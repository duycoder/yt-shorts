"""Versioned, data-driven Phase 6 StyleProfile schema with validation and migration."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from sports_shorts.clips.models import OutputMode
from sports_shorts.composition.models import AspectRatio, BackgroundStyle, FallbackBehavior, FramingMode
from sports_shorts.editing.models import (
    ColorPreset,
    LowFpsSlowMoPolicy,
    OperationType,
    SlowMoFrequencyPreset,
    SpeedCurve,
    TextAnimation,
    TextTemplate,
    TransitionType,
    ZoomDirection,
    ZoomIntensityPreset,
)
from sports_shorts.highlights.models import Sport

STYLE_SCHEMA_VERSION = 1
STYLE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class StyleCategory(StrEnum):
    CINEMATIC = "cinematic"
    VIRAL = "viral"
    BROADCAST = "broadcast"
    STORYTELLING = "storytelling"
    HYPER = "hyper"
    CLEAN = "clean"
    SPORT_VARIANT = "sport_variant"
    CUSTOM = "custom"
    REFERENCE_PROPOSED = "reference_proposed"


class TargetPlatform(StrEnum):
    YOUTUBE_SHORTS = "youtube_shorts"
    TIKTOK = "tiktok"
    REELS = "reels"
    GENERAL = "general"


def _check_hex(value: str, label: str) -> None:
    if not HEX_COLOR_RE.match(value):
        raise ValueError(f"{label} must be a 6-digit hex color like #FFFFFF.")


@dataclass(frozen=True, slots=True)
class PacingConfig:
    output_mode: OutputMode = OutputMode.COMBINED
    target_duration_ms: int = 30_000
    min_segment_duration_ms: int = 1_000
    max_segment_duration_ms: int = 20_000
    max_outputs: int = 3
    pre_roll_ms: int = 250
    post_roll_ms: int = 250

    def __post_init__(self) -> None:
        if not 1_000 <= self.target_duration_ms <= 600_000:
            raise ValueError("Style target_duration_ms must be between 1 and 600 seconds.")
        if self.min_segment_duration_ms < 1_000:
            raise ValueError("Style min_segment_duration_ms must be at least 1,000 ms.")
        if not self.min_segment_duration_ms <= self.max_segment_duration_ms <= 600_000:
            raise ValueError("Style max_segment_duration_ms must be >= min and <= 600 seconds.")
        if not 1 <= self.max_outputs <= 100:
            raise ValueError("Style max_outputs must be between 1 and 100.")
        if not 0 <= self.pre_roll_ms <= 10_000 or not 0 <= self.post_roll_ms <= 10_000:
            raise ValueError("Style pre_roll_ms and post_roll_ms must be between 0 and 10 seconds.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_mode": self.output_mode.value,
            "target_duration_ms": self.target_duration_ms,
            "min_segment_duration_ms": self.min_segment_duration_ms,
            "max_segment_duration_ms": self.max_segment_duration_ms,
            "max_outputs": self.max_outputs,
            "pre_roll_ms": self.pre_roll_ms,
            "post_roll_ms": self.post_roll_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PacingConfig:
        return cls(
            output_mode=OutputMode(str(data.get("output_mode", "combined"))),
            target_duration_ms=int(data.get("target_duration_ms", 30_000)),
            min_segment_duration_ms=int(data.get("min_segment_duration_ms", 1_000)),
            max_segment_duration_ms=int(data.get("max_segment_duration_ms", 20_000)),
            max_outputs=int(data.get("max_outputs", 3)),
            pre_roll_ms=int(data.get("pre_roll_ms", 250)),
            post_roll_ms=int(data.get("post_roll_ms", 250)),
        )


@dataclass(frozen=True, slots=True)
class TransitionConfig:
    enabled: bool = False
    transition_type: TransitionType = TransitionType.HARD_CUT
    duration_ms: int = 300

    def __post_init__(self) -> None:
        if self.transition_type is TransitionType.CROSSFADE and not 100 <= self.duration_ms <= 1_500:
            raise ValueError("Style crossfade duration_ms must be between 100 and 1,500 ms.")
        if self.duration_ms < 0:
            raise ValueError("Style transition duration_ms cannot be negative.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "transition_type": self.transition_type.value,
            "duration_ms": self.duration_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TransitionConfig:
        return cls(
            enabled=bool(data.get("enabled", False)),
            transition_type=TransitionType(str(data.get("transition_type", "hard_cut"))),
            duration_ms=int(data.get("duration_ms", 300)),
        )


@dataclass(frozen=True, slots=True)
class ZoomMotionConfig:
    intensity_preset: ZoomIntensityPreset = ZoomIntensityPreset.OFF
    direction: ZoomDirection = ZoomDirection.IN
    max_zoom: float = 1.12

    def __post_init__(self) -> None:
        if not 1.00 <= self.max_zoom <= 1.45:
            raise ValueError("Style zoom max_zoom must be between 1.00 and 1.45.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "intensity_preset": self.intensity_preset.value,
            "direction": self.direction.value,
            "max_zoom": self.max_zoom,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ZoomMotionConfig:
        return cls(
            intensity_preset=ZoomIntensityPreset(str(data.get("intensity_preset", "off"))),
            direction=ZoomDirection(str(data.get("direction", "in"))),
            max_zoom=float(data.get("max_zoom", 1.12)),
        )


@dataclass(frozen=True, slots=True)
class SlowMoConfig:
    frequency_preset: SlowMoFrequencyPreset = SlowMoFrequencyPreset.OFF
    factor: float = 0.75
    curve: SpeedCurve = SpeedCurve.EASE_IN_OUT
    low_fps_policy: LowFpsSlowMoPolicy = LowFpsSlowMoPolicy.CLAMP_SAFE

    def __post_init__(self) -> None:
        if not 0.45 <= self.factor <= 1.50:
            raise ValueError("Style slow-motion factor must be between 0.45 and 1.50.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "frequency_preset": self.frequency_preset.value,
            "factor": self.factor,
            "curve": self.curve.value,
            "low_fps_policy": self.low_fps_policy.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SlowMoConfig:
        return cls(
            frequency_preset=SlowMoFrequencyPreset(str(data.get("frequency_preset", "off"))),
            factor=float(data.get("factor", 0.75)),
            curve=SpeedCurve(str(data.get("curve", "ease_in_out"))),
            low_fps_policy=LowFpsSlowMoPolicy(str(data.get("low_fps_policy", "clamp_safe"))),
        )


@dataclass(frozen=True, slots=True)
class TypographyTheme:
    title_template: TextTemplate = TextTemplate.TOP_HEADLINE
    title_animation: TextAnimation = TextAnimation.FADE
    caption_animation: TextAnimation = TextAnimation.POP
    font_family: str = "Segoe UI"
    title_font_size: int = 44
    caption_font_size: int = 40
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FACC15"
    stroke_color: str = "#111827"
    stroke_width: int = 3
    box_color: str = "#111827"
    box_opacity: float = 0.70
    title_anchor_y: float = 0.13
    caption_anchor_y: float = 0.84
    enable_title_by_default: bool = False
    default_title_text: str = "Match Highlight"

    def __post_init__(self) -> None:
        if not 16 <= self.title_font_size <= 110:
            raise ValueError("Style title_font_size must be between 16 and 110.")
        if not 16 <= self.caption_font_size <= 96:
            raise ValueError("Style caption_font_size must be between 16 and 96.")
        _check_hex(self.text_color, "text_color")
        _check_hex(self.highlight_color, "highlight_color")
        _check_hex(self.stroke_color, "stroke_color")
        _check_hex(self.box_color, "box_color")
        if not 0 <= self.stroke_width <= 12:
            raise ValueError("Style stroke_width must be between 0 and 12.")
        if not 0.0 <= self.box_opacity <= 1.0:
            raise ValueError("Style box_opacity must be between 0 and 1.")
        if not 0.05 <= self.title_anchor_y <= 0.95 or not 0.05 <= self.caption_anchor_y <= 0.95:
            raise ValueError("Style anchor_y coordinates must be between 0.05 and 0.95.")
        if self.title_template is TextTemplate.PLAYER_LABEL and self.enable_title_by_default:
            raise ValueError("Built-in or default styles cannot auto-enable unverified player/team labels.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "title_template": self.title_template.value,
            "title_animation": self.title_animation.value,
            "caption_animation": self.caption_animation.value,
            "font_family": self.font_family,
            "title_font_size": self.title_font_size,
            "caption_font_size": self.caption_font_size,
            "text_color": self.text_color,
            "highlight_color": self.highlight_color,
            "stroke_color": self.stroke_color,
            "stroke_width": self.stroke_width,
            "box_color": self.box_color,
            "box_opacity": self.box_opacity,
            "title_anchor_y": self.title_anchor_y,
            "caption_anchor_y": self.caption_anchor_y,
            "enable_title_by_default": self.enable_title_by_default,
            "default_title_text": self.default_title_text,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TypographyTheme:
        return cls(
            title_template=TextTemplate(str(data.get("title_template", "top_headline"))),
            title_animation=TextAnimation(str(data.get("title_animation", "fade"))),
            caption_animation=TextAnimation(str(data.get("caption_animation", "pop"))),
            font_family=str(data.get("font_family", "Segoe UI")),
            title_font_size=int(data.get("title_font_size", 44)),
            caption_font_size=int(data.get("caption_font_size", 40)),
            text_color=str(data.get("text_color", "#FFFFFF")),
            highlight_color=str(data.get("highlight_color", "#FACC15")),
            stroke_color=str(data.get("stroke_color", "#111827")),
            stroke_width=int(data.get("stroke_width", 3)),
            box_color=str(data.get("box_color", "#111827")),
            box_opacity=float(data.get("box_opacity", 0.70)),
            title_anchor_y=float(data.get("title_anchor_y", 0.13)),
            caption_anchor_y=float(data.get("caption_anchor_y", 0.84)),
            enable_title_by_default=bool(data.get("enable_title_by_default", False)),
            default_title_text=str(data.get("default_title_text", "Match Highlight")),
        )


@dataclass(frozen=True, slots=True)
class ColorTheme:
    enabled: bool = False
    preset: ColorPreset = ColorPreset.NONE
    contrast: float = 1.0
    brightness: float = 0.0
    saturation: float = 1.0

    def __post_init__(self) -> None:
        if not 0.70 <= self.contrast <= 1.45:
            raise ValueError("Style color contrast must be between 0.70 and 1.45.")
        if not -0.25 <= self.brightness <= 0.25:
            raise ValueError("Style color brightness must be between -0.25 and +0.25.")
        if not 0.50 <= self.saturation <= 1.55:
            raise ValueError("Style color saturation must be between 0.50 and 1.55.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "preset": self.preset.value,
            "contrast": self.contrast,
            "brightness": self.brightness,
            "saturation": self.saturation,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ColorTheme:
        return cls(
            enabled=bool(data.get("enabled", False)),
            preset=ColorPreset(str(data.get("preset", "none"))),
            contrast=float(data.get("contrast", 1.0)),
            brightness=float(data.get("brightness", 0.0)),
            saturation=float(data.get("saturation", 1.0)),
        )


@dataclass(frozen=True, slots=True)
class AudioStyleConfig:
    keep_commentary: bool = True
    gain_db: float = 0.0
    loudness_normalize: bool = True
    target_lufs: float = -16.0
    fade_in_ms: int = 200
    fade_out_ms: int = 300
    music_asset_path: str = ""
    music_license_attested: bool = False
    music_gain_db: float = -16.0
    duck_under_commentary: bool = True

    def __post_init__(self) -> None:
        if not -24.0 <= self.gain_db <= 12.0:
            raise ValueError("Style audio gain_db must be between -24 and +12 dB.")
        if not -24.0 <= self.target_lufs <= -12.0:
            raise ValueError("Style target_lufs must be between -24 and -12 LUFS.")
        if not 0 <= self.fade_in_ms <= 3_000 or not 0 <= self.fade_out_ms <= 3_000:
            raise ValueError("Style audio fades must be between 0 and 3,000 ms.")
        if not -36.0 <= self.music_gain_db <= 0.0:
            raise ValueError("Style music_gain_db must be between -36 and 0 dB.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "keep_commentary": self.keep_commentary,
            "gain_db": self.gain_db,
            "loudness_normalize": self.loudness_normalize,
            "target_lufs": self.target_lufs,
            "fade_in_ms": self.fade_in_ms,
            "fade_out_ms": self.fade_out_ms,
            "music_asset_path": self.music_asset_path,
            "music_license_attested": self.music_license_attested,
            "music_gain_db": self.music_gain_db,
            "duck_under_commentary": self.duck_under_commentary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AudioStyleConfig:
        return cls(
            keep_commentary=bool(data.get("keep_commentary", True)),
            gain_db=float(data.get("gain_db", 0.0)),
            loudness_normalize=bool(data.get("loudness_normalize", True)),
            target_lufs=float(data.get("target_lufs", -16.0)),
            fade_in_ms=int(data.get("fade_in_ms", 200)),
            fade_out_ms=int(data.get("fade_out_ms", 300)),
            music_asset_path=str(data.get("music_asset_path", "")),
            music_license_attested=bool(data.get("music_license_attested", False)),
            music_gain_db=float(data.get("music_gain_db", -16.0)),
            duck_under_commentary=bool(data.get("duck_under_commentary", True)),
        )


@dataclass(frozen=True, slots=True)
class CompositionPreferences:
    aspect_ratio: AspectRatio = AspectRatio.VERTICAL
    framing_mode: FramingMode = FramingMode.SMART_TRACK
    background_style: BackgroundStyle = BackgroundStyle.BLUR
    low_confidence_fallback: FallbackBehavior = FallbackBehavior.FIT_BACKGROUND
    safe_area_percent: int = 8
    auto_detect_scoreboard: bool = False
    max_movement_per_second: float = 0.42
    look_ahead_ms: int = 500

    def __post_init__(self) -> None:
        if not 0 <= self.safe_area_percent <= 20:
            raise ValueError("Style safe_area_percent must be between 0 and 20.")
        if not 0.05 <= self.max_movement_per_second <= 2.0:
            raise ValueError("Style max_movement_per_second must be between 0.05 and 2.0.")
        if not 0 <= self.look_ahead_ms <= 5_000:
            raise ValueError("Style look_ahead_ms must be between 0 and 5,000 ms.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "aspect_ratio": self.aspect_ratio.value,
            "framing_mode": self.framing_mode.value,
            "background_style": self.background_style.value,
            "low_confidence_fallback": self.low_confidence_fallback.value,
            "safe_area_percent": self.safe_area_percent,
            "auto_detect_scoreboard": self.auto_detect_scoreboard,
            "max_movement_per_second": self.max_movement_per_second,
            "look_ahead_ms": self.look_ahead_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CompositionPreferences:
        return cls(
            aspect_ratio=AspectRatio(str(data.get("aspect_ratio", "9:16"))),
            framing_mode=FramingMode(str(data.get("framing_mode", "smart_track"))),
            background_style=BackgroundStyle(str(data.get("background_style", "blur"))),
            low_confidence_fallback=FallbackBehavior(str(data.get("low_confidence_fallback", "fit_background"))),
            safe_area_percent=int(data.get("safe_area_percent", 8)),
            auto_detect_scoreboard=bool(data.get("auto_detect_scoreboard", False)),
            max_movement_per_second=float(data.get("max_movement_per_second", 0.42)),
            look_ahead_ms=int(data.get("look_ahead_ms", 500)),
        )


@dataclass(frozen=True, slots=True)
class StyleProfile:
    """Reusable, versioned editing + composition configuration independent of highlight scoring."""

    style_id: str
    name: str
    description: str
    version: str = "1.0.0"
    schema_version: int = STYLE_SCHEMA_VERSION
    category: StyleCategory = StyleCategory.CUSTOM
    supported_sports: tuple[Sport, ...] = (Sport.GENERAL,)
    pacing: PacingConfig = field(default_factory=PacingConfig)
    transitions: TransitionConfig = field(default_factory=TransitionConfig)
    zoom: ZoomMotionConfig = field(default_factory=ZoomMotionConfig)
    slow_motion: SlowMoConfig = field(default_factory=SlowMoConfig)
    typography: TypographyTheme = field(default_factory=TypographyTheme)
    color: ColorTheme = field(default_factory=ColorTheme)
    audio: AudioStyleConfig = field(default_factory=AudioStyleConfig)
    composition: CompositionPreferences = field(default_factory=CompositionPreferences)
    intensity: float = 1.0
    prohibited_effects: tuple[OperationType, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    fallback_notes: str = "Unsupported effects fall back gracefully without altering accepted highlights."
    is_builtin: bool = False
    source_note: str = ""

    def __post_init__(self) -> None:
        if not STYLE_ID_RE.match(self.style_id):
            raise ValueError("style_id must be 2–64 lowercase alphanumeric, dash, or underscore characters.")
        if not self.name.strip() or len(self.name.strip()) > 80:
            raise ValueError("Style name must contain between 1 and 80 characters.")
        if not self.version.strip():
            raise ValueError("Style version cannot be empty.")
        if self.schema_version != STYLE_SCHEMA_VERSION:
            raise ValueError(f"Unsupported StyleProfile schema_version: {self.schema_version}")
        if not self.supported_sports:
            raise ValueError("StyleProfile must support at least one sport.")
        if not 0.0 <= self.intensity <= 1.5:
            raise ValueError("Style intensity must be between 0.0 and 1.5.")

    def version_snapshot(self, applied_intensity: float | None = None) -> dict[str, Any]:
        return {
            "style_id": self.style_id,
            "name": self.name,
            "version": self.version,
            "schema_version": self.schema_version,
            "category": self.category.value,
            "intensity": round(self.intensity if applied_intensity is None else applied_intensity, 3),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "style_id": self.style_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "schema_version": self.schema_version,
            "category": self.category.value,
            "supported_sports": [s.value for s in self.supported_sports],
            "pacing": self.pacing.to_dict(),
            "transitions": self.transitions.to_dict(),
            "zoom": self.zoom.to_dict(),
            "slow_motion": self.slow_motion.to_dict(),
            "typography": self.typography.to_dict(),
            "color": self.color.to_dict(),
            "audio": self.audio.to_dict(),
            "composition": self.composition.to_dict(),
            "intensity": self.intensity,
            "prohibited_effects": [op.value for op in self.prohibited_effects],
            "required_capabilities": list(self.required_capabilities),
            "fallback_notes": self.fallback_notes,
            "is_builtin": self.is_builtin,
            "source_note": self.source_note,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, force_builtin: bool | None = None) -> StyleProfile:
        migrated = migrate_style_dict(raw)
        sports = tuple(Sport(str(s)) for s in migrated.get("supported_sports", ["general"]))
        prohibited = tuple(OperationType(str(op)) for op in migrated.get("prohibited_effects", ()))
        is_builtin = bool(migrated.get("is_builtin", False)) if force_builtin is None else force_builtin
        return cls(
            style_id=str(migrated["style_id"]),
            name=str(migrated["name"]),
            description=str(migrated.get("description", "")),
            version=str(migrated.get("version", "1.0.0")),
            schema_version=int(migrated.get("schema_version", STYLE_SCHEMA_VERSION)),
            category=StyleCategory(str(migrated.get("category", "custom"))),
            supported_sports=sports,
            pacing=PacingConfig.from_dict(dict(migrated.get("pacing", {}))),
            transitions=TransitionConfig.from_dict(dict(migrated.get("transitions", {}))),
            zoom=ZoomMotionConfig.from_dict(dict(migrated.get("zoom", {}))),
            slow_motion=SlowMoConfig.from_dict(dict(migrated.get("slow_motion", {}))),
            typography=TypographyTheme.from_dict(dict(migrated.get("typography", {}))),
            color=ColorTheme.from_dict(dict(migrated.get("color", {}))),
            audio=AudioStyleConfig.from_dict(dict(migrated.get("audio", {}))),
            composition=CompositionPreferences.from_dict(dict(migrated.get("composition", {}))),
            intensity=float(migrated.get("intensity", 1.0)),
            prohibited_effects=prohibited,
            required_capabilities=tuple(str(c) for c in migrated.get("required_capabilities", ())),
            fallback_notes=str(
                migrated.get(
                    "fallback_notes",
                    "Unsupported effects fall back gracefully without altering accepted highlights.",
                )
            ),
            is_builtin=is_builtin,
            source_note=str(migrated.get("source_note", "")),
        )


def migrate_style_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate legacy schema_version 0 style payloads safely to schema_version 1."""
    if not isinstance(data, dict):
        raise ValueError("Style profile JSON must be an object.")
    version = int(data.get("schema_version", 0))
    if version > STYLE_SCHEMA_VERSION:
        raise ValueError(
            f"Style profile uses newer schema_version {version} (supported: <= {STYLE_SCHEMA_VERSION})."
        )
    migrated = dict(data)
    if version == 0:
        # Legacy v0 used flat keys `id`, `sports`, `color_preset`, `framing_mode`
        if "style_id" not in migrated and "id" in migrated:
            migrated["style_id"] = migrated.pop("id")
        if "supported_sports" not in migrated and "sports" in migrated:
            migrated["supported_sports"] = migrated.pop("sports")
        if "color" not in migrated and "color_preset" in migrated:
            preset = str(migrated.pop("color_preset"))
            migrated["color"] = {"enabled": preset != "none", "preset": preset}
        if "composition" not in migrated and "framing_mode" in migrated:
            migrated["composition"] = {"framing_mode": str(migrated.pop("framing_mode"))}
        migrated["schema_version"] = STYLE_SCHEMA_VERSION
    return migrated


def slugify_style_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    if len(slug) < 2:
        slug = "custom_style"
    return slug[:60]
