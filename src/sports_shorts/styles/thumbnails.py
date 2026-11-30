"""Render deterministic Qt preview thumbnail cards for the Phase 6 Style Gallery."""

from __future__ import annotations

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

from sports_shorts.styles.models import StyleProfile

_THUMB_APP: QApplication | None = None


def render_style_thumbnail_qimage(profile: StyleProfile, width: int = 126, height: int = 180) -> QImage:
    """Paint a compact visual preview card reflecting a style's color, framing, and typography tokens."""
    global _THUMB_APP
    if QApplication.instance() is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _THUMB_APP = QApplication([])

    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(QColor("#0f172a"))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Background field tinted by style color contrast/saturation
    sat = profile.color.saturation if profile.color.enabled else 1.0
    con = profile.color.contrast if profile.color.enabled else 1.0
    r = min(255, max(20, int(38 * con)))
    g = min(255, max(35, int(74 * sat)))
    b = min(255, max(45, int(112 * con)))
    frame_rect = QRectF(8, 8, width - 16, height - 16)
    painter.fillRect(frame_rect, QColor(r, g, b))

    # Indicate fit-with-background vs cropped framing
    if profile.composition.framing_mode.value == "fit_background":
        band = QRectF(frame_rect.left() + 4, frame_rect.center().y() - 32, frame_rect.width() - 8, 64)
        painter.fillRect(band, QColor(min(255, r + 28), min(255, g + 34), min(255, b + 30)))
        painter.setPen(QPen(QColor("#94a3b8"), 1))
        painter.drawRect(band)

    # Safe area inset guide
    ix = frame_rect.width() * profile.composition.safe_area_percent / 100.0
    iy = frame_rect.height() * profile.composition.safe_area_percent / 100.0
    painter.setPen(QPen(QColor("#67e8f9"), 1, Qt.PenStyle.DashLine))
    painter.drawRect(frame_rect.adjusted(ix, iy, -ix, -iy))

    # Broadcast scoreboard badge if broadcast-aware
    if profile.composition.auto_detect_scoreboard:
        painter.fillRect(QRectF(frame_rect.left() + 6, frame_rect.top() + 6, 36, 12), QColor("#22c55e"))

    # Typography title pill at configured anchor_y
    typo = profile.typography
    pill_y = frame_rect.top() + frame_rect.height() * typo.title_anchor_y - 10
    pill_y = max(frame_rect.top() + 10, min(frame_rect.bottom() - 28, pill_y))
    pill = QRectF(frame_rect.left() + 12, pill_y, frame_rect.width() - 24, 20)
    bg_col = QColor(typo.box_color)
    bg_col.setAlphaF(max(0.25, typo.box_opacity))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(bg_col)
    painter.drawRoundedRect(pill, 4, 4)
    painter.setPen(QColor(typo.text_color))
    font = QFont(typo.font_family)
    font.setPixelSize(9)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, typo.default_title_text[:14])

    # Caption accent pill near caption_anchor_y
    cap_y = frame_rect.top() + frame_rect.height() * typo.caption_anchor_y - 8
    cap_y = max(frame_rect.top() + 26, min(frame_rect.bottom() - 22, cap_y))
    if abs(cap_y - pill_y) < 22:
        cap_y = min(frame_rect.bottom() - 22, pill_y + 24)
    cap_rect = QRectF(frame_rect.left() + 16, cap_y, frame_rect.width() - 32, 14)
    painter.setBrush(QColor(typo.highlight_color))
    painter.drawRoundedRect(cap_rect, 3, 3)

    painter.setPen(QPen(QColor("#475569"), 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(frame_rect)
    painter.end()
    return img
