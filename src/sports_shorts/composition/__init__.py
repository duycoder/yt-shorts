"""Resolution-independent vertical reframing, sport framing policies, and subject tracking."""

from sports_shorts.composition.broadcast import StaticOverlayRegionDetector
from sports_shorts.composition.geometry import (
    COURT_FIT_WIDTH_FRACTION,
    CropBox,
    court_fit_crop_box,
    crop_box,
    crop_dimensions,
    evaluate_transform_at,
    interpolate_center,
    output_dimensions,
    protected_region_fits,
    safe_area_box,
)
from sports_shorts.composition.models import (
    AspectRatio,
    BackgroundStyle,
    BroadcastRegionDetector,
    CompositionConfig,
    CropKeyframe,
    DetectedRegion,
    FallbackBehavior,
    FramingMode,
    NormalizedRect,
    SubjectTracker,
    TrackingPoint,
    TrackingResult,
)
from sports_shorts.composition.policies import POLICIES, SportFramingPolicy, apply_policy_defaults, policy_for
from sports_shorts.composition.tracker import MotionCentroidTracker

__all__ = [
    "AspectRatio",
    "BackgroundStyle",
    "BroadcastRegionDetector",
    "COURT_FIT_WIDTH_FRACTION",
    "CompositionConfig",
    "CropBox",
    "CropKeyframe",
    "DetectedRegion",
    "FallbackBehavior",
    "FramingMode",
    "MotionCentroidTracker",
    "NormalizedRect",
    "POLICIES",
    "SportFramingPolicy",
    "StaticOverlayRegionDetector",
    "SubjectTracker",
    "TrackingPoint",
    "TrackingResult",
    "apply_policy_defaults",
    "court_fit_crop_box",
    "crop_box",
    "crop_dimensions",
    "evaluate_transform_at",
    "interpolate_center",
    "output_dimensions",
    "policy_for",
    "protected_region_fits",
    "safe_area_box",
]
