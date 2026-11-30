"""Safe-area text/caption layout, broadcast collision avoidance, and shared preview/PNG painter."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QApplication

from sports_shorts.editing.models import (
    CaptionTrackOperation,
    ColorAdjustmentOperation,
    TextAlignment,
    TextAnimation,
    TextOverlayOperation,
    ZoomDirection,
    ZoomOperation,
)

_OFFSCREEN_APP: QApplication | None = None
_QT_PAINT_LOCK = threading.RLock()


def _ensure_gui_app() -> None:
    global _OFFSCREEN_APP
    if QApplication.instance() is None:
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError(
                "QApplication must be initialized on the main thread before rendering text or caption overlays in a background worker."
            )
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _OFFSCREEN_APP = QApplication([])


@dataclass(frozen=True, slots=True)
class PixelRect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def intersects(self, other: PixelRect, margin: int = 6) -> bool:
        return not (
            self.right + margin <= other.x
            or other.right + margin <= self.x
            or self.bottom + margin <= other.y
            or other.bottom + margin <= self.y
        )


@dataclass(frozen=True, slots=True)
class PlacedOverlay:
    overlay_id: str
    kind: str  # "title" | "caption"
    start_ms: int
    end_ms: int
    x: int
    y: int
    width: int
    height: int
    lines: tuple[str, ...]
    font_family: str
    font_size: int
    text_color: str
    highlight_color: str | None
    stroke_color: str
    stroke_width: int
    shadow_color: str
    shadow_offset: int
    box_color: str
    box_opacity: float
    animation: TextAnimation
    avoided_collision: bool = False
    bold: bool = True
    italic: bool = False
    alignment: TextAlignment = TextAlignment.CENTER
    letter_spacing: float = 0.0
    text_opacity: float = 1.0
    exit_animation: TextAnimation | None = None
    enter_duration_ms: int = 180
    exit_duration_ms: int = 180
    render_scale: float = 1.0
    char_count: int = 1
    source_operation_id: str | None = None

    @property
    def rect(self) -> PixelRect:
        return PixelRect(self.x, self.y, self.width, self.height)


def safe_output_rect(output_width: int, output_height: int, safe_area_percent: int) -> PixelRect:
    inset_x = round(output_width * max(0, min(20, safe_area_percent)) / 100.0)
    inset_y = round(output_height * max(0, min(20, safe_area_percent)) / 100.0)
    return PixelRect(
        x=inset_x,
        y=inset_y,
        width=max(40, output_width - 2 * inset_x),
        height=max(40, output_height - 2 * inset_y),
    )


def broadcast_rects_in_output(output_profile: Mapping[str, Any]) -> list[PixelRect]:
    """Project Phase 4 protected/detected broadcast regions into output frame pixel space."""
    out_w = int(output_profile.get("width", 1080))
    out_h = int(output_profile.get("height", 1920))
    transforms = output_profile.get("segment_transforms", [])
    rects: list[PixelRect] = []
    if not isinstance(transforms, Sequence):
        return rects

    for transform in transforms:
        if not isinstance(transform, Mapping):
            continue
        src_w = max(1, int(transform.get("source_width", out_w)))
        src_h = max(1, int(transform.get("source_height", out_h)))
        raw_regions: list[Mapping[str, Any]] = []
        prot = transform.get("protected_region")
        if isinstance(prot, Mapping):
            raw_regions.append(prot)
        for det in transform.get("detected_regions", ()) or ():
            if isinstance(det, Mapping) and isinstance(det.get("rect"), Mapping):
                raw_regions.append(det["rect"])

        mode = str(transform.get("mode", "fit"))
        for reg in raw_regions:
            left = float(reg.get("left", 0.0))
            top = float(reg.get("top", 0.0))
            right = float(reg.get("right", 0.0))
            bottom = float(reg.get("bottom", 0.0))
            if right <= left or bottom <= top:
                continue
            if mode != "crop":
                scale = min(out_w / src_w, out_h / src_h)
                fit_w = src_w * scale
                fit_h = src_h * scale
                off_x = (out_w - fit_w) / 2.0
                off_y = (out_h - fit_h) / 2.0
                rx = int(round(off_x + left * fit_w))
                ry = int(round(off_y + top * fit_h))
                rw = max(1, int(round((right - left) * fit_w)))
                rh = max(1, int(round((bottom - top) * fit_h)))
                rects.append(PixelRect(rx, ry, rw, rh))
            else:
                crop_w = max(1, int(transform.get("crop_width", src_w)))
                crop_h = max(1, int(transform.get("crop_height", src_h)))
                kfs = transform.get("keyframes") or [{"center_x": 0.5, "center_y": 0.5}]
                first_kf = kfs[0] if isinstance(kfs, Sequence) and kfs and isinstance(kfs[0], Mapping) else {}
                cx = float(first_kf.get("center_x", 0.5))
                cy = float(first_kf.get("center_y", 0.5))
                bx = min(max(0.0, cx * src_w - crop_w / 2.0), float(src_w - crop_w))
                by = min(max(0.0, cy * src_h - crop_h / 2.0), float(src_h - crop_h))
                rx0 = max(0.0, (left * src_w - bx) * out_w / crop_w)
                ry0 = max(0.0, (top * src_h - by) * out_h / crop_h)
                rx1 = min(float(out_w), (right * src_w - bx) * out_w / crop_w)
                ry1 = min(float(out_h), (bottom * src_h - by) * out_h / crop_h)
                if rx1 > rx0 + 2 and ry1 > ry0 + 2:
                    rects.append(PixelRect(int(round(rx0)), int(round(ry0)), int(round(rx1 - rx0)), int(round(ry1 - ry0))))
    return rects


def layout_overlays_for_composition(
    output_width: int,
    output_height: int,
    safe_area_percent: int,
    text_ops: Sequence[TextOverlayOperation],
    caption_ops: Sequence[CaptionTrackOperation],
    broadcast_rects: Sequence[PixelRect] = (),
    duration_ms: int | None = None,
) -> tuple[PlacedOverlay, ...]:
    """Compute safe-area-clamped, collision-free overlay boxes for titles and captions."""
    if not any(op.enabled for op in text_ops) and not any(op.enabled for op in caption_ops):
        return ()
    with _QT_PAINT_LOCK:
        _ensure_gui_app()
        return _layout_overlays_locked(
            output_width,
            output_height,
            safe_area_percent,
            text_ops,
            caption_ops,
            broadcast_rects,
            duration_ms,
        )


def _layout_overlays_locked(
    output_width: int,
    output_height: int,
    safe_area_percent: int,
    text_ops: Sequence[TextOverlayOperation],
    caption_ops: Sequence[CaptionTrackOperation],
    broadcast_rects: Sequence[PixelRect] = (),
    duration_ms: int | None = None,
) -> tuple[PlacedOverlay, ...]:
    safe_rect = safe_output_rect(output_width, output_height, safe_area_percent)
    placed: list[PlacedOverlay] = []

    ordered_text_ops = sorted(
        enumerate(text_ops),
        key=lambda pair: (pair[1].display_order, pair[0]),
    )
    for _orig_idx, op in ordered_text_ops:
        if not op.enabled:
            continue
        end_ms = min(op.timeline_end_ms, duration_ms) if duration_ms is not None else op.timeline_end_ms
        if end_ms <= op.timeline_start_ms:
            continue
        # Free-positioned text overlays scale proportionally to 1080p reference width so preview matches export
        scale = (output_width / 1080.0) if op.free_position else 1.0
        eff_font_size = max(10, int(round(op.font_size * scale)))
        eff_stroke = int(round(op.stroke_width * scale)) if op.stroke_width > 0 else 0
        if op.stroke_width > 0 and eff_stroke == 0:
            eff_stroke = 1
        eff_shadow = int(round(op.shadow_offset * scale)) if op.shadow_offset > 0 else 0
        if op.shadow_offset > 0 and eff_shadow == 0:
            eff_shadow = 1
        eff_letter_spacing = round(op.letter_spacing * scale, 2)
        max_card_w = max(80, int(round(output_width * 0.92))) if op.free_position else safe_rect.width
        lines, box_w, box_h = _measure_card(
            op.text,
            op.font_family,
            eff_font_size,
            max_card_w,
            bold=op.bold,
            italic=op.italic,
            letter_spacing=eff_letter_spacing,
            stroke_width=eff_stroke,
            shadow_offset=eff_shadow,
            compact_padding=op.box_opacity <= 0.01 and op.free_position,
        )
        ax = op.anchor_x if op.anchor_x is not None else 0.5
        ay = op.anchor_y if op.anchor_y is not None else 0.12
        raw_x = round(ax * output_width - box_w / 2.0)
        raw_y = round(ay * output_height - box_h / 2.0)
        if op.free_position:
            x = min(max(0, raw_x), max(0, output_width - box_w))
            y = min(max(0, raw_y), max(0, output_height - box_h))
            moved = False
        else:
            x, y, moved = _clamp_and_avoid_collisions(
                raw_x,
                raw_y,
                box_w,
                box_h,
                safe_rect,
                broadcast_rects,
                [p.rect for p in placed if _times_overlap(op.timeline_start_ms, end_ms, p.start_ms, p.end_ms)],
                output_height,
            )
        exit_anim = op.exit_animation if op.exit_animation is not None else op.animation
        char_count = max(1, sum(len(line) for line in lines))
        placed.append(
            PlacedOverlay(
                overlay_id=f"title_{op.operation_id}",
                kind="title",
                start_ms=op.timeline_start_ms,
                end_ms=end_ms,
                x=x,
                y=y,
                width=box_w,
                height=box_h,
                lines=lines,
                font_family=op.font_family,
                font_size=eff_font_size,
                text_color=op.text_color,
                highlight_color=None,
                stroke_color=op.stroke_color,
                stroke_width=eff_stroke,
                shadow_color=op.shadow_color,
                shadow_offset=eff_shadow,
                box_color=op.box_color,
                box_opacity=op.box_opacity,
                animation=op.animation,
                avoided_collision=moved,
                bold=op.bold,
                italic=op.italic,
                alignment=op.alignment,
                letter_spacing=eff_letter_spacing,
                text_opacity=op.text_opacity,
                exit_animation=exit_anim,
                enter_duration_ms=op.enter_duration_ms,
                exit_duration_ms=op.exit_duration_ms,
                render_scale=scale,
                char_count=char_count,
                source_operation_id=op.operation_id,
            )
        )

    for cap_op in caption_ops:
        if not cap_op.enabled:
            continue
        track_end = cap_op.timeline_end_ms if cap_op.timeline_end_ms is not None else duration_ms
        for cue in cap_op.cues:
            cue_start = max(cap_op.timeline_start_ms, cue.start_ms)
            cue_end = cue.end_ms
            if track_end is not None:
                cue_end = min(cue_end, track_end)
            if duration_ms is not None:
                cue_end = min(cue_end, duration_ms)
            if cue_end - cue_start < 60:
                continue
            display_text = f"{cue.speaker}: {cue.text}" if cue.speaker.strip() else cue.text
            lines, box_w, box_h = _measure_card(display_text, cap_op.font_family, cap_op.font_size, safe_rect.width)
            raw_x = round(cap_op.anchor_x * output_width - box_w / 2.0)
            raw_y = round(cap_op.anchor_y * output_height - box_h / 2.0)
            x, y, moved = _clamp_and_avoid_collisions(
                raw_x,
                raw_y,
                box_w,
                box_h,
                safe_rect,
                broadcast_rects,
                [p.rect for p in placed if _times_overlap(cue_start, cue_end, p.start_ms, p.end_ms)],
                output_height,
            )
            placed.append(
                PlacedOverlay(
                    overlay_id=f"cap_{cap_op.operation_id}_{cue.cue_id}",
                    kind="caption",
                    start_ms=cue_start,
                    end_ms=cue_end,
                    x=x,
                    y=y,
                    width=box_w,
                    height=box_h,
                    lines=lines,
                    font_family=cap_op.font_family,
                    font_size=cap_op.font_size,
                    text_color=cap_op.text_color,
                    highlight_color=cap_op.highlight_color,
                    stroke_color=cap_op.stroke_color,
                    stroke_width=cap_op.stroke_width,
                    shadow_color="#000000",
                    shadow_offset=2,
                    box_color=cap_op.box_color,
                    box_opacity=cap_op.box_opacity,
                    animation=cap_op.animation,
                    avoided_collision=moved,
                )
            )
    return tuple(placed)


def render_overlay_card_qimage(overlay: PlacedOverlay) -> QImage:
    """Render a single placed title or caption card onto a transparent RGBA QImage."""
    with _QT_PAINT_LOCK:
        _ensure_gui_app()
        return _render_overlay_card_locked(overlay)


def _render_overlay_card_locked(overlay: PlacedOverlay) -> QImage:
    image = QImage(overlay.width, overlay.height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    if overlay.box_opacity > 0.01:
        bg = QColor(overlay.box_color)
        bg.setAlphaF(max(0.0, min(1.0, overlay.box_opacity)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        radius = min(18.0, overlay.height * 0.24)
        painter.drawRoundedRect(QRectF(1.0, 1.0, overlay.width - 2.0, overlay.height - 2.0), radius, radius)

        if overlay.kind == "caption" and overlay.highlight_color:
            accent = QColor(overlay.highlight_color)
            accent.setAlpha(230)
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(6.0, 8.0, 6.0, max(8.0, overlay.height - 16.0)), 3.0, 3.0)

    font = _build_overlay_font(
        overlay.font_family,
        overlay.font_size,
        bold=overlay.bold,
        italic=overlay.italic,
        letter_spacing=overlay.letter_spacing,
    )
    metrics = QFontMetrics(font)
    line_height = metrics.height()
    total_text_h = line_height * len(overlay.lines)
    top_y = (overlay.height - total_text_h) / 2.0 + metrics.ascent()
    inner_pad_x = max(12.0, round(overlay.font_size * 0.45))
    text_alpha = max(0.0, min(1.0, overlay.text_opacity))

    for idx, line in enumerate(overlay.lines):
        baseline_y = top_y + idx * line_height
        raw_path = QPainterPath()
        raw_path.addText(QPointF(0.0, baseline_y), font, line)
        bounds = raw_path.boundingRect()
        if overlay.alignment is TextAlignment.LEFT:
            shift_x = inner_pad_x - bounds.left()
        elif overlay.alignment is TextAlignment.RIGHT:
            shift_x = (overlay.width - inner_pad_x) - bounds.right()
        else:
            shift_x = (overlay.width - bounds.width()) / 2.0 - bounds.left()
        text_path = raw_path.translated(shift_x, 0.0)

        if overlay.shadow_offset > 0:
            shadow_path = text_path.translated(overlay.shadow_offset, overlay.shadow_offset)
            shadow_col = QColor(overlay.shadow_color)
            shadow_col.setAlphaF(0.725 * text_alpha)
            painter.fillPath(shadow_path, shadow_col)

        if overlay.stroke_width > 0:
            stroke_col = QColor(overlay.stroke_color)
            stroke_col.setAlphaF(text_alpha)
            pen = QPen(
                stroke_col,
                overlay.stroke_width * 2,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.strokePath(text_path, pen)

        fill_color = QColor(
            overlay.highlight_color
            if (overlay.kind == "caption" and overlay.highlight_color and idx == 0 and ":" in line)
            else overlay.text_color
        )
        fill_color.setAlphaF(text_alpha)
        painter.fillPath(text_path, fill_color)

    painter.end()
    return image


def save_overlay_png(overlay: PlacedOverlay, target_path: Path) -> Path:
    img = render_overlay_card_qimage(overlay)
    if not img.save(str(target_path), "PNG"):
        raise OSError(f"Could not write overlay PNG to {target_path.name}")
    return target_path


def evaluate_zoom_factor(op: ZoomOperation, timestamp_ms: int) -> float:
    if not op.enabled or not (op.timeline_start_ms <= timestamp_ms <= op.timeline_end_ms):
        return 1.0
    span = max(1, op.timeline_end_ms - op.timeline_start_ms)
    progress = max(0.0, min(1.0, (timestamp_ms - op.timeline_start_ms) / span))
    extra = op.max_zoom - 1.0
    if op.direction is ZoomDirection.IN:
        return 1.0 + extra * progress
    if op.direction is ZoomDirection.OUT:
        return 1.0 + extra * (1.0 - progress)
    # PULSE: smooth triangle 0 -> 1 -> 0
    tri = 1.0 - abs(2.0 * progress - 1.0)
    return 1.0 + extra * tri


def apply_preview_effects_to_qimage(
    before_image: QImage,
    timestamp_ms: int,
    zoom_ops: Sequence[ZoomOperation],
    color_ops: Sequence[ColorAdjustmentOperation],
    placed_overlays: Sequence[PlacedOverlay],
) -> QImage:
    """Apply Phase 5 zoom, color grading, and timed overlays to create the 'After' preview frame."""
    _ensure_gui_app()
    if before_image.isNull():
        return before_image
    width = before_image.width()
    height = before_image.height()
    working = before_image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)

    # 1. Zoom (uses exact same progress curve and center anchor as FFmpeg)
    for zop in zoom_ops:
        factor = evaluate_zoom_factor(zop, timestamp_ms)
        if factor > 1.001:
            crop_w = max(2, int(round(width / factor)))
            crop_h = max(2, int(round(height / factor)))
            cx = int(round((width - crop_w) * zop.center_x))
            cy = int(round((height - crop_h) * zop.center_y))
            cx = max(0, min(width - crop_w, cx))
            cy = max(0, min(height - crop_h, cy))
            working = working.copy(QRect(cx, cy, crop_w, crop_h)).scaled(
                width,
                height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

    # 2. Color adjustment (contrast, brightness, saturation matching FFmpeg eq)
    active_colors = [
        cop for cop in color_ops
        if cop.enabled
        and cop.timeline_start_ms <= timestamp_ms
        and (cop.timeline_end_ms is None or timestamp_ms <= cop.timeline_end_ms)
    ]
    if active_colors:
        cop = active_colors[-1]
        c = float(cop.contrast or 1.0)
        b = float(cop.brightness or 0.0)
        s = float(cop.saturation or 1.0)
        if abs(c - 1.0) > 1e-3 or abs(b) > 1e-3 or abs(s - 1.0) > 1e-3:
            working = _apply_cbs_qimage(working, c, b, s)

    # 3. Timed title and caption overlays (shared animation math with FFmpeg compiler)
    painter = QPainter(working)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    for ov in placed_overlays:
        if not (ov.start_ms <= timestamp_ms <= ov.end_ms):
            continue
        card = render_overlay_card_qimage(ov)
        alpha, dy, scale_factor, reveal_ratio = evaluate_overlay_animation(ov, timestamp_ms)
        if alpha <= 0.005 or reveal_ratio <= 0.005:
            continue
        painter.setOpacity(alpha)
        src_w = card.width() * reveal_ratio
        src_rect = QRectF(0.0, 0.0, src_w, float(card.height()))
        scaled_full_w = card.width() * scale_factor
        scaled_h = card.height() * scale_factor
        cx = ov.x + ov.width / 2.0
        cy = ov.y + ov.height / 2.0 + dy
        dest_x = cx - scaled_full_w / 2.0
        dest_y = cy - scaled_h / 2.0
        dest_rect = QRectF(dest_x, dest_y, scaled_full_w * reveal_ratio, scaled_h)
        painter.drawImage(dest_rect, card, src_rect)
    painter.setOpacity(1.0)
    painter.end()
    return working


def evaluate_overlay_animation(ov: PlacedOverlay, timestamp_ms: int) -> tuple[float, float, float, float]:
    """Return (alpha, dy_px, scale_factor, reveal_ratio) matching ffmpeg_graph.py."""
    dur = max(1, ov.end_ms - ov.start_ms)
    enter_anim = ov.animation
    exit_anim = ov.exit_animation if ov.exit_animation is not None else ov.animation
    enter_ms = min(ov.enter_duration_ms, int(dur * 0.45)) if enter_anim is not TextAnimation.NONE else 0
    exit_ms = min(ov.exit_duration_ms, int(dur * 0.45)) if exit_anim is not TextAnimation.NONE else 0

    elapsed = max(0, timestamp_ms - ov.start_ms)
    remaining = max(0, ov.end_ms - timestamp_ms)

    alpha = 1.0
    dy = 0.0
    scale_factor = 1.0
    reveal_ratio = 1.0
    slide_px = max(12.0, round(28.0 * ov.render_scale))
    chars = max(1, ov.char_count)

    # Entrance animation
    if enter_ms > 0 and elapsed < enter_ms:
        p = max(0.0, min(1.0, elapsed / enter_ms))
        if enter_anim is TextAnimation.FADE:
            alpha = min(alpha, max(0.02, p))
        elif enter_anim in {TextAnimation.SLIDE, TextAnimation.SLIDE_UP}:
            alpha = min(alpha, max(0.05, p))
            dy += slide_px * (1.0 - p)
        elif enter_anim in {TextAnimation.SCALE, TextAnimation.POP}:
            alpha = min(alpha, max(0.05, p))
            scale_factor *= 0.72 + 0.28 * p
        elif enter_anim is TextAnimation.TYPEWRITER:
            step = min(chars, int(p * chars) + 1)
            reveal_ratio = min(reveal_ratio, step / chars)

    # Exit animation
    if exit_ms > 0 and remaining < exit_ms:
        p_out = max(0.0, min(1.0, 1.0 - remaining / exit_ms))  # 0 at exit start -> 1 at end
        p_rem = 1.0 - p_out
        if exit_anim is TextAnimation.FADE:
            alpha = min(alpha, max(0.02, p_rem))
        elif exit_anim in {TextAnimation.SLIDE, TextAnimation.SLIDE_UP}:
            alpha = min(alpha, max(0.05, p_rem))
            dy += slide_px * p_out
        elif exit_anim in {TextAnimation.SCALE, TextAnimation.POP}:
            alpha = min(alpha, max(0.05, p_rem))
            scale_factor *= 0.72 + 0.28 * p_rem
        elif exit_anim is TextAnimation.TYPEWRITER:
            step = max(0, int(p_rem * chars + 0.999))
            reveal_ratio = min(reveal_ratio, step / chars)

    return alpha, dy, scale_factor, reveal_ratio


def _animation_state(ov: PlacedOverlay, timestamp_ms: int) -> tuple[float, float]:
    alpha, dy, _scale, _reveal = evaluate_overlay_animation(ov, timestamp_ms)
    return alpha, dy


def _apply_cbs_qimage(image: QImage, contrast: float, brightness: float, saturation: float) -> QImage:
    """Fast memoryview preview color adjustment matching FFmpeg eq(contrast, brightness, saturation)."""
    small_w = min(image.width(), 240)
    small_h = min(image.height(), 426)
    scaled = (
        image.scaled(small_w, small_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if (small_w != image.width() or small_h != image.height())
        else image.copy()
    ).convertToFormat(QImage.Format.Format_RGB32)

    b_offset = brightness * 255.0
    cb_lut = [max(0.0, min(255.0, (v - 128.0) * contrast + 128.0 + b_offset)) for v in range(256)]
    buf = scaled.bits()
    stride = scaled.bytesPerLine()
    width = scaled.width()
    height = scaled.height()

    if abs(saturation - 1.0) <= 1e-3:
        int_lut = [int(round(x)) for x in cb_lut]
        for y in range(height):
            row_base = y * stride
            for x in range(width):
                idx = row_base + x * 4
                buf[idx] = int_lut[buf[idx]]
                buf[idx + 1] = int_lut[buf[idx + 1]]
                buf[idx + 2] = int_lut[buf[idx + 2]]
    else:
        for y in range(height):
            row_base = y * stride
            for x in range(width):
                idx = row_base + x * 4
                bl = cb_lut[buf[idx]]
                g = cb_lut[buf[idx + 1]]
                r = cb_lut[buf[idx + 2]]
                luma = 0.299 * r + 0.587 * g + 0.114 * bl
                nr = int(luma + (r - luma) * saturation + 0.5)
                ng = int(luma + (g - luma) * saturation + 0.5)
                nb = int(luma + (bl - luma) * saturation + 0.5)
                buf[idx] = 0 if nb < 0 else (255 if nb > 255 else nb)
                buf[idx + 1] = 0 if ng < 0 else (255 if ng > 255 else ng)
                buf[idx + 2] = 0 if nr < 0 else (255 if nr > 255 else nr)

    if scaled.width() != image.width() or scaled.height() != image.height():
        return scaled.scaled(
            image.width(),
            image.height(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return scaled


def _build_overlay_font(
    font_family: str,
    font_size: int,
    *,
    bold: bool = True,
    italic: bool = False,
    letter_spacing: float = 0.0,
) -> QFont:
    font = QFont(font_family)
    font.setPixelSize(max(10, font_size))
    font.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    font.setItalic(italic)
    if abs(letter_spacing) > 1e-3:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    return font


def _measure_card(
    text: str,
    font_family: str,
    font_size: int,
    max_width: int,
    *,
    bold: bool = True,
    italic: bool = False,
    letter_spacing: float = 0.0,
    stroke_width: int = 3,
    shadow_offset: int = 2,
    compact_padding: bool = False,
) -> tuple[tuple[str, ...], int, int]:
    font = _build_overlay_font(
        font_family,
        font_size,
        bold=bold,
        italic=italic,
        letter_spacing=letter_spacing,
    )
    metrics = QFontMetrics(font)
    edge_extra = max(stroke_width, shadow_offset)
    if compact_padding:
        pad_x = max(14, round(font_size * 0.40)) + edge_extra
        pad_y = max(8, round(font_size * 0.22)) + edge_extra
    else:
        pad_x = max(18, round(font_size * 0.62)) + edge_extra
        pad_y = max(10, round(font_size * 0.36)) + edge_extra
    usable_width = max(80, max_width - 2 * pad_x)

    raw_paragraphs = text.strip().splitlines() or [text.strip()]
    lines: list[str] = []
    for paragraph in raw_paragraphs:
        words = paragraph.strip().split()
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip() if current else word
            if metrics.horizontalAdvance(candidate) <= usable_width or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
    if not lines:
        lines = [text.strip() or " "]

    widest = max(metrics.horizontalAdvance(line) for line in lines)
    box_w = min(max_width, max(64, widest + 2 * pad_x))
    box_h = max(28, metrics.height() * len(lines) + 2 * pad_y)
    # Ensure even dimensions for clean FFmpeg YUV420 overlay alignment
    box_w += box_w % 2
    box_h += box_h % 2
    return tuple(lines), box_w, box_h


def _clamp_and_avoid_collisions(
    raw_x: int,
    raw_y: int,
    box_w: int,
    box_h: int,
    safe_rect: PixelRect,
    broadcast_rects: Sequence[PixelRect],
    peer_rects: Sequence[PixelRect],
    output_height: int,
) -> tuple[int, int, bool]:
    x = min(max(safe_rect.x, raw_x), max(safe_rect.x, safe_rect.right - box_w))
    y = min(max(safe_rect.y, raw_y), max(safe_rect.y, safe_rect.bottom - box_h))
    avoided = False
    obstacles = [*broadcast_rects, *peer_rects]

    for _attempt in range(8):
        candidate = PixelRect(x, y, box_w, box_h)
        blocker = next((obs for obs in obstacles if candidate.intersects(obs)), None)
        if blocker is None:
            break
        avoided = True
        # Prefer pushing downward when in the upper half, upward when in the lower half.
        if y + box_h // 2 <= output_height // 2:
            next_y = blocker.bottom + 10
            if next_y + box_h <= safe_rect.bottom:
                y = next_y
                continue
        next_y = blocker.y - box_h - 10
        if next_y >= safe_rect.y:
            y = next_y
            continue
        # Fallback: place at whichever safe edge has room
        y = min(max(safe_rect.y, blocker.bottom + 10), max(safe_rect.y, safe_rect.bottom - box_h))
        break
    return x, y, avoided


def _times_overlap(s0: int, e0: int, s1: int, e1: int) -> bool:
    return max(s0, s1) < min(e0, e1)
