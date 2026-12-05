"""ASS (Advanced SubStation Alpha) subtitle generator for animated Rally Hit Counter."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from sports_shorts.rally_hud.config import RallyHudConfig
from sports_shorts.rally_hud.models import RallyHitMetadata


def hex_to_ass_bgr(hex_color: str, *, alpha_hex: str = "00") -> str:
    """Convert `#RRGGBB` into ASS Style color format `&HAABBGGRR`."""
    cleaned = hex_color.lstrip("#").upper()
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    rr, gg, bb = cleaned[0:2], cleaned[2:4], cleaned[4:6]
    return f"&H{alpha_hex.upper()}{bb}{gg}{rr}"


def hex_to_ass_inline_bgr(hex_color: str) -> str:
    """Convert `#RRGGBB` into ASS inline override color format `&HBBGGRR&`."""
    cleaned = hex_color.lstrip("#").upper()
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    rr, gg, bb = cleaned[0:2], cleaned[2:4], cleaned[4:6]
    return f"&H{bb}{gg}{rr}&"


def color_for_hit_count(hit_number: int, config: RallyHudConfig) -> str:
    """Return `#RRGGBB` heat color according to rally hit count thresholds."""
    if hit_number >= config.high_heat_threshold:
        return config.color_high_hex
    if hit_number >= config.mid_heat_threshold:
        return config.color_mid_hex
    return config.color_low_hex


def format_ass_timestamp(seconds: float) -> str:
    """Format seconds as ASS `H:MM:SS.cc` (centiseconds)."""
    clamped = max(0.0, float(seconds))
    total_cs = int(round(clamped * 100.0))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _estimate_counter_box(
    output_width: int,
    output_height: int,
    config: RallyHudConfig,
) -> tuple[int, int]:
    """Return estimated `(width, height)` in pixels for the `\\an8` hit counter label."""
    scale = min(output_width / 1080.0, output_height / 1920.0)
    eff_font = max(20, int(round(config.counter_font_size * scale)))
    est_w = max(int(round(220 * scale)), int(round(eff_font * 4.5)))
    est_h = max(int(round(80 * scale)), int(round(eff_font * 1.45)))
    return est_w, est_h


def _counter_overlaps_rects(
    cx: int,
    cy: int,
    est_w: int,
    est_h: int,
    rects: Sequence[tuple[int, int, int, int]],
    margin: int = 12,
) -> bool:
    left = cx - est_w // 2
    right = cx + est_w // 2
    top = cy
    bottom = cy + est_h
    for rx, ry, rw, rh in rects:
        if not (right + margin <= rx or rx + rw + margin <= left or bottom + margin <= ry or ry + rh + margin <= top):
            return True
    return False


def compute_hit_counter_position(
    output_width: int,
    output_height: int,
    config: RallyHudConfig,
    protected_rects: Sequence[tuple[int, int, int, int]] = (),
) -> tuple[int, int]:
    """Compute `(x, y)` inside the YouTube Shorts Safe Zone, avoiding right buttons & bottom 25%.

    `protected_rects` is an optional sequence of `(x, y, width, height)` boxes in output pixels
    (such as broadcast scoreboards or active text overlays) to dodge vertically if overlapped.
    """
    # YouTube Shorts Safe Zone bounds:
    # - Keep clear of top status bar / progress bar (~8% top)
    # - Keep strictly above bottom 25% title/description zone (y <= 70% height)
    # - Keep left of right-hand Like/Comment/Share buttons (x <= 78% width)
    min_x = int(round(output_width * 0.14))
    max_x = int(round(output_width * 0.78))
    min_y = int(round(output_height * 0.085))
    max_y = int(round(output_height * 0.68))

    x = max(min_x, min(max_x, int(round(output_width * config.counter_x_ratio))))
    y = max(min_y, min(max_y, int(round(output_height * config.counter_y_ratio))))

    est_w, est_h = _estimate_counter_box(output_width, output_height, config)

    def overlaps_any(cx: int, cy: int) -> bool:
        return _counter_overlaps_rects(cx, cy, est_w, est_h, protected_rects)

    if protected_rects and overlaps_any(x, y):
        mid_y = int(round(output_height * 0.50))
        if y >= mid_y:
            # Bottom-anchored counter: dodge cleanly ABOVE any overlapping lower-half box (e.g. captions)
            lower_blocks = [
                (rx, ry, rw, rh)
                for rx, ry, rw, rh in protected_rects
                if ry + rh > mid_y and _counter_overlaps_rects(x, y, est_w, est_h, ((rx, ry, rw, rh),))
            ]
            above_lower = (
                min((ry - est_h - 24 for _rx, ry, _rw, _rh in lower_blocks), default=y)
                if lower_blocks
                else y
            )
            candidates_xy = [
                (x, above_lower),
                (x, int(round(output_height * 0.60))),
                (x, int(round(output_height * 0.52))),
                (min_x + est_w // 2, y),
                (x, int(round(output_height * 0.13))),
            ]
        else:
            # Top-anchored counter: dodge cleanly BELOW upper blocking boxes (ignoring bottom-half tags)
            upper_blocks = [
                (rx, ry, rw, rh)
                for rx, ry, rw, rh in protected_rects
                if ry < mid_y
            ]
            below_upper = (
                max((ry + rh + 24 for _rx, ry, _rw, rh in upper_blocks), default=y)
                if upper_blocks
                else y
            )
            candidates_xy = [
                (x, below_upper),
                (x, int(round(output_height * 0.34))),
                (x, int(round(output_height * 0.68))),
                (min_x + est_w // 2, int(round(output_height * 0.085))),
                (min_x + est_w // 2, int(round(output_height * 0.68))),
            ]
        for cand_x, cand_y in candidates_xy:
            clamped_x = max(min_x, min(max_x, int(cand_x)))
            clamped_y = max(min_y, min(max_y, int(cand_y)))
            if not overlaps_any(clamped_x, clamped_y):
                x, y = clamped_x, clamped_y
                break

    return x, y


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def generate_hit_counter_ass(
    metadata: RallyHitMetadata,
    config: RallyHudConfig,
    *,
    output_width: int = 1080,
    output_height: int = 1920,
    protected_rects: Sequence[tuple[int, int, int, int]] = (),
    timed_protected_rects: Sequence[tuple[int, int, int, int, float, float]] = (),
) -> str:
    """Generate a complete UTF-8 ASS subtitle script for the animated Rally Hit Counter.

    `protected_rects`: static `(x, y, width, height)` obstacles (e.g. broadcast scoreboards).
    `timed_protected_rects`: time-bounded `(x, y, width, height, start_s, end_s)` overlays
    (e.g. match intro titles) so temporary intros never force the hit counter onto the court
    for the entire rest of the rally.
    """
    play_w = max(16, int(output_width))
    play_h = max(16, int(output_height))
    scale_factor = min(play_w / 1080.0, play_h / 1920.0)
    font_size = max(20, int(round(config.counter_font_size * scale_factor)))
    outline_px = max(2, int(round(6 * scale_factor)))
    shadow_px = max(1, int(round(3 * scale_factor)))

    primary_ass = hex_to_ass_bgr(config.color_low_hex)
    outline_ass = hex_to_ass_bgr(config.color_outline_hex)

    hits = metadata.hit_timestamps
    total_duration = max(metadata.duration, (hits[-1] + 0.5) if hits else 0.0)

    # Separate persistent overlays (>= 40% of hit display span) from short intro cards
    static_rects: list[tuple[int, int, int, int]] = list(protected_rects)
    temp_timed_rects: list[tuple[int, int, int, int, float, float]] = []
    if hits and timed_protected_rects:
        span_start = hits[0]
        span_end = max(span_start + 0.05, total_duration)
        hit_span = span_end - span_start
        for rx, ry, rw, rh, t0, t1 in timed_protected_rects:
            overlap = max(0.0, min(span_end, float(t1)) - max(span_start, float(t0)))
            if overlap <= 0.0:
                continue
            if overlap / hit_span >= 0.40:
                static_rects.append((rx, ry, rw, rh))
            else:
                temp_timed_rects.append((rx, ry, rw, rh, float(t0), float(t1)))

    base_x, base_y = compute_hit_counter_position(play_w, play_h, config, protected_rects=static_rects)
    est_w, est_h = _estimate_counter_box(play_w, play_h, config)

    lines = [
        "[Script Info]",
        "; Generated by AI Sports Shorts Generator - Rally Hit Counter (Phase 1)",
        "ScriptType: v4.00+",
        f"PlayResX: {play_w}",
        f"PlayResY: {play_h}",
        "ScaledBorderAndShadow: yes",
        "WrapStyle: 2",
        "",
        "[V4+ Styles]",
        (
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding"
        ),
        (
            f"Style: HitCounter,{config.counter_font_name},{font_size},{primary_ass},&H000000FF,"
            f"{outline_ass},&H80000000,-1,0,0,0,100,100,0,0,1,{outline_px},{shadow_px},8,40,40,40,1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    pop_scale = int(config.counter_pop_scale_percent)
    pop_ms = int(config.counter_pop_duration_ms)

    for idx, hit_start in enumerate(hits):
        hit_number = idx + 1
        next_start = hits[idx + 1] if idx + 1 < len(hits) else total_duration
        hit_end = max(hit_start + 0.04, next_start)

        draw_start = hit_start
        draw_x, draw_y = base_x, base_y
        if temp_timed_rects:
            active_temp = [
                r for r in temp_timed_rects if r[4] < hit_end and r[5] > hit_start
            ]
            blocking = [
                r for r in active_temp if _counter_overlaps_rects(base_x, base_y, est_w, est_h, (r[:4],))
            ]
            if blocking:
                latest_end = max(r[5] for r in blocking)
                # If a fading intro clears right after the hit (<= 0.35s), let the counter pop in cleanly
                # at the prime upper backdrop the instant the intro finishes fading out.
                if (latest_end - hit_start) <= 0.35 and (hit_end - latest_end) >= 0.25:
                    draw_start = latest_end
                else:
                    combined = static_rects + [r[:4] for r in active_temp]
                    draw_x, draw_y = compute_hit_counter_position(
                        play_w, play_h, config, protected_rects=combined
                    )

        color_hex = color_for_hit_count(hit_number, config)
        ass_inline_color = hex_to_ass_inline_bgr(color_hex)

        tags = [f"\\an8", f"\\pos({draw_x},{draw_y})", f"\\1c{ass_inline_color}"]
        if pop_scale > 100 and pop_ms > 0:
            tags.append(f"\\fscx{pop_scale}\\fscy{pop_scale}\\t(0,{pop_ms},\\fscx100\\fscy100)")

        try:
            label = config.counter_label_format.format(count=hit_number, total=metadata.total_hits)
        except (KeyError, ValueError):
            label = f"HITS: {hit_number}"

        safe_label = _escape_ass_text(label)
        lines.append(
            f"Dialogue: 0,{format_ass_timestamp(draw_start)},{format_ass_timestamp(hit_end)},"
            f"HitCounter,,0,0,0,,{{{''.join(tags)}}}{safe_label}"
        )

    return "\n".join(lines) + "\n"


def write_hit_counter_ass(
    metadata: RallyHitMetadata,
    config: RallyHudConfig,
    output_path: Path,
    *,
    output_width: int = 1080,
    output_height: int = 1920,
    protected_rects: Sequence[tuple[int, int, int, int]] = (),
    timed_protected_rects: Sequence[tuple[int, int, int, int, float, float]] = (),
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    content = generate_hit_counter_ass(
        metadata,
        config,
        output_width=output_width,
        output_height=output_height,
        protected_rects=protected_rects,
        timed_protected_rects=timed_protected_rects,
    )
    output_path.write_text(content, encoding="utf-8")
    return output_path
