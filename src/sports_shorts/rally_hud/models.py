"""Intermediate JSON metadata and debug diagnostics models for Rally Hit Counter."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class RallyHitMetadata:
    """Canonical intermediate JSON output separating audio detection from visual rendering."""

    video_id: str
    duration: float
    total_hits: int
    hit_timestamps: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.video_id or not self.video_id.strip():
            raise ValueError("video_id cannot be empty.")
        if self.duration < 0.0:
            raise ValueError("duration cannot be negative.")
        cleaned = tuple(sorted(round(float(t), 3) for t in self.hit_timestamps if float(t) >= 0.0))
        object.__setattr__(self, "hit_timestamps", cleaned)
        object.__setattr__(self, "total_hits", len(cleaned))

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_id": self.video_id,
            "duration": round(float(self.duration), 3),
            "total_hits": self.total_hits,
            "hit_timestamps": [round(float(t), 3) for t in self.hit_timestamps],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RallyHitMetadata:
        raw_hits = data.get("hit_timestamps", ())
        if not isinstance(raw_hits, (list, tuple)):
            raise ValueError("hit_timestamps must be a list of timestamps in seconds.")
        timestamps = tuple(float(item) for item in raw_hits)
        return cls(
            video_id=str(data.get("video_id", "rally")),
            duration=float(data.get("duration", 0.0)),
            total_hits=len(timestamps),
            hit_timestamps=timestamps,
        )

    def save_json(self, path: Path) -> Path:
        """Atomically write the intermediate metadata JSON to disk."""
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=".hits_", suffix=".tmp", dir=path.parent)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
        return path

    @classmethod
    def load_json(cls, path: Path) -> RallyHitMetadata:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Expected a JSON object in {path}")
        return cls.from_dict(raw)


@dataclass(frozen=True, slots=True)
class HitDebugEntry:
    hit_number: int
    timestamp_s: float
    gap_from_prev_s: float | None
    onset_strength: float


@dataclass(frozen=True, slots=True)
class AudioAnalysisDebugInfo:
    """Tuning diagnostics to help adjust delta, min_wait_sec, and hpss_margin."""

    video_id: str
    duration_s: float
    sample_rate: int
    hpss_margin: float
    bandpass_low_hz: float
    bandpass_high_hz: float
    min_wait_sec: float
    delta: float
    onset_env_min: float
    onset_env_median: float
    onset_env_p90: float
    onset_env_max: float
    entries: tuple[HitDebugEntry, ...]
    warnings: tuple[str, ...] = ()

    def format_report(self) -> str:
        lines = [
            f"=== Rally Audio Onset Debug Report: {self.video_id} ===",
            f"Duration:       {self.duration_s:.3f} s",
            f"Sample rate:    {self.sample_rate} Hz (mono)",
            f"HPSS margin:    {self.hpss_margin:.2f}",
            f"Bandpass:       {self.bandpass_low_hz:.0f}–{self.bandpass_high_hz:.0f} Hz (Butterworth 4th-order zero-phase)",
            f"Peak picking:   min_wait_sec={self.min_wait_sec:.3f}s, delta={self.delta:.3f}",
            f"Onset envelope: min={self.onset_env_min:.4f}, median={self.onset_env_median:.4f}, "
            f"p90={self.onset_env_p90:.4f}, max={self.onset_env_max:.4f}",
            f"Total hits:     {len(self.entries)}",
        ]
        if self.warnings:
            lines.append("Warnings:")
            for w in self.warnings:
                lines.append(f"  - {w}")
        lines.append("")
        lines.append("Hit # | Time (s) | Gap (s) | Norm Strength")
        lines.append("------+----------+---------+--------------")
        for entry in self.entries:
            gap_str = f"{entry.gap_from_prev_s:7.3f}" if entry.gap_from_prev_s is not None else "    ---"
            lines.append(
                f"{entry.hit_number:5d} | {entry.timestamp_s:8.3f} | {gap_str} | {entry.onset_strength:13.4f}"
            )
        return "\n".join(lines) + "\n"
