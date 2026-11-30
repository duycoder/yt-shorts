"""Validated composition settings, tracking results, and pluggable interfaces."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Protocol, Sequence

from sports_shorts.highlights.models import Sport


class AspectRatio(StrEnum):
    VERTICAL = "9:16"
    LANDSCAPE = "16:9"
    SQUARE = "1:1"
    SOURCE = "source"


class FramingMode(StrEnum):
    SMART_TRACK = "smart_track"
    CENTER_CROP = "center_crop"
    COURT_FIT = "court_fit"
    FIT_BACKGROUND = "fit_background"
    MANUAL = "manual"
    BROADCAST_AWARE = "broadcast_aware"


class BackgroundStyle(StrEnum):
    BLUR = "blur"
    SOLID = "solid"


class FallbackBehavior(StrEnum):
    FIT_BACKGROUND = "fit_background"
    COURT_FIT = "court_fit"
    CENTER_CROP = "center_crop"


@dataclass(frozen=True, slots=True)
class CropKeyframe:
    timestamp_ms: int
    center_x: float
    center_y: float

    def __post_init__(self) -> None:
        if self.timestamp_ms < 0:
            raise ValueError("Crop keyframe time cannot be negative.")
        if not 0.0 <= self.center_x <= 1.0 or not 0.0 <= self.center_y <= 1.0:
            raise ValueError("Crop keyframe coordinates must be normalized from 0 to 1.")


@dataclass(frozen=True, slots=True)
class NormalizedRect:
    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self) -> None:
        if not all(0.0 <= value <= 1.0 for value in (self.left, self.top, self.right, self.bottom)):
            raise ValueError("Protected-region coordinates must be between 0 and 1.")
        if self.right <= self.left or self.bottom <= self.top:
            raise ValueError("Protected region must have positive width and height.")

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top

    @property
    def center_x(self) -> float:
        return (self.left + self.right) / 2.0

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0


@dataclass(frozen=True, slots=True)
class DetectedRegion:
    rect: NormalizedRect
    confidence: float
    label: str
    reason: str

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Detected region confidence must be between 0 and 1.")
        if not self.label.strip():
            raise ValueError("Detected region label cannot be empty.")


@dataclass(frozen=True, slots=True)
class CompositionConfig:
    aspect_ratio: AspectRatio = AspectRatio.VERTICAL
    framing_mode: FramingMode = FramingMode.FIT_BACKGROUND
    background_style: BackgroundStyle = BackgroundStyle.BLUR
    safe_area_percent: int = 8
    show_safe_area: bool = True
    manual_keyframes: tuple[CropKeyframe, ...] = ()
    protected_region: NormalizedRect | None = None
    auto_detect_scoreboard: bool = False
    low_confidence_fallback: FallbackBehavior = FallbackBehavior.FIT_BACKGROUND
    sport_policy: Sport | None = None
    look_ahead_ms: int = 500
    max_movement_per_second: float = 0.45
    confidence_threshold: float = 0.18
    deadzone: float | None = None
    tracking_sample_rate_hz: int = 2
    output_width: int = 1080

    def __post_init__(self) -> None:
        if not 0 <= self.safe_area_percent <= 20:
            raise ValueError("Safe-area inset must be between 0 and 20 percent.")
        if self.look_ahead_ms < 0 or self.look_ahead_ms > 5_000:
            raise ValueError("Tracking look-ahead must be between 0 and 5 seconds.")
        if not 0.05 <= self.max_movement_per_second <= 2.0:
            raise ValueError("Maximum crop movement must be between 0.05 and 2 source widths per second.")
        if not 0.0 <= self.confidence_threshold <= 1.0:
            raise ValueError("Tracking confidence threshold must be between 0 and 1.")
        if self.deadzone is not None and not 0.0 <= self.deadzone <= 0.25:
            raise ValueError("Tracking deadzone must be between 0 and 0.25 frame widths.")
        if self.tracking_sample_rate_hz not in {1, 2, 4, 5}:
            raise ValueError("Tracking sample rate must be 1, 2, 4, or 5 frames per second.")
        if self.output_width < 320 or self.output_width > 3_840 or self.output_width % 2:
            raise ValueError("Output width must be an even number between 320 and 3,840 pixels.")
        if tuple(sorted(self.manual_keyframes, key=lambda item: item.timestamp_ms)) != self.manual_keyframes:
            raise ValueError("Manual crop keyframes must be ordered by timestamp.")
        if len({item.timestamp_ms for item in self.manual_keyframes}) != len(self.manual_keyframes):
            raise ValueError("Manual crop keyframes cannot share a timestamp.")

    def to_dict(self) -> dict[str, Any]:
        """Serialize into a plain JSON-safe dictionary."""
        return {
            "aspect_ratio": self.aspect_ratio.value,
            "framing_mode": self.framing_mode.value,
            "background_style": self.background_style.value,
            "safe_area_percent": self.safe_area_percent,
            "show_safe_area": self.show_safe_area,
            "manual_keyframes": [asdict(point) for point in self.manual_keyframes],
            "protected_region": asdict(self.protected_region) if self.protected_region else None,
            "auto_detect_scoreboard": self.auto_detect_scoreboard,
            "low_confidence_fallback": self.low_confidence_fallback.value,
            "sport_policy": self.sport_policy.value if self.sport_policy else None,
            "look_ahead_ms": self.look_ahead_ms,
            "max_movement_per_second": self.max_movement_per_second,
            "confidence_threshold": self.confidence_threshold,
            "deadzone": self.deadzone,
            "tracking_sample_rate_hz": self.tracking_sample_rate_hz,
            "output_width": self.output_width,
        }


@dataclass(frozen=True, slots=True)
class TrackingPoint:
    timestamp_ms: int
    center_x: float
    center_y: float
    confidence: float
    spread_x: float = 0.0
    subject_count: int = 0

    def __post_init__(self) -> None:
        if self.timestamp_ms < 0:
            raise ValueError("Tracking time cannot be negative.")
        if not 0.0 <= self.center_x <= 1.0 or not 0.0 <= self.center_y <= 1.0:
            raise ValueError("Tracked coordinates must be normalized from 0 to 1.")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Tracking confidence must be between 0 and 1.")
        if not 0.0 <= self.spread_x <= 1.0:
            raise ValueError("Tracking spread must be between 0 and 1.")
        if self.subject_count < 0:
            raise ValueError("Subject count cannot be negative.")


@dataclass(frozen=True, slots=True)
class TrackingResult:
    points: tuple[TrackingPoint, ...]
    mean_confidence: float
    used_fallback: bool
    fallback_reason: str = ""
    tracker_name: str = ""
    detected_regions: tuple[DetectedRegion, ...] = ()
    fallback_mode: FallbackBehavior = FallbackBehavior.FIT_BACKGROUND


class SubjectTracker(Protocol):
    """Pluggable tracker contract; frames are timestamped low-resolution grayscale bytes."""

    name: str

    def track(
        self,
        frames: Sequence[tuple[int, bytes]],
        width: int,
        height: int,
        config: CompositionConfig,
        sport: Sport = Sport.GENERAL,
    ) -> TrackingResult: ...


class BroadcastRegionDetector(Protocol):
    """Pluggable detector for static on-screen broadcast overlays such as scoreboards."""

    name: str

    def detect(
        self,
        frames: Sequence[tuple[int, bytes]],
        width: int,
        height: int,
    ) -> tuple[DetectedRegion, ...]: ...
