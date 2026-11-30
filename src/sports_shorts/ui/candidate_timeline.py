"""Compact clickable overview of candidate ranges on a source timeline."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QRectF
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate


class CandidateTimeline(QWidget):
    seek_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._duration_ms = 0
        self._position_ms = 0
        self._candidates: tuple[HighlightCandidate, ...] = ()
        self.setMinimumHeight(18)
        self.setMaximumHeight(22)
        self.setAccessibleName("Highlight candidate timeline")
        self.setToolTip("Candidate ranges are shown as colored markers. Click the timeline to seek.")

    def set_data(
        self,
        duration_ms: int,
        position_ms: int,
        candidates: tuple[HighlightCandidate, ...] | list[HighlightCandidate],
    ) -> None:
        self._duration_ms = max(0, duration_ms)
        self._position_ms = max(0, position_ms)
        self._candidates = tuple(candidates)
        self.update()

    def set_position(self, position_ms: int) -> None:
        self._position_ms = max(0, position_ms)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track_y = (self.height() - 6) / 2
        track = QRectF(0, track_y, self.width(), 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#d1d5db"))
        painter.drawRoundedRect(track, 3, 3)
        if self._duration_ms > 0 and self.width() > 0:
            colors = {
                CandidateStatus.PROPOSED: QColor("#f59e0b"),
                CandidateStatus.ACCEPTED: QColor("#16a34a"),
                CandidateStatus.REJECTED: QColor("#9ca3af"),
                CandidateStatus.EDITED: QColor("#2563eb"),
            }
            for candidate in self._candidates:
                x = candidate.start_ms / self._duration_ms * self.width()
                right = candidate.end_ms / self._duration_ms * self.width()
                marker = QRectF(x, track_y - 3, max(3.0, right - x), 12)
                painter.setBrush(colors[candidate.status])
                painter.drawRoundedRect(marker, 2, 2)
            x_position = self._position_ms / self._duration_ms * self.width()
            painter.setBrush(QColor("#111827"))
            painter.drawRoundedRect(QRectF(x_position - 1.0, 0, 2.0, self.height()), 1, 1)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        if event.button() == Qt.MouseButton.LeftButton and self._duration_ms > 0:
            ratio = max(0.0, min(1.0, event.position().x() / max(1, self.width())))
            self.seek_requested.emit(round(ratio * self._duration_ms))
            event.accept()
            return
        event.ignore()
