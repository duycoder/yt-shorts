"""Standalone CLI for Rally Hit Counter & Progress Bar (`python -m sports_shorts.rally_hud`)."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.runtime_config import EncoderPreference
from sports_shorts.rally_hud.config import (
    ProgressBarMode,
    ProgressBarPosition,
    RallyHudConfig,
    default_config_path,
)
from sports_shorts.rally_hud.service import process_standalone_rally_video


def _parse_float_csv(raw: str) -> tuple[float, ...]:
    values: list[float] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned:
            values.append(float(cleaned))
    return tuple(values)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rally-hud",
        description="Analyze rally audio hits (HPSS + Butterworth + librosa) and render ASS Hit Counter & Progress Bar.",
    )
    parser.add_argument("--input", "-i", required=True, type=Path, help="Path to local rally video (.mp4/.mov/.mkv)")
    parser.add_argument("--output", "-o", type=Path, default=None, help="Output MP4 path (default: <input>_hud.mp4)")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help=f"Optional JSON config file (default: {default_config_path().name})",
    )
    parser.add_argument("--enable-hit-counter", action="store_true", help="Enable animated ASS Rally Hit Counter")
    parser.add_argument("--enable-progress-bar", action="store_true", help="Enable FFmpeg Rally Progress Bar")
    parser.add_argument(
        "--progress-style",
        choices=("smooth", "stepped"),
        default=None,
        help="Progress bar animation mode (smooth or stepped per hit)",
    )
    parser.add_argument(
        "--progress-position",
        choices=("top_edge", "below_court", "custom_y"),
        default=None,
        help="Progress bar vertical placement inside safe zone",
    )
    parser.add_argument("--delta", type=float, default=None, help="Onset peak-picking delta threshold (default 0.15)")
    parser.add_argument("--min-wait", type=float, default=None, help="Minimum seconds between hits (default 0.28)")
    parser.add_argument("--hpss-margin", type=float, default=None, help="HPSS separation margin (default 3.0)")
    parser.add_argument("--label-format", type=str, default=None, help="Counter text template, e.g. 'HITS: {count}'")
    parser.add_argument(
        "--counter-y",
        type=float,
        default=None,
        help="Vertical position ratio inside Shorts safe zone (0.05..0.72, default 0.68 bottom safe zone)",
    )
    parser.add_argument(
        "--tight-trim",
        action="store_true",
        help="Trim pre-serve dead air and post-point replay tails snapped to first/last detected hit",
    )
    parser.add_argument("--lead-in-ms", type=int, default=None, help="Lead-in ms before first hit for --tight-trim (default 500)")
    parser.add_argument("--floor-tail-ms", type=int, default=None, help="Tail ms after last hit for --tight-trim (default 750)")
    parser.add_argument("--loop-audio", action="store_true", help="Apply 70ms anti-click audio fade-in/out for seamless Shorts loops")
    parser.add_argument(
        "--enable-smash-sfx",
        action="store_true",
        help="Mix subtle, royalty-free procedural punch SFX onto top peak smash hits",
    )
    parser.add_argument(
        "--export-youtube-meta",
        action="store_true",
        help="Save curiosity-driven YouTube titles, description & Frame-1 hook sidecar (.youtube.txt/.json)",
    )
    parser.add_argument(
        "--best-moment",
        type=str,
        default=None,
        help="Optional 1-line highlight moment to lead the generated YouTube title (e.g. 'Insane diving save')",
    )
    parser.add_argument(
        "--max-per-day",
        type=int,
        choices=(1, 2, 3),
        default=None,
        help="Upload pace for generated publish schedule (1=Week 1 recommended, 2=steady growth)",
    )
    parser.add_argument("--hits-json", type=Path, default=None, help="Reuse an existing .hits.json instead of re-analyzing")
    parser.add_argument("--output-json", type=Path, default=None, help="Custom path for exported hits metadata JSON")
    parser.add_argument("--analyze-only", action="store_true", help="Only extract audio, detect hits, and export JSON/debug")
    parser.add_argument("--debug-dir", type=Path, default=None, help="Save debug report, .hits.json, and .hits.ass here")
    parser.add_argument(
        "--debug-click-track",
        action="store_true",
        help="Also export a .clicks.wav with audible beeps at each detected hit timestamp (requires --debug-dir)",
    )
    parser.add_argument(
        "--sweep-delta",
        type=str,
        default="",
        help="Comma-separated delta values to compare rapidly, e.g. '0.10,0.15,0.20,0.25'",
    )
    parser.add_argument(
        "--encoder",
        choices=("auto", "cpu_only", "h264_nvenc", "h264_qsv", "h264_amf"),
        default="auto",
        help="FFmpeg video encoder preference",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cfg = RallyHudConfig.load_json(args.config) if args.config is not None else RallyHudConfig.load_json()
    updates: dict[str, object] = {}
    if args.enable_hit_counter:
        updates["enable_hit_counter"] = True
    if args.enable_progress_bar:
        updates["enable_progress_bar"] = True
    if args.progress_style is not None:
        updates["progress_bar_mode"] = ProgressBarMode(args.progress_style)
    if args.progress_position is not None:
        updates["progress_bar_position"] = ProgressBarPosition(args.progress_position)
    if args.delta is not None:
        updates["delta"] = float(args.delta)
    if args.min_wait is not None:
        updates["min_wait_sec"] = float(args.min_wait)
    if args.hpss_margin is not None:
        updates["hpss_margin"] = float(args.hpss_margin)
    if args.label_format is not None:
        updates["counter_label_format"] = args.label_format
    if args.counter_y is not None:
        updates["counter_y_ratio"] = float(args.counter_y)
    if args.tight_trim:
        updates["tight_trim_enabled"] = True
    if args.lead_in_ms is not None:
        updates["trim_lead_in_ms"] = int(args.lead_in_ms)
    if args.floor_tail_ms is not None:
        updates["trim_floor_tail_ms"] = int(args.floor_tail_ms)
    if args.loop_audio:
        updates["loop_audio_polish"] = True
    if args.enable_smash_sfx:
        updates["enable_smash_sfx"] = True
    if args.export_youtube_meta:
        updates["export_youtube_metadata"] = True
    if args.best_moment is not None:
        updates["best_moment_note"] = args.best_moment.strip()
    if args.max_per_day is not None:
        updates["publish_max_per_day"] = int(args.max_per_day)

    cfg = replace(cfg, **updates) if updates else cfg
    sweep_vals = _parse_float_csv(args.sweep_delta) if args.sweep_delta else ()

    try:
        result = process_standalone_rally_video(
            args.input,
            output_video=args.output,
            config=cfg,
            analyze_only=bool(args.analyze_only),
            hits_json_path=args.hits_json,
            output_json_path=args.output_json,
            debug_dir=args.debug_dir,
            write_click_track=bool(args.debug_click_track),
            sweep_deltas=sweep_vals,
            encoder_preference=EncoderPreference(args.encoder),
            progress=lambda pct, msg: print(f"[rally-hud {pct:3d}%] {msg}", flush=True),
        )
    except (SportsShortsError, ValueError, OSError) as exc:
        print(f"[rally-hud ERROR] {exc}", file=sys.stderr)
        return 1

    if result.debug_info is not None:
        print("\n" + result.debug_info.format_report(), flush=True)
    if result.json_path is not None:
        print(f"[rally-hud] Metadata JSON: {result.json_path}", flush=True)
    if result.ass_path is not None:
        print(f"[rally-hud] Subtitle ASS:  {result.ass_path}", flush=True)
    if result.output_path is not None:
        print(f"[rally-hud] Output MP4:    {result.output_path}", flush=True)
    if result.youtube_metadata is not None:
        print(f"[rally-hud] YT Title:      {result.youtube_metadata.primary_title}", flush=True)
        print(f"[rally-hud] Hook Style:    {result.youtube_metadata.hook_style_id} ({result.youtube_metadata.hook_headline})", flush=True)
    for warn in result.warnings:
        print(f"[rally-hud WARN] {warn}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
