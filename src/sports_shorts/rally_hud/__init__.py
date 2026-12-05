"""Modular Rally Hit Counter (.ass) & Progress Bar (FFmpeg filter) package (Phase 1)."""

from sports_shorts.rally_hud.ass_generator import (
    color_for_hit_count,
    compute_hit_counter_position,
    generate_hit_counter_ass,
    write_hit_counter_ass,
)
from sports_shorts.rally_hud.audio_analyzer import (
    analyze_video_hits,
    detect_rally_hits_from_wav,
    extract_mono_wav,
    remap_source_hits_to_output_timeline,
    sweep_delta_on_wav,
)
from sports_shorts.rally_hud.config import (
    ProgressBarMode,
    ProgressBarPosition,
    RallyHudConfig,
    default_config_path,
)
from sports_shorts.rally_hud.hook_generator import (
    MatchupContext,
    RallyTelemetry,
    YouTubeMetadataPack,
    extract_rally_telemetry,
    generate_youtube_metadata_pack,
    parse_matchup_context,
)
from sports_shorts.rally_hud.models import AudioAnalysisDebugInfo, HitDebugEntry, RallyHitMetadata
from sports_shorts.rally_hud.progress_bar import (
    build_progress_fraction_expr,
    build_rally_hud_filter_stages,
    compute_progress_bar_geometry,
    escape_ffmpeg_filter_path,
)
from sports_shorts.rally_hud.service import (
    PreparedRallyHud,
    StandaloneHudResult,
    prepare_rally_hud_for_composition,
    process_standalone_rally_video,
)
from sports_shorts.rally_hud.smash_sfx import render_smash_sfx_track_wav, select_smash_timestamps
from sports_shorts.rally_hud.trim_optimizer import (
    PreanalyzedCompositionHits,
    TightTrimResult,
    compute_tight_trim_bounds,
    tighten_compositions_with_audio,
)

__all__ = [
    "AudioAnalysisDebugInfo",
    "HitDebugEntry",
    "MatchupContext",
    "PreanalyzedCompositionHits",
    "PreparedRallyHud",
    "ProgressBarMode",
    "ProgressBarPosition",
    "RallyHitMetadata",
    "RallyHudConfig",
    "RallyTelemetry",
    "StandaloneHudResult",
    "TightTrimResult",
    "YouTubeMetadataPack",
    "analyze_video_hits",
    "build_progress_fraction_expr",
    "build_rally_hud_filter_stages",
    "color_for_hit_count",
    "compute_hit_counter_position",
    "compute_progress_bar_geometry",
    "compute_tight_trim_bounds",
    "default_config_path",
    "detect_rally_hits_from_wav",
    "escape_ffmpeg_filter_path",
    "extract_mono_wav",
    "extract_rally_telemetry",
    "generate_hit_counter_ass",
    "generate_youtube_metadata_pack",
    "parse_matchup_context",
    "prepare_rally_hud_for_composition",
    "process_standalone_rally_video",
    "remap_source_hits_to_output_timeline",
    "sweep_delta_on_wav",
    "tighten_compositions_with_audio",
    "write_hit_counter_ass",
]
