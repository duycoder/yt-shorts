"""FFmpeg filter_complex builder for Rally Progress Bar (smooth & stepped) and ASS Hit Counter."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from sports_shorts.rally_hud.config import ProgressBarMode, ProgressBarPosition, RallyHudConfig


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path (including Windows drive colons) for FFmpeg `ass=filename='...'`."""
    posix = path.expanduser().resolve().as_posix()
    return (
        posix.replace("\\", "/")
        .replace(":", r"\:")
        .replace("'", r"\'")
        .replace(",", r"\,")
        .replace("[", r"\[")
        .replace("]", r"\]")
    )


def _balanced_step_expr(intervals: list[tuple[float, str]], tail: str) -> str:
    """Build an O(log N)-depth binary tree of FFmpeg `if(lt(t\\,...),...)` step expressions."""
    if not intervals:
        return tail
    if len(intervals) == 1:
        t_end, expr = intervals[0]
        return f"if(lt(t\\,{t_end:.3f})\\,{expr}\\,{tail})"
    mid = len(intervals) // 2
    split_t = intervals[mid - 1][0]
    left_branch = _balanced_step_expr(intervals[: mid - 1], intervals[mid - 1][1])
    right_branch = _balanced_step_expr(intervals[mid:], tail)
    return f"if(lt(t\\,{split_t:.3f})\\,{left_branch}\\,{right_branch})"


def build_progress_fraction_expr(
    duration_s: float,
    mode: ProgressBarMode,
    hit_timestamps: Sequence[float] = (),
) -> str:
    """Return an FFmpeg `overlay` expression in `[0, 1]` representing rally completion at time `t`."""
    dur = max(0.05, float(duration_s))
    if mode is ProgressBarMode.STEPPED and hit_timestamps:
        hits = sorted(float(t) for t in hit_timestamps if float(t) >= 0.0)
        total = len(hits)
        if total > 0:
            intervals: list[tuple[float, str]] = [(hits[0], "0.0000")]
            for idx in range(total - 1):
                frac = (idx + 1) / float(total)
                intervals.append((hits[idx + 1], f"{frac:.4f}"))
            return _balanced_step_expr(intervals, "1.0000")
    return f"min(1\\,max(0\\,t/{dur:.3f}))"


def compute_progress_bar_geometry(
    output_width: int,
    output_height: int,
    config: RallyHudConfig,
    *,
    bar_y_override: int | None = None,
) -> tuple[int, int, int, int]:
    """Compute `(x, y, width, height)` for the progress bar inside the Shorts Safe Zone."""
    scale_x = output_width / 1080.0
    scale_y = output_height / 1920.0
    margin_x = max(0, min(output_width // 4, int(round(config.progress_bar_margin_x_px * scale_x))))
    bar_w = max(32, (output_width - 2 * margin_x) & ~1)
    bar_h = max(4, int(round(config.progress_bar_height_px * scale_y)))
    bar_h = bar_h + (bar_h % 2)

    if bar_y_override is not None:
        bar_y = max(8, min(output_height - bar_h - 8, int(bar_y_override)))
    elif config.progress_bar_position is ProgressBarPosition.BELOW_COURT:
        # In 9:16 Court Fit / Fit with Background, a 16:9 or 0.62-width court box centers around y=50%
        # and terminates near ~68-70% height — safely above the bottom 25% YouTube Shorts UI overlay.
        bar_y = int(round(output_height * 0.70))
    else:
        bar_y = int(round(output_height * config.progress_bar_y_ratio))

    # Clamp strictly above the bottom 25% YouTube Shorts title/description zone
    max_safe_y = max(12, int(round(output_height * 0.73)) - bar_h)
    bar_y = max(8, min(max_safe_y, bar_y))
    return margin_x, bar_y, bar_w, bar_h


def _hex_to_ffmpeg_color(hex_color: str, alpha: float | None = None) -> str:
    cleaned = hex_color.lstrip("#").upper()
    base = f"0x{cleaned}"
    if alpha is not None:
        return f"{base}@{max(0.0, min(1.0, alpha)):.2f}"
    return base


def build_rally_hud_filter_stages(
    input_label: str,
    *,
    output_width: int,
    output_height: int,
    duration_s: float,
    config: RallyHudConfig,
    ass_path: Path | None = None,
    hit_timestamps: Sequence[float] = (),
    bar_y_override: int | None = None,
    fps: float = 30.0,
    tag_prefix: str = "rhud",
) -> tuple[list[str], str]:
    """Append pure-FFmpeg Progress Bar + ASS Hit Counter stages onto `input_label`.

    Uses zero extra `-i` inputs (progress bar is generated via FFmpeg `color` + `overlay`,
    avoiding the static-width limitation of `drawbox` while staying 100% fast CPU filter_complex).
    Returns `(filter_chains, new_video_label)`.
    """
    if not config.is_enabled:
        return [], input_label

    filters: list[str] = []
    cur_label = input_label

    if config.enable_progress_bar:
        bar_x, bar_y, bar_w, bar_h = compute_progress_bar_geometry(
            output_width,
            output_height,
            config,
            bar_y_override=bar_y_override,
        )
        safe_fps = max(10.0, min(120.0, float(fps or 30.0)))
        gen_dur = max(0.5, float(duration_s) + 2.0)
        prog_expr = build_progress_fraction_expr(
            duration_s,
            config.progress_bar_mode,
            hit_timestamps=hit_timestamps,
        )
        track_color = _hex_to_ffmpeg_color(config.progress_bar_track_hex, config.progress_bar_track_opacity)
        fill_color = _hex_to_ffmpeg_color(config.progress_bar_fill_hex, 0.96)

        track_lbl = f"[{tag_prefix}_trk]"
        fill_lbl = f"[{tag_prefix}_fil]"
        bar_lbl = f"[{tag_prefix}_bar]"
        out_bar_lbl = f"[{tag_prefix}_vbar]"

        # 1) Semi-transparent static track + 2) sliding fill bar clipped strictly to bar_w x bar_h
        filters.append(
            f"color=c={track_color}:s={bar_w}x{bar_h}:r={safe_fps:.2f}:d={gen_dur:.3f},format=rgba{track_lbl}"
        )
        filters.append(
            f"color=c={fill_color}:s={bar_w}x{bar_h}:r={safe_fps:.2f}:d={gen_dur:.3f},format=rgba{fill_lbl}"
        )
        filters.append(
            f"{track_lbl}{fill_lbl}overlay=x='-W*(1-({prog_expr}))':y=0:eval=frame:shortest=1{bar_lbl}"
        )
        filters.append(
            f"{cur_label}{bar_lbl}overlay=x={bar_x}:y={bar_y}:shortest=1{out_bar_lbl}"
        )
        cur_label = out_bar_lbl

    if config.enable_hit_counter and ass_path is not None and ass_path.is_file():
        escaped = escape_ffmpeg_filter_path(ass_path)
        out_ass_lbl = f"[{tag_prefix}_vass]"
        filters.append(f"{cur_label}ass=filename='{escaped}'{out_ass_lbl}")
        cur_label = out_ass_lbl

    return filters, cur_label
