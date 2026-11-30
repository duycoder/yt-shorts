"""Typed, validated, serializable Phase 5 editing operations and EditPlan schema."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
EDIT_PLAN_SCHEMA_VERSION = 1


class OperationType(StrEnum):
    CUT = "cut"
    TRANSITION = "transition"
    ZOOM = "zoom"
    SPEED_CHANGE = "speed_change"
    FREEZE_FRAME = "freeze_frame"
    TEXT_OVERLAY = "text_overlay"
    CAPTION_TRACK = "caption_track"
    AUDIO_GAIN = "audio_gain"
    AUDIO_FADE = "audio_fade"
    MUSIC_TRACK = "music_track"
    COLOR_ADJUSTMENT = "color_adjustment"


class TransitionType(StrEnum):
    HARD_CUT = "hard_cut"
    CROSSFADE = "crossfade"


class ZoomDirection(StrEnum):
    IN = "in"
    OUT = "out"
    PULSE = "pulse"


class ZoomIntensityPreset(StrEnum):
    OFF = "off"
    SUBTLE = "subtle"
    MODERATE = "moderate"
    STRONG = "strong"


class SlowMoFrequencyPreset(StrEnum):
    OFF = "off"
    PEAK_ONLY = "peak_only"
    SELECTIVE = "selective"


class SpeedCurve(StrEnum):
    CONSTANT = "constant"
    EASE_IN_OUT = "ease_in_out"
    RAMP_IN = "ramp_in"
    RAMP_OUT = "ramp_out"


class LowFpsSlowMoPolicy(StrEnum):
    CLAMP_SAFE = "clamp_safe"
    SKIP_WITH_WARNING = "skip_with_warning"
    ALLOW_FRAME_HOLD = "allow_frame_hold"


class TextTemplate(StrEnum):
    TOP_HEADLINE = "top_headline"
    LOWER_THIRD = "lower_third"
    CALLOUT = "callout"
    PLAYER_LABEL = "player_label"


class TextAnimation(StrEnum):
    NONE = "none"
    FADE = "fade"
    SLIDE_UP = "slide_up"
    POP = "pop"
    SLIDE = "slide"
    SCALE = "scale"
    TYPEWRITER = "typewriter"


class TextAlignment(StrEnum):
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"


class ColorPreset(StrEnum):
    NONE = "none"
    CRISP_CONTRAST = "crisp_contrast"
    VIBRANT_COURT = "vibrant_court"
    CLEAN_NEUTRAL = "clean_neutral"
    CUSTOM = "custom"


COLOR_PRESET_VALUES: dict[ColorPreset, tuple[float, float, float]] = {
    ColorPreset.NONE: (1.0, 0.0, 1.0),
    ColorPreset.CRISP_CONTRAST: (1.08, 0.01, 1.05),
    ColorPreset.VIBRANT_COURT: (1.05, 0.01, 1.16),
    ColorPreset.CLEAN_NEUTRAL: (1.03, 0.02, 0.96),
}

TEMPLATE_DEFAULT_ANCHORS: dict[TextTemplate, tuple[float, float]] = {
    TextTemplate.TOP_HEADLINE: (0.50, 0.12),
    TextTemplate.LOWER_THIRD: (0.50, 0.80),
    TextTemplate.CALLOUT: (0.50, 0.24),
    TextTemplate.PLAYER_LABEL: (0.50, 0.76),
}


def _validate_base(operation_id: str, start_ms: int, end_ms: int | None) -> None:
    if not operation_id or not operation_id.strip():
        raise ValueError("Every editing operation requires a non-empty operation_id.")
    if start_ms < 0:
        raise ValueError("Operation timeline_start_ms cannot be negative.")
    if end_ms is not None and end_ms <= start_ms:
        raise ValueError("Operation timeline_end_ms must be greater than timeline_start_ms.")


def _validate_hex_color(value: str, label: str) -> None:
    if not HEX_COLOR_RE.match(value):
        raise ValueError(f"{label} must be a 6-digit hex color such as #FFFFFF.")


@dataclass(frozen=True, slots=True)
class CutOperation:
    operation_id: str
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    segment_index: int = 0
    trim_lead_ms: int = 0
    trim_tail_ms: int = 0
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.CUT, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if self.segment_index < 0:
            raise ValueError("Cut segment_index cannot be negative.")
        if self.trim_lead_ms < 0 or self.trim_tail_ms < 0:
            raise ValueError("Cut trim adjustments cannot be negative.")
        if self.trim_lead_ms > 10_000 or self.trim_tail_ms > 10_000:
            raise ValueError("Cut trim adjustments cannot exceed 10 seconds.")


@dataclass(frozen=True, slots=True)
class TransitionOperation:
    operation_id: str
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    boundary_index: int | None = None  # None applies to segment boundaries selectively
    transition_type: TransitionType = TransitionType.CROSSFADE
    duration_ms: int = 350
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.TRANSITION, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if self.boundary_index is not None and self.boundary_index < 0:
            raise ValueError("Transition boundary_index cannot be negative.")
        if self.transition_type is TransitionType.CROSSFADE and not 100 <= self.duration_ms <= 1_500:
            raise ValueError("Crossfade duration must be between 100 and 1,500 ms.")
        if self.transition_type is TransitionType.HARD_CUT and self.duration_ms < 0:
            raise ValueError("Transition duration cannot be negative.")


@dataclass(frozen=True, slots=True)
class ZoomOperation:
    operation_id: str
    timeline_start_ms: int
    timeline_end_ms: int
    direction: ZoomDirection = ZoomDirection.IN
    max_zoom: float = 1.12
    center_x: float = 0.5
    center_y: float = 0.5
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.ZOOM, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if not 1.02 <= self.max_zoom <= 1.50:
            raise ValueError("Zoom factor must be between 1.02x and 1.50x to avoid obscuring sports action.")
        if not 0.0 <= self.center_x <= 1.0 or not 0.0 <= self.center_y <= 1.0:
            raise ValueError("Zoom center coordinates must be normalized between 0 and 1.")


@dataclass(frozen=True, slots=True)
class SpeedChangeOperation:
    operation_id: str
    timeline_start_ms: int
    timeline_end_ms: int
    factor: float = 0.75
    curve: SpeedCurve = SpeedCurve.CONSTANT
    low_fps_policy: LowFpsSlowMoPolicy = LowFpsSlowMoPolicy.CLAMP_SAFE
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.SPEED_CHANGE, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if not 0.40 <= self.factor <= 2.00:
            raise ValueError("Speed change factor must be between 0.40x and 2.00x.")
        if self.timeline_end_ms - self.timeline_start_ms < 250:
            raise ValueError("Speed change window must be at least 250 ms.")


@dataclass(frozen=True, slots=True)
class FreezeFrameOperation:
    operation_id: str
    timeline_start_ms: int
    timeline_end_ms: int
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.FREEZE_FRAME, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        hold_ms = self.timeline_end_ms - self.timeline_start_ms
        if not 100 <= hold_ms <= 2_000:
            raise ValueError("Freeze-frame hold duration (end - start) must be between 100 and 2,000 ms.")

    @property
    def hold_duration_ms(self) -> int:
        return self.timeline_end_ms - self.timeline_start_ms


@dataclass(frozen=True, slots=True)
class TextOverlayOperation:
    operation_id: str
    timeline_start_ms: int
    timeline_end_ms: int
    text: str
    template: TextTemplate = TextTemplate.TOP_HEADLINE
    verified_by_user: bool = False
    font_family: str = "Segoe UI"
    font_size: int = 44
    text_color: str = "#FFFFFF"
    stroke_color: str = "#111827"
    stroke_width: int = 3
    shadow_color: str = "#000000"
    shadow_offset: int = 2
    box_color: str = "#111827"
    box_opacity: float = 0.72
    anchor_x: float | None = None
    anchor_y: float | None = None
    animation: TextAnimation = TextAnimation.FADE
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""
    # Simple Text Overlay Editor styling, positioning, ordering, and entrance/exit controls
    bold: bool = True
    italic: bool = False
    alignment: TextAlignment = TextAlignment.CENTER
    letter_spacing: float = 0.0
    text_opacity: float = 1.0
    exit_animation: TextAnimation | None = None
    enter_duration_ms: int = 300
    exit_duration_ms: int = 300
    free_position: bool = False
    display_order: int = 0

    op_type: OperationType = field(default=OperationType.TEXT_OVERLAY, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        cleaned = self.text.strip()
        if not cleaned or len(cleaned) > 140:
            raise ValueError("Text overlay must contain between 1 and 140 characters.")
        if not 16 <= self.font_size <= 120:
            raise ValueError("Font size must be between 16 and 120 px.")
        _validate_hex_color(self.text_color, "Text color")
        _validate_hex_color(self.stroke_color, "Stroke color")
        _validate_hex_color(self.shadow_color, "Shadow color")
        _validate_hex_color(self.box_color, "Background box color")
        if not 0 <= self.stroke_width <= 12:
            raise ValueError("Stroke width must be between 0 and 12 px.")
        if not 0 <= self.shadow_offset <= 12:
            raise ValueError("Shadow offset must be between 0 and 12 px.")
        if not 0.0 <= self.box_opacity <= 1.0:
            raise ValueError("Box opacity must be between 0 and 1.")
        if not 0.0 <= self.text_opacity <= 1.0:
            raise ValueError("Text opacity must be between 0 and 1.")
        if not -4.0 <= self.letter_spacing <= 24.0:
            raise ValueError("Letter spacing must be between -4 and 24 px.")
        if not 0 <= self.enter_duration_ms <= 2_000:
            raise ValueError("Entrance animation duration must be between 0 and 2,000 ms.")
        if not 0 <= self.exit_duration_ms <= 2_000:
            raise ValueError("Exit animation duration must be between 0 and 2,000 ms.")
        if self.display_order < 0:
            raise ValueError("Display order cannot be negative.")
        default_x, default_y = TEMPLATE_DEFAULT_ANCHORS[self.template]
        ax = default_x if self.anchor_x is None else self.anchor_x
        ay = default_y if self.anchor_y is None else self.anchor_y
        if not 0.0 <= ax <= 1.0 or not 0.0 <= ay <= 1.0:
            raise ValueError("Overlay anchor coordinates must be normalized between 0 and 1.")
        object.__setattr__(self, "anchor_x", ax)
        object.__setattr__(self, "anchor_y", ay)


@dataclass(frozen=True, slots=True)
class CaptionCue:
    cue_id: str
    start_ms: int
    end_ms: int
    text: str
    speaker: str = ""

    def __post_init__(self) -> None:
        if not self.cue_id.strip():
            raise ValueError("Caption cue requires a cue_id.")
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError("Caption cue boundaries must satisfy 0 <= start_ms < end_ms.")
        if not self.text.strip() or len(self.text.strip()) > 160:
            raise ValueError("Caption cue text must contain between 1 and 160 characters.")


@dataclass(frozen=True, slots=True)
class CaptionTrackOperation:
    operation_id: str
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    cues: tuple[CaptionCue, ...] = ()
    font_family: str = "Segoe UI"
    font_size: int = 40
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FACC15"
    stroke_color: str = "#111827"
    stroke_width: int = 3
    box_color: str = "#111827"
    box_opacity: float = 0.70
    anchor_x: float = 0.50
    anchor_y: float = 0.84
    animation: TextAnimation = TextAnimation.POP
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.CAPTION_TRACK, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if not 16 <= self.font_size <= 100:
            raise ValueError("Caption font size must be between 16 and 100 px.")
        _validate_hex_color(self.text_color, "Caption text color")
        _validate_hex_color(self.highlight_color, "Caption highlight color")
        _validate_hex_color(self.stroke_color, "Caption stroke color")
        _validate_hex_color(self.box_color, "Caption box color")
        if not 0 <= self.stroke_width <= 12:
            raise ValueError("Caption stroke width must be between 0 and 12 px.")
        if not 0.0 <= self.box_opacity <= 1.0:
            raise ValueError("Caption box opacity must be between 0 and 1.")
        if not 0.0 <= self.anchor_x <= 1.0 or not 0.0 <= self.anchor_y <= 1.0:
            raise ValueError("Caption position must be normalized between 0 and 1.")
        ordered = tuple(sorted(self.cues, key=lambda cue: (cue.start_ms, cue.end_ms)))
        if ordered != self.cues:
            raise ValueError("Caption cues must be ordered chronologically.")
        for left, right in zip(ordered, ordered[1:]):
            if right.start_ms < left.end_ms:
                raise ValueError("Caption cues in a track cannot overlap in time.")


@dataclass(frozen=True, slots=True)
class AudioGainOperation:
    operation_id: str
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    keep_commentary: bool = True
    gain_db: float = 0.0
    loudness_normalize: bool = False
    target_lufs: float = -16.0
    true_peak_dbtp: float = -1.0
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.AUDIO_GAIN, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if not -24.0 <= self.gain_db <= 18.0:
            raise ValueError("Audio gain must be between -24 dB and +18 dB.")
        if not -24.0 <= self.target_lufs <= -11.0:
            raise ValueError("Target loudness must be between -24 and -11 LUFS.")
        if not -6.0 <= self.true_peak_dbtp <= -0.1:
            raise ValueError("True-peak ceiling must be between -6.0 and -0.1 dBTP.")


@dataclass(frozen=True, slots=True)
class AudioFadeOperation:
    operation_id: str
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    fade_in_ms: int = 250
    fade_out_ms: int = 350
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.AUDIO_FADE, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if not 0 <= self.fade_in_ms <= 5_000 or not 0 <= self.fade_out_ms <= 5_000:
            raise ValueError("Audio fade-in and fade-out must be between 0 and 5,000 ms.")


@dataclass(frozen=True, slots=True)
class MusicTrackOperation:
    operation_id: str
    asset_path: str
    license_attested: bool = False
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    asset_offset_ms: int = 0
    gain_db: float = -14.0
    duck_under_commentary: bool = True
    duck_amount_db: float = 8.0
    fade_in_ms: int = 300
    fade_out_ms: int = 500
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.MUSIC_TRACK, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if self.asset_offset_ms < 0:
            raise ValueError("Music asset_offset_ms cannot be negative.")
        if not -36.0 <= self.gain_db <= 6.0:
            raise ValueError("Music volume must be between -36 dB and +6 dB.")
        if not 0.0 <= self.duck_amount_db <= 18.0:
            raise ValueError("Music ducking must be between 0 dB and 18 dB.")
        if not 0 <= self.fade_in_ms <= 5_000 or not 0 <= self.fade_out_ms <= 5_000:
            raise ValueError("Music fade durations must be between 0 and 5,000 ms.")


@dataclass(frozen=True, slots=True)
class ColorAdjustmentOperation:
    operation_id: str
    timeline_start_ms: int = 0
    timeline_end_ms: int | None = None
    preset: ColorPreset = ColorPreset.CRISP_CONTRAST
    contrast: float | None = None
    brightness: float | None = None
    saturation: float | None = None
    enabled: bool = True
    source_reference: str | None = None
    evidence_reference: str = ""

    op_type: OperationType = field(default=OperationType.COLOR_ADJUSTMENT, init=False)

    def __post_init__(self) -> None:
        _validate_base(self.operation_id, self.timeline_start_ms, self.timeline_end_ms)
        if self.preset is not ColorPreset.CUSTOM and self.preset in COLOR_PRESET_VALUES:
            pc, pb, ps = COLOR_PRESET_VALUES[self.preset]
            c = pc if self.contrast is None else self.contrast
            b = pb if self.brightness is None else self.brightness
            s = ps if self.saturation is None else self.saturation
        else:
            c = 1.0 if self.contrast is None else self.contrast
            b = 0.0 if self.brightness is None else self.brightness
            s = 1.0 if self.saturation is None else self.saturation
        if not 0.70 <= c <= 1.50:
            raise ValueError("Color contrast must be between 0.70 and 1.50.")
        if not -0.25 <= b <= 0.25:
            raise ValueError("Color brightness must be between -0.25 and +0.25.")
        if not 0.50 <= s <= 1.60:
            raise ValueError("Color saturation must be between 0.50 and 1.60.")
        object.__setattr__(self, "contrast", round(c, 4))
        object.__setattr__(self, "brightness", round(b, 4))
        object.__setattr__(self, "saturation", round(s, 4))


EditOperation = (
    CutOperation
    | TransitionOperation
    | ZoomOperation
    | SpeedChangeOperation
    | FreezeFrameOperation
    | TextOverlayOperation
    | CaptionTrackOperation
    | AudioGainOperation
    | AudioFadeOperation
    | MusicTrackOperation
    | ColorAdjustmentOperation
)


def default_operation(op_type: OperationType, operation_id: str | None = None, duration_ms: int = 4_000) -> EditOperation:
    """Return a clean default-parameterized operation instance for reset-to-default."""
    oid = operation_id or uuid.uuid4().hex[:12]
    end_window = max(500, min(duration_ms, 2_500))
    match op_type:
        case OperationType.CUT:
            return CutOperation(operation_id=oid, enabled=False)
        case OperationType.TRANSITION:
            return TransitionOperation(operation_id=oid, enabled=False)
        case OperationType.ZOOM:
            return ZoomOperation(operation_id=oid, timeline_start_ms=0, timeline_end_ms=end_window, enabled=False)
        case OperationType.SPEED_CHANGE:
            return SpeedChangeOperation(operation_id=oid, timeline_start_ms=0, timeline_end_ms=end_window, enabled=False)
        case OperationType.FREEZE_FRAME:
            return FreezeFrameOperation(operation_id=oid, timeline_start_ms=0, timeline_end_ms=400, enabled=False)
        case OperationType.TEXT_OVERLAY:
            return TextOverlayOperation(
                operation_id=oid,
                timeline_start_ms=0,
                timeline_end_ms=end_window,
                text="Match Highlight",
                template=TextTemplate.TOP_HEADLINE,
                enabled=False,
            )
        case OperationType.CAPTION_TRACK:
            return CaptionTrackOperation(operation_id=oid, cues=(), enabled=False)
        case OperationType.AUDIO_GAIN:
            return AudioGainOperation(operation_id=oid, enabled=False)
        case OperationType.AUDIO_FADE:
            return AudioFadeOperation(operation_id=oid, enabled=False)
        case OperationType.MUSIC_TRACK:
            return MusicTrackOperation(operation_id=oid, asset_path="", license_attested=False, enabled=False)
        case OperationType.COLOR_ADJUSTMENT:
            return ColorAdjustmentOperation(operation_id=oid, preset=ColorPreset.CRISP_CONTRAST, enabled=False)
    raise ValueError(f"Unsupported operation type: {op_type}")


def reset_operation(operation: EditOperation, duration_ms: int = 4_000) -> EditOperation:
    """Reset an existing operation to sensible defaults while preserving its operation_id."""
    return default_operation(operation.op_type, operation_id=operation.operation_id, duration_ms=duration_ms)


def operation_to_dict(op: EditOperation) -> dict[str, Any]:
    base: dict[str, Any] = {
        "op_type": op.op_type.value,
        "operation_id": op.operation_id,
        "timeline_start_ms": op.timeline_start_ms,
        "timeline_end_ms": op.timeline_end_ms,
        "enabled": op.enabled,
        "source_reference": op.source_reference,
        "evidence_reference": op.evidence_reference,
    }
    if isinstance(op, CutOperation):
        base.update(segment_index=op.segment_index, trim_lead_ms=op.trim_lead_ms, trim_tail_ms=op.trim_tail_ms)
    elif isinstance(op, TransitionOperation):
        base.update(
            boundary_index=op.boundary_index,
            transition_type=op.transition_type.value,
            duration_ms=op.duration_ms,
        )
    elif isinstance(op, ZoomOperation):
        base.update(
            direction=op.direction.value,
            max_zoom=op.max_zoom,
            center_x=op.center_x,
            center_y=op.center_y,
        )
    elif isinstance(op, SpeedChangeOperation):
        base.update(
            factor=op.factor,
            curve=op.curve.value,
            low_fps_policy=op.low_fps_policy.value,
        )
    elif isinstance(op, FreezeFrameOperation):
        pass
    elif isinstance(op, TextOverlayOperation):
        base.update(
            text=op.text,
            template=op.template.value,
            verified_by_user=op.verified_by_user,
            font_family=op.font_family,
            font_size=op.font_size,
            text_color=op.text_color,
            stroke_color=op.stroke_color,
            stroke_width=op.stroke_width,
            shadow_color=op.shadow_color,
            shadow_offset=op.shadow_offset,
            box_color=op.box_color,
            box_opacity=op.box_opacity,
            anchor_x=op.anchor_x,
            anchor_y=op.anchor_y,
            animation=op.animation.value,
            bold=op.bold,
            italic=op.italic,
            alignment=op.alignment.value,
            letter_spacing=op.letter_spacing,
            text_opacity=op.text_opacity,
            exit_animation=op.exit_animation.value if op.exit_animation is not None else None,
            enter_duration_ms=op.enter_duration_ms,
            exit_duration_ms=op.exit_duration_ms,
            free_position=op.free_position,
            display_order=op.display_order,
        )
    elif isinstance(op, CaptionTrackOperation):
        base.update(
            cues=[
                {
                    "cue_id": cue.cue_id,
                    "start_ms": cue.start_ms,
                    "end_ms": cue.end_ms,
                    "text": cue.text,
                    "speaker": cue.speaker,
                }
                for cue in op.cues
            ],
            font_family=op.font_family,
            font_size=op.font_size,
            text_color=op.text_color,
            highlight_color=op.highlight_color,
            stroke_color=op.stroke_color,
            stroke_width=op.stroke_width,
            box_color=op.box_color,
            box_opacity=op.box_opacity,
            anchor_x=op.anchor_x,
            anchor_y=op.anchor_y,
            animation=op.animation.value,
        )
    elif isinstance(op, AudioGainOperation):
        base.update(
            keep_commentary=op.keep_commentary,
            gain_db=op.gain_db,
            loudness_normalize=op.loudness_normalize,
            target_lufs=op.target_lufs,
            true_peak_dbtp=op.true_peak_dbtp,
        )
    elif isinstance(op, AudioFadeOperation):
        base.update(fade_in_ms=op.fade_in_ms, fade_out_ms=op.fade_out_ms)
    elif isinstance(op, MusicTrackOperation):
        base.update(
            asset_path=op.asset_path,
            license_attested=op.license_attested,
            asset_offset_ms=op.asset_offset_ms,
            gain_db=op.gain_db,
            duck_under_commentary=op.duck_under_commentary,
            duck_amount_db=op.duck_amount_db,
            fade_in_ms=op.fade_in_ms,
            fade_out_ms=op.fade_out_ms,
        )
    elif isinstance(op, ColorAdjustmentOperation):
        base.update(
            preset=op.preset.value,
            contrast=op.contrast,
            brightness=op.brightness,
            saturation=op.saturation,
        )
    return base


def operation_from_dict(data: dict[str, Any]) -> EditOperation:
    op_type = OperationType(str(data["op_type"]))
    common = {
        "operation_id": str(data["operation_id"]),
        "timeline_start_ms": int(data.get("timeline_start_ms", 0)),
        "timeline_end_ms": int(data["timeline_end_ms"]) if data.get("timeline_end_ms") is not None else None,
        "enabled": bool(data.get("enabled", True)),
        "source_reference": data.get("source_reference"),
        "evidence_reference": str(data.get("evidence_reference", "")),
    }
    match op_type:
        case OperationType.CUT:
            return CutOperation(
                **common,
                segment_index=int(data.get("segment_index", 0)),
                trim_lead_ms=int(data.get("trim_lead_ms", 0)),
                trim_tail_ms=int(data.get("trim_tail_ms", 0)),
            )
        case OperationType.TRANSITION:
            return TransitionOperation(
                **common,
                boundary_index=int(data["boundary_index"]) if data.get("boundary_index") is not None else None,
                transition_type=TransitionType(str(data.get("transition_type", "crossfade"))),
                duration_ms=int(data.get("duration_ms", 350)),
            )
        case OperationType.ZOOM:
            if common["timeline_end_ms"] is None:
                raise ValueError("ZoomOperation requires an explicit timeline_end_ms.")
            return ZoomOperation(
                **common,
                direction=ZoomDirection(str(data.get("direction", "in"))),
                max_zoom=float(data.get("max_zoom", 1.12)),
                center_x=float(data.get("center_x", 0.5)),
                center_y=float(data.get("center_y", 0.5)),
            )
        case OperationType.SPEED_CHANGE:
            if common["timeline_end_ms"] is None:
                raise ValueError("SpeedChangeOperation requires an explicit timeline_end_ms.")
            return SpeedChangeOperation(
                **common,
                factor=float(data.get("factor", 0.75)),
                curve=SpeedCurve(str(data.get("curve", "constant"))),
                low_fps_policy=LowFpsSlowMoPolicy(str(data.get("low_fps_policy", "clamp_safe"))),
            )
        case OperationType.FREEZE_FRAME:
            if common["timeline_end_ms"] is None:
                raise ValueError("FreezeFrameOperation requires an explicit timeline_end_ms.")
            return FreezeFrameOperation(**common)
        case OperationType.TEXT_OVERLAY:
            if common["timeline_end_ms"] is None:
                raise ValueError("TextOverlayOperation requires an explicit timeline_end_ms.")
            return TextOverlayOperation(
                **common,
                text=str(data["text"]),
                template=TextTemplate(str(data.get("template", "top_headline"))),
                verified_by_user=bool(data.get("verified_by_user", False)),
                font_family=str(data.get("font_family", "Segoe UI")),
                font_size=int(data.get("font_size", 44)),
                text_color=str(data.get("text_color", "#FFFFFF")),
                stroke_color=str(data.get("stroke_color", "#111827")),
                stroke_width=int(data.get("stroke_width", 3)),
                shadow_color=str(data.get("shadow_color", "#000000")),
                shadow_offset=int(data.get("shadow_offset", 2)),
                box_color=str(data.get("box_color", "#111827")),
                box_opacity=float(data.get("box_opacity", 0.72)),
                anchor_x=float(data["anchor_x"]) if data.get("anchor_x") is not None else None,
                anchor_y=float(data["anchor_y"]) if data.get("anchor_y") is not None else None,
                animation=TextAnimation(str(data.get("animation", "fade"))),
                bold=bool(data.get("bold", True)),
                italic=bool(data.get("italic", False)),
                alignment=TextAlignment(str(data.get("alignment", "center"))),
                letter_spacing=float(data.get("letter_spacing", 0.0)),
                text_opacity=float(data.get("text_opacity", 1.0)),
                exit_animation=(
                    TextAnimation(str(data["exit_animation"]))
                    if data.get("exit_animation") is not None
                    else None
                ),
                enter_duration_ms=int(data.get("enter_duration_ms", 300)),
                exit_duration_ms=int(data.get("exit_duration_ms", 300)),
                free_position=bool(data.get("free_position", False)),
                display_order=int(data.get("display_order", 0)),
            )
        case OperationType.CAPTION_TRACK:
            cues = tuple(
                CaptionCue(
                    cue_id=str(raw["cue_id"]),
                    start_ms=int(raw["start_ms"]),
                    end_ms=int(raw["end_ms"]),
                    text=str(raw["text"]),
                    speaker=str(raw.get("speaker", "")),
                )
                for raw in data.get("cues", ())
            )
            return CaptionTrackOperation(
                **common,
                cues=cues,
                font_family=str(data.get("font_family", "Segoe UI")),
                font_size=int(data.get("font_size", 40)),
                text_color=str(data.get("text_color", "#FFFFFF")),
                highlight_color=str(data.get("highlight_color", "#FACC15")),
                stroke_color=str(data.get("stroke_color", "#111827")),
                stroke_width=int(data.get("stroke_width", 3)),
                box_color=str(data.get("box_color", "#111827")),
                box_opacity=float(data.get("box_opacity", 0.70)),
                anchor_x=float(data.get("anchor_x", 0.50)),
                anchor_y=float(data.get("anchor_y", 0.84)),
                animation=TextAnimation(str(data.get("animation", "pop"))),
            )
        case OperationType.AUDIO_GAIN:
            return AudioGainOperation(
                **common,
                keep_commentary=bool(data.get("keep_commentary", True)),
                gain_db=float(data.get("gain_db", 0.0)),
                loudness_normalize=bool(data.get("loudness_normalize", False)),
                target_lufs=float(data.get("target_lufs", -16.0)),
                true_peak_dbtp=float(data.get("true_peak_dbtp", -1.0)),
            )
        case OperationType.AUDIO_FADE:
            return AudioFadeOperation(
                **common,
                fade_in_ms=int(data.get("fade_in_ms", 250)),
                fade_out_ms=int(data.get("fade_out_ms", 350)),
            )
        case OperationType.MUSIC_TRACK:
            return MusicTrackOperation(
                **common,
                asset_path=str(data.get("asset_path", "")),
                license_attested=bool(data.get("license_attested", False)),
                asset_offset_ms=int(data.get("asset_offset_ms", 0)),
                gain_db=float(data.get("gain_db", -14.0)),
                duck_under_commentary=bool(data.get("duck_under_commentary", True)),
                duck_amount_db=float(data.get("duck_amount_db", 8.0)),
                fade_in_ms=int(data.get("fade_in_ms", 300)),
                fade_out_ms=int(data.get("fade_out_ms", 500)),
            )
        case OperationType.COLOR_ADJUSTMENT:
            return ColorAdjustmentOperation(
                **common,
                preset=ColorPreset(str(data.get("preset", "crisp_contrast"))),
                contrast=float(data["contrast"]) if data.get("contrast") is not None else None,
                brightness=float(data["brightness"]) if data.get("brightness") is not None else None,
                saturation=float(data["saturation"]) if data.get("saturation") is not None else None,
            )
    raise ValueError(f"Unsupported operation type: {op_type}")


@dataclass(frozen=True, slots=True)
class EditPlan:
    """Ordered, serializable collection of Phase 5 editing operations."""

    operations: tuple[EditOperation, ...] = ()
    zoom_preset: ZoomIntensityPreset = ZoomIntensityPreset.OFF
    slowmo_preset: SlowMoFrequencyPreset = SlowMoFrequencyPreset.OFF
    schema_version: int = EDIT_PLAN_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != EDIT_PLAN_SCHEMA_VERSION:
            raise ValueError(f"Unsupported EditPlan schema version: {self.schema_version}")
        ids = [op.operation_id for op in self.operations]
        if len(ids) != len(set(ids)):
            raise ValueError("Operation IDs within an EditPlan must be unique.")

    @property
    def has_active_effects(self) -> bool:
        return (
            any(op.enabled for op in self.operations)
            or self.zoom_preset is not ZoomIntensityPreset.OFF
            or self.slowmo_preset is not SlowMoFrequencyPreset.OFF
        )

    def enabled_operations(self, op_type: OperationType | None = None) -> tuple[EditOperation, ...]:
        return tuple(
            op for op in self.operations
            if op.enabled and (op_type is None or op.op_type is op_type)
        )

    def with_upserted(self, operation: EditOperation) -> EditPlan:
        updated: list[EditOperation] = []
        replaced = False
        for existing in self.operations:
            if existing.operation_id == operation.operation_id:
                updated.append(operation)
                replaced = True
            else:
                updated.append(existing)
        if not replaced:
            updated.append(operation)
        return replace(self, operations=tuple(updated))

    def with_removed(self, operation_id: str) -> EditPlan:
        return replace(self, operations=tuple(op for op in self.operations if op.operation_id != operation_id))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "zoom_preset": self.zoom_preset.value,
            "slowmo_preset": self.slowmo_preset.value,
            "operations": [operation_to_dict(op) for op in self.operations],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EditPlan:
        version = int(data.get("schema_version", EDIT_PLAN_SCHEMA_VERSION))
        if version != EDIT_PLAN_SCHEMA_VERSION:
            raise ValueError(f"Unsupported EditPlan schema version: {version}")
        ops = tuple(operation_from_dict(item) for item in data.get("operations", ()))
        return cls(
            operations=ops,
            zoom_preset=ZoomIntensityPreset(str(data.get("zoom_preset", "off"))),
            slowmo_preset=SlowMoFrequencyPreset(str(data.get("slowmo_preset", "off"))),
            schema_version=version,
        )
