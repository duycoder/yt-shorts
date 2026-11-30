"""Phase 6 Multi-Style Engine, built-in versioned presets, reference analyzer, and Auto Style."""

from sports_shorts.styles.applicator import AppliedStyleResult, apply_style_to_configs
from sports_shorts.styles.models import (
    STYLE_SCHEMA_VERSION,
    AudioStyleConfig,
    ColorTheme,
    CompositionPreferences,
    PacingConfig,
    SlowMoConfig,
    StyleCategory,
    StyleProfile,
    TargetPlatform,
    TransitionConfig,
    TypographyTheme,
    ZoomMotionConfig,
    migrate_style_dict,
    slugify_style_id,
)
from sports_shorts.styles.recommender import StyleRecommendation, recommend_style
from sports_shorts.styles.reference_analyzer import (
    ReferenceAnalysisReport,
    ReferenceCharacteristics,
    ReferenceStyleAnalyzer,
    build_reference_report_from_frames,
)
from sports_shorts.styles.registry import StyleRegistry

__all__ = [
    "AppliedStyleResult",
    "AudioStyleConfig",
    "ColorTheme",
    "CompositionPreferences",
    "PacingConfig",
    "ReferenceAnalysisReport",
    "ReferenceCharacteristics",
    "ReferenceStyleAnalyzer",
    "STYLE_SCHEMA_VERSION",
    "SlowMoConfig",
    "StyleCategory",
    "StyleProfile",
    "StyleRecommendation",
    "StyleRegistry",
    "TargetPlatform",
    "TransitionConfig",
    "TypographyTheme",
    "ZoomMotionConfig",
    "apply_style_to_configs",
    "build_reference_report_from_frames",
    "migrate_style_dict",
    "recommend_style",
    "slugify_style_id",
]
