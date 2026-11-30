"""Phase 7 Multi-Segment Timeline Editor, Unified Preview, Revisions, and Batch Production Queue UI."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.clips.service import ClipGenerationService
from sports_shorts.composition.geometry import court_fit_crop_box, crop_box, output_dimensions
from sports_shorts.composition.models import CompositionConfig, FramingMode
from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.i18n import tr, translate_widget_tree
from sports_shorts.core.runtime_config import RuntimeSettingsStore
from sports_shorts.editing.models import EditPlan
from sports_shorts.editing.overlays import apply_preview_effects_to_qimage
from sports_shorts.editing.planner import prepare_composition_edits
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate
from sports_shorts.media.models import MediaSource
from sports_shorts.production.batch_queue import (
    BatchJobStatus,
    BatchQueueManager,
    BatchRenderJob,
    recommended_max_concurrency,
)
from sports_shorts.production.preview import (
    preview_limitations_for,
    segment_start_on_timeline,
    timeline_position_to_segment,
)
from sports_shorts.production.timeline import RevisionRepository, TimelineDocument, TimelineEditor
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.styles.registry import StyleRegistry


class TimelinePreviewCanvas(QWidget):
    """Unified proxy-quality preview displaying output aspect ratio, safe areas, and Phase 5 overlays."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(460, 290)
        self.setStyleSheet("background: #0f172a;")
        self.image = QImage()
        self.safe_area_percent = 8
        self.show_safe_area = True
        self.badge_text = "Preview quality (proxy)"

    def set_preview(self, image: QImage, safe_area_percent: int, show_safe_area: bool, badge: str) -> None:
        self.image = image
        self.safe_area_percent = safe_area_percent
        self.show_safe_area = show_safe_area
        self.badge_text = badge
        self.update()

    def paintEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt virtual method name
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0f172a"))
        if self.image.isNull():
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Preview quality · waiting for video frame…")
            painter.end()
            return

        scaled = self.image.size().scaled(self.width() - 16, self.height() - 34, Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(
            (self.width() - scaled.width()) / 2.0,
            28 + ((self.height() - 34) - scaled.height()) / 2.0,
            scaled.width(),
            scaled.height(),
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(target, self.image)
        painter.setPen(QPen(QColor("#475569"), 1))
        painter.drawRect(target)

        if self.show_safe_area and self.safe_area_percent > 0:
            ix = target.width() * self.safe_area_percent / 100.0
            iy = target.height() * self.safe_area_percent / 100.0
            painter.setPen(QPen(QColor("#67e8f9"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(target.adjusted(ix, iy, -ix, -iy))

        painter.setPen(QColor("#e2e8f0"))
        painter.drawText(QRectF(8, 4, self.width() - 16, 20), Qt.AlignmentFlag.AlignCenter, self.badge_text)
        painter.end()


class ProductionStudioDialog(QDialog):
    """Multi-segment timeline editing, undo/redo, revisions, unified preview, and batch queue."""

    _queue_job_updated = Signal(object)

    def __init__(
        self,
        project_repository: ProjectRepository,
        source: MediaSource,
        candidates: list[HighlightCandidate],
        initial_composition: CompositionConfig | None = None,
        initial_edit_plan: EditPlan | None = None,
        initial_style_metadata: dict | None = None,
        parent: QWidget | None = None,
        queue_manager: BatchQueueManager | None = None,
        highlight_mode_id: str | None = None,
        subject_label: str | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.repository = project_repository
        self.source = source
        self.all_candidates = list(candidates)
        self.eligible_candidates = [
            c for c in candidates
            if c.source_id == source.source_id and c.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}
        ]
        self._style_registry = StyleRegistry(project_repository.project.location / "styles")
        self._revision_repo = RevisionRepository(project_repository)

        initial_doc = TimelineDocument.from_candidates(
            source,
            self.eligible_candidates,
            composition_config=initial_composition or CompositionConfig(),
            edit_plan=initial_edit_plan or EditPlan(),
            style_metadata=initial_style_metadata,
            highlight_mode_id=highlight_mode_id,
            subject_label=subject_label,
            request_id=request_id,
        )
        self.editor = TimelineEditor(initial_doc)
        self._raw_frame = QImage()
        self._playing_composition = False
        self._active_play_seg_idx = 0
        self._pending_seek_ms: int | None = None
        self._cleaned_up = False
        self._own_queue_manager = queue_manager is None

        self._runtime_settings = RuntimeSettingsStore().load()
        self._proxy_max_w, self._proxy_max_h = self._runtime_settings.preview_max_dimensions
        sources_map = {s.source_id: s for s in project_repository.list_sources()}
        sources_map.setdefault(source.source_id, source)
        self.queue_manager = queue_manager or BatchQueueManager(
            project_repository,
            sources_map,
            candidates_by_source={source.source_id: self.all_candidates},
            clip_service=ClipGenerationService(
                renderer=FfmpegRenderer(encoder_preference=self._runtime_settings.encoder_preference)
            ),
            max_concurrency=self._runtime_settings.max_concurrent_renders or recommended_max_concurrency(),
            on_update=self._emit_queue_update,
        )
        if queue_manager is not None:
            queue_manager.on_update = self._emit_queue_update
        self._queue_job_updated.connect(self._refresh_queue_table)

        self.setWindowTitle("Timeline Editor, Preview & Batch Production Studio")
        self.resize(1340, 900)

        root = QVBoxLayout(self)

        # Top action toolbar: Undo/Redo, Revisions, Style/Framing/Effects
        toolbar = QHBoxLayout()
        self.undo_btn = QPushButton("Undo")
        self.undo_btn.clicked.connect(self._undo)
        self.redo_btn = QPushButton("Redo")
        self.redo_btn.clicked.connect(self._redo)
        self.save_rev_btn = QPushButton("Save Revision")
        self.save_rev_btn.clicked.connect(self._save_revision)
        self.revision_combo = QComboBox()
        self.revision_combo.setMinimumWidth(180)
        self.load_rev_btn = QPushButton("Load Revision")
        self.load_rev_btn.clicked.connect(self._load_revision)
        self.style_btn = QPushButton("Change Style…")
        self.style_btn.clicked.connect(self._change_style)
        self.framing_btn = QPushButton("Framing…")
        self.framing_btn.clicked.connect(self._edit_framing)
        self.effects_btn = QPushButton("Effects & Captions…")
        self.effects_btn.clicked.connect(self._edit_effects)
        for widget in (
            self.undo_btn,
            self.redo_btn,
            self.save_rev_btn,
            self.revision_combo,
            self.load_rev_btn,
        ):
            toolbar.addWidget(widget)
        toolbar.addStretch(1)
        for widget in (self.style_btn, self.framing_btn, self.effects_btn):
            toolbar.addWidget(widget)
        root.addLayout(toolbar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left side: Preview + Multi-segment Timeline Editor
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self.preview_canvas = TimelinePreviewCanvas(self)
        left_layout.addWidget(self.preview_canvas, 2)

        scrub_row = QHBoxLayout()
        self.play_btn = QPushButton("Play Preview")
        self.play_btn.clicked.connect(self._toggle_play)
        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.valueChanged.connect(self._timeline_scrubbed)
        self.timeline_clock = QLabel("00:00.0 / 00:00.0")
        self.safe_area_check = QCheckBox("Safe area")
        self.safe_area_check.setChecked(True)
        self.safe_area_check.toggled.connect(self._refresh_preview)
        scrub_row.addWidget(self.play_btn)
        scrub_row.addWidget(self.timeline_slider, 1)
        scrub_row.addWidget(self.timeline_clock)
        scrub_row.addWidget(self.safe_area_check)
        left_layout.addLayout(scrub_row)

        self.preview_warn_label = QLabel("")
        self.preview_warn_label.setWordWrap(True)
        self.preview_warn_label.setStyleSheet("color: #92400e;")
        left_layout.addWidget(self.preview_warn_label)

        # Media player for audio + frame preview
        self.preview_player = QMediaPlayer(self)
        self.preview_audio = QAudioOutput(self)
        self.video_sink = QVideoSink(self)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._frame_decoded)
        self.preview_player.positionChanged.connect(self._player_pos_changed)
        self.preview_player.playbackStateChanged.connect(self._playback_state_changed)
        self.preview_player.mediaStatusChanged.connect(self._media_status_changed)
        if source.local_path and Path(source.local_path).is_file():
            self.preview_player.setSource(QUrl.fromLocalFile(source.local_path))

        # Timeline segment table & segment edit controls
        seg_group = QGroupBox("Multi-Segment Timeline")
        seg_layout = QVBoxLayout(seg_group)
        self.segment_table = QTableWidget(0, 6)
        self.segment_table.setHorizontalHeaderLabels(["#", "Start", "End", "Duration", "Effects", "Candidate / Note"])
        self.segment_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.segment_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.segment_table.horizontalHeader().setStretchLastSection(True)
        self.segment_table.currentCellChanged.connect(self._segment_row_selected)
        self.segment_table.itemChanged.connect(self._segment_item_changed)
        seg_layout.addWidget(self.segment_table, 1)

        trim_row = QHBoxLayout()
        self.trim_start_spin = QDoubleSpinBox()
        self.trim_start_spin.setRange(0.0, 86_400.0)
        self.trim_start_spin.setDecimals(2)
        self.trim_start_spin.setSuffix(" s")
        self.trim_end_spin = QDoubleSpinBox()
        self.trim_end_spin.setRange(0.0, 86_400.0)
        self.trim_end_spin.setDecimals(2)
        self.trim_end_spin.setSuffix(" s")
        self.apply_trim_btn = QPushButton("Apply Trim")
        self.apply_trim_btn.clicked.connect(self._apply_trim)
        trim_row.addWidget(QLabel("Trim start"))
        trim_row.addWidget(self.trim_start_spin)
        trim_row.addWidget(QLabel("end"))
        trim_row.addWidget(self.trim_end_spin)
        trim_row.addWidget(self.apply_trim_btn)
        seg_layout.addLayout(trim_row)

        seg_btns = QHBoxLayout()
        self.move_up_btn = QPushButton("Move Up")
        self.move_up_btn.clicked.connect(lambda: self._move_segment(-1))
        self.move_down_btn = QPushButton("Move Down")
        self.move_down_btn.clicked.connect(lambda: self._move_segment(1))
        self.split_btn = QPushButton("Split")
        self.split_btn.clicked.connect(self._split_segment)
        self.merge_btn = QPushButton("Merge Next")
        self.merge_btn.clicked.connect(self._merge_with_next)
        self.replace_btn = QPushButton("Replace…")
        self.replace_btn.clicked.connect(self._replace_segment)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(self._remove_segment)
        self.regen_btn = QPushButton("Regenerate")
        self.regen_btn.clicked.connect(self._regenerate_segments)
        for btn in (
            self.move_up_btn,
            self.move_down_btn,
            self.split_btn,
            self.merge_btn,
            self.replace_btn,
            self.remove_btn,
            self.regen_btn,
        ):
            seg_btns.addWidget(btn)
        seg_layout.addLayout(seg_btns)
        left_layout.addWidget(seg_group, 2)
        splitter.addWidget(left_widget)

        # Right side: Safe Export Naming + Persistent Batch Render Queue
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)

        naming_group = QGroupBox("Export Naming & Queue Settings")
        naming_form = QFormLayout(naming_group)
        self.title_input = QLineEdit(self.editor.document.title)
        self.title_input.editingFinished.connect(self._apply_title_edit)
        naming_form.addRow("Composition title", self.title_input)

        self.template_input = QLineEdit(self.editor.document.naming_template)
        self.template_input.textChanged.connect(self._update_output_path_preview)
        naming_form.addRow("Filename template", self.template_input)

        dir_row = QHBoxLayout()
        self.export_dir_input = QLineEdit(str((project_repository.project.location / "exports").resolve()))
        self.export_dir_input.textChanged.connect(self._update_output_path_preview)
        self.browse_dir_btn = QPushButton("Browse…")
        self.browse_dir_btn.clicked.connect(self._choose_export_dir)
        dir_row.addWidget(self.export_dir_input, 1)
        dir_row.addWidget(self.browse_dir_btn)
        naming_form.addRow("Output folder", dir_row)

        self.resolved_path_label = QLabel("")
        self.resolved_path_label.setWordWrap(True)
        self.resolved_path_label.setStyleSheet("color: #166534; font-family: Consolas, monospace;")
        naming_form.addRow("Next output path", self.resolved_path_label)

        conc_row = QHBoxLayout()
        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(1, self.queue_manager.concurrency_cap)
        self.concurrency_spin.setValue(self.queue_manager.max_concurrency)
        self.concurrency_spin.valueChanged.connect(self.queue_manager.set_max_concurrency)
        self.fps_combo = QComboBox()
        self.fps_combo.addItem("Preserve source", None)
        for fps in (24, 25, 30, 50, 60):
            self.fps_combo.addItem(f"{fps} fps", fps)
        conc_row.addWidget(self.concurrency_spin)
        conc_row.addWidget(QLabel("Max concurrent · FPS"))
        conc_row.addWidget(self.fps_combo)
        naming_form.addRow("Resource limit", conc_row)

        self.enqueue_btn = QPushButton("Add Current Timeline to Batch Queue")
        self.enqueue_btn.clicked.connect(self._enqueue_current)
        naming_form.addRow("", self.enqueue_btn)
        right_layout.addWidget(naming_group)

        queue_group = QGroupBox("Batch Production Queue (persisted across restarts)")
        q_layout = QVBoxLayout(queue_group)
        self.recovery_label = QLabel(
            " · ".join(self.queue_manager.recovery_notes)
            if self.queue_manager.recovery_notes
            else "Queue state persists atomically in batch_queue.json."
        )
        self.recovery_label.setWordWrap(True)
        self.recovery_label.setStyleSheet("color: #6b7280;")
        q_layout.addWidget(self.recovery_label)

        self.queue_table = QTableWidget(0, 7)
        self.queue_table.setHorizontalHeaderLabels(
            ["Job", "Style", "Output file", "Status", "Progress", "Details", "Mode & Subject"]
        )
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_table.horizontalHeader().setStretchLastSection(True)
        q_layout.addWidget(self.queue_table, 1)

        q_btns = QHBoxLayout()
        self.start_queue_btn = QPushButton("Start Queue")
        self.start_queue_btn.clicked.connect(self.queue_manager.start_queue)
        self.pause_job_btn = QPushButton("Pause")
        self.pause_job_btn.clicked.connect(self._pause_selected_job)
        self.resume_job_btn = QPushButton("Resume")
        self.resume_job_btn.clicked.connect(self._resume_selected_job)
        self.cancel_job_btn = QPushButton("Cancel")
        self.cancel_job_btn.clicked.connect(self._cancel_selected_job)
        self.retry_job_btn = QPushButton("Retry")
        self.retry_job_btn.clicked.connect(self._retry_selected_job)
        self.remove_job_btn = QPushButton("Remove")
        self.remove_job_btn.clicked.connect(self._remove_selected_job)
        for btn in (
            self.start_queue_btn,
            self.pause_job_btn,
            self.resume_job_btn,
            self.cancel_job_btn,
            self.retry_job_btn,
            self.remove_job_btn,
        ):
            q_btns.addWidget(btn)
        q_layout.addLayout(q_btns)
        right_layout.addWidget(queue_group, 1)
        splitter.addWidget(right_widget)
        splitter.setSizes([720, 600])
        root.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.status_label = QLabel("Edit segments, preview audio/captions, switch styles, and queue batch renders.")
        self.status_label.setWordWrap(True)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        bottom.addWidget(self.status_label, 1)
        bottom.addWidget(self.close_btn)
        root.addLayout(bottom)

        self._seed_fallback_frame()
        self._refresh_all()
        self._refresh_revisions()
        self._refresh_queue_table()
        translate_widget_tree(self)

    # ------------------------------------------------------------------
    # Timeline actions & Undo/Redo/Revisions
    # ------------------------------------------------------------------
    def _undo(self) -> None:
        if not self.editor.can_undo:
            return
        self.editor.undo()
        self._refresh_all()

    def _redo(self) -> None:
        if not self.editor.can_redo:
            return
        self.editor.redo()
        self._refresh_all()

    def _save_revision(self) -> None:
        label, ok = QInputDialog.getText(self, "Save Timeline Revision", "Revision note:", text="")
        if not ok:
            return
        try:
            rec = self._revision_repo.save_revision(self.editor.document, label=label)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Save revision failed", str(exc))
            return
        self._refresh_revisions(select_num=rec.revision_number)
        self.status_label.setText(f"Saved revision #{rec.revision_number:04d} ({rec.label}) without altering prior versions.")

    def _load_revision(self) -> None:
        rev_num = self.revision_combo.currentData()
        if rev_num is None:
            return
        try:
            loaded = self._revision_repo.load_revision(self.source.source_id, int(rev_num))
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Load revision failed", str(exc))
            return
        self.editor.load_snapshot(loaded, label=f"Load rev #{int(rev_num):04d}")
        self._refresh_all()
        self.status_label.setText(f"Loaded revision #{int(rev_num):04d}.")

    def _refresh_revisions(self, select_num: int | None = None) -> None:
        revs = self._revision_repo.list_revisions(self.source.source_id)
        self.revision_combo.clear()
        for idx, rec in enumerate(revs):
            self.revision_combo.addItem(
                f"Rev {rec.revision_number:04d} · {rec.label} ({rec.segment_count} seg · {rec.style_name})",
                rec.revision_number,
            )
            if select_num is not None and rec.revision_number == select_num:
                self.revision_combo.setCurrentIndex(idx)
        self.load_rev_btn.setEnabled(bool(revs))

    def _selected_segment_index(self) -> int:
        return self.segment_table.currentRow()

    def _apply_trim(self) -> None:
        idx = self._selected_segment_index()
        if idx < 0 or not self.source.metadata:
            return
        try:
            self.editor.trim(
                idx,
                round(self.trim_start_spin.value() * 1_000),
                round(self.trim_end_spin.value() * 1_000),
                self.source.metadata.duration_ms,
            )
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Trim failed", str(exc))
            return
        self._refresh_all(select_row=idx)

    def _move_segment(self, offset: int) -> None:
        idx = self._selected_segment_index()
        target = idx + offset
        if idx < 0 or not 0 <= target < len(self.editor.document.segments):
            return
        self.editor.reorder(idx, target)
        self._refresh_all(select_row=target)

    def _split_segment(self) -> None:
        idx = self._selected_segment_index()
        if idx < 0:
            return
        seg = self.editor.document.segments[idx]
        mid = (seg.source_start_ms + seg.source_end_ms) // 2
        try:
            self.editor.split(idx, mid)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Split failed", str(exc))
            return
        self._refresh_all(select_row=idx)

    def _merge_with_next(self) -> None:
        idx = self._selected_segment_index()
        if idx < 0 or idx + 1 >= len(self.editor.document.segments):
            return
        try:
            self.editor.merge(idx, idx + 1)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Merge failed", str(exc))
            return
        self._refresh_all(select_row=idx)

    def _replace_segment(self) -> None:
        idx = self._selected_segment_index()
        if idx < 0 or not self.eligible_candidates:
            return
        labels = [
            f"{_clock(c.start_ms)}–{_clock(c.end_ms)} · {c.candidate_id[:8]} ({c.status.value})"
            for c in self.eligible_candidates
        ]
        chosen, ok = QInputDialog.getItem(self, "Replace Segment", "Choose accepted highlight:", labels, 0, False)
        if not ok:
            return
        cand = self.eligible_candidates[labels.index(chosen)]
        try:
            self.editor.replace_with_candidate(idx, cand)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Replace failed", str(exc))
            return
        self._refresh_all(select_row=idx)

    def _remove_segment(self) -> None:
        idx = self._selected_segment_index()
        if idx < 0:
            return
        try:
            self.editor.remove(idx)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Cannot remove segment", str(exc))
            return
        self._refresh_all(select_row=max(0, idx - 1))

    def _regenerate_segments(self) -> None:
        try:
            self.editor.regenerate_from_candidates(self.eligible_candidates)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Regenerate failed", str(exc))
            return
        self._refresh_all(select_row=0)

    def _segment_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 4:
            return
        row = item.row()
        if 0 <= row < len(self.editor.document.segments):
            enabled = item.checkState() == Qt.CheckState.Checked
            if self.editor.document.segments[row].effects_enabled != enabled:
                self.editor.toggle_segment_effects(row, enabled)
                self._refresh_all(select_row=row)

    def _segment_row_selected(self, row: int, *_args) -> None:
        segs = self.editor.document.segments
        if 0 <= row < len(segs):
            seg = segs[row]
            self.trim_start_spin.setValue(seg.source_start_ms / 1_000.0)
            self.trim_end_spin.setValue(seg.source_end_ms / 1_000.0)
            t_start = segment_start_on_timeline(segs, row)
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setValue(min(self.timeline_slider.maximum(), t_start))
            self.timeline_slider.blockSignals(False)
            self._safe_seek(seg.source_start_ms)
            self._refresh_preview()

    # ------------------------------------------------------------------
    # Style / Framing / Effects integration (zero highlight re-analysis!)
    # ------------------------------------------------------------------
    def _change_style(self) -> None:
        from sports_shorts.ui.style_gallery_dialog import StyleGalleryDialog

        meta = self.editor.document.style_metadata or {}
        dlg = StyleGalleryDialog(
            self._style_registry,
            self.source,
            self.eligible_candidates,
            initial_style_id=str(meta["style_id"]) if "style_id" in meta else None,
            initial_intensity=float(meta.get("intensity", 1.0)),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_profile is not None:
            applied = self.editor.apply_style(
                dlg.selected_profile,
                self.source,
                self.eligible_candidates,
                Path(self.export_dir_input.text().strip() or (self.repository.project.location / "exports")),
                intensity=dlg.selected_intensity,
            )
            self._refresh_all()
            note = f" · {' '.join(applied.fallback_warnings)}" if applied.fallback_warnings else ""
            self.status_label.setText(f"Applied style {dlg.selected_profile.name} without rerunning highlight analysis.{note}")

    def _edit_framing(self) -> None:
        from sports_shorts.ui.composition_dialog import CompositionDialog

        dlg = CompositionDialog(self.source, self.eligible_candidates, self.editor.document.composition_config, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.editor.set_composition(dlg.composition_config)
            self._refresh_all()

    def _edit_effects(self) -> None:
        from sports_shorts.ui.effects_dialog import EffectsDialog

        dlg = EffectsDialog(
            self.source,
            self.eligible_candidates,
            self.editor.document.composition_config,
            self.editor.document.edit_plan,
            self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.editor.set_edit_plan(dlg.edit_plan)
            self._refresh_all()

    # ------------------------------------------------------------------
    # Unified Preview & Audio Playback
    # ------------------------------------------------------------------
    def _seed_fallback_frame(self) -> None:
        src_w = min(1280, self.source.metadata.width) if self.source.metadata else 640
        src_h = min(720, self.source.metadata.height) if self.source.metadata else 360
        img = QImage(src_w, src_h, QImage.Format.Format_RGB32)
        img.fill(QColor("#1e293b"))
        p = QPainter(img)
        p.setPen(QColor("#e2e8f0"))
        p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, self.source.display_name)
        p.end()
        self._raw_frame = img

    def _frame_decoded(self, frame: QVideoFrame) -> None:
        img = frame.toImage()
        if not img.isNull():
            if img.width() > self._proxy_max_w or img.height() > self._proxy_max_h:
                img = img.scaled(
                    self._proxy_max_w,
                    self._proxy_max_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
            self._raw_frame = img
            self._refresh_preview()

    def _safe_seek(self, position_ms: int) -> None:
        ready_states = {
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.EndOfMedia,
        }
        if self.preview_player.mediaStatus() in ready_states:
            self._pending_seek_ms = None
            self.preview_player.setPosition(position_ms)
        else:
            self._pending_seek_ms = position_ms

    def _media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self._pending_seek_ms is not None:
            target = self._pending_seek_ms
            self._pending_seek_ms = None
            self.preview_player.setPosition(target)

    def _toggle_play(self) -> None:
        if self.preview_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._playing_composition = False
            self.preview_player.pause()
        else:
            segs = self.editor.document.segments
            idx, seg, src_ms = timeline_position_to_segment(segs, self.timeline_slider.value())
            self._active_play_seg_idx = idx
            self._playing_composition = True
            self._safe_seek(src_ms)
            self.preview_player.play()

    def _playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_btn.setText("Pause Preview" if state == QMediaPlayer.PlaybackState.PlayingState else "Play Preview")

    def _timeline_scrubbed(self, timeline_ms: int) -> None:
        segs = self.editor.document.segments
        idx, _seg, src_ms = timeline_position_to_segment(segs, timeline_ms)
        self._active_play_seg_idx = idx
        if not self._playing_composition:
            self._safe_seek(src_ms)
        self._refresh_preview()

    def _player_pos_changed(self, src_pos_ms: int) -> None:
        if not self._playing_composition:
            return
        segs = self.editor.document.segments
        if not 0 <= self._active_play_seg_idx < len(segs):
            self._playing_composition = False
            self.preview_player.pause()
            return
        seg = segs[self._active_play_seg_idx]
        if src_pos_ms >= seg.source_end_ms:
            if self._active_play_seg_idx + 1 < len(segs):
                self._active_play_seg_idx += 1
                self.preview_player.setPosition(segs[self._active_play_seg_idx].source_start_ms)
            else:
                self._playing_composition = False
                self.preview_player.pause()
            return
        tl_ms = segment_start_on_timeline(segs, self._active_play_seg_idx) + max(0, src_pos_ms - seg.source_start_ms)
        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setValue(min(self.timeline_slider.maximum(), tl_ms))
        self.timeline_slider.blockSignals(False)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        doc = self.editor.document
        total_ms = max(1, doc.total_duration_ms)
        tl_ms = min(total_ms, self.timeline_slider.value())
        self.timeline_clock.setText(f"{_clock(tl_ms)} / {_clock(total_ms)}")

        src_img = self._raw_frame
        src_w = max(2, src_img.width())
        src_h = max(2, src_img.height())
        out_w, out_h = output_dimensions(src_w, src_h, doc.composition_config.aspect_ratio, output_width=450)
        if doc.composition_config.framing_mode is FramingMode.COURT_FIT:
            base = QImage(out_w, out_h, QImage.Format.Format_RGB32)
            base.fill(QColor("#0f172a"))
            cbox = court_fit_crop_box(src_w, src_h)
            fitted = src_img.copy(QRect(cbox.x, cbox.y, cbox.width, cbox.height)).scaled(
                out_w, out_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
            )
            p = QPainter(base)
            p.drawImage((out_w - fitted.width()) // 2, (out_h - fitted.height()) // 2, fitted)
            p.end()
        elif doc.composition_config.framing_mode is FramingMode.FIT_BACKGROUND:
            base = QImage(out_w, out_h, QImage.Format.Format_RGB32)
            base.fill(QColor("#0f172a"))
            fitted = src_img.scaled(out_w, out_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            p = QPainter(base)
            p.drawImage((out_w - fitted.width()) // 2, (out_h - fitted.height()) // 2, fitted)
            p.end()
        else:
            box = crop_box(src_w, src_h, out_w, out_h, 0.5, 0.5, doc.composition_config.protected_region)
            base = src_img.copy(QRect(box.x, box.y, box.width, box.height)).scaled(
                out_w, out_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation
            )

        rendered = base
        try:
            comp_edl = doc.to_short_composition(self.source)
            comp_edl = comp_edl.__class__(
                composition_id=comp_edl.composition_id,
                title=comp_edl.title,
                segments=comp_edl.segments,
                target_duration_ms=comp_edl.target_duration_ms,
                output_profile={
                    **comp_edl.output_profile,
                    "width": out_w,
                    "height": out_h,
                    "safe_area_percent": doc.composition_config.safe_area_percent,
                },
                output_order=0,
            )
            prepared = prepare_composition_edits(
                self.source,
                comp_edl,
                doc.edit_plan,
                candidates_by_id={c.candidate_id: c for c in self.all_candidates},
            )
            rendered = apply_preview_effects_to_qimage(
                base,
                timestamp_ms=min(tl_ms, prepared.final_duration_ms),
                zoom_ops=prepared.zoom_operations,
                color_ops=prepared.color_operations,
                placed_overlays=prepared.placed_overlays,
            )
        except (ValueError, SportsShortsError):
            pass

        style_name = doc.style_metadata.get("name", "Manual") if isinstance(doc.style_metadata, dict) else "Manual"
        badge = f"Preview quality (proxy <={self._proxy_max_w}×{self._proxy_max_h}) · {doc.composition_config.aspect_ratio.value} · {style_name}"
        self.preview_canvas.set_preview(
            rendered,
            safe_area_percent=doc.composition_config.safe_area_percent,
            show_safe_area=self.safe_area_check.isChecked(),
            badge=badge,
        )
        lims = preview_limitations_for(doc.edit_plan, doc.segments)
        self.preview_warn_label.setText("Preview notes: " + " ".join(lims) if lims else "")

    def _refresh_all(self, select_row: int | None = None) -> None:
        doc = self.editor.document
        self.undo_btn.setEnabled(self.editor.can_undo)
        self.undo_btn.setText(f"Undo ({self.editor.undo_label})" if self.editor.can_undo else "Undo")
        self.redo_btn.setEnabled(self.editor.can_redo)
        self.redo_btn.setText(f"Redo ({self.editor.redo_label})" if self.editor.can_redo else "Redo")

        self.segment_table.blockSignals(True)
        self.segment_table.setRowCount(0)
        for idx, seg in enumerate(doc.segments):
            self.segment_table.insertRow(idx)
            self.segment_table.setItem(idx, 0, QTableWidgetItem(str(idx + 1)))
            self.segment_table.setItem(idx, 1, QTableWidgetItem(_clock(seg.source_start_ms)))
            self.segment_table.setItem(idx, 2, QTableWidgetItem(_clock(seg.source_end_ms)))
            self.segment_table.setItem(idx, 3, QTableWidgetItem(f"{seg.duration_ms / 1_000:.2f}s"))
            fx_item = QTableWidgetItem()
            fx_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            fx_item.setCheckState(Qt.CheckState.Checked if seg.effects_enabled else Qt.CheckState.Unchecked)
            self.segment_table.setItem(idx, 4, fx_item)
            ref = f"{(seg.linked_candidate_id or 'custom')[:8]} {seg.note}".strip()
            self.segment_table.setItem(idx, 5, QTableWidgetItem(ref))
        self.segment_table.blockSignals(False)

        target_row = 0 if select_row is None else min(select_row, len(doc.segments) - 1)
        if doc.segments:
            self.segment_table.selectRow(target_row)
            seg = doc.segments[target_row]
            self.trim_start_spin.setValue(seg.source_start_ms / 1_000.0)
            self.trim_end_spin.setValue(seg.source_end_ms / 1_000.0)

        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setRange(0, max(1, doc.total_duration_ms))
        self.timeline_slider.blockSignals(False)
        if self.title_input.text() != doc.title:
            self.title_input.blockSignals(True)
            self.title_input.setText(doc.title)
            self.title_input.blockSignals(False)
        self._update_output_path_preview()
        self._refresh_preview()

    def _apply_title_edit(self) -> None:
        text = self.title_input.text().strip()
        if not text:
            self.title_input.setText(self.editor.document.title)
            return
        if text != self.editor.document.title:
            self.editor.set_title(text)
            self._refresh_all()

    # ------------------------------------------------------------------
    # Export Naming & Batch Queue UI handlers
    # ------------------------------------------------------------------
    def _choose_export_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Batch Export Folder", self.export_dir_input.text())
        if chosen:
            self.export_dir_input.setText(str(Path(chosen).resolve()))

    def _update_output_path_preview(self) -> None:
        try:
            resolved = self.queue_manager.preview_output_path(
                self.editor.document,
                self.export_dir_input.text().strip() or (self.repository.project.location / "exports"),
                naming_template=self.template_input.text(),
            )
            self.resolved_path_label.setText(str(resolved))
            self.resolved_path_label.setStyleSheet("color: #166534; font-family: Consolas, monospace;")
        except SportsShortsError as exc:
            self.resolved_path_label.setText(tr(f"Invalid template: {exc}"))
            self.resolved_path_label.setStyleSheet("color: #991b1b;")

    def _enqueue_current(self) -> None:
        try:
            self._apply_title_edit()
            self.editor.set_naming_template(self.template_input.text())
            job = self.queue_manager.enqueue(
                self.editor.document,
                self.export_dir_input.text().strip(),
                naming_template=self.template_input.text(),
                output_frame_rate=self.fps_combo.currentData(),
                auto_start=False,
            )
        except SportsShortsError as exc:
            QMessageBox.warning(self, tr("Could not add batch job"), tr(str(exc)))
            return
        self._refresh_all()
        self._refresh_queue_table()
        self.status_label.setText(tr(f"Queued batch render -> {Path(job.output_path).name}"))

    def _emit_queue_update(self, job: BatchRenderJob) -> None:
        self._queue_job_updated.emit(job)

    def _selected_job_id(self) -> str | None:
        row = self.queue_table.currentRow()
        if row < 0:
            return None
        item = self.queue_table.item(row, 0)
        return str(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _refresh_queue_table(self, *_args) -> None:
        selected_id = self._selected_job_id()
        jobs = self.queue_manager.list_jobs()
        self.queue_table.setRowCount(0)
        for row, job in enumerate(jobs):
            self.queue_table.insertRow(row)
            id_item = QTableWidgetItem(f"{job.title} · {job.job_id[:6]}")
            id_item.setData(Qt.ItemDataRole.UserRole, job.job_id)
            if job.attempt_id or job.revision_id:
                id_item.setToolTip(f"Revision: {job.revision_id or '-'} · Attempt: {job.attempt_id or '-'}")
            self.queue_table.setItem(row, 0, id_item)
            style_txt = f"{job.style_id or 'manual'} v{job.style_version or '-'}"
            self.queue_table.setItem(row, 1, QTableWidgetItem(style_txt))
            self.queue_table.setItem(row, 2, QTableWidgetItem(Path(job.output_path).name))
            self.queue_table.setItem(row, 3, QTableWidgetItem(tr(job.status.value)))
            self.queue_table.setItem(row, 4, QTableWidgetItem(f"{job.progress}%"))
            detail = tr(job.error_details or job.status_message)
            self.queue_table.setItem(row, 5, QTableWidgetItem(detail))
            mode_subj = " · ".join(
                part for part in (job.highlight_mode_id or "", job.subject_label or "") if part
            ) or "—"
            self.queue_table.setItem(row, 6, QTableWidgetItem(mode_subj))
            if selected_id and job.job_id == selected_id:
                self.queue_table.selectRow(row)

    def _pause_selected_job(self) -> None:
        if jid := self._selected_job_id():
            self.queue_manager.pause_job(jid)
            self._refresh_queue_table()

    def _resume_selected_job(self) -> None:
        if jid := self._selected_job_id():
            self.queue_manager.resume_job(jid)
            self._refresh_queue_table()

    def _cancel_selected_job(self) -> None:
        if jid := self._selected_job_id():
            self.queue_manager.cancel_job(jid)
            self._refresh_queue_table()

    def _retry_selected_job(self) -> None:
        if jid := self._selected_job_id():
            try:
                self.queue_manager.retry_job(jid)
            except SportsShortsError as exc:
                QMessageBox.warning(self, tr("Retry unavailable"), tr(str(exc)))
            self._refresh_queue_table()

    def _remove_selected_job(self) -> None:
        if jid := self._selected_job_id():
            try:
                self.queue_manager.remove_job(jid)
            except SportsShortsError as exc:
                QMessageBox.warning(self, tr("Cannot remove job"), tr(str(exc)))
            self._refresh_queue_table()

    def _cleanup_media(self) -> None:
        if self._cleaned_up:
            return
        self._cleaned_up = True
        self._playing_composition = False
        self._pending_seek_ms = None
        try:
            self.video_sink.videoFrameChanged.disconnect(self._frame_decoded)
        except (TypeError, RuntimeError):
            pass
        self.preview_player.stop()
        self.preview_player.setVideoSink(None)
        self.preview_player.setSource(QUrl())
        if self.queue_manager.on_update == self._emit_queue_update:
            self.queue_manager.on_update = None
        if self._own_queue_manager:
            self.queue_manager.shutdown()

    def accept(self) -> None:
        self._cleanup_media()
        super().accept()

    def reject(self) -> None:
        self._cleanup_media()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        self._cleanup_media()
        event.accept()


def _clock(milliseconds: int) -> str:
    seconds, remainder = divmod(max(0, milliseconds), 1_000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}.{remainder // 100:01d}"
