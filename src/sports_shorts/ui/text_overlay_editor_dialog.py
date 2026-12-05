"""Simple, practical CapCut-inspired Text Overlay Editor for 9:16 Sports Shorts (per-clip & standalone)."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QEvent, QItemSelectionModel, QPointF, QRect, QRectF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QMouseEvent, QPainter, QPen, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.clips.models import ClipSegment, OutputMode, RenderConfig, ShortComposition
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.composition.geometry import court_fit_crop_box, crop_box, output_dimensions
from sports_shorts.composition.models import AspectRatio, CompositionConfig, FallbackBehavior, FramingMode
from sports_shorts.composition.policies import policy_for
from sports_shorts.composition.service import CompositionService
from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.i18n import get_language, tr, translate_widget_tree
from sports_shorts.editing.models import (
    EditOperation,
    EditPlan,
    TextAlignment,
    TextAnimation,
    TextOverlayOperation,
)
from sports_shorts.editing.overlays import (
    PlacedOverlay,
    apply_preview_effects_to_qimage,
    evaluate_overlay_animation,
)
from sports_shorts.editing.planner import prepare_composition_edits
from sports_shorts.editing.text_presets import (
    DEFAULT_SEQUENCE_LINES,
    DEFAULT_TEXT_FONTS,
    HOOK_TEMPLATE_CHOICES,
    QUICK_COLOR_SWATCHES,
    TEXT_LAYOUT_PRESETS,
    apply_preset_to_layers,
    build_text_sequence,
    build_viral_hook_overlays,
    clone_layers_for_clip,
    copy_style_between_layers,
    create_single_text_layer,
    new_text_layer_id,
)
from sports_shorts.highlights.models import HighlightCandidate, Sport
from sports_shorts.media.models import AuthorizationStatus, ImportStatus, MediaSource, SourceType
from sports_shorts.media.probe import MediaProbe
from sports_shorts.projects.repository import ProjectRepository


_ANIMATION_CHOICES: tuple[tuple[str, TextAnimation], ...] = (
    ("None", TextAnimation.NONE),
    ("Fade", TextAnimation.FADE),
    ("Slide", TextAnimation.SLIDE),
    ("Scale", TextAnimation.SCALE),
    ("Typewriter", TextAnimation.TYPEWRITER),
)

_PRESET_CHOICES: tuple[tuple[str, str], ...] = (
    ("Sports Broadcast", "sports_broadcast"),
    ("Minimal", "minimal"),
    ("Cinematic", "cinematic"),
)

_COMBINED_SCOPE_KEY = "__combined__"


def _normalize_anim_for_ui(anim: TextAnimation | None) -> TextAnimation:
    if anim is None:
        return TextAnimation.FADE
    if anim is TextAnimation.SLIDE_UP:
        return TextAnimation.SLIDE
    if anim is TextAnimation.POP:
        return TextAnimation.SCALE
    return anim


def extract_video_frame_qimage(video_path: Path, timestamp_ms: int, max_width: int = 960) -> QImage:
    """Fast single-frame FFmpeg decode so any timestamp of a long match renders immediately in preview."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not video_path.is_file():
        return QImage()
    sec = max(0.0, timestamp_ms / 1_000.0)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{sec:.3f}",
        "-i",
        str(video_path.resolve()),
        "-frames:v",
        "1",
        "-vf",
        f"scale='min({max_width},iw)':-2",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "pipe:1",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3.0,
            check=False,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and proc.stdout:
            img = QImage()
            if img.loadFromData(proc.stdout, "PNG") and not img.isNull():
                return img
    except (OSError, subprocess.TimeoutExpired):
        pass
    return QImage()


class CreateTextSequenceDialog(QDialog):
    """Enter multiple lines to generate an ordered, independently editable text sequence."""

    def __init__(
        self,
        clip_duration_ms: int,
        *,
        default_preset_id: str = "sports_broadcast",
        has_existing_layers: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.clip_duration_ms = max(1_000, clip_duration_ms)
        self.setWindowTitle("Create Text Sequence")
        self.resize(520, 470)

        root = QVBoxLayout(self)
        root.addWidget(
            QLabel(
                "Enter one text item per line. Each line becomes an independent, editable text layer."
            )
        )

        self.lines_edit = QPlainTextEdit()
        self.lines_edit.setPlainText("\n".join(DEFAULT_SEQUENCE_LINES))
        self.lines_edit.setMinimumHeight(150)
        root.addWidget(self.lines_edit, 1)

        hint = QLabel(
            "Tip: 'EP. 03' in the default example is the highlight series episode number, not the rally index."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #475569; font-size: 11px;")
        root.addWidget(hint)

        form = QFormLayout()
        self.hook_template_combo = QComboBox()
        self.hook_template_combo.addItem("Classic Multi-Line Sequence (Default)", "classic")
        for hook_id, hook_label in HOOK_TEMPLATE_CHOICES:
            self.hook_template_combo.addItem(hook_label, hook_id)
        self.hook_template_combo.currentIndexChanged.connect(self._on_hook_template_changed)
        form.addRow("Hook template", self.hook_template_combo)

        self.preset_combo = QComboBox()
        for label, pid in _PRESET_CHOICES:
            self.preset_combo.addItem(label, pid)
        p_idx = self.preset_combo.findData(default_preset_id)
        if p_idx >= 0:
            self.preset_combo.setCurrentIndex(p_idx)
        form.addRow("Layout preset", self.preset_combo)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Stacked together (overlap in upper-center)", True)
        self.mode_combo.addItem("One at a time (sequential)", False)
        form.addRow("Display style", self.mode_combo)

        max_s = max(1.0, self.clip_duration_ms / 1_000.0)
        self.start_spin = QDoubleSpinBox()
        self.start_spin.setRange(0.0, max(0.0, max_s - 0.3))
        self.start_spin.setDecimals(1)
        self.start_spin.setSingleStep(0.1)
        self.start_spin.setSuffix(" s")
        self.start_spin.setValue(min(0.2, max(0.0, max_s - 0.5)))
        form.addRow("Start time", self.start_spin)

        self.stagger_spin = QDoubleSpinBox()
        self.stagger_spin.setRange(0.0, 5.0)
        self.stagger_spin.setDecimals(2)
        self.stagger_spin.setSingleStep(0.05)
        self.stagger_spin.setSuffix(" s")
        self.stagger_spin.setValue(0.35)
        form.addRow("Delay between lines", self.stagger_spin)

        self.hold_spin = QDoubleSpinBox()
        self.hold_spin.setRange(0.5, max(1.0, max_s))
        self.hold_spin.setDecimals(1)
        self.hold_spin.setSingleStep(0.5)
        self.hold_spin.setSuffix(" s")
        self.hold_spin.setValue(min(4.5, max_s))
        form.addRow("Visible duration", self.hold_spin)

        self.replace_check = QCheckBox("Replace existing text layers")
        self.replace_check.setChecked(not has_existing_layers)
        form.addRow("", self.replace_check)
        root.addLayout(form)

        btns = QHBoxLayout()
        self.default_btn = QPushButton("Load Default Example")
        self.default_btn.clicked.connect(lambda: self.lines_edit.setPlainText("\n".join(DEFAULT_SEQUENCE_LINES)))
        btns.addWidget(self.default_btn)
        btns.addStretch(1)
        self.create_btn = QPushButton("Create Sequence")
        self.create_btn.clicked.connect(self._confirm)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        btns.addWidget(self.create_btn)
        btns.addWidget(self.cancel_btn)
        root.addLayout(btns)
        translate_widget_tree(self)

    def _confirm(self) -> None:
        if not self.lines():
            QMessageBox.information(self, tr("Create Text Sequence"), tr("Enter at least one non-empty text line."))
            return
        self.accept()

    def _on_hook_template_changed(self) -> None:
        hook_id = self.hook_template_id()
        max_s = max(1.0, self.clip_duration_ms / 1_000.0)
        examples = {
            "shot_count_hook": ("26-SHOT RALLY 🔥", "Player A vs Player B"),
            "climax_hook": ("WAIT FOR SHOT #26 💥", "Player A vs Player B"),
            "speed_hook": ("0.3s REFLEX BATTLE ⚡", "Player A vs Player B"),
            "matchup_classic": ("TOURNAMENT 2025", "Player A vs Player B"),
        }
        if hook_id in examples:
            self.lines_edit.setPlainText("\n".join(examples[hook_id]))
            self.hold_spin.setValue(min(2.6, max_s))
            self.start_spin.setValue(min(0.1, max(0.0, max_s - 0.5)))

    def hook_template_id(self) -> str:
        return str(self.hook_template_combo.currentData() or "classic")

    def lines(self) -> list[str]:
        return [line.strip() for line in self.lines_edit.toPlainText().splitlines() if line.strip()]

    def preset_id(self) -> str:
        return str(self.preset_combo.currentData())

    def stacked_overlap(self) -> bool:
        return bool(self.mode_combo.currentData())

    def start_ms(self) -> int:
        return round(self.start_spin.value() * 1_000)

    def stagger_ms(self) -> int:
        return round(self.stagger_spin.value() * 1_000)

    def hold_duration_ms(self) -> int:
        return round(self.hold_spin.value() * 1_000)

    def replace_existing(self) -> bool:
        return self.replace_check.isChecked()


class CopyStyleToClipsDialog(QDialog):
    """Select target clips and choose whether to copy selected text + config or style only."""

    def __init__(
        self,
        source_clip_label: str,
        target_clips: Sequence[tuple[str, str, int]],  # (scope_key, display_label, existing_layer_count)
        *,
        selected_layer_count: int = 1,
        total_layer_count: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Copy Selected Text & Style to Other Clips")
        self.resize(520, 460)

        root = QVBoxLayout(self)
        vi = get_language() == "vi"
        scope_note = (
            f"Đang chọn {selected_layer_count}/{total_layer_count} lớp chữ"
            if vi
            else f"{selected_layer_count}/{total_layer_count} text layer(s) selected"
        )
        header = QLabel(f"{tr('Copy from:')} {source_clip_label}\n{scope_note}")
        header.setProperty("_i18n_skip", True)
        header.setStyleSheet("font-weight: 600; color: #0f172a;")
        root.addWidget(header)

        mode_group = QGroupBox("What to copy")
        m_lay = QVBoxLayout(mode_group)
        self.style_and_text_radio = QRadioButton(
            "Copy selected text & full config (content, style, position, timing, animations)"
        )
        self.replace_target_check = QCheckBox("Replace existing text on target clips (uncheck to append)")
        self.replace_target_check.setChecked(True)
        self.style_only_radio = QRadioButton(
            "Copy style only (keep each clip's own text content)"
        )
        self.include_position_check = QCheckBox("Also sync text position (X / Y)")
        self.include_position_check.setChecked(True)

        # Default to copying selected text + full config when multiple rows or empty target clips exist
        self.style_and_text_radio.setChecked(True)
        self.style_and_text_radio.toggled.connect(self.replace_target_check.setEnabled)
        self.style_only_radio.toggled.connect(self.include_position_check.setEnabled)
        self.replace_target_check.setEnabled(self.style_and_text_radio.isChecked())
        self.include_position_check.setEnabled(self.style_only_radio.isChecked())

        m_lay.addWidget(self.style_and_text_radio)
        m_lay.addWidget(self.replace_target_check)
        m_lay.addWidget(self.style_only_radio)
        m_lay.addWidget(self.include_position_check)
        root.addWidget(mode_group)

        root.addWidget(QLabel("Select target clips:"))
        self.clip_list = QListWidget()
        for scope_key, label, _count in target_clips:
            item = QListWidgetItem(label)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, scope_key)
            self.clip_list.addItem(item)
        root.addWidget(self.clip_list, 1)

        sel_row = QHBoxLayout()
        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        self.clear_all_btn = QPushButton("Clear Selection")
        self.clear_all_btn.clicked.connect(lambda: self._set_all_checked(False))
        sel_row.addWidget(self.select_all_btn)
        sel_row.addWidget(self.clear_all_btn)
        sel_row.addStretch(1)
        root.addLayout(sel_row)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.apply_btn = QPushButton("Apply to Selected Clips")
        self.apply_btn.clicked.connect(self._confirm)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        btns.addWidget(self.apply_btn)
        btns.addWidget(self.cancel_btn)
        root.addLayout(btns)
        translate_widget_tree(self)

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.clip_list.count()):
            self.clip_list.item(i).setCheckState(state)

    def _confirm(self) -> None:
        if not self.selected_scopes():
            QMessageBox.information(
                self,
                tr("Copy Selected Text & Style to Other Clips"),
                tr("Select at least one target clip."),
            )
            return
        self.accept()

    def selected_scopes(self) -> list[str]:
        return [
            str(self.clip_list.item(i).data(Qt.ItemDataRole.UserRole))
            for i in range(self.clip_list.count())
            if self.clip_list.item(i).checkState() == Qt.CheckState.Checked
        ]

    def style_only(self) -> bool:
        return self.style_only_radio.isChecked()

    def include_position(self) -> bool:
        return self.include_position_check.isChecked()

    def replace_existing(self) -> bool:
        return self.replace_target_check.isChecked()


class InteractiveTextPreviewCanvas(QWidget):
    """Interactive 9:16 preview canvas supporting direct click-to-select and drag-to-position."""

    layer_selected = Signal(str)
    layer_moved = Signal(str, float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(250, 380)
        self.setMouseTracking(True)
        self.setStyleSheet("background: #0f172a; border-radius: 6px;")
        self.frame_image = QImage()
        self.placed_overlays: tuple[PlacedOverlay, ...] = ()
        self.timestamp_ms: int = 0
        self.selected_operation_id: str | None = None
        self.safe_area_percent: int = 8
        self.show_safe_area: bool = True

        self._image_rect = QRectF()
        self._dragging_op_id: str | None = None
        self._drag_grab_offset = QPointF(0.0, 0.0)
        self._snapped_center_x: bool = False

    def set_state(
        self,
        frame_image: QImage,
        placed_overlays: Sequence[PlacedOverlay],
        timestamp_ms: int,
        selected_operation_id: str | None,
        *,
        safe_area_percent: int = 8,
        show_safe_area: bool = True,
    ) -> None:
        self.frame_image = frame_image
        self.placed_overlays = tuple(placed_overlays)
        self.timestamp_ms = timestamp_ms
        self.selected_operation_id = selected_operation_id
        self.safe_area_percent = safe_area_percent
        self.show_safe_area = show_safe_area
        self.update()

    def _compute_image_rect(self) -> QRectF:
        if self.frame_image.isNull():
            return QRectF()
        pad = 10
        avail_w = max(40, self.width() - pad * 2)
        avail_h = max(40, self.height() - pad * 2)
        scaled = self.frame_image.size().scaled(avail_w, avail_h, Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(
            (self.width() - scaled.width()) / 2.0,
            (self.height() - scaled.height()) / 2.0,
            float(scaled.width()),
            float(scaled.height()),
        )

    def _overlay_widget_rect(self, ov: PlacedOverlay) -> QRectF:
        if self._image_rect.isEmpty() or self.frame_image.isNull():
            return QRectF()
        sx = self._image_rect.width() / max(1, self.frame_image.width())
        sy = self._image_rect.height() / max(1, self.frame_image.height())
        _alpha, dy, scale_f, _reveal = evaluate_overlay_animation(ov, self.timestamp_ms)
        cx = ov.x + ov.width / 2.0
        cy = ov.y + ov.height / 2.0 + dy
        w = ov.width * scale_f
        h = ov.height * scale_f
        return QRectF(
            self._image_rect.left() + (cx - w / 2.0) * sx,
            self._image_rect.top() + (cy - h / 2.0) * sy,
            w * sx,
            h * sy,
        )

    def _hit_test(self, pos: QPointF) -> PlacedOverlay | None:
        for ov in reversed(self.placed_overlays):
            if not (ov.start_ms <= self.timestamp_ms <= ov.end_ms):
                continue
            if not ov.source_operation_id:
                continue
            rect = self._overlay_widget_rect(ov).adjusted(-6.0, -6.0, 6.0, 6.0)
            if rect.contains(pos):
                return ov
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pos = event.position()
        hit = self._hit_test(pos)
        if hit is not None and hit.source_operation_id:
            self._dragging_op_id = hit.source_operation_id
            rect = self._overlay_widget_rect(hit)
            self._drag_grab_offset = pos - rect.center()
            self.selected_operation_id = hit.source_operation_id
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.layer_selected.emit(hit.source_operation_id)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        pos = event.position()
        if self._dragging_op_id and not self._image_rect.isEmpty():
            center_pt = pos - self._drag_grab_offset
            nx = (center_pt.x() - self._image_rect.left()) / max(1.0, self._image_rect.width())
            ny = (center_pt.y() - self._image_rect.top()) / max(1.0, self._image_rect.height())
            nx = max(0.03, min(0.97, nx))
            ny = max(0.03, min(0.97, ny))
            if abs(nx - 0.50) <= 0.018:
                nx = 0.50
                self._snapped_center_x = True
            else:
                self._snapped_center_x = False
            self.layer_moved.emit(self._dragging_op_id, round(nx, 4), round(ny, 4))
            event.accept()
            return

        if self._hit_test(pos) is not None:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.MouseButton.LeftButton and self._dragging_op_id is not None:
            self._dragging_op_id = None
            self._snapped_center_x = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt override
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0f172a"))
        if self.frame_image.isNull():
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("Open a 9:16 clip to preview text overlays"))
            painter.end()
            return

        self._image_rect = self._compute_image_rect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(self._image_rect, self.frame_image)
        painter.setPen(QPen(QColor("#334155"), 1))
        painter.drawRect(self._image_rect)

        if self.show_safe_area and self.safe_area_percent > 0:
            ix = self._image_rect.width() * self.safe_area_percent / 100.0
            iy = self._image_rect.height() * self.safe_area_percent / 100.0
            safe_r = self._image_rect.adjusted(ix, iy, -ix, -iy)
            painter.setPen(QPen(QColor(103, 232, 249, 130), 1, Qt.PenStyle.DashLine))
            painter.drawRect(safe_r)

        if self._snapped_center_x:
            mid_x = self._image_rect.center().x()
            painter.setPen(QPen(QColor("#38bdf8"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(mid_x, self._image_rect.top()), QPointF(mid_x, self._image_rect.bottom()))

        if self.selected_operation_id:
            for ov in self.placed_overlays:
                if ov.source_operation_id != self.selected_operation_id:
                    continue
                if not (ov.start_ms <= self.timestamp_ms <= ov.end_ms):
                    continue
                sel_rect = self._overlay_widget_rect(ov)
                painter.setPen(QPen(QColor("#38bdf8"), 2, Qt.PenStyle.DashLine))
                painter.drawRect(sel_rect)
                painter.setBrush(QColor("#38bdf8"))
                painter.setPen(Qt.PenStyle.NoPen)
                for corner in (sel_rect.topLeft(), sel_rect.topRight(), sel_rect.bottomLeft(), sel_rect.bottomRight()):
                    painter.drawEllipse(corner, 3.5, 3.5)
                break
        painter.end()


class _TextOverlayExportWorker(QThread):
    """Background worker reusing existing CompositionService + FfmpegRenderer + MediaProbe."""

    progress_changed = Signal(int, str)
    export_succeeded = Signal(str, int)
    export_failed = Signal(str)

    def __init__(
        self,
        source: MediaSource,
        segments: tuple[ClipSegment, ...],
        composition_config: CompositionConfig,
        edit_plan: EditPlan,
        output_path: Path,
        sport: Sport = Sport.GENERAL,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.source = source
        self.segments = segments
        self.composition_config = composition_config
        self.edit_plan = edit_plan
        self.output_path = output_path
        self.sport = sport
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            if not self.source.local_path or not Path(self.source.local_path).is_file():
                raise SportsShortsError("Source video file is missing. Open a local 9:16 video clip first.")
            meta = self.source.metadata
            if meta is None:
                raise SportsShortsError("Source video metadata is missing.")

            total_ms = sum(seg.duration_ms for seg in self.segments)
            comp = ShortComposition(
                composition_id=uuid.uuid4().hex,
                title=self.output_path.stem,
                segments=self.segments,
                target_duration_ms=total_ms,
                output_profile={
                    "container": "mp4",
                    "video_codec": "h264",
                    "audio_codec": "aac" if meta.audio_stream_count else None,
                    "width": meta.width + (meta.width % 2),
                    "height": meta.height + (meta.height % 2),
                    "frame_rate": meta.frame_rate,
                    "safe_area_percent": self.composition_config.safe_area_percent,
                },
                output_order=0,
            )

            already_portrait = meta.height > meta.width
            if not already_portrait:
                self.progress_changed.emit(5, "Planning vertical framing…")
                comp = CompositionService().prepare(
                    self.source,
                    (comp,),
                    self.composition_config,
                    sport=self.sport,
                    cancel_event=self._cancel_event,
                )[0]

            config = RenderConfig(
                output_directory=self.output_path.parent,
                mode=OutputMode.COMBINED,
                target_duration_ms=min(600_000, max(1_000, total_ms)),
                min_segment_duration_ms=1_000,
                max_segment_duration_ms=600_000,
                max_outputs=1,
                composition=self.composition_config,
                edit_plan=self.edit_plan,
                output_filenames=(self.output_path.name,),
            )
            prepared = prepare_composition_edits(
                self.source,
                comp,
                self.edit_plan,
                output_frame_rate=config.output_frame_rate,
            )
            renderer = FfmpegRenderer()
            artifacts = renderer.render(
                self.source,
                (comp,),
                config,
                progress=lambda pct, msg: self.progress_changed.emit(10 + int(pct * 0.85), msg),
                cancel_event=self._cancel_event,
                prepared_edits_by_comp_id={comp.composition_id: prepared},
            )
            if not artifacts or not artifacts[0].file_path.is_file():
                raise SportsShortsError("FFmpeg did not produce an output video.")
            out_file = artifacts[0].file_path
            self.progress_changed.emit(96, "Checking exported MP4 metadata…")
            probed = MediaProbe().inspect(out_file)
            if probed.duration_ms <= 0 or probed.width <= 0 or probed.height <= 0:
                raise SportsShortsError("Exported MP4 failed metadata validation.")
            self.progress_changed.emit(100, "Export complete.")
            self.export_succeeded.emit(str(out_file), probed.duration_ms)
        except Exception as exc:  # noqa: BLE001
            self.export_failed.emit(str(exc))


class TextOverlayEditorDialog(QDialog):
    """Simple, focused Text Overlay Editor for 9:16 Sports Shorts — supports per-clip editing & single-clip export."""

    def __init__(
        self,
        source: MediaSource | None = None,
        candidates: Sequence[HighlightCandidate] = (),
        composition_config: CompositionConfig | None = None,
        initial_plan: EditPlan | None = None,
        *,
        project_repository: ProjectRepository | None = None,
        initial_candidate_id: str | None = None,
        allow_apply: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_repository = project_repository
        self.source: MediaSource | None = source
        self.candidates: list[HighlightCandidate] = list(candidates)
        self.composition_config = composition_config or CompositionConfig(
            aspect_ratio=AspectRatio.VERTICAL,
            framing_mode=FramingMode.FIT_BACKGROUND,
        )
        self.allow_apply = allow_apply
        base_plan = initial_plan or EditPlan()
        self.initial_plan = base_plan
        self.edit_plan = base_plan

        self._non_text_ops: list[EditOperation] = [
            op for op in base_plan.operations if not isinstance(op, TextOverlayOperation)
        ]

        # Organize text layers per clip (key = candidate_id or _COMBINED_SCOPE_KEY)
        valid_cand_ids = {c.candidate_id for c in self.candidates}
        self._layers_by_scope: dict[str, list[TextOverlayOperation]] = {}
        for op in sorted(
            [op for op in base_plan.operations if isinstance(op, TextOverlayOperation)],
            key=lambda item: item.display_order,
        ):
            scope = op.source_reference if (op.source_reference in valid_cand_ids) else _COMBINED_SCOPE_KEY
            self._layers_by_scope.setdefault(scope, []).append(op)

        if self.candidates:
            if initial_candidate_id and initial_candidate_id in valid_cand_ids:
                self._active_scope: str = initial_candidate_id
            else:
                self._active_scope = self.candidates[0].candidate_id
        else:
            self._active_scope = _COMBINED_SCOPE_KEY

        self._layers: list[TextOverlayOperation] = list(self._layers_by_scope.get(self._active_scope, []))
        self._reindex_layers()
        self._selected_layer_id: str | None = self._layers[0].operation_id if self._layers else None
        self._loading_inspector = False
        self._raw_source_frame = QImage()
        self._is_playing = False
        self._export_worker: _TextOverlayExportWorker | None = None
        self.last_exported_path: Path | None = None

        self._clip_duration_ms = self._compute_clip_duration_ms()

        self.setWindowTitle("Text Overlay Editor (9:16)")
        self._apply_responsive_size()

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # Row 1: Top bar — Clip summary + Open clip + Preset controls
        top_bar = QHBoxLayout()
        self.clip_label = QLabel(self._clip_summary_text())
        self.clip_label.setProperty("_i18n_skip", True)
        self.clip_label.setStyleSheet("font-weight: 600; color: #0f172a;")
        self.open_clip_btn = QPushButton("Open 9:16 Clip…")
        self.open_clip_btn.clicked.connect(self._open_local_clip)

        self.preset_combo = QComboBox()
        for label, pid in _PRESET_CHOICES:
            self.preset_combo.addItem(label, pid)
        self.apply_preset_btn = QPushButton("Apply Preset")
        self.apply_preset_btn.clicked.connect(self._apply_selected_preset)
        self.load_default_seq_btn = QPushButton("Load Default Example")
        self.load_default_seq_btn.clicked.connect(self._load_default_sequence)

        self.framing_label = QLabel("Framing")
        self.framing_combo = QComboBox()
        for label, fm in (
            ("Smart tracking", FramingMode.SMART_TRACK),
            ("Center crop", FramingMode.CENTER_CROP),
            ("Court fit (zoomed full court)", FramingMode.COURT_FIT),
            ("Fit with background", FramingMode.FIT_BACKGROUND),
        ):
            self.framing_combo.addItem(label, fm.value)
        fm_idx = self.framing_combo.findData(self.composition_config.framing_mode.value)
        if fm_idx >= 0:
            self.framing_combo.setCurrentIndex(fm_idx)
        self.framing_combo.currentIndexChanged.connect(self._on_framing_changed)

        top_bar.addWidget(self.clip_label, 1)
        top_bar.addWidget(self.open_clip_btn)
        top_bar.addWidget(self.framing_label)
        top_bar.addWidget(self.framing_combo)
        top_bar.addWidget(QLabel("Layout preset"))
        top_bar.addWidget(self.preset_combo)
        top_bar.addWidget(self.apply_preset_btn)
        top_bar.addWidget(self.load_default_seq_btn)
        root.addLayout(top_bar)

        # Row 2: Per-clip switcher bar (visible whenever editing highlight clips!)
        self.clip_selector_bar = QFrame()
        self.clip_selector_bar.setStyleSheet(
            "QFrame { background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 6px; }"
        )
        clip_bar_layout = QHBoxLayout(self.clip_selector_bar)
        clip_bar_layout.setContentsMargins(8, 4, 8, 4)
        clip_bar_layout.setSpacing(6)
        self.clip_bar_title = QLabel("Editing clip:")
        self.clip_bar_title.setStyleSheet("font-weight: 600; color: #1e3a8a; border: none; background: transparent;")
        self.prev_clip_btn = QPushButton("Prev Clip")
        self.prev_clip_btn.clicked.connect(lambda: self._step_clip(-1))
        self.clip_combo = QComboBox()
        self.clip_combo.setProperty("_i18n_skip", True)
        self.clip_combo.currentIndexChanged.connect(self._on_clip_combo_changed)
        self.next_clip_btn = QPushButton("Next Clip")
        self.next_clip_btn.clicked.connect(lambda: self._step_clip(1))
        self.copy_from_prev_btn = QPushButton("Copy Text from Prev Clip")
        self.copy_from_prev_btn.clicked.connect(self._copy_text_from_previous_clip)
        self.copy_style_to_clips_btn = QPushButton("Copy Style to Clips…")
        self.copy_style_to_clips_btn.clicked.connect(self._open_copy_style_to_clips)
        clip_bar_layout.addWidget(self.clip_bar_title)
        clip_bar_layout.addWidget(self.prev_clip_btn)
        clip_bar_layout.addWidget(self.clip_combo, 1)
        clip_bar_layout.addWidget(self.next_clip_btn)
        clip_bar_layout.addWidget(self.copy_from_prev_btn)
        clip_bar_layout.addWidget(self.copy_style_to_clips_btn)
        root.addWidget(self.clip_selector_bar)

        # Main 3-column body
        body = QHBoxLayout()

        # Left column: Simple layer list + actions
        left_col = QVBoxLayout()
        left_col.addWidget(QLabel("Text layers · order, timing & visibility"))

        create_row = QHBoxLayout()
        self.add_text_btn = QPushButton("+ Add Text")
        self.add_text_btn.clicked.connect(self._add_single_text)
        self.create_sequence_btn = QPushButton("Create Sequence…")
        self.create_sequence_btn.clicked.connect(self._open_create_sequence)
        self.select_all_layers_btn = QPushButton("Select All")
        self.select_all_layers_btn.clicked.connect(self._select_all_layers)
        create_row.addWidget(self.add_text_btn)
        create_row.addWidget(self.create_sequence_btn)
        create_row.addWidget(self.select_all_layers_btn)
        left_col.addLayout(create_row)

        self.layer_table = QTableWidget(0, 5)
        self.layer_table.setHorizontalHeaderLabels(["#", "On", "Text", "Start", "End"])
        self.layer_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.layer_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.layer_table.setStyleSheet(
            "QTableWidget::item:selected { background-color: #dbeafe; color: #0f172a; }"
        )
        self.layer_table.verticalHeader().setVisible(False)
        hdr = self.layer_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.layer_table.itemSelectionChanged.connect(self._table_selection_changed)
        self.layer_table.itemChanged.connect(self._table_item_changed)
        self.layer_table.cellDoubleClicked.connect(self._table_double_clicked)
        self._delete_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.layer_table)
        self._delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._delete_shortcut.activated.connect(self._delete_selected)
        left_col.addWidget(self.layer_table, 1)

        layer_btns = QHBoxLayout()
        self.duplicate_btn = QPushButton("Duplicate Row")
        self.duplicate_btn.clicked.connect(self._duplicate_selected)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setProperty("_i18n_skip", True)
        self.delete_btn.clicked.connect(self._delete_selected)
        self.move_up_btn = QPushButton("Up")
        self.move_up_btn.clicked.connect(lambda: self._move_selected(-1))
        self.move_down_btn = QPushButton("Down")
        self.move_down_btn.clicked.connect(lambda: self._move_selected(1))
        for b in (self.duplicate_btn, self.delete_btn, self.move_up_btn, self.move_down_btn):
            layer_btns.addWidget(b)
        left_col.addLayout(layer_btns)

        self.clone_selected_to_clips_btn = QPushButton("Clone Selected Text & Style to Other Clips…")
        self.clone_selected_to_clips_btn.clicked.connect(self._open_copy_style_to_clips)
        left_col.addWidget(self.clone_selected_to_clips_btn)
        body.addLayout(left_col, 3)

        # Center column: Draggable 9:16 video preview + simple scrubber
        center_col = QVBoxLayout()
        self.preview_canvas = InteractiveTextPreviewCanvas(self)
        self.preview_canvas.layer_selected.connect(self._select_layer_by_id)
        self.preview_canvas.layer_moved.connect(self._on_canvas_layer_moved)
        center_col.addWidget(self.preview_canvas, 1)

        play_row = QHBoxLayout()
        self.play_btn = QPushButton("Play")
        self.play_btn.clicked.connect(self._toggle_play)
        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.setRange(0, self._clip_duration_ms)
        self.timeline_slider.setValue(min(1_000, self._clip_duration_ms // 4))
        self.timeline_slider.valueChanged.connect(self._on_slider_changed)
        self.timeline_slider.sliderReleased.connect(self._refresh_real_frame_for_playhead)
        self.clock_label = QLabel(self._format_clock(self.timeline_slider.value()))
        self.clock_label.setProperty("_i18n_skip", True)
        self.safe_area_check = QCheckBox("Safe area")
        self.safe_area_check.setChecked(True)
        self.safe_area_check.toggled.connect(self._refresh_preview)
        play_row.addWidget(self.play_btn)
        play_row.addWidget(self.timeline_slider, 1)
        play_row.addWidget(self.clock_label)
        play_row.addWidget(self.safe_area_check)
        center_col.addLayout(play_row)

        drag_hint = QLabel("Drag text directly on the 9:16 preview to reposition. Snaps to center.")
        drag_hint.setStyleSheet("color: #475569; font-size: 11px;")
        drag_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center_col.addWidget(drag_hint)
        body.addLayout(center_col, 3)

        # Right column: Compact CapCut-inspired inspector inside scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumWidth(400)
        self.inspector_widget = self._build_inspector()
        scroll.setWidget(self.inspector_widget)
        body.addWidget(scroll, 5)
        root.addLayout(body, 1)

        # Progress + status + bottom buttons
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        root.addWidget(self.progress_bar)

        self.status_label = QLabel("Add text or create a sequence, drag on the 9:16 preview, then export or apply.")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #334155;")
        root.addWidget(self.status_label)

        bottom_row = QHBoxLayout()
        self.export_btn = QPushButton("")
        self.export_btn.setProperty("_i18n_skip", True)
        self.export_btn.clicked.connect(self._start_direct_export)
        bottom_row.addWidget(self.export_btn)
        bottom_row.addStretch(1)
        self.apply_btn = QPushButton("Apply Text Overlays")
        self.apply_btn.clicked.connect(self._apply_and_accept)
        self.apply_btn.setVisible(self.allow_apply)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        bottom_row.addWidget(self.apply_btn)
        bottom_row.addWidget(self.close_btn)
        root.addLayout(bottom_row)

        # Media player + smooth animation playback timer
        self.preview_player = QMediaPlayer(self)
        self.preview_audio = QAudioOutput(self)
        self.preview_audio.setVolume(0.0)
        self.video_sink = QVideoSink(self)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._source_frame_decoded)
        self.preview_player.mediaStatusChanged.connect(self._media_status_changed)

        self._play_timer = QTimer(self)
        self._play_timer.setInterval(33)
        self._play_timer.timeout.connect(self._advance_playback)

        self._populate_clip_combo()
        self._load_source_media()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        translate_widget_tree(self)
        self._update_export_button_label()
        self._update_layer_action_buttons()
        self._refresh_preview()

    def _apply_responsive_size(self) -> None:
        target_w, target_h = 1140, 740
        app = QApplication.instance()
        if app is not None:
            screen = app.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                if avail.width() > 300 and avail.height() > 300:
                    target_w = min(target_w, max(900, avail.width() - 48))
                    target_h = min(target_h, max(600, avail.height() - 64))
        self.resize(target_w, target_h)

    # ------------------------------------------------------------------
    # Per-clip switching & copying
    # ------------------------------------------------------------------
    def _active_candidate(self) -> HighlightCandidate | None:
        if self._active_scope == _COMBINED_SCOPE_KEY:
            return None
        for cand in self.candidates:
            if cand.candidate_id == self._active_scope:
                return cand
        return None

    def _scope_source_reference(self) -> str | None:
        return None if self._active_scope == _COMBINED_SCOPE_KEY else self._active_scope

    def _commit_active_scope_layers(self) -> None:
        ref = self._scope_source_reference()
        self._layers = [
            replace(layer, display_order=idx, source_reference=ref)
            for idx, layer in enumerate(self._layers)
        ]
        self._layers_by_scope[self._active_scope] = list(self._layers)

    def _populate_clip_combo(self) -> None:
        self.clip_combo.blockSignals(True)
        self.clip_combo.clear()
        vi = get_language() == "vi"
        total = len(self.candidates)
        if total == 0:
            self.clip_selector_bar.hide()
            self.clip_combo.blockSignals(False)
            return

        self.clip_selector_bar.show()
        selected_idx = 0
        for idx, cand in enumerate(self.candidates):
            dur_s = max(0.1, (cand.end_ms - cand.start_ms) / 1_000.0)
            count = len(self._layers_by_scope.get(cand.candidate_id, ()))
            count_txt = f"{count} chữ" if vi else f"{count} text"
            label = (
                f"Clip {idx + 1}/{total} · {self._format_clock(cand.start_ms)}–{self._format_clock(cand.end_ms)} "
                f"({dur_s:.1f}s) · [{count_txt}]"
            )
            self.clip_combo.addItem(label, cand.candidate_id)
            if cand.candidate_id == self._active_scope:
                selected_idx = idx
        if total > 1:
            comb_dur_s = sum(max(500, c.end_ms - c.start_ms) for c in self.candidates) / 1_000.0
            comb_count = len(self._layers_by_scope.get(_COMBINED_SCOPE_KEY, ()))
            comb_txt = f"{comb_count} chữ" if vi else f"{comb_count} text"
            comb_label = (
                f"Toàn bộ gộp chung ({total} clip · {comb_dur_s:.1f}s) · [{comb_txt}]"
                if vi
                else f"Combined all ({total} clips · {comb_dur_s:.1f}s) · [{comb_txt}]"
            )
            self.clip_combo.addItem(comb_label, _COMBINED_SCOPE_KEY)
            if self._active_scope == _COMBINED_SCOPE_KEY:
                selected_idx = self.clip_combo.count() - 1
        self.clip_combo.setCurrentIndex(selected_idx)
        self.clip_combo.blockSignals(False)
        self._update_clip_nav_buttons()

    def _update_clip_nav_buttons(self) -> None:
        if not self.candidates:
            return
        idx = self.clip_combo.currentIndex()
        self.prev_clip_btn.setEnabled(idx > 0)
        self.next_clip_btn.setEnabled(0 <= idx < self.clip_combo.count() - 1)
        self.copy_from_prev_btn.setEnabled(idx > 0 and self._active_scope != _COMBINED_SCOPE_KEY)
        self.copy_style_to_clips_btn.setEnabled(bool(self._layers))
        if hasattr(self, "clone_selected_to_clips_btn"):
            self.clone_selected_to_clips_btn.setEnabled(bool(self._layers))

    def _update_export_button_label(self) -> None:
        vi = get_language() == "vi"
        cand = self._active_candidate()
        if cand is not None:
            clip_num = next((i + 1 for i, c in enumerate(self.candidates) if c.candidate_id == cand.candidate_id), 1)
            self.export_btn.setText(
                f"Xuất riêng Clip {clip_num}…" if vi else f"Export Clip {clip_num}…"
            )
        else:
            self.export_btn.setText("Xuất video…" if vi else "Export Video…")

    def _on_clip_combo_changed(self, index: int) -> None:
        if index < 0:
            return
        new_scope = str(self.clip_combo.itemData(index))
        if new_scope == self._active_scope:
            return
        self.select_clip_scope(new_scope)

    def _step_clip(self, delta: int) -> None:
        target = self.clip_combo.currentIndex() + delta
        if 0 <= target < self.clip_combo.count():
            self.clip_combo.setCurrentIndex(target)

    def select_clip_scope(self, scope_key: str) -> None:
        """Switch active editing scope to a specific highlight candidate_id or combined view."""
        self._commit_active_scope_layers()
        self._is_playing = False
        self._play_timer.stop()
        self.preview_player.pause()
        self.play_btn.setText(tr("Play"))

        self._active_scope = scope_key
        self._layers = list(self._layers_by_scope.get(scope_key, []))
        self._reindex_layers()
        self._selected_layer_id = self._layers[0].operation_id if self._layers else None
        self._clip_duration_ms = self._compute_clip_duration_ms()

        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setRange(0, self._clip_duration_ms)
        self.timeline_slider.setValue(min(1_000, self._clip_duration_ms // 4))
        self.timeline_slider.blockSignals(False)

        self.clip_label.setText(self._clip_summary_text())
        self._populate_clip_combo()
        self._update_export_button_label()
        self._refresh_real_frame_for_playhead()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _copy_text_from_previous_clip(self) -> None:
        idx = self.clip_combo.currentIndex()
        if idx <= 0 or self._active_scope == _COMBINED_SCOPE_KEY:
            return
        prev_scope = str(self.clip_combo.itemData(idx - 1))
        prev_layers = self._layers_by_scope.get(prev_scope, [])
        if not prev_layers:
            QMessageBox.information(
                self,
                tr("Copy Text from Prev Clip"),
                tr("The previous clip does not have any text layers yet."),
            )
            return
        copied = clone_layers_for_clip(
            prev_layers,
            target_source_reference=self._scope_source_reference(),
            target_duration_ms=self._clip_duration_ms,
        )
        self._layers = copied
        self._commit_active_scope_layers()
        self._selected_layer_id = copied[0].operation_id if copied else None
        self._populate_clip_combo()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()
        self.status_label.setText(tr(f"Copied {len(copied)} text layer(s) from previous clip."))

    def _open_copy_style_to_clips(self) -> None:
        self._commit_active_scope_layers()
        if not self._layers:
            QMessageBox.information(
                self,
                tr("Copy Selected Text & Style to Other Clips"),
                tr("Add at least one text layer on this clip first."),
            )
            return
        vi = get_language() == "vi"
        total = len(self.candidates)
        targets: list[tuple[str, str, int]] = []
        for idx, cand in enumerate(self.candidates):
            if cand.candidate_id == self._active_scope:
                continue
            dur_s = max(0.1, (cand.end_ms - cand.start_ms) / 1_000.0)
            cnt = len(self._layers_by_scope.get(cand.candidate_id, ()))
            cnt_txt = f"{cnt} chữ" if vi else f"{cnt} text"
            label = (
                f"Clip {idx + 1}/{total} · {self._format_clock(cand.start_ms)}–{self._format_clock(cand.end_ms)} "
                f"({dur_s:.1f}s) · [{cnt_txt}]"
            )
            targets.append((cand.candidate_id, label, cnt))
        if not targets:
            QMessageBox.information(
                self,
                tr("Copy Selected Text & Style to Other Clips"),
                tr(
                    "Only 1 clip is currently approved in this editor, so there are no other target clips yet. "
                    "Approve or check more highlights in the main window or Generate Shorts dialog, then reopen this editor."
                ),
            )
            return

        selected_layers = self._selected_layers_for_copy()
        dlg = CopyStyleToClipsDialog(
            self.clip_combo.currentText(),
            targets,
            selected_layer_count=len(selected_layers),
            total_layer_count=len(self._layers),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        updated_count, skipped_empty = self.copy_style_to_clips(
            dlg.selected_scopes(),
            style_only=dlg.style_only(),
            include_position=dlg.include_position(),
            source_layers=selected_layers,
            replace_existing=dlg.replace_existing(),
        )
        if dlg.style_only():
            msg = f"Applied text style to {updated_count} clip(s)."
            if skipped_empty > 0:
                msg += f" ({skipped_empty} empty clip(s) had no text yet — use 'Copy selected text & full config' to populate them.)"
        else:
            msg = f"Copied {len(selected_layers)} text layer(s) & style to {updated_count} clip(s)."
        self.status_label.setText(tr(msg))
        self.status_label.setStyleSheet("color: #166534; font-weight: 500;")

    def _selected_layers_for_copy(self) -> list[TextOverlayOperation]:
        rows = self._selected_rows()
        if rows:
            return [self._layers[r] for r in rows if 0 <= r < len(self._layers)]
        return list(self._layers)

    def copy_style_to_clips(
        self,
        target_scopes: Sequence[str],
        *,
        style_only: bool = True,
        include_position: bool = True,
        source_layers: Sequence[TextOverlayOperation] | None = None,
        replace_existing: bool = True,
    ) -> tuple[int, int]:
        """Copy selected layers + config (or style only) from active clip to target clip scopes.

        Returns ``(updated_clip_count, skipped_empty_clip_count)``.
        """
        self._commit_active_scope_layers()
        chosen_source = list(source_layers) if source_layers is not None else list(self._layers)
        if not chosen_source:
            return 0, 0
        cand_by_id = {c.candidate_id: c for c in self.candidates}
        updated_clips = 0
        skipped_empty = 0
        for scope in target_scopes:
            if scope == self._active_scope:
                continue
            cand = cand_by_id.get(scope)
            target_dur = (
                max(1_000, cand.end_ms - cand.start_ms)
                if cand is not None
                else self._clip_duration_ms
            )
            ref = None if scope == _COMBINED_SCOPE_KEY else scope
            existing = list(self._layers_by_scope.get(scope, ()))
            if style_only:
                if not existing:
                    skipped_empty += 1
                    continue
                self._layers_by_scope[scope] = copy_style_between_layers(
                    chosen_source,
                    existing,
                    include_position=include_position,
                )
            else:
                cloned = clone_layers_for_clip(
                    chosen_source,
                    target_source_reference=ref,
                    target_duration_ms=target_dur,
                )
                if replace_existing or not existing:
                    self._layers_by_scope[scope] = cloned
                else:
                    merged = [*existing, *cloned]
                    self._layers_by_scope[scope] = [
                        replace(layer, display_order=idx, source_reference=ref)
                        for idx, layer in enumerate(merged)
                    ]
            updated_clips += 1
        self._populate_clip_combo()
        return updated_clips, skipped_empty

    # ------------------------------------------------------------------
    # Inspector UI
    # ------------------------------------------------------------------
    def _build_inspector(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(8)

        # 1. Text · Timing
        text_group = QGroupBox("Text · Timing")
        t_form = QFormLayout(text_group)
        self.text_input = QLineEdit()
        self.text_input.setMaxLength(140)
        self.text_input.setPlaceholderText("Enter text overlay…")
        self.text_input.textChanged.connect(self._on_inspector_changed)
        t_form.addRow("Content", self.text_input)

        time_row = QHBoxLayout()
        self.start_sec_spin = QDoubleSpinBox()
        self.start_sec_spin.setRange(0.0, 600.0)
        self.start_sec_spin.setDecimals(2)
        self.start_sec_spin.setSingleStep(0.1)
        self.start_sec_spin.setSuffix(" s")
        self.start_sec_spin.valueChanged.connect(self._on_inspector_changed)
        self.end_sec_spin = QDoubleSpinBox()
        self.end_sec_spin.setRange(0.1, 600.0)
        self.end_sec_spin.setDecimals(2)
        self.end_sec_spin.setSingleStep(0.1)
        self.end_sec_spin.setSuffix(" s")
        self.end_sec_spin.valueChanged.connect(self._on_inspector_changed)
        time_row.addWidget(QLabel("Start"))
        time_row.addWidget(self.start_sec_spin)
        time_row.addWidget(QLabel("End"))
        time_row.addWidget(self.end_sec_spin)
        t_form.addRow("Timing", time_row)
        layout.addWidget(text_group)

        # 2. Style · Effects (CapCut-inspired)
        style_group = QGroupBox("Style · Effects")
        s_form = QFormLayout(style_group)

        font_row = QHBoxLayout()
        self.font_combo = QComboBox()
        for family in DEFAULT_TEXT_FONTS:
            self.font_combo.addItem(family, family)
        self.font_combo.currentIndexChanged.connect(self._on_inspector_changed)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(16, 120)
        self.size_spin.setSuffix(" px")
        self.size_spin.valueChanged.connect(self._on_inspector_changed)
        font_row.addWidget(self.font_combo, 2)
        font_row.addWidget(self.size_spin, 1)
        s_form.addRow("Font & size", font_row)

        bi_row = QHBoxLayout()
        self.bold_check = QCheckBox("Bold")
        self.bold_check.toggled.connect(self._on_inspector_changed)
        self.italic_check = QCheckBox("Italic")
        self.italic_check.toggled.connect(self._on_inspector_changed)
        self.align_combo = QComboBox()
        for label, align in (("Center", TextAlignment.CENTER), ("Left", TextAlignment.LEFT), ("Right", TextAlignment.RIGHT)):
            self.align_combo.addItem(label, align.value)
        self.align_combo.currentIndexChanged.connect(self._on_inspector_changed)
        bi_row.addWidget(self.bold_check)
        bi_row.addWidget(self.italic_check)
        bi_row.addWidget(self.align_combo, 1)
        s_form.addRow("Format", bi_row)

        spacing_row = QHBoxLayout()
        self.letter_spacing_spin = QDoubleSpinBox()
        self.letter_spacing_spin.setRange(-4.0, 24.0)
        self.letter_spacing_spin.setDecimals(1)
        self.letter_spacing_spin.setSingleStep(0.5)
        self.letter_spacing_spin.setSuffix(" px")
        self.letter_spacing_spin.valueChanged.connect(self._on_inspector_changed)
        self.text_opacity_spin = QSpinBox()
        self.text_opacity_spin.setRange(0, 100)
        self.text_opacity_spin.setSuffix(" %")
        self.text_opacity_spin.valueChanged.connect(self._on_inspector_changed)
        spacing_row.addWidget(self.letter_spacing_spin)
        spacing_row.addWidget(QLabel("Opacity"))
        spacing_row.addWidget(self.text_opacity_spin)
        s_form.addRow("Letter spacing", spacing_row)

        color_row = QHBoxLayout()
        self._text_color = "#FFFFFF"
        self.text_color_btn = self._make_color_btn(self._text_color, self._pick_text_color)
        color_row.addWidget(self.text_color_btn)
        self.swatch_buttons: list[QPushButton] = []
        for _name, hex_col in QUICK_COLOR_SWATCHES:
            sw = QPushButton("")
            sw.setFixedSize(22, 22)
            sw.setProperty("_i18n_skip", True)
            sw.setToolTip(hex_col)
            sw.setStyleSheet(f"background-color: {hex_col}; border: 1px solid #64748b; border-radius: 4px;")
            sw.clicked.connect(lambda _c=False, hc=hex_col: self._set_text_color(hc))
            color_row.addWidget(sw)
            self.swatch_buttons.append(sw)
        color_row.addStretch(1)
        s_form.addRow("Text color", color_row)

        stroke_row = QHBoxLayout()
        self._stroke_color = "#0F172A"
        self.stroke_width_spin = QSpinBox()
        self.stroke_width_spin.setRange(0, 12)
        self.stroke_width_spin.setSuffix(" px")
        self.stroke_width_spin.valueChanged.connect(self._on_inspector_changed)
        self.stroke_color_btn = self._make_color_btn(self._stroke_color, self._pick_stroke_color)
        stroke_row.addWidget(self.stroke_width_spin)
        stroke_row.addWidget(self.stroke_color_btn)
        stroke_row.addStretch(1)
        s_form.addRow("Outline / Stroke", stroke_row)

        shadow_row = QHBoxLayout()
        self._shadow_color = "#000000"
        self.shadow_offset_spin = QSpinBox()
        self.shadow_offset_spin.setRange(0, 12)
        self.shadow_offset_spin.setSuffix(" px")
        self.shadow_offset_spin.valueChanged.connect(self._on_inspector_changed)
        self.shadow_color_btn = self._make_color_btn(self._shadow_color, self._pick_shadow_color)
        shadow_row.addWidget(self.shadow_offset_spin)
        shadow_row.addWidget(self.shadow_color_btn)
        shadow_row.addStretch(1)
        s_form.addRow("Shadow", shadow_row)

        bg_row = QHBoxLayout()
        self._box_color = "#0F172A"
        self.box_color_btn = self._make_color_btn(self._box_color, self._pick_box_color)
        self.box_opacity_spin = QSpinBox()
        self.box_opacity_spin.setRange(0, 100)
        self.box_opacity_spin.setSuffix(" %")
        self.box_opacity_spin.valueChanged.connect(self._on_inspector_changed)
        bg_row.addWidget(self.box_color_btn)
        bg_row.addWidget(QLabel("Opacity"))
        bg_row.addWidget(self.box_opacity_spin)
        bg_row.addStretch(1)
        s_form.addRow("Background", bg_row)
        layout.addWidget(style_group)

        # 3. Position · Animation
        anim_group = QGroupBox("Position · Animation")
        a_form = QFormLayout(anim_group)

        pos_row = QHBoxLayout()
        self.pos_x_spin = QDoubleSpinBox()
        self.pos_x_spin.setRange(0.0, 100.0)
        self.pos_x_spin.setDecimals(1)
        self.pos_x_spin.setSuffix(" %")
        self.pos_x_spin.valueChanged.connect(self._on_inspector_changed)
        self.pos_y_spin = QDoubleSpinBox()
        self.pos_y_spin.setRange(0.0, 100.0)
        self.pos_y_spin.setDecimals(1)
        self.pos_y_spin.setSuffix(" %")
        self.pos_y_spin.valueChanged.connect(self._on_inspector_changed)
        self.center_h_btn = QPushButton("Center X")
        self.center_h_btn.clicked.connect(self._center_selected_horizontally)
        pos_row.addWidget(QLabel("X"))
        pos_row.addWidget(self.pos_x_spin)
        pos_row.addWidget(QLabel("Y"))
        pos_row.addWidget(self.pos_y_spin)
        pos_row.addWidget(self.center_h_btn)
        a_form.addRow("Position", pos_row)

        enter_row = QHBoxLayout()
        self.enter_anim_combo = QComboBox()
        for label, anim in _ANIMATION_CHOICES:
            self.enter_anim_combo.addItem(label, anim.value)
        self.enter_anim_combo.currentIndexChanged.connect(self._on_inspector_changed)
        self.enter_dur_spin = QSpinBox()
        self.enter_dur_spin.setRange(0, 2_000)
        self.enter_dur_spin.setSingleStep(50)
        self.enter_dur_spin.setSuffix(" ms")
        self.enter_dur_spin.valueChanged.connect(self._on_inspector_changed)
        enter_row.addWidget(self.enter_anim_combo, 1)
        enter_row.addWidget(self.enter_dur_spin)
        a_form.addRow("Entrance", enter_row)

        exit_row = QHBoxLayout()
        self.exit_anim_combo = QComboBox()
        for label, anim in _ANIMATION_CHOICES:
            self.exit_anim_combo.addItem(label, anim.value)
        self.exit_anim_combo.currentIndexChanged.connect(self._on_inspector_changed)
        self.exit_dur_spin = QSpinBox()
        self.exit_dur_spin.setRange(0, 2_000)
        self.exit_dur_spin.setSingleStep(50)
        self.exit_dur_spin.setSuffix(" ms")
        self.exit_dur_spin.valueChanged.connect(self._on_inspector_changed)
        exit_row.addWidget(self.exit_anim_combo, 1)
        exit_row.addWidget(self.exit_dur_spin)
        a_form.addRow("Exit", exit_row)
        layout.addWidget(anim_group)
        layout.addStretch(1)
        return panel

    @staticmethod
    def _make_color_btn(hex_color: str, handler) -> QPushButton:
        btn = QPushButton(hex_color)
        btn.setProperty("_i18n_skip", True)
        btn.setMinimumWidth(84)
        btn.clicked.connect(handler)
        TextOverlayEditorDialog._style_color_btn(btn, hex_color)
        return btn

    @staticmethod
    def _style_color_btn(btn: QPushButton, hex_color: str) -> None:
        col = QColor(hex_color)
        luma = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
        fg = "#0f172a" if luma > 145 else "#ffffff"
        btn.setText(hex_color.upper())
        btn.setStyleSheet(
            f"background-color: {hex_color}; color: {fg}; border: 1px solid #64748b; "
            "border-radius: 4px; padding: 3px 8px; font-weight: 600;"
        )

    # ------------------------------------------------------------------
    # Clip loading & Real Video Frame Extraction
    # ------------------------------------------------------------------
    def _compute_clip_duration_ms(self) -> int:
        cand = self._active_candidate()
        if cand is not None:
            return max(1_000, cand.end_ms - cand.start_ms)
        if self.candidates:
            return max(1_000, sum(max(500, c.end_ms - c.start_ms) for c in self.candidates))
        if self.source is not None and self.source.metadata is not None:
            return max(1_000, self.source.metadata.duration_ms)
        return 10_000

    def _source_timestamp_for_playhead(self, playhead_ms: int) -> int:
        cand = self._active_candidate()
        if cand is not None:
            return min(cand.end_ms, cand.start_ms + max(0, playhead_ms))
        if self.candidates:
            acc = 0
            for item in self.candidates:
                dur = max(500, item.end_ms - item.start_ms)
                if playhead_ms <= acc + dur:
                    return item.start_ms + max(0, playhead_ms - acc)
                acc += dur
            return self.candidates[-1].end_ms
        return max(0, playhead_ms)

    def _clip_summary_text(self) -> str:
        if self.source is None:
            return tr("No clip loaded · Click 'Open 9:16 Clip…' to choose a video")
        meta = self.source.metadata
        dims = f"{meta.width}×{meta.height}" if meta else ""
        dur = self._format_clock(self._clip_duration_ms)
        prefix = "Video" if get_language() == "vi" else "Clip"
        return f"{prefix}: {self.source.display_name} ({dims} · {dur})"

    def _load_source_media(self) -> None:
        self._clip_duration_ms = self._compute_clip_duration_ms()
        self.timeline_slider.setRange(0, self._clip_duration_ms)
        self.clip_label.setText(self._clip_summary_text())
        self._seed_fallback_frame()
        self._refresh_real_frame_for_playhead()
        if self.source is not None and self.source.local_path and Path(self.source.local_path).is_file():
            self.preview_player.setSource(QUrl.fromLocalFile(str(Path(self.source.local_path).resolve())))
        else:
            self.preview_player.setSource(QUrl())

    def _refresh_real_frame_for_playhead(self) -> None:
        if self.source is None or not self.source.local_path:
            return
        video_path = Path(self.source.local_path)
        if not video_path.is_file():
            return
        src_ms = self._source_timestamp_for_playhead(self.timeline_slider.value())
        frame = extract_video_frame_qimage(video_path, src_ms)
        if not frame.isNull():
            self._raw_source_frame = frame
            self._refresh_preview()

    def _open_local_clip(self) -> None:
        start_dir = ""
        if self.project_repository is not None:
            exports = self.project_repository.project.location / "exports"
            start_dir = str(exports if exports.is_dir() else self.project_repository.project.location)
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Open Existing 9:16 Video Clip"),
            start_dir,
            "Video files (*.mp4 *.mov *.mkv *.webm);;All files (*.*)",
        )
        if not chosen:
            return
        self.open_clip_path(Path(chosen))

    def open_clip_path(self, clip_path: Path) -> None:
        """Load an existing local video clip directly into the 9:16 editor."""
        resolved = clip_path.expanduser().resolve()
        try:
            meta = MediaProbe().inspect(resolved)
        except SportsShortsError as exc:
            QMessageBox.warning(self, tr("Could not open video clip"), tr(str(exc)))
            return
        self._commit_active_scope_layers()
        self.source = MediaSource(
            source_id=f"clip_{uuid.uuid4().hex[:10]}",
            source_type=SourceType.LOCAL_FILE,
            display_name=resolved.name,
            local_path=str(resolved),
            source_uri=None,
            authorization_status=AuthorizationStatus.NOT_REQUIRED,
            import_status=ImportStatus.IMPORTED,
            created_at="",
            metadata=meta,
        )
        self.candidates = []
        self._active_scope = _COMBINED_SCOPE_KEY
        self._layers = list(self._layers_by_scope.get(_COMBINED_SCOPE_KEY, []))
        self._reindex_layers()
        self._selected_layer_id = self._layers[0].operation_id if self._layers else None
        self._populate_clip_combo()
        self._update_export_button_label()
        self._load_source_media()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()
        self.status_label.setText(
            tr(f"Loaded clip '{resolved.name}' ({meta.width}×{meta.height}, {self._format_clock(meta.duration_ms)}).")
        )

    def _seed_fallback_frame(self) -> None:
        if self.source and self.source.metadata:
            w, h = self.source.metadata.width, self.source.metadata.height
        else:
            w, h = 540, 960
        if w > 960 or h > 960:
            scale = 960 / max(w, h)
            w = max(2, int(round(w * scale)))
            h = max(2, int(round(h * scale)))
        img = QImage(w, h, QImage.Format.Format_RGB32)
        img.fill(QColor("#1e293b"))
        p = QPainter(img)
        p.setPen(QPen(QColor("#334155"), 2))
        p.drawRect(int(w * 0.08), int(h * 0.35), int(w * 0.84), int(h * 0.45))
        p.setPen(QColor("#94a3b8"))
        label = self.source.display_name if self.source else "9:16 Sports Short Preview"
        p.drawText(QRect(0, int(h * 0.48), w, 60), Qt.AlignmentFlag.AlignCenter, label)
        p.end()
        self._raw_source_frame = img

    def _media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self._is_playing:
            self.preview_player.setPosition(self._source_timestamp_for_playhead(self.timeline_slider.value()))
            self.preview_player.play()

    def _source_frame_decoded(self, frame: QVideoFrame) -> None:
        image = frame.toImage()
        if not image.isNull():
            if image.width() > 960 or image.height() > 960:
                image = image.scaled(960, 960, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            self._raw_source_frame = image
            if not self._is_playing:
                self.preview_player.pause()
            self._refresh_preview()

    def _compose_base_frame(self) -> tuple[QImage, int, int]:
        src_img = self._raw_source_frame
        src_w = max(2, src_img.width())
        src_h = max(2, src_img.height())
        if src_h > src_w:
            out_w = 540
            out_h = max(2, int(round(out_w * src_h / src_w)))
            out_h += out_h % 2
            scaled = src_img.scaled(out_w, out_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            return scaled, out_w, out_h

        out_w, out_h = output_dimensions(src_w, src_h, self.composition_config.aspect_ratio, output_width=540)
        if self.composition_config.framing_mode is FramingMode.COURT_FIT:
            canvas = QImage(out_w, out_h, QImage.Format.Format_RGB32)
            canvas.fill(QColor("#0f172a"))
            cbox = court_fit_crop_box(src_w, src_h)
            court_img = src_img.copy(QRect(cbox.x, cbox.y, cbox.width, cbox.height))
            fitted = court_img.scaled(out_w, out_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p = QPainter(canvas)
            p.drawImage((out_w - fitted.width()) // 2, (out_h - fitted.height()) // 2, fitted)
            p.end()
            return canvas, out_w, out_h
        if self.composition_config.framing_mode is FramingMode.FIT_BACKGROUND:
            canvas = QImage(out_w, out_h, QImage.Format.Format_RGB32)
            canvas.fill(QColor("#0f172a"))
            fitted = src_img.scaled(out_w, out_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p = QPainter(canvas)
            p.drawImage((out_w - fitted.width()) // 2, (out_h - fitted.height()) // 2, fitted)
            p.end()
            return canvas, out_w, out_h

        box = crop_box(src_w, src_h, out_w, out_h, 0.5, 0.5, self.composition_config.protected_region)
        cropped = src_img.copy(QRect(box.x, box.y, box.width, box.height)).scaled(
            out_w,
            out_h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        return cropped, out_w, out_h

    def _on_framing_changed(self, *_args) -> None:
        raw = self.framing_combo.currentData()
        if not raw:
            return
        mode = FramingMode(str(raw))
        if mode is FramingMode.SMART_TRACK:
            active_sport = self.candidates[0].sport if self.candidates else None
            policy = policy_for(active_sport) if active_sport is not None else None
            if policy is not None and policy.shuttle_tracking:
                self.composition_config = replace(
                    self.composition_config,
                    framing_mode=mode,
                    low_confidence_fallback=FallbackBehavior.CENTER_CROP,
                    sport_policy=active_sport,
                    max_movement_per_second=policy.max_movement_per_second,
                    look_ahead_ms=policy.look_ahead_ms,
                    confidence_threshold=policy.confidence_threshold,
                    deadzone=policy.deadzone,
                    tracking_sample_rate_hz=policy.sample_rate_hz,
                )
            else:
                self.composition_config = replace(
                    self.composition_config,
                    framing_mode=mode,
                    low_confidence_fallback=FallbackBehavior.CENTER_CROP,
                )
        else:
            self.composition_config = replace(self.composition_config, framing_mode=mode)
        self._refresh_preview()

    # ------------------------------------------------------------------
    # Layer CRUD, Sequence & Presets
    # ------------------------------------------------------------------
    def _reindex_layers(self) -> None:
        ref = self._scope_source_reference()
        self._layers = [
            replace(layer, display_order=idx, source_reference=ref)
            for idx, layer in enumerate(self._layers)
        ]

    def _selected_index(self) -> int | None:
        if not self._selected_layer_id:
            return None
        for idx, layer in enumerate(self._layers):
            if layer.operation_id == self._selected_layer_id:
                return idx
        return None

    def _add_single_text(self) -> None:
        preset_id = str(self.preset_combo.currentData())
        now_ms = self.timeline_slider.value()
        # Start slightly before playhead so entrance fade/slide is immediately visible at full opacity
        start_ms = min(max(0, now_ms - 350), max(0, self._clip_duration_ms - 500))
        end_ms = min(self._clip_duration_ms, start_ms + 3_000)
        offset_y = min(0.80, 0.14 + (len(self._layers) % 6) * 0.065)
        layer = create_single_text_layer(
            text=f"TEXT {len(self._layers) + 1}",
            start_ms=start_ms,
            end_ms=end_ms,
            clip_duration_ms=self._clip_duration_ms,
            preset_id=preset_id,
            anchor_x=0.50,
            anchor_y=round(offset_y, 4),
            display_order=len(self._layers),
        )
        self._layers.append(replace(layer, source_reference=self._scope_source_reference()))
        self._commit_active_scope_layers()
        self._selected_layer_id = layer.operation_id
        self._populate_clip_combo()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _open_create_sequence(self) -> None:
        dlg = CreateTextSequenceDialog(
            self._clip_duration_ms,
            default_preset_id=str(self.preset_combo.currentData()),
            has_existing_layers=bool(self._layers),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        hook_id = dlg.hook_template_id()
        if hook_id != "classic":
            raw_lines = dlg.lines()
            headline = raw_lines[0] if raw_lines else "INCREDIBLE RALLY 🔥"
            subtitle = raw_lines[1] if len(raw_lines) >= 2 else ""
            tournament = raw_lines[2] if len(raw_lines) >= 3 else ""
            self.create_viral_hook(
                hook_id,
                headline=headline,
                subtitle=subtitle,
                tournament=tournament,
                preset_id=dlg.preset_id(),
                start_ms=dlg.start_ms(),
                hold_duration_ms=dlg.hold_duration_ms(),
                replace_existing=dlg.replace_existing(),
            )
            return
        self.create_sequence(
            dlg.lines(),
            preset_id=dlg.preset_id(),
            start_ms=dlg.start_ms(),
            stagger_ms=dlg.stagger_ms(),
            hold_duration_ms=dlg.hold_duration_ms(),
            stacked_overlap=dlg.stacked_overlap(),
            replace_existing=dlg.replace_existing(),
        )

    def create_viral_hook(
        self,
        hook_style_id: str,
        *,
        headline: str,
        subtitle: str = "",
        tournament: str = "",
        preset_id: str = "sports_broadcast",
        start_ms: int = 100,
        hold_duration_ms: int = 2_600,
        replace_existing: bool = True,
    ) -> list[TextOverlayOperation]:
        base_order = 0 if replace_existing else len(self._layers)
        ref = self._scope_source_reference()
        created = [
            replace(op, source_reference=ref)
            for op in build_viral_hook_overlays(
                hook_style_id,
                headline=headline,
                subtitle=subtitle,
                tournament=tournament,
                clip_duration_ms=self._clip_duration_ms,
                preset_id=preset_id,
                start_ms=start_ms,
                hold_duration_ms=hold_duration_ms,
                base_display_order=base_order,
            )
        ]
        if replace_existing:
            self._layers = created
        else:
            self._layers.extend(created)
        self._commit_active_scope_layers()
        if created:
            self._selected_layer_id = created[0].operation_id
            preview_t = min(max(0, self._clip_duration_ms - 350), created[0].timeline_start_ms + 400)
            self.timeline_slider.setValue(preview_t)
        self._populate_clip_combo()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()
        return created

    def _load_default_sequence(self) -> None:
        self.create_sequence(
            DEFAULT_SEQUENCE_LINES,
            preset_id=str(self.preset_combo.currentData()),
            start_ms=200,
            stagger_ms=350,
            hold_duration_ms=min(4_500, self._clip_duration_ms),
            stacked_overlap=True,
            replace_existing=True,
        )

    def create_sequence(
        self,
        lines: Sequence[str],
        *,
        preset_id: str = "sports_broadcast",
        start_ms: int = 200,
        stagger_ms: int = 350,
        hold_duration_ms: int = 4_500,
        stacked_overlap: bool = True,
        replace_existing: bool = True,
        bottom_series_tag: bool = True,
    ) -> list[TextOverlayOperation]:
        base_order = 0 if replace_existing else len(self._layers)
        ref = self._scope_source_reference()
        created = [
            replace(op, source_reference=ref)
            for op in build_text_sequence(
                lines,
                clip_duration_ms=self._clip_duration_ms,
                preset_id=preset_id,
                start_ms=start_ms,
                stagger_ms=stagger_ms,
                hold_duration_ms=hold_duration_ms,
                stacked_overlap=stacked_overlap,
                base_display_order=base_order,
                bottom_series_tag=bottom_series_tag,
            )
        ]
        if replace_existing:
            self._layers = created
        else:
            self._layers.extend(created)
        self._commit_active_scope_layers()
        if created:
            self._selected_layer_id = created[0].operation_id
            last = created[-1]
            mid_last = (last.timeline_start_ms + last.timeline_end_ms) // 2
            preview_t = min(max(0, self._clip_duration_ms - 350), max(last.timeline_start_ms, mid_last))
            self.timeline_slider.setValue(preview_t)
        self._populate_clip_combo()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()
        return created

    def _selected_rows(self) -> list[int]:
        sel_model = self.layer_table.selectionModel()
        rows: list[int] = []
        if sel_model is not None:
            rows = sorted({idx.row() for idx in sel_model.selectedRows() if 0 <= idx.row() < len(self._layers)})
        if not rows:
            idx = self._selected_index()
            if idx is not None:
                rows = [idx]
        return rows

    def _select_all_layers(self) -> None:
        if not self._layers:
            return
        self.layer_table.selectAll()
        if self._selected_layer_id is None:
            self._selected_layer_id = self._layers[0].operation_id
        self._update_layer_action_buttons()
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _duplicate_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        insert_at = rows[-1] + 1
        new_ids: list[str] = []
        for offset, r in enumerate(rows):
            src = self._layers[r]
            dup = replace(
                src,
                operation_id=new_text_layer_id(),
                anchor_y=round(min(0.92, (src.anchor_y or 0.16) + 0.055), 4),
                free_position=True,
                source_reference=self._scope_source_reference(),
            )
            self._layers.insert(insert_at + offset, dup)
            new_ids.append(dup.operation_id)
        self._commit_active_scope_layers()
        self._selected_layer_id = new_ids[0]
        self._populate_clip_combo()
        self._refresh_layer_table(selected_ids=set(new_ids))
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _delete_selected(self) -> None:
        rows = self._selected_rows()
        if not rows:
            return
        first_removed = rows[0]
        for r in reversed(rows):
            if 0 <= r < len(self._layers):
                self._layers.pop(r)
        self._commit_active_scope_layers()
        if self._layers:
            self._selected_layer_id = self._layers[min(first_removed, len(self._layers) - 1)].operation_id
        else:
            self._selected_layer_id = None
        self._populate_clip_combo()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _move_selected(self, offset: int) -> None:
        idx = self._selected_index()
        if idx is None:
            return
        target = idx + offset
        if not (0 <= target < len(self._layers)):
            return
        self._layers[idx], self._layers[target] = self._layers[target], self._layers[idx]
        self._commit_active_scope_layers()
        self._refresh_layer_table()
        self._refresh_preview()

    def _apply_selected_preset(self) -> None:
        preset_id = str(self.preset_combo.currentData())
        if not self._layers:
            self._load_default_sequence()
            return
        self._layers = apply_preset_to_layers(self._layers, preset_id)
        self._commit_active_scope_layers()
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()
        preset_name = TEXT_LAYOUT_PRESETS[preset_id].name
        self.status_label.setText(tr(f"Applied '{preset_name}' layout preset. Every text layer stays editable."))

    # ------------------------------------------------------------------
    # Table <-> Inspector <-> Canvas synchronization
    # ------------------------------------------------------------------
    def _update_layer_action_buttons(self) -> None:
        rows = self._selected_rows()
        count = len(rows)
        has_sel = count > 0
        self.select_all_layers_btn.setEnabled(bool(self._layers))
        self.duplicate_btn.setEnabled(has_sel)
        self.delete_btn.setEnabled(has_sel)
        vi = get_language() == "vi"
        base_del = "Xóa" if vi else "Delete"
        self.delete_btn.setText(f"{base_del} ({count})" if count > 1 else base_del)
        self.move_up_btn.setEnabled(count == 1 and rows[0] > 0)
        self.move_down_btn.setEnabled(count == 1 and rows[0] < len(self._layers) - 1)
        self.clone_selected_to_clips_btn.setEnabled(bool(self._layers))
        self._update_clip_nav_buttons()

    def _refresh_layer_table(self, selected_ids: set[str] | None = None) -> None:
        self.layer_table.blockSignals(True)
        self.layer_table.setRowCount(0)
        target_ids = selected_ids if selected_ids is not None else (
            {self._selected_layer_id} if self._selected_layer_id else set()
        )
        selected_rows: list[int] = []
        primary_row = -1
        for idx, layer in enumerate(self._layers):
            self.layer_table.insertRow(idx)
            order_item = QTableWidgetItem(str(idx + 1))
            order_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            order_item.setData(Qt.ItemDataRole.UserRole, layer.operation_id)

            check_item = QTableWidgetItem()
            check_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable
            )
            check_item.setCheckState(Qt.CheckState.Checked if layer.enabled else Qt.CheckState.Unchecked)
            check_item.setData(Qt.ItemDataRole.UserRole, layer.operation_id)

            text_item = QTableWidgetItem(layer.text)
            text_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            start_item = QTableWidgetItem(self._format_clock(layer.timeline_start_ms))
            start_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            end_item = QTableWidgetItem(self._format_clock(layer.timeline_end_ms))
            end_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            self.layer_table.setItem(idx, 0, order_item)
            self.layer_table.setItem(idx, 1, check_item)
            self.layer_table.setItem(idx, 2, text_item)
            self.layer_table.setItem(idx, 3, start_item)
            self.layer_table.setItem(idx, 4, end_item)
            if layer.operation_id in target_ids:
                selected_rows.append(idx)
            if layer.operation_id == self._selected_layer_id:
                primary_row = idx

        sel_model = self.layer_table.selectionModel()
        if selected_rows and sel_model is not None:
            if primary_row < 0:
                primary_row = selected_rows[0]
            self.layer_table.setCurrentCell(primary_row, 2, QItemSelectionModel.SelectionFlag.NoUpdate)
            for row in selected_rows:
                idx_left = self.layer_table.model().index(row, 0)
                sel_model.select(
                    idx_left,
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                )
        self.layer_table.blockSignals(False)
        self._update_layer_action_buttons()

    def _table_selection_changed(self) -> None:
        sel_model = self.layer_table.selectionModel()
        rows = sorted(
            {idx.row() for idx in sel_model.selectedRows() if 0 <= idx.row() < len(self._layers)}
        ) if sel_model is not None else []
        cur = self.layer_table.currentRow()
        if rows:
            active_row = cur if cur in rows else rows[0]
            self._selected_layer_id = self._layers[active_row].operation_id
        else:
            self._selected_layer_id = None
        self._update_layer_action_buttons()
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _table_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 1:
            return
        op_id = item.data(Qt.ItemDataRole.UserRole)
        enabled = item.checkState() == Qt.CheckState.Checked
        for idx, layer in enumerate(self._layers):
            if layer.operation_id == op_id:
                self._layers[idx] = replace(layer, enabled=enabled)
                break
        self._commit_active_scope_layers()
        self._refresh_preview()

    def _table_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._layers):
            layer = self._layers[row]
            mid_ms = (layer.timeline_start_ms + layer.timeline_end_ms) // 2
            self.timeline_slider.setValue(min(self._clip_duration_ms, mid_ms))
            self._refresh_real_frame_for_playhead()

    def _select_layer_by_id(self, op_id: str) -> None:
        self._selected_layer_id = op_id
        self._refresh_layer_table()
        self._sync_inspector_from_selected()
        self._refresh_preview()

    def _sync_inspector_from_selected(self) -> None:
        idx = self._selected_index()
        has_sel = idx is not None
        self.inspector_widget.setEnabled(has_sel)
        if idx is None:
            return
        layer = self._layers[idx]
        self._loading_inspector = True
        try:
            self.text_input.setText(layer.text)
            max_s = max(1.0, self._clip_duration_ms / 1_000.0)
            self.start_sec_spin.setRange(0.0, max(0.0, max_s - 0.1))
            self.end_sec_spin.setRange(0.1, max(0.2, max_s))
            self.start_sec_spin.setValue(layer.timeline_start_ms / 1_000.0)
            self.end_sec_spin.setValue(layer.timeline_end_ms / 1_000.0)

            f_idx = self.font_combo.findData(layer.font_family)
            if f_idx < 0:
                self.font_combo.addItem(layer.font_family, layer.font_family)
                f_idx = self.font_combo.count() - 1
            self.font_combo.setCurrentIndex(f_idx)
            self.size_spin.setValue(layer.font_size)
            self.bold_check.setChecked(layer.bold)
            self.italic_check.setChecked(layer.italic)
            a_idx = self.align_combo.findData(layer.alignment.value)
            if a_idx >= 0:
                self.align_combo.setCurrentIndex(a_idx)
            self.letter_spacing_spin.setValue(layer.letter_spacing)
            self.text_opacity_spin.setValue(round(layer.text_opacity * 100))

            self._text_color = layer.text_color
            self._style_color_btn(self.text_color_btn, self._text_color)
            self._stroke_color = layer.stroke_color
            self.stroke_width_spin.setValue(layer.stroke_width)
            self._style_color_btn(self.stroke_color_btn, self._stroke_color)
            self._shadow_color = layer.shadow_color
            self.shadow_offset_spin.setValue(layer.shadow_offset)
            self._style_color_btn(self.shadow_color_btn, self._shadow_color)
            self._box_color = layer.box_color
            self._style_color_btn(self.box_color_btn, self._box_color)
            self.box_opacity_spin.setValue(round(layer.box_opacity * 100))

            self.pos_x_spin.setValue(round((layer.anchor_x if layer.anchor_x is not None else 0.5) * 100.0, 1))
            self.pos_y_spin.setValue(round((layer.anchor_y if layer.anchor_y is not None else 0.16) * 100.0, 1))

            enter_ui = _normalize_anim_for_ui(layer.animation)
            exit_ui = _normalize_anim_for_ui(layer.exit_animation if layer.exit_animation is not None else layer.animation)
            e_idx = self.enter_anim_combo.findData(enter_ui.value)
            if e_idx >= 0:
                self.enter_anim_combo.setCurrentIndex(e_idx)
            x_idx = self.exit_anim_combo.findData(exit_ui.value)
            if x_idx >= 0:
                self.exit_anim_combo.setCurrentIndex(x_idx)
            self.enter_dur_spin.setValue(layer.enter_duration_ms)
            self.exit_dur_spin.setValue(layer.exit_duration_ms)
        finally:
            self._loading_inspector = False

    def _on_inspector_changed(self, *_args) -> None:
        if self._loading_inspector:
            return
        idx = self._selected_index()
        if idx is None:
            return
        layer = self._layers[idx]
        text = self.text_input.text().strip() or layer.text
        start_ms = max(0, round(self.start_sec_spin.value() * 1_000))
        end_ms = max(start_ms + 100, round(self.end_sec_spin.value() * 1_000))
        end_ms = min(end_ms, max(start_ms + 100, self._clip_duration_ms))

        try:
            updated = replace(
                layer,
                text=text[:140],
                timeline_start_ms=start_ms,
                timeline_end_ms=end_ms,
                font_family=str(self.font_combo.currentData()),
                font_size=self.size_spin.value(),
                bold=self.bold_check.isChecked(),
                italic=self.italic_check.isChecked(),
                alignment=TextAlignment(str(self.align_combo.currentData())),
                letter_spacing=round(self.letter_spacing_spin.value(), 2),
                text_opacity=round(self.text_opacity_spin.value() / 100.0, 3),
                text_color=self._text_color,
                stroke_width=self.stroke_width_spin.value(),
                stroke_color=self._stroke_color,
                shadow_offset=self.shadow_offset_spin.value(),
                shadow_color=self._shadow_color,
                box_color=self._box_color,
                box_opacity=round(self.box_opacity_spin.value() / 100.0, 3),
                anchor_x=round(self.pos_x_spin.value() / 100.0, 4),
                anchor_y=round(self.pos_y_spin.value() / 100.0, 4),
                animation=TextAnimation(str(self.enter_anim_combo.currentData())),
                exit_animation=TextAnimation(str(self.exit_anim_combo.currentData())),
                enter_duration_ms=self.enter_dur_spin.value(),
                exit_duration_ms=self.exit_dur_spin.value(),
                free_position=True,
                verified_by_user=True,
                source_reference=self._scope_source_reference(),
            )
        except ValueError:
            return

        self._layers[idx] = updated
        self._commit_active_scope_layers()
        self.layer_table.blockSignals(True)
        if self.layer_table.item(idx, 2) is not None:
            self.layer_table.item(idx, 2).setText(updated.text)
        if self.layer_table.item(idx, 3) is not None:
            self.layer_table.item(idx, 3).setText(self._format_clock(updated.timeline_start_ms))
        if self.layer_table.item(idx, 4) is not None:
            self.layer_table.item(idx, 4).setText(self._format_clock(updated.timeline_end_ms))
        self.layer_table.blockSignals(False)
        self._refresh_preview()

    def _on_canvas_layer_moved(self, op_id: str, anchor_x: float, anchor_y: float) -> None:
        for idx, layer in enumerate(self._layers):
            if layer.operation_id == op_id:
                self._layers[idx] = replace(layer, anchor_x=anchor_x, anchor_y=anchor_y, free_position=True)
                self._commit_active_scope_layers()
                if op_id == self._selected_layer_id:
                    self._loading_inspector = True
                    self.pos_x_spin.setValue(round(anchor_x * 100.0, 1))
                    self.pos_y_spin.setValue(round(anchor_y * 100.0, 1))
                    self._loading_inspector = False
                break
        self._refresh_preview()

    def _center_selected_horizontally(self) -> None:
        self.pos_x_spin.setValue(50.0)

    def _set_text_color(self, hex_color: str) -> None:
        self._text_color = hex_color.upper()
        self._style_color_btn(self.text_color_btn, self._text_color)
        self._on_inspector_changed()

    def _pick_text_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._text_color), self, tr("Choose Text Color"))
        if chosen.isValid():
            self._set_text_color(chosen.name().upper())

    def _pick_stroke_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._stroke_color), self, tr("Choose Outline Color"))
        if chosen.isValid():
            self._stroke_color = chosen.name().upper()
            self._style_color_btn(self.stroke_color_btn, self._stroke_color)
            self._on_inspector_changed()

    def _pick_shadow_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._shadow_color), self, tr("Choose Shadow Color"))
        if chosen.isValid():
            self._shadow_color = chosen.name().upper()
            self._style_color_btn(self.shadow_color_btn, self._shadow_color)
            self._on_inspector_changed()

    def _pick_box_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._box_color), self, tr("Choose Background Color"))
        if chosen.isValid():
            self._box_color = chosen.name().upper()
            self._style_color_btn(self.box_color_btn, self._box_color)
            self._on_inspector_changed()

    # ------------------------------------------------------------------
    # Playback & Live Preview rendering
    # ------------------------------------------------------------------
    def _toggle_play(self) -> None:
        self._is_playing = not self._is_playing
        self.play_btn.setText(tr("Pause") if self._is_playing else tr("Play"))
        if self._is_playing:
            if self.timeline_slider.value() >= self._clip_duration_ms - 50:
                self.timeline_slider.setValue(0)
            self._play_timer.start()
            if self.preview_player.mediaStatus() in {
                QMediaPlayer.MediaStatus.LoadedMedia,
                QMediaPlayer.MediaStatus.BufferedMedia,
                QMediaPlayer.MediaStatus.BufferingMedia,
            }:
                self.preview_player.setPosition(self._source_timestamp_for_playhead(self.timeline_slider.value()))
                self.preview_player.play()
        else:
            self._play_timer.stop()
            self.preview_player.pause()

    def _advance_playback(self) -> None:
        next_ms = self.timeline_slider.value() + 33
        if next_ms >= self._clip_duration_ms:
            self.timeline_slider.setValue(self._clip_duration_ms)
            self._is_playing = False
            self._play_timer.stop()
            self.preview_player.pause()
            self.play_btn.setText(tr("Play"))
            return
        self.timeline_slider.setValue(next_ms)

    def _on_slider_changed(self, value: int) -> None:
        self.clock_label.setText(self._format_clock(value))
        self._refresh_preview()

    def build_edit_plan(self) -> EditPlan:
        """Return full EditPlan combining all non-text operations + all per-clip & global text layers."""
        self._commit_active_scope_layers()
        all_text_ops: list[TextOverlayOperation] = []
        seen_ids: set[str] = set()
        # Preserve deterministic ordering: combined/global layers first, then per-clip in candidate order
        ordered_scopes = [_COMBINED_SCOPE_KEY, *[c.candidate_id for c in self.candidates]]
        for extra_scope in self._layers_by_scope:
            if extra_scope not in ordered_scopes:
                ordered_scopes.append(extra_scope)
        for scope in ordered_scopes:
            for layer in self._layers_by_scope.get(scope, ()):
                if layer.operation_id in seen_ids:
                    layer = replace(layer, operation_id=new_text_layer_id())
                seen_ids.add(layer.operation_id)
                all_text_ops.append(layer)
        return EditPlan(
            operations=tuple([*self._non_text_ops, *all_text_ops]),
            zoom_preset=self.initial_plan.zoom_preset,
            slowmo_preset=self.initial_plan.slowmo_preset,
        )

    def _active_scope_edit_plan(self) -> EditPlan:
        """Return an EditPlan scoped specifically to the currently selected clip (or combined view)."""
        self._commit_active_scope_layers()
        if self._active_scope == _COMBINED_SCOPE_KEY:
            return self.build_edit_plan()
        # Include global layers + this clip's layers (planner will filter cleanly via source_reference too)
        global_layers = list(self._layers_by_scope.get(_COMBINED_SCOPE_KEY, ()))
        scoped_ops: list[EditOperation] = [*self._non_text_ops, *global_layers, *self._layers]
        return EditPlan(
            operations=tuple(scoped_ops),
            zoom_preset=self.initial_plan.zoom_preset,
            slowmo_preset=self.initial_plan.slowmo_preset,
        )

    def _preview_segments(self) -> tuple[ClipSegment, ...]:
        cand = self._active_candidate()
        if cand is not None:
            return (ClipSegment(cand.source_id, cand.start_ms, cand.end_ms, 0, cand.candidate_id),)
        if self.candidates:
            return tuple(
                ClipSegment(c.source_id, c.start_ms, c.end_ms, idx, c.candidate_id)
                for idx, c in enumerate(self.candidates)
            )
        src_id = self.source.source_id if self.source else "preview-src"
        return (ClipSegment(src_id, 0, self._clip_duration_ms, 0, None),)

    def _refresh_preview(self, *_args) -> None:
        ts = self.timeline_slider.value()
        self.clock_label.setText(self._format_clock(ts))
        base_img, out_w, out_h = self._compose_base_frame()
        placed: tuple[PlacedOverlay, ...] = ()
        rendered = base_img

        if self.source is not None and self.source.metadata is not None:
            stub_source = self.source
        else:
            from sports_shorts.media.models import MediaMetadata

            stub_source = MediaSource(
                source_id="preview-src",
                source_type=SourceType.LOCAL_FILE,
                display_name="preview.mp4",
                local_path="preview.mp4",
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="",
                metadata=MediaMetadata(
                    duration_ms=self._clip_duration_ms,
                    width=out_w,
                    height=out_h,
                    frame_rate_numerator=30,
                    frame_rate_denominator=1,
                    video_codec="h264",
                    audio_codec=None,
                    audio_stream_count=0,
                    pixel_format="yuv420p",
                    bit_rate=1_000_000,
                    file_size_bytes=100_000,
                    container_format="mp4",
                ),
            )

        try:
            plan = self._active_scope_edit_plan()
            segs = self._preview_segments()
            comp = ShortComposition(
                composition_id="text-preview-comp",
                title="Text Preview",
                segments=segs,
                target_duration_ms=self._clip_duration_ms,
                output_profile={
                    "width": out_w,
                    "height": out_h,
                    "safe_area_percent": self.composition_config.safe_area_percent,
                },
                output_order=0,
            )
            prepared = prepare_composition_edits(
                stub_source,
                comp,
                plan,
                candidates_by_id={c.candidate_id: c for c in self.candidates},
            )
            placed = prepared.placed_overlays
            rendered = apply_preview_effects_to_qimage(
                base_img,
                timestamp_ms=min(ts, prepared.final_duration_ms),
                zoom_ops=prepared.zoom_operations,
                color_ops=prepared.color_operations,
                placed_overlays=placed,
            )
        except (ValueError, SportsShortsError) as exc:
            self.status_label.setText(tr(str(exc)))

        self.preview_canvas.set_state(
            rendered,
            placed,
            ts,
            self._selected_layer_id,
            safe_area_percent=self.composition_config.safe_area_percent,
            show_safe_area=self.safe_area_check.isChecked(),
        )

    # ------------------------------------------------------------------
    # Direct Single-Clip / Video Export & Apply
    # ------------------------------------------------------------------
    def _start_direct_export(self) -> None:
        if self._export_worker is not None:
            return
        if self.source is None or not self.source.local_path or not Path(self.source.local_path).is_file():
            QMessageBox.information(
                self,
                tr("No clip loaded"),
                tr("Click 'Open 9:16 Clip…' to choose an existing video file before exporting."),
            )
            return

        default_dir = Path(self.source.local_path).resolve().parent
        if self.project_repository is not None:
            default_dir = (self.project_repository.project.location / "exports").resolve()
            default_dir.mkdir(parents=True, exist_ok=True)
        cand = self._active_candidate()
        if cand is not None:
            clip_num = next((i + 1 for i, c in enumerate(self.candidates) if c.candidate_id == cand.candidate_id), 1)
            stem = f"clip_{clip_num:02d}_text"
        else:
            stem = f"{Path(self.source.local_path).stem}_text"
        default_name = self._next_unique_filename(default_dir, stem)
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            tr("Export Video with Text Overlays"),
            str(default_dir / default_name),
            "MP4 video (*.mp4)",
        )
        if not chosen:
            return
        out_path = Path(chosen).expanduser().resolve()
        if out_path.suffix.lower() != ".mp4":
            out_path = out_path.with_suffix(".mp4")
        if out_path == Path(self.source.local_path).resolve():
            QMessageBox.warning(
                self,
                tr("Invalid output path"),
                tr("An output path points to the source video. Choose another filename."),
            )
            return
        if out_path.exists():
            out_path = out_path.parent / self._next_unique_filename(out_path.parent, out_path.stem)

        self.start_export_to_path(out_path)

    def start_export_to_path(self, out_path: Path) -> None:
        """Render the currently selected clip (or full 9:16 video) with its text overlays via FfmpegRenderer."""
        assert self.source is not None
        self._is_playing = False
        self._play_timer.stop()
        self.preview_player.pause()
        self.play_btn.setText(tr("Play"))

        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self._set_export_busy(True)
        self.status_label.setText(tr("Rendering video with text overlays…"))
        self.status_label.setStyleSheet("color: #0369a1; font-weight: 500;")

        active_cand = self._active_candidate()
        effective_sport = (
            active_cand.sport
            if active_cand is not None
            else (self.candidates[0].sport if self.candidates else Sport.GENERAL)
        )
        self._export_worker = _TextOverlayExportWorker(
            self.source,
            self._preview_segments(),
            self.composition_config,
            self._active_scope_edit_plan(),
            out_path,
            sport=effective_sport,
            parent=self,
        )
        self._export_worker.progress_changed.connect(self._export_progress)
        self._export_worker.export_succeeded.connect(self._export_succeeded)
        self._export_worker.export_failed.connect(self._export_failed)
        self._export_worker.finished.connect(self._export_finished)
        self._export_worker.start()

    def _export_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(percent)
        self.status_label.setText(tr(message))

    def _export_succeeded(self, file_path: str, duration_ms: int) -> None:
        self.last_exported_path = Path(file_path)
        self.progress_bar.setValue(100)
        self.status_label.setText(
            tr(f"Export complete: {self.last_exported_path.name} ({self._format_clock(duration_ms)})")
        )
        self.status_label.setStyleSheet("color: #166534; font-weight: 500;")

    def _export_failed(self, message: str) -> None:
        self.status_label.setText(tr(message))
        self.status_label.setStyleSheet("color: #991b1b;")

    def _export_finished(self) -> None:
        worker = self._export_worker
        self._export_worker = None
        self._set_export_busy(False)
        self.progress_bar.hide()
        if worker is not None:
            worker.deleteLater()

    def _set_export_busy(self, busy: bool) -> None:
        for w in (
            self.open_clip_btn,
            self.framing_combo,
            self.preset_combo,
            self.apply_preset_btn,
            self.load_default_seq_btn,
            self.clip_combo,
            self.prev_clip_btn,
            self.next_clip_btn,
            self.copy_from_prev_btn,
            self.copy_style_to_clips_btn,
            self.add_text_btn,
            self.create_sequence_btn,
            self.select_all_layers_btn,
            self.clone_selected_to_clips_btn,
            self.layer_table,
            self.inspector_widget,
            self.export_btn,
            self.apply_btn,
        ):
            w.setEnabled(not busy)
        self.close_btn.setText(tr("Cancel export") if busy else tr("Close"))
        if not busy:
            self._update_clip_nav_buttons()

    def _apply_and_accept(self) -> None:
        self.edit_plan = self.build_edit_plan()
        self._stop_playback()
        self.accept()

    def _stop_playback(self) -> None:
        self._is_playing = False
        self._play_timer.stop()
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())

    def reject(self) -> None:
        if self._export_worker is not None:
            self._export_worker.cancel()
            return
        self._stop_playback()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self._export_worker is not None:
            self._export_worker.cancel()
            event.ignore()
            return
        self._stop_playback()
        event.accept()

    @staticmethod
    def _next_unique_filename(folder: Path, stem: str) -> str:
        for idx in range(1, 10_000):
            candidate = f"{stem}_{idx:03d}.mp4"
            if not (folder / candidate).exists():
                return candidate
        return f"{stem}_{uuid.uuid4().hex[:6]}.mp4"

    @staticmethod
    def _format_clock(milliseconds: int) -> str:
        seconds, remainder = divmod(max(0, milliseconds), 1_000)
        minutes, seconds = divmod(seconds, 60)
        return f"{minutes:02d}:{seconds:02d}.{remainder // 100:01d}"
