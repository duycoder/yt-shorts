"""Configuration schema and JSON loader for Rally Hit Counter & Progress Bar (Phase 1)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ProgressBarMode(StrEnum):
    SMOOTH = "smooth"
    STEPPED = "stepped"


class ProgressBarPosition(StrEnum):
    TOP_EDGE = "top_edge"
    BELOW_COURT = "below_court"
    CUSTOM_Y = "custom_y"


def default_config_path() -> Path:
    return Path(__file__).resolve().parent / "default_config.json"


@dataclass(frozen=True, slots=True)
class RallyHudConfig:
    """Opt-in configuration for Rally Hit Counter (.ass) & Progress Bar (FFmpeg filter)."""

    enable_hit_counter: bool = False
    enable_progress_bar: bool = False

    # Audio extraction & onset detection (Step 1 & 2)
    sample_rate: int = 22_050
    hpss_margin: float = 3.0
    bandpass_low_hz: float = 1_500.0
    bandpass_high_hz: float = 6_000.0
    bandpass_order: int = 4
    hop_length: int = 512
    min_wait_sec: float = 0.28
    delta: float = 0.15
    backtrack: bool = False
    max_impulse_fwhm_ms: float = 48.0
    min_attack_ratio: float = 3.0
    min_decay_ratio: float = 3.0

    # Rally Hit Counter styling & Shorts Safe Zone (Step 3)
    counter_label_format: str = "HITS: {count}"
    counter_font_name: str = "Bahnschrift"
    counter_font_size: int = 74
    counter_pop_scale_percent: int = 125
    counter_pop_duration_ms: int = 100
    counter_x_ratio: float = 0.50
    counter_y_ratio: float = 0.68
    color_low_hex: str = "#FFFFFF"
    color_mid_hex: str = "#FFAE00"
    color_high_hex: str = "#FF2A2A"
    color_outline_hex: str = "#000000"
    mid_heat_threshold: int = 15
    high_heat_threshold: int = 30

    # Progress Bar styling & positioning (Step 4)
    progress_bar_mode: ProgressBarMode = ProgressBarMode.SMOOTH
    progress_bar_position: ProgressBarPosition = ProgressBarPosition.TOP_EDGE
    progress_bar_height_px: int = 10
    progress_bar_margin_x_px: int = 48
    progress_bar_y_ratio: float = 0.055
    progress_bar_fill_hex: str = "#FFD60A"
    progress_bar_track_hex: str = "#000000"
    progress_bar_track_opacity: float = 0.48

    # Shorts retention & publishing helpers (opt-in, default OFF)
    tight_trim_enabled: bool = False
    trim_lead_in_ms: int = 500
    trim_floor_tail_ms: int = 750
    trim_min_duration_ms: int = 2_000
    loop_audio_polish: bool = False
    enable_smash_sfx: bool = False
    smash_sfx_threshold: float = 0.78
    smash_sfx_max_count: int = 3
    smash_sfx_gain: float = 0.24
    export_youtube_metadata: bool = False
    best_moment_note: str = ""
    publish_max_per_day: int = 1

    # Intermediate data persistence & optional pre-computed JSON reuse
    save_intermediate_json: bool = True
    precomputed_hits_json: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.progress_bar_mode, str) and not isinstance(self.progress_bar_mode, ProgressBarMode):
            object.__setattr__(self, "progress_bar_mode", ProgressBarMode(self.progress_bar_mode))
        if isinstance(self.progress_bar_position, str) and not isinstance(
            self.progress_bar_position, ProgressBarPosition
        ):
            object.__setattr__(self, "progress_bar_position", ProgressBarPosition(self.progress_bar_position))

        if not 8_000 <= self.sample_rate <= 96_000:
            raise ValueError("sample_rate must be between 8000 and 96000 Hz.")
        if not 1.0 <= self.hpss_margin <= 12.0:
            raise ValueError("hpss_margin must be between 1.0 and 12.0.")
        nyquist = self.sample_rate / 2.0
        if not (50.0 <= self.bandpass_low_hz < self.bandpass_high_hz < nyquist):
            raise ValueError(
                f"Bandpass range must satisfy 50 <= low < high < Nyquist ({nyquist:.0f} Hz)."
            )
        if not 1 <= self.bandpass_order <= 8:
            raise ValueError("bandpass_order must be between 1 and 8.")
        if self.hop_length not in {128, 256, 512, 1024}:
            raise ValueError("hop_length must be one of 128, 256, 512, or 1024.")
        if not 0.05 <= self.min_wait_sec <= 3.0:
            raise ValueError("min_wait_sec must be between 0.05 and 3.0 seconds.")
        if not 0.01 <= self.delta <= 2.0:
            raise ValueError("delta must be between 0.01 and 2.0.")
        if not 12.0 <= self.max_impulse_fwhm_ms <= 200.0:
            raise ValueError("max_impulse_fwhm_ms must be between 12 and 200 ms.")
        if not 1.0 <= self.min_attack_ratio <= 20.0 or not 1.0 <= self.min_decay_ratio <= 20.0:
            raise ValueError("min_attack_ratio and min_decay_ratio must be between 1.0 and 20.0.")
        if not 24 <= self.counter_font_size <= 220:
            raise ValueError("counter_font_size must be between 24 and 220.")
        if not 100 <= self.counter_pop_scale_percent <= 200:
            raise ValueError("counter_pop_scale_percent must be between 100 and 200.")
        if not 0 <= self.counter_pop_duration_ms <= 500:
            raise ValueError("counter_pop_duration_ms must be between 0 and 500 ms.")
        if not 0.05 <= self.counter_x_ratio <= 0.90:
            raise ValueError("counter_x_ratio must be between 0.05 and 0.90.")
        if not 0.05 <= self.counter_y_ratio <= 0.72:
            raise ValueError("counter_y_ratio must stay in the YouTube Shorts safe zone (0.05 to 0.72).")
        if not 1 < self.mid_heat_threshold < self.high_heat_threshold:
            raise ValueError("Heat thresholds must satisfy 1 < mid_heat_threshold < high_heat_threshold.")
        if not 4 <= self.progress_bar_height_px <= 36:
            raise ValueError("progress_bar_height_px must be between 4 and 36.")
        if not 0 <= self.progress_bar_margin_x_px <= 300:
            raise ValueError("progress_bar_margin_x_px must be between 0 and 300.")
        if not 0.0 <= self.progress_bar_y_ratio <= 0.85:
            raise ValueError("progress_bar_y_ratio must be between 0.0 and 0.85.")
        if not 0.0 <= self.progress_bar_track_opacity <= 1.0:
            raise ValueError("progress_bar_track_opacity must be between 0.0 and 1.0.")
        if not 100 <= self.trim_lead_in_ms <= 3_000:
            raise ValueError("trim_lead_in_ms must be between 100 and 3000 ms.")
        if not 150 <= self.trim_floor_tail_ms <= 3_000:
            raise ValueError("trim_floor_tail_ms must be between 150 and 3000 ms.")
        if not 1_000 <= self.trim_min_duration_ms <= 15_000:
            raise ValueError("trim_min_duration_ms must be between 1000 and 15000 ms.")
        if not 0.40 <= self.smash_sfx_threshold <= 0.98:
            raise ValueError("smash_sfx_threshold must be between 0.40 and 0.98.")
        if not 1 <= self.smash_sfx_max_count <= 8:
            raise ValueError("smash_sfx_max_count must be between 1 and 8.")
        if not 0.05 <= self.smash_sfx_gain <= 0.60:
            raise ValueError("smash_sfx_gain must be between 0.05 and 0.60.")
        if not 1 <= self.publish_max_per_day <= 3:
            raise ValueError("publish_max_per_day must be between 1 and 3.")

        for field_name in (
            "color_low_hex",
            "color_mid_hex",
            "color_high_hex",
            "color_outline_hex",
            "progress_bar_fill_hex",
            "progress_bar_track_hex",
        ):
            val = str(getattr(self, field_name))
            if not HEX_COLOR_RE.fullmatch(val):
                raise ValueError(f"{field_name} must be a #RRGGBB hex color, got {val!r}.")

    @property
    def is_enabled(self) -> bool:
        """True when visual HUD overlays (Hit Counter or Progress Bar) should be rendered."""
        return bool(self.enable_hit_counter or self.enable_progress_bar)

    @property
    def has_any_feature(self) -> bool:
        """True when any visual HUD, tight trim, loop polish, smash SFX, or YouTube metadata feature is active."""
        return bool(
            self.is_enabled
            or self.tight_trim_enabled
            or self.loop_audio_polish
            or self.enable_smash_sfx
            or self.export_youtube_metadata
        )

    @property
    def needs_audio_analysis(self) -> bool:
        return bool(
            self.enable_hit_counter
            or (self.enable_progress_bar and self.progress_bar_mode is ProgressBarMode.STEPPED)
            or self.tight_trim_enabled
            or self.enable_smash_sfx
            or self.export_youtube_metadata
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["progress_bar_mode"] = self.progress_bar_mode.value
        payload["progress_bar_position"] = self.progress_bar_position.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RallyHudConfig:
        base = cls()
        kwargs: dict[str, Any] = {}
        valid_fields = {f for f in asdict(base)}
        for key, value in data.items():
            if key not in valid_fields:
                continue
            if key == "progress_bar_mode":
                kwargs[key] = ProgressBarMode(str(value))
            elif key == "progress_bar_position":
                kwargs[key] = ProgressBarPosition(str(value))
            else:
                kwargs[key] = value
        return replace(base, **kwargs)

    @classmethod
    def load_json(cls, path: Path | None = None) -> RallyHudConfig:
        target = path or default_config_path()
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Rally HUD config must be a JSON object: {target}")
        return cls.from_dict(raw)

    def save_json(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path
