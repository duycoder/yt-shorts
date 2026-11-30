"""Phase 5 Effects, Titles, Captions, and Audio editor with live Before/After preview."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.clips.models import ClipSegment, ShortComposition
from sports_shorts.composition.geometry import court_fit_crop_box, crop_box, output_dimensions
from sports_shorts.composition.models import CompositionConfig, FramingMode
from sports_shorts.core.errors import EditingError, SportsShortsError
from sports_shorts.core.i18n import translate_widget_tree
from sports_shorts.editing.audio import validate_audio_operations
from sports_shorts.editing.captions import clip_cues_to_duration, load_subtitle_file
from sports_shorts.editing.models import (
    AudioFadeOperation,
    AudioGainOperation,
    CaptionCue,
    CaptionTrackOperation,
    ColorAdjustmentOperation,
    ColorPreset,
    CutOperation,
    EditOperation,
    EditPlan,
    FreezeFrameOperation,
    LowFpsSlowMoPolicy,
    MusicTrackOperation,
    OperationType,
    SlowMoFrequencyPreset,
    SpeedChangeOperation,
    SpeedCurve,
    TextAnimation,
    TextOverlayOperation,
    TextTemplate,
    TransitionOperation,
    TransitionType,
    ZoomDirection,
    ZoomIntensityPreset,
    ZoomOperation,
    default_operation,
)
from sports_shorts.editing.overlays import (
    PlacedOverlay,
    apply_preview_effects_to_qimage,
    layout_overlays_for_composition,
    safe_output_rect,
)
from sports_shorts.editing.planner import prepare_composition_edits
from sports_shorts.highlights.models import HighlightCandidate
from sports_shorts.media.models import MediaSource


class BeforeAfterPreviewCanvas(QWidget):
    """Side-by-side Before and After preview canvas sharing exact render parameters."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(560, 290)
        self.setStyleSheet("background: #0f172a;")
        self.before_image = QImage()
        self.after_image = QImage()
        self.safe_area_percent = 8
        self.show_safe_area = True

    def set_frames(
        self,
        before: QImage,
        after: QImage,
        safe_area_percent: int = 8,
        show_safe_area: bool = True,
    ) -> None:
        self.before_image = before
        self.after_image = after
        self.safe_area_percent = safe_area_percent
        self.show_safe_area = show_safe_area
        self.update()

    def paintEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt virtual method name
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0f172a"))
        if self.before_image.isNull() or self.after_image.isNull():
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Waiting for preview frame…")
            painter.end()
            return

        gap = 14
        half_w = max(80, (self.width() - gap * 3) // 2)
        avail_h = max(80, self.height() - 36)

        left_slot = QRectF(gap, 28, half_w, avail_h)
        right_slot = QRectF(gap * 2 + half_w, 28, half_w, avail_h)

        self._draw_panel(painter, left_slot, self.before_image, "BEFORE (un-edited framing)", draw_safe=False)
        self._draw_panel(painter, right_slot, self.after_image, "AFTER (Phase 5 effects + safe area)", draw_safe=self.show_safe_area)
        painter.end()

    def _draw_panel(self, painter: QPainter, slot: QRectF, image: QImage, title: str, draw_safe: bool) -> None:
        painter.setPen(QColor("#e2e8f0"))
        painter.drawText(
            QRectF(slot.left(), 4, slot.width(), 20),
            Qt.AlignmentFlag.AlignCenter,
            title,
        )
        scaled = image.size().scaled(int(slot.width()), int(slot.height()), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(
            slot.left() + (slot.width() - scaled.width()) / 2.0,
            slot.top() + (slot.height() - scaled.height()) / 2.0,
            scaled.width(),
            scaled.height(),
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(target, image)
        painter.setPen(QPen(QColor("#334155"), 1))
        painter.drawRect(target)

        if draw_safe and self.safe_area_percent > 0:
            ix = target.width() * self.safe_area_percent / 100.0
            iy = target.height() * self.safe_area_percent / 100.0
            safe_r = target.adjusted(ix, iy, -ix, -iy)
            painter.setPen(QPen(QColor("#67e8f9"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(safe_r)


class EffectsDialog(QDialog):
    """Configure Phase 5 editing operations with enable/disable toggles, reset, and Before/After preview."""

    def __init__(
        self,
        source: MediaSource,
        candidates: list[HighlightCandidate],
        composition_config: CompositionConfig,
        initial_plan: EditPlan,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.source = source
        self.candidates = list(candidates)
        self.composition_config = composition_config
        self.initial_plan = initial_plan
        self.edit_plan = initial_plan
        self._raw_source_frame = QImage()
        self._cues: list[CaptionCue] = []
        self._extra_text_overlays: list[TextOverlayOperation] = []

        total_dur = sum(max(500, c.end_ms - c.start_ms) for c in candidates) if candidates else (
            source.metadata.duration_ms if source.metadata else 6_000
        )
        self._preview_duration_ms = max(1_000, total_dur)

        self.setWindowTitle("Effects, Titles, Captions & Audio")
        self.resize(1160, 880)

        root = QVBoxLayout(self)
        root.addWidget(
            QLabel(
                "Configure selective editing operations. Original source video is never modified; "
                "all operations share exact parameters between preview and FFmpeg rendering."
            )
        )

        self.preview_canvas = BeforeAfterPreviewCanvas(self)
        root.addWidget(self.preview_canvas, 2)

        scrub_row = QHBoxLayout()
        scrub_row.addWidget(QLabel("Short timeline preview"))
        self.timeline_slider = QSlider(Qt.Orientation.Horizontal)
        self.timeline_slider.setRange(0, self._preview_duration_ms)
        self.timeline_slider.setValue(min(500, self._preview_duration_ms // 4))
        self.timeline_slider.valueChanged.connect(self._refresh_preview)
        scrub_row.addWidget(self.timeline_slider, 1)
        self.timeline_label = QLabel("00:00.5")
        scrub_row.addWidget(self.timeline_label)
        self.safe_overlay_check = QCheckBox("Show safe-area guide")
        self.safe_overlay_check.setChecked(True)
        self.safe_overlay_check.toggled.connect(self._refresh_preview)
        scrub_row.addWidget(self.safe_overlay_check)
        root.addLayout(scrub_row)

        # Decode a real preview frame from the first selected highlight when available
        self.preview_player = QMediaPlayer(self)
        self.preview_audio = QAudioOutput(self)
        self.preview_audio.setVolume(0.0)
        self.video_sink = QVideoSink(self)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self._source_frame_decoded)
        self.preview_player.mediaStatusChanged.connect(self._media_status_changed)
        if source.local_path and Path(source.local_path).is_file():
            self.preview_player.setSource(QUrl.fromLocalFile(source.local_path))

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_timing_tab(), "Timing & Motion")
        self.tabs.addTab(self._build_title_tab(), "Titles & Overlays")
        self.tabs.addTab(self._build_captions_tab(), "Captions")
        self.tabs.addTab(self._build_audio_color_tab(), "Audio & Color")
        root.addWidget(self.tabs, 2)

        self.diagnostics_label = QLabel("Effects restrained by default. Enable only what adds clarity.")
        self.diagnostics_label.setWordWrap(True)
        self.diagnostics_label.setStyleSheet("color: #374151;")
        root.addWidget(self.diagnostics_label)

        btn_row = QHBoxLayout()
        self.reset_all_button = QPushButton("Reset All Effects")
        self.reset_all_button.clicked.connect(self._reset_all)
        self.guide_button = QPushButton("? Visual Guide")
        self.guide_button.clicked.connect(self._open_visual_guide)
        btn_row.addWidget(self.reset_all_button)
        btn_row.addWidget(self.guide_button)
        btn_row.addStretch(1)
        self.apply_button = QPushButton("Apply Effects")
        self.apply_button.clicked.connect(self._accept_plan)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        btn_row.addWidget(self.apply_button)
        btn_row.addWidget(self.cancel_button)
        root.addLayout(btn_row)

        self._seed_fallback_frame()
        self._load_from_plan(initial_plan)
        self._refresh_preview()
        translate_widget_tree(self)

    # ------------------------------------------------------------------
    # Tab builders
    # ------------------------------------------------------------------
    def _build_timing_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)

        left = QVBoxLayout()
        preset_group = QGroupBox("Selective Restraint Presets (never applied to every clip)")
        preset_form = QFormLayout(preset_group)
        self.zoom_preset_combo = QComboBox()
        for label, zp in (
            ("Off", ZoomIntensityPreset.OFF),
            ("Subtle (1.08x on top peak)", ZoomIntensityPreset.SUBTLE),
            ("Moderate (1.15x on top peak)", ZoomIntensityPreset.MODERATE),
            ("Strong (1.24x on top peak)", ZoomIntensityPreset.STRONG),
        ):
            self.zoom_preset_combo.addItem(label, zp.value)
        self.zoom_preset_combo.currentIndexChanged.connect(self._refresh_preview)
        preset_form.addRow("Zoom intensity preset", self.zoom_preset_combo)

        self.slowmo_preset_combo = QComboBox()
        for label, sp in (
            ("Off", SlowMoFrequencyPreset.OFF),
            ("Top peak moment only", SlowMoFrequencyPreset.PEAK_ONLY),
            ("Selective (max 1 in 3 moments)", SlowMoFrequencyPreset.SELECTIVE),
        ):
            self.slowmo_preset_combo.addItem(label, sp.value)
        self.slowmo_preset_combo.currentIndexChanged.connect(self._refresh_preview)
        preset_form.addRow("Slow-motion frequency", self.slowmo_preset_combo)
        left.addWidget(preset_group)

        cut_trans_group = QGroupBox("Cuts & Transitions")
        ct_form = QFormLayout(cut_trans_group)
        cut_row = QHBoxLayout()
        self.cut_enabled = QCheckBox("Trim first segment")
        self.cut_enabled.toggled.connect(self._refresh_preview)
        self.cut_lead_ms = QSpinBox()
        self.cut_lead_ms.setRange(0, 5_000)
        self.cut_lead_ms.setSuffix(" ms lead")
        self.cut_tail_ms = QSpinBox()
        self.cut_tail_ms.setRange(0, 5_000)
        self.cut_tail_ms.setSuffix(" ms tail")
        self.cut_reset_btn = QPushButton("Reset")
        self.cut_reset_btn.clicked.connect(self._reset_cut)
        cut_row.addWidget(self.cut_enabled)
        cut_row.addWidget(self.cut_lead_ms)
        cut_row.addWidget(self.cut_tail_ms)
        cut_row.addWidget(self.cut_reset_btn)
        ct_form.addRow("Cut trim", cut_row)

        trans_row = QHBoxLayout()
        self.trans_enabled = QCheckBox("Enable crossfade")
        self.trans_enabled.toggled.connect(self._refresh_preview)
        self.trans_duration_ms = QSpinBox()
        self.trans_duration_ms.setRange(100, 1_500)
        self.trans_duration_ms.setValue(350)
        self.trans_duration_ms.setSingleStep(50)
        self.trans_duration_ms.setSuffix(" ms")
        self.trans_reset_btn = QPushButton("Reset")
        self.trans_reset_btn.clicked.connect(self._reset_transition)
        trans_row.addWidget(self.trans_enabled)
        trans_row.addWidget(self.trans_duration_ms)
        trans_row.addWidget(self.trans_reset_btn)
        ct_form.addRow("Segment transition", trans_row)
        left.addWidget(cut_trans_group)
        layout.addLayout(left, 1)

        right = QVBoxLayout()
        zoom_group = QGroupBox("Punch-in / Punch-out Zoom")
        z_form = QFormLayout(zoom_group)
        z_head = QHBoxLayout()
        self.zoom_enabled = QCheckBox("Enable explicit zoom")
        self.zoom_enabled.toggled.connect(self._refresh_preview)
        self.zoom_reset_btn = QPushButton("Reset")
        self.zoom_reset_btn.clicked.connect(self._reset_zoom)
        z_head.addWidget(self.zoom_enabled)
        z_head.addStretch(1)
        z_head.addWidget(self.zoom_reset_btn)
        z_form.addRow("", z_head)

        z_win = QHBoxLayout()
        self.zoom_start_ms = self._ms_spin(0)
        self.zoom_end_ms = self._ms_spin(min(2_000, self._preview_duration_ms))
        self.zoom_start_ms.valueChanged.connect(self._refresh_preview)
        self.zoom_end_ms.valueChanged.connect(self._refresh_preview)
        z_win.addWidget(QLabel("Start"))
        z_win.addWidget(self.zoom_start_ms)
        z_win.addWidget(QLabel("End"))
        z_win.addWidget(self.zoom_end_ms)
        z_form.addRow("Window", z_win)

        z_cfg = QHBoxLayout()
        self.zoom_dir_combo = QComboBox()
        for label, zd in (("Punch in", ZoomDirection.IN), ("Punch out", ZoomDirection.OUT), ("Emphasis pulse", ZoomDirection.PULSE)):
            self.zoom_dir_combo.addItem(label, zd.value)
        self.zoom_dir_combo.currentIndexChanged.connect(self._refresh_preview)
        self.zoom_factor_spin = QDoubleSpinBox()
        self.zoom_factor_spin.setRange(1.02, 1.50)
        self.zoom_factor_spin.setDecimals(2)
        self.zoom_factor_spin.setSingleStep(0.02)
        self.zoom_factor_spin.setValue(1.14)
        self.zoom_factor_spin.setSuffix("x")
        self.zoom_factor_spin.valueChanged.connect(self._refresh_preview)
        z_cfg.addWidget(self.zoom_dir_combo)
        z_cfg.addWidget(self.zoom_factor_spin)
        z_form.addRow("Direction & scale", z_cfg)
        right.addWidget(zoom_group)

        speed_group = QGroupBox("Speed Ramping, Slow Motion & Freeze Hold")
        s_form = QFormLayout(speed_group)
        s_head = QHBoxLayout()
        self.speed_enabled = QCheckBox("Enable speed change")
        self.speed_enabled.toggled.connect(self._refresh_preview)
        self.speed_reset_btn = QPushButton("Reset")
        self.speed_reset_btn.clicked.connect(self._reset_speed)
        s_head.addWidget(self.speed_enabled)
        s_head.addStretch(1)
        s_head.addWidget(self.speed_reset_btn)
        s_form.addRow("", s_head)

        s_win = QHBoxLayout()
        self.speed_start_ms = self._ms_spin(0)
        self.speed_end_ms = self._ms_spin(min(2_000, self._preview_duration_ms))
        self.speed_factor_spin = QDoubleSpinBox()
        self.speed_factor_spin.setRange(0.40, 2.00)
        self.speed_factor_spin.setDecimals(2)
        self.speed_factor_spin.setSingleStep(0.05)
        self.speed_factor_spin.setValue(0.75)
        self.speed_factor_spin.setSuffix("x")
        self.speed_factor_spin.valueChanged.connect(self._refresh_preview)
        self.speed_curve_combo = QComboBox()
        for label, sc in (
            ("Ease in/out ramp", SpeedCurve.EASE_IN_OUT),
            ("Constant", SpeedCurve.CONSTANT),
            ("Ramp in", SpeedCurve.RAMP_IN),
            ("Ramp out", SpeedCurve.RAMP_OUT),
        ):
            self.speed_curve_combo.addItem(label, sc.value)
        self.low_fps_combo = QComboBox()
        for label, pol in (
            ("Clamp to smooth >=24 fps", LowFpsSlowMoPolicy.CLAMP_SAFE),
            ("Skip if source FPS too low", LowFpsSlowMoPolicy.SKIP_WITH_WARNING),
            ("Allow frame hold", LowFpsSlowMoPolicy.ALLOW_FRAME_HOLD),
        ):
            self.low_fps_combo.addItem(label, pol.value)
        self.low_fps_combo.currentIndexChanged.connect(self._refresh_preview)
        s_win.addWidget(self.speed_start_ms)
        s_win.addWidget(self.speed_end_ms)
        s_win.addWidget(self.speed_factor_spin)
        s_form.addRow("Start / End / Factor", s_win)
        s_curve_row = QHBoxLayout()
        s_curve_row.addWidget(self.speed_curve_combo)
        s_curve_row.addWidget(self.low_fps_combo)
        s_form.addRow("Curve & low-FPS rule", s_curve_row)

        f_row = QHBoxLayout()
        self.freeze_enabled = QCheckBox("Freeze frame at")
        self.freeze_enabled.toggled.connect(self._refresh_preview)
        self.freeze_at_ms = self._ms_spin(min(500, self._preview_duration_ms // 2))
        self.freeze_hold_ms = QSpinBox()
        self.freeze_hold_ms.setRange(100, 2_000)
        self.freeze_hold_ms.setValue(400)
        self.freeze_hold_ms.setSuffix(" ms hold")
        self.freeze_reset_btn = QPushButton("Reset")
        self.freeze_reset_btn.clicked.connect(self._reset_freeze)
        f_row.addWidget(self.freeze_enabled)
        f_row.addWidget(self.freeze_at_ms)
        f_row.addWidget(self.freeze_hold_ms)
        f_row.addWidget(self.freeze_reset_btn)
        s_form.addRow("Freeze emphasis", f_row)
        right.addWidget(speed_group)
        layout.addLayout(right, 1)
        return tab

    def _build_title_tab(self) -> QWidget:
        tab = QWidget()
        form = QFormLayout(tab)

        head = QHBoxLayout()
        self.title_enabled = QCheckBox("Enable headline / graphic overlay")
        self.title_enabled.toggled.connect(self._refresh_preview)
        self.open_text_editor_btn = QPushButton("Open Text Overlay Editor (9:16)…")
        self.open_text_editor_btn.clicked.connect(self._open_text_overlay_editor)
        self.title_reset_btn = QPushButton("Reset Title")
        self.title_reset_btn.clicked.connect(self._reset_title)
        head.addWidget(self.title_enabled)
        head.addWidget(self.open_text_editor_btn)
        head.addStretch(1)
        head.addWidget(self.title_reset_btn)
        form.addRow("", head)

        self.title_template_combo = QComboBox()
        for label, tmpl in (
            ("Top headline", TextTemplate.TOP_HEADLINE),
            ("Lower third", TextTemplate.LOWER_THIRD),
            ("Action callout", TextTemplate.CALLOUT),
            ("Player / team label (requires verification)", TextTemplate.PLAYER_LABEL),
        ):
            self.title_template_combo.addItem(label, tmpl.value)
        self.title_template_combo.currentIndexChanged.connect(self._title_template_changed)
        form.addRow("Template", self.title_template_combo)

        self.title_text_input = QLineEdit("Match Highlight")
        self.title_text_input.setMaxLength(140)
        self.title_text_input.textChanged.connect(self._refresh_preview)
        form.addRow("Overlay text", self.title_text_input)

        self.title_verified_check = QCheckBox(
            "I verified this player/team name is accurate for this footage (no fabricated identities)"
        )
        self.title_verified_check.toggled.connect(self._refresh_preview)
        form.addRow("Identity check", self.title_verified_check)

        win_row = QHBoxLayout()
        self.title_start_ms = self._ms_spin(0)
        self.title_end_ms = self._ms_spin(min(3_000, self._preview_duration_ms))
        self.title_start_ms.valueChanged.connect(self._refresh_preview)
        self.title_end_ms.valueChanged.connect(self._refresh_preview)
        self.title_anim_combo = QComboBox()
        for label, anim in (
            ("Fade", TextAnimation.FADE),
            ("Slide up", TextAnimation.SLIDE_UP),
            ("Pop", TextAnimation.POP),
            ("None", TextAnimation.NONE),
        ):
            self.title_anim_combo.addItem(label, anim.value)
        self.title_anim_combo.currentIndexChanged.connect(self._refresh_preview)
        win_row.addWidget(QLabel("Start"))
        win_row.addWidget(self.title_start_ms)
        win_row.addWidget(QLabel("End"))
        win_row.addWidget(self.title_end_ms)
        win_row.addWidget(QLabel("Animation"))
        win_row.addWidget(self.title_anim_combo)
        form.addRow("Timing & motion", win_row)

        style_row = QHBoxLayout()
        self.title_font_size = QSpinBox()
        self.title_font_size.setRange(16, 120)
        self.title_font_size.setValue(44)
        self.title_font_size.setSuffix(" px")
        self.title_font_size.valueChanged.connect(self._refresh_preview)
        self.title_color_input = QLineEdit("#FFFFFF")
        self.title_color_input.setMaximumWidth(95)
        self.title_color_input.textChanged.connect(self._refresh_preview)
        self.title_stroke_spin = QSpinBox()
        self.title_stroke_spin.setRange(0, 12)
        self.title_stroke_spin.setValue(3)
        self.title_stroke_spin.setSuffix(" px stroke")
        self.title_stroke_spin.valueChanged.connect(self._refresh_preview)
        self.title_x_spin = self._pct_spin(50.0)
        self.title_y_spin = self._pct_spin(12.0)
        self.title_x_spin.valueChanged.connect(self._refresh_preview)
        self.title_y_spin.valueChanged.connect(self._refresh_preview)
        style_row.addWidget(self.title_font_size)
        style_row.addWidget(QLabel("Color"))
        style_row.addWidget(self.title_color_input)
        style_row.addWidget(self.title_stroke_spin)
        style_row.addWidget(QLabel("X"))
        style_row.addWidget(self.title_x_spin)
        style_row.addWidget(QLabel("Y"))
        style_row.addWidget(self.title_y_spin)
        form.addRow("Typography & position", style_row)
        return tab

    def _build_captions_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        top = QHBoxLayout()
        self.captions_enabled = QCheckBox("Enable animated captions")
        self.captions_enabled.toggled.connect(self._refresh_preview)
        self.import_srt_btn = QPushButton("Import .SRT / .VTT…")
        self.import_srt_btn.clicked.connect(self._import_subtitles)
        self.captions_reset_btn = QPushButton("Reset Captions")
        self.captions_reset_btn.clicked.connect(self._reset_captions)
        top.addWidget(self.captions_enabled)
        top.addWidget(self.import_srt_btn)
        top.addStretch(1)
        top.addWidget(self.captions_reset_btn)
        layout.addLayout(top)

        mid = QHBoxLayout()
        self.cue_list = QListWidget()
        self.cue_list.currentItemChanged.connect(self._cue_selected)
        mid.addWidget(self.cue_list, 2)

        cue_form_box = QVBoxLayout()
        cue_times = QHBoxLayout()
        self.cue_start_ms = self._ms_spin(0)
        self.cue_end_ms = self._ms_spin(min(1_500, self._preview_duration_ms))
        cue_times.addWidget(QLabel("Start"))
        cue_times.addWidget(self.cue_start_ms)
        cue_times.addWidget(QLabel("End"))
        cue_times.addWidget(self.cue_end_ms)
        cue_form_box.addLayout(cue_times)

        self.cue_text_input = QLineEdit()
        self.cue_text_input.setPlaceholderText("Caption line text…")
        cue_form_box.addWidget(self.cue_text_input)

        cue_btns = QHBoxLayout()
        self.add_cue_btn = QPushButton("Add / Update Cue")
        self.add_cue_btn.clicked.connect(self._upsert_cue)
        self.del_cue_btn = QPushButton("Remove Cue")
        self.del_cue_btn.clicked.connect(self._remove_selected_cue)
        cue_btns.addWidget(self.add_cue_btn)
        cue_btns.addWidget(self.del_cue_btn)
        cue_form_box.addLayout(cue_btns)

        pos_row = QHBoxLayout()
        self.cap_font_size = QSpinBox()
        self.cap_font_size.setRange(16, 100)
        self.cap_font_size.setValue(40)
        self.cap_font_size.setSuffix(" px")
        self.cap_font_size.valueChanged.connect(self._refresh_preview)
        self.cap_x_spin = self._pct_spin(50.0)
        self.cap_y_spin = self._pct_spin(84.0)
        self.cap_x_spin.valueChanged.connect(self._refresh_preview)
        self.cap_y_spin.valueChanged.connect(self._refresh_preview)
        pos_row.addWidget(QLabel("Size"))
        pos_row.addWidget(self.cap_font_size)
        pos_row.addWidget(QLabel("X"))
        pos_row.addWidget(self.cap_x_spin)
        pos_row.addWidget(QLabel("Y"))
        pos_row.addWidget(self.cap_y_spin)
        cue_form_box.addLayout(pos_row)
        mid.addLayout(cue_form_box, 3)
        layout.addLayout(mid)
        return tab

    def _build_audio_color_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)

        audio_group = QGroupBox("Audio Processing & Licensed Music")
        a_form = QFormLayout(audio_group)

        g_row = QHBoxLayout()
        self.audio_gain_enabled = QCheckBox("Enable gain / loudness")
        self.audio_gain_enabled.toggled.connect(self._refresh_preview)
        self.keep_commentary_check = QCheckBox("Keep original commentary")
        self.keep_commentary_check.setChecked(True)
        self.keep_commentary_check.toggled.connect(self._refresh_preview)
        self.audio_gain_reset = QPushButton("Reset")
        self.audio_gain_reset.clicked.connect(self._reset_audio_gain)
        g_row.addWidget(self.audio_gain_enabled)
        g_row.addWidget(self.keep_commentary_check)
        g_row.addWidget(self.audio_gain_reset)
        a_form.addRow("Commentary", g_row)

        lvl_row = QHBoxLayout()
        self.gain_db_spin = QDoubleSpinBox()
        self.gain_db_spin.setRange(-24.0, 18.0)
        self.gain_db_spin.setDecimals(1)
        self.gain_db_spin.setSuffix(" dB")
        self.gain_db_spin.valueChanged.connect(self._refresh_preview)
        self.loudnorm_check = QCheckBox("Normalize (-16 LUFS)")
        self.loudnorm_check.toggled.connect(self._refresh_preview)
        lvl_row.addWidget(self.gain_db_spin)
        lvl_row.addWidget(self.loudnorm_check)
        a_form.addRow("Gain & loudness", lvl_row)

        fade_row = QHBoxLayout()
        self.audio_fade_enabled = QCheckBox("Enable fades")
        self.audio_fade_enabled.toggled.connect(self._refresh_preview)
        self.fade_in_spin = QSpinBox()
        self.fade_in_spin.setRange(0, 5_000)
        self.fade_in_spin.setValue(250)
        self.fade_in_spin.setSuffix(" ms in")
        self.fade_out_spin = QSpinBox()
        self.fade_out_spin.setRange(0, 5_000)
        self.fade_out_spin.setValue(350)
        self.fade_out_spin.setSuffix(" ms out")
        self.audio_fade_reset = QPushButton("Reset")
        self.audio_fade_reset.clicked.connect(self._reset_audio_fade)
        fade_row.addWidget(self.audio_fade_enabled)
        fade_row.addWidget(self.fade_in_spin)
        fade_row.addWidget(self.fade_out_spin)
        fade_row.addWidget(self.audio_fade_reset)
        a_form.addRow("Audio fade", fade_row)

        m_head = QHBoxLayout()
        self.music_enabled = QCheckBox("Enable music / SFX bed")
        self.music_enabled.toggled.connect(self._refresh_preview)
        self.music_browse_btn = QPushButton("Choose audio…")
        self.music_browse_btn.clicked.connect(self._choose_music_file)
        self.music_reset_btn = QPushButton("Reset")
        self.music_reset_btn.clicked.connect(self._reset_music)
        m_head.addWidget(self.music_enabled)
        m_head.addWidget(self.music_browse_btn)
        m_head.addWidget(self.music_reset_btn)
        a_form.addRow("Music track", m_head)

        self.music_path_input = QLineEdit()
        self.music_path_input.setPlaceholderText("Local licensed audio file (.mp3, .wav, .m4a)…")
        self.music_path_input.textChanged.connect(self._refresh_preview)
        a_form.addRow("Asset file", self.music_path_input)

        self.music_license_check = QCheckBox("I own or hold a valid license for this audio asset")
        self.music_license_check.toggled.connect(self._refresh_preview)
        a_form.addRow("Rights check", self.music_license_check)

        m_mix = QHBoxLayout()
        self.music_gain_spin = QDoubleSpinBox()
        self.music_gain_spin.setRange(-36.0, 6.0)
        self.music_gain_spin.setValue(-14.0)
        self.music_gain_spin.setSuffix(" dB")
        self.music_gain_spin.valueChanged.connect(self._refresh_preview)
        self.music_duck_check = QCheckBox("Duck under commentary")
        self.music_duck_check.setChecked(True)
        m_mix.addWidget(self.music_gain_spin)
        m_mix.addWidget(self.music_duck_check)
        a_form.addRow("Music mix", m_mix)
        layout.addWidget(audio_group, 3)

        color_group = QGroupBox("Reversible Color Polish")
        c_form = QFormLayout(color_group)
        c_head = QHBoxLayout()
        self.color_enabled = QCheckBox("Enable color adjustment")
        self.color_enabled.toggled.connect(self._refresh_preview)
        self.color_reset_btn = QPushButton("Reset")
        self.color_reset_btn.clicked.connect(self._reset_color)
        c_head.addWidget(self.color_enabled)
        c_head.addStretch(1)
        c_head.addWidget(self.color_reset_btn)
        c_form.addRow("", c_head)

        self.color_preset_combo = QComboBox()
        for label, cp in (
            ("Crisp contrast", ColorPreset.CRISP_CONTRAST),
            ("Vibrant court", ColorPreset.VIBRANT_COURT),
            ("Clean neutral", ColorPreset.CLEAN_NEUTRAL),
            ("Custom", ColorPreset.CUSTOM),
            ("None", ColorPreset.NONE),
        ):
            self.color_preset_combo.addItem(label, cp.value)
        self.color_preset_combo.currentIndexChanged.connect(self._color_preset_changed)
        c_form.addRow("Preset", self.color_preset_combo)

        self.contrast_spin = QDoubleSpinBox()
        self.contrast_spin.setRange(0.70, 1.50)
        self.contrast_spin.setDecimals(2)
        self.contrast_spin.setSingleStep(0.02)
        self.contrast_spin.setValue(1.08)
        self.contrast_spin.valueChanged.connect(self._refresh_preview)
        c_form.addRow("Contrast", self.contrast_spin)

        self.brightness_spin = QDoubleSpinBox()
        self.brightness_spin.setRange(-0.25, 0.25)
        self.brightness_spin.setDecimals(2)
        self.brightness_spin.setSingleStep(0.01)
        self.brightness_spin.setValue(0.01)
        self.brightness_spin.valueChanged.connect(self._refresh_preview)
        c_form.addRow("Brightness", self.brightness_spin)

        self.saturation_spin = QDoubleSpinBox()
        self.saturation_spin.setRange(0.50, 1.60)
        self.saturation_spin.setDecimals(2)
        self.saturation_spin.setSingleStep(0.02)
        self.saturation_spin.setValue(1.05)
        self.saturation_spin.valueChanged.connect(self._refresh_preview)
        c_form.addRow("Saturation", self.saturation_spin)
        layout.addWidget(color_group, 2)
        return tab

    # ------------------------------------------------------------------
    # Helpers & Reset-to-default per operation
    # ------------------------------------------------------------------
    def _ms_spin(self, value: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(0, max(60_000, self._preview_duration_ms * 2))
        spin.setSingleStep(100)
        spin.setSuffix(" ms")
        spin.setValue(value)
        return spin

    @staticmethod
    def _pct_spin(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 100.0)
        spin.setDecimals(1)
        spin.setSuffix(" %")
        spin.setValue(value)
        return spin

    def _reset_cut(self) -> None:
        op = default_operation(OperationType.CUT)
        assert isinstance(op, CutOperation)
        self.cut_enabled.setChecked(op.enabled)
        self.cut_lead_ms.setValue(op.trim_lead_ms)
        self.cut_tail_ms.setValue(op.trim_tail_ms)
        self._refresh_preview()

    def _reset_transition(self) -> None:
        op = default_operation(OperationType.TRANSITION)
        assert isinstance(op, TransitionOperation)
        self.trans_enabled.setChecked(op.enabled)
        self.trans_duration_ms.setValue(op.duration_ms)
        self._refresh_preview()

    def _reset_zoom(self) -> None:
        op = default_operation(OperationType.ZOOM, duration_ms=self._preview_duration_ms)
        assert isinstance(op, ZoomOperation)
        self.zoom_enabled.setChecked(op.enabled)
        self.zoom_start_ms.setValue(op.timeline_start_ms)
        self.zoom_end_ms.setValue(op.timeline_end_ms)
        self.zoom_dir_combo.setCurrentIndex(self.zoom_dir_combo.findData(op.direction.value))
        self.zoom_factor_spin.setValue(op.max_zoom)
        self._refresh_preview()

    def _reset_speed(self) -> None:
        op = default_operation(OperationType.SPEED_CHANGE, duration_ms=self._preview_duration_ms)
        assert isinstance(op, SpeedChangeOperation)
        self.speed_enabled.setChecked(op.enabled)
        self.speed_start_ms.setValue(op.timeline_start_ms)
        self.speed_end_ms.setValue(op.timeline_end_ms)
        self.speed_factor_spin.setValue(op.factor)
        self.speed_curve_combo.setCurrentIndex(self.speed_curve_combo.findData(op.curve.value))
        self.low_fps_combo.setCurrentIndex(self.low_fps_combo.findData(op.low_fps_policy.value))
        self._refresh_preview()

    def _reset_freeze(self) -> None:
        op = default_operation(OperationType.FREEZE_FRAME, duration_ms=self._preview_duration_ms)
        assert isinstance(op, FreezeFrameOperation)
        self.freeze_enabled.setChecked(op.enabled)
        self.freeze_at_ms.setValue(op.timeline_start_ms)
        self.freeze_hold_ms.setValue(op.hold_duration_ms)
        self._refresh_preview()

    def _reset_title(self) -> None:
        op = default_operation(OperationType.TEXT_OVERLAY, duration_ms=self._preview_duration_ms)
        assert isinstance(op, TextOverlayOperation)
        self._extra_text_overlays.clear()
        self.title_enabled.setChecked(op.enabled)
        self.title_template_combo.setCurrentIndex(self.title_template_combo.findData(op.template.value))
        self.title_text_input.setText(op.text)
        self.title_verified_check.setChecked(False)
        self.title_start_ms.setValue(op.timeline_start_ms)
        self.title_end_ms.setValue(op.timeline_end_ms)
        self.title_font_size.setValue(op.font_size)
        self.title_color_input.setText(op.text_color)
        self.title_stroke_spin.setValue(op.stroke_width)
        self.title_x_spin.setValue((op.anchor_x or 0.5) * 100.0)
        self.title_y_spin.setValue((op.anchor_y or 0.12) * 100.0)
        self._refresh_preview()

    def _reset_captions(self) -> None:
        op = default_operation(OperationType.CAPTION_TRACK, duration_ms=self._preview_duration_ms)
        assert isinstance(op, CaptionTrackOperation)
        self.captions_enabled.setChecked(op.enabled)
        self._cues.clear()
        self._refresh_cue_list()
        self.cap_font_size.setValue(op.font_size)
        self.cap_x_spin.setValue(op.anchor_x * 100.0)
        self.cap_y_spin.setValue(op.anchor_y * 100.0)
        self._refresh_preview()

    def _reset_audio_gain(self) -> None:
        op = default_operation(OperationType.AUDIO_GAIN)
        assert isinstance(op, AudioGainOperation)
        self.audio_gain_enabled.setChecked(op.enabled)
        self.keep_commentary_check.setChecked(op.keep_commentary)
        self.gain_db_spin.setValue(op.gain_db)
        self.loudnorm_check.setChecked(op.loudness_normalize)
        self._refresh_preview()

    def _reset_audio_fade(self) -> None:
        op = default_operation(OperationType.AUDIO_FADE)
        assert isinstance(op, AudioFadeOperation)
        self.audio_fade_enabled.setChecked(op.enabled)
        self.fade_in_spin.setValue(op.fade_in_ms)
        self.fade_out_spin.setValue(op.fade_out_ms)
        self._refresh_preview()

    def _reset_music(self) -> None:
        op = default_operation(OperationType.MUSIC_TRACK)
        assert isinstance(op, MusicTrackOperation)
        self.music_enabled.setChecked(op.enabled)
        self.music_path_input.setText(op.asset_path)
        self.music_license_check.setChecked(False)
        self.music_gain_spin.setValue(op.gain_db)
        self.music_duck_check.setChecked(op.duck_under_commentary)
        self._refresh_preview()

    def _reset_color(self) -> None:
        op = default_operation(OperationType.COLOR_ADJUSTMENT)
        assert isinstance(op, ColorAdjustmentOperation)
        self.color_enabled.setChecked(op.enabled)
        self.color_preset_combo.setCurrentIndex(self.color_preset_combo.findData(op.preset.value))
        self.contrast_spin.setValue(float(op.contrast or 1.08))
        self.brightness_spin.setValue(float(op.brightness or 0.01))
        self.saturation_spin.setValue(float(op.saturation or 1.05))
        self._refresh_preview()

    def _reset_all(self) -> None:
        self.zoom_preset_combo.setCurrentIndex(0)
        self.slowmo_preset_combo.setCurrentIndex(0)
        self._reset_cut()
        self._reset_transition()
        self._reset_zoom()
        self._reset_speed()
        self._reset_freeze()
        self._reset_title()
        self._reset_captions()
        self._reset_audio_gain()
        self._reset_audio_fade()
        self._reset_music()
        self._reset_color()

    # ------------------------------------------------------------------
    # Plan load & build
    # ------------------------------------------------------------------
    def _load_from_plan(self, plan: EditPlan) -> None:
        self.zoom_preset_combo.setCurrentIndex(self.zoom_preset_combo.findData(plan.zoom_preset.value))
        self.slowmo_preset_combo.setCurrentIndex(self.slowmo_preset_combo.findData(plan.slowmo_preset.value))
        for op in plan.operations:
            if isinstance(op, CutOperation):
                self.cut_enabled.setChecked(op.enabled)
                self.cut_lead_ms.setValue(op.trim_lead_ms)
                self.cut_tail_ms.setValue(op.trim_tail_ms)
            elif isinstance(op, TransitionOperation):
                self.trans_enabled.setChecked(op.enabled and op.transition_type is TransitionType.CROSSFADE)
                self.trans_duration_ms.setValue(max(100, op.duration_ms))
            elif isinstance(op, ZoomOperation) and not op.operation_id.startswith("preset_"):
                self.zoom_enabled.setChecked(op.enabled)
                self.zoom_start_ms.setValue(op.timeline_start_ms)
                self.zoom_end_ms.setValue(op.timeline_end_ms)
                self.zoom_dir_combo.setCurrentIndex(self.zoom_dir_combo.findData(op.direction.value))
                self.zoom_factor_spin.setValue(op.max_zoom)
            elif isinstance(op, SpeedChangeOperation) and not op.operation_id.startswith("preset_"):
                self.speed_enabled.setChecked(op.enabled)
                self.speed_start_ms.setValue(op.timeline_start_ms)
                self.speed_end_ms.setValue(op.timeline_end_ms)
                self.speed_factor_spin.setValue(op.factor)
                self.speed_curve_combo.setCurrentIndex(self.speed_curve_combo.findData(op.curve.value))
                self.low_fps_combo.setCurrentIndex(self.low_fps_combo.findData(op.low_fps_policy.value))
            elif isinstance(op, FreezeFrameOperation):
                self.freeze_enabled.setChecked(op.enabled)
                self.freeze_at_ms.setValue(op.timeline_start_ms)
                self.freeze_hold_ms.setValue(op.hold_duration_ms)
            elif isinstance(op, TextOverlayOperation):
                if op.operation_id.startswith("text_layer_"):
                    self._extra_text_overlays.append(op)
                    continue
                self.title_enabled.setChecked(op.enabled)
                self.title_template_combo.setCurrentIndex(self.title_template_combo.findData(op.template.value))
                self.title_text_input.setText(op.text)
                self.title_verified_check.setChecked(op.verified_by_user)
                self.title_start_ms.setValue(op.timeline_start_ms)
                self.title_end_ms.setValue(op.timeline_end_ms)
                self.title_font_size.setValue(op.font_size)
                self.title_color_input.setText(op.text_color)
                self.title_stroke_spin.setValue(op.stroke_width)
                self.title_x_spin.setValue((op.anchor_x or 0.5) * 100.0)
                self.title_y_spin.setValue((op.anchor_y or 0.12) * 100.0)
                self.title_anim_combo.setCurrentIndex(self.title_anim_combo.findData(op.animation.value))
            elif isinstance(op, CaptionTrackOperation):
                self.captions_enabled.setChecked(op.enabled)
                self._cues = list(op.cues)
                self._refresh_cue_list()
                self.cap_font_size.setValue(op.font_size)
                self.cap_x_spin.setValue(op.anchor_x * 100.0)
                self.cap_y_spin.setValue(op.anchor_y * 100.0)
            elif isinstance(op, AudioGainOperation):
                self.audio_gain_enabled.setChecked(op.enabled)
                self.keep_commentary_check.setChecked(op.keep_commentary)
                self.gain_db_spin.setValue(op.gain_db)
                self.loudnorm_check.setChecked(op.loudness_normalize)
            elif isinstance(op, AudioFadeOperation):
                self.audio_fade_enabled.setChecked(op.enabled)
                self.fade_in_spin.setValue(op.fade_in_ms)
                self.fade_out_spin.setValue(op.fade_out_ms)
            elif isinstance(op, MusicTrackOperation):
                self.music_enabled.setChecked(op.enabled)
                self.music_path_input.setText(op.asset_path)
                self.music_license_check.setChecked(op.license_attested)
                self.music_gain_spin.setValue(op.gain_db)
                self.music_duck_check.setChecked(op.duck_under_commentary)
            elif isinstance(op, ColorAdjustmentOperation):
                self.color_enabled.setChecked(op.enabled)
                self.color_preset_combo.setCurrentIndex(self.color_preset_combo.findData(op.preset.value))
                self.contrast_spin.setValue(float(op.contrast or 1.0))
                self.brightness_spin.setValue(float(op.brightness or 0.0))
                self.saturation_spin.setValue(float(op.saturation or 1.0))

    def _build_plan(self) -> EditPlan:
        ops: list[EditOperation] = [
            CutOperation(
                operation_id="ui_cut",
                segment_index=0,
                trim_lead_ms=self.cut_lead_ms.value(),
                trim_tail_ms=self.cut_tail_ms.value(),
                enabled=self.cut_enabled.isChecked(),
            ),
            TransitionOperation(
                operation_id="ui_transition",
                transition_type=TransitionType.CROSSFADE if self.trans_enabled.isChecked() else TransitionType.HARD_CUT,
                duration_ms=self.trans_duration_ms.value(),
                enabled=self.trans_enabled.isChecked(),
            ),
            ZoomOperation(
                operation_id="ui_zoom",
                timeline_start_ms=self.zoom_start_ms.value(),
                timeline_end_ms=max(self.zoom_start_ms.value() + 200, self.zoom_end_ms.value()),
                direction=ZoomDirection(self.zoom_dir_combo.currentData()),
                max_zoom=round(self.zoom_factor_spin.value(), 3),
                enabled=self.zoom_enabled.isChecked(),
            ),
            SpeedChangeOperation(
                operation_id="ui_speed",
                timeline_start_ms=self.speed_start_ms.value(),
                timeline_end_ms=max(self.speed_start_ms.value() + 300, self.speed_end_ms.value()),
                factor=round(self.speed_factor_spin.value(), 3),
                curve=SpeedCurve(self.speed_curve_combo.currentData()),
                low_fps_policy=LowFpsSlowMoPolicy(self.low_fps_combo.currentData()),
                enabled=self.speed_enabled.isChecked(),
            ),
            FreezeFrameOperation(
                operation_id="ui_freeze",
                timeline_start_ms=self.freeze_at_ms.value(),
                timeline_end_ms=self.freeze_at_ms.value() + self.freeze_hold_ms.value(),
                enabled=self.freeze_enabled.isChecked(),
            ),
            TextOverlayOperation(
                operation_id="ui_title",
                timeline_start_ms=self.title_start_ms.value(),
                timeline_end_ms=max(self.title_start_ms.value() + 200, self.title_end_ms.value()),
                text=self.title_text_input.text().strip() or "Match Highlight",
                template=TextTemplate(self.title_template_combo.currentData()),
                verified_by_user=self.title_verified_check.isChecked(),
                font_size=self.title_font_size.value(),
                text_color=self.title_color_input.text().strip() or "#FFFFFF",
                stroke_width=self.title_stroke_spin.value(),
                anchor_x=round(self.title_x_spin.value() / 100.0, 4),
                anchor_y=round(self.title_y_spin.value() / 100.0, 4),
                animation=TextAnimation(self.title_anim_combo.currentData()),
                enabled=self.title_enabled.isChecked(),
            ),
            CaptionTrackOperation(
                operation_id="ui_captions",
                cues=tuple(sorted(self._cues, key=lambda c: (c.start_ms, c.end_ms))),
                font_size=self.cap_font_size.value(),
                anchor_x=round(self.cap_x_spin.value() / 100.0, 4),
                anchor_y=round(self.cap_y_spin.value() / 100.0, 4),
                enabled=self.captions_enabled.isChecked(),
            ),
            AudioGainOperation(
                operation_id="ui_audio_gain",
                keep_commentary=self.keep_commentary_check.isChecked(),
                gain_db=round(self.gain_db_spin.value(), 2),
                loudness_normalize=self.loudnorm_check.isChecked(),
                enabled=self.audio_gain_enabled.isChecked(),
            ),
            AudioFadeOperation(
                operation_id="ui_audio_fade",
                fade_in_ms=self.fade_in_spin.value(),
                fade_out_ms=self.fade_out_spin.value(),
                enabled=self.audio_fade_enabled.isChecked(),
            ),
            MusicTrackOperation(
                operation_id="ui_music",
                asset_path=self.music_path_input.text().strip(),
                license_attested=self.music_license_check.isChecked(),
                gain_db=round(self.music_gain_spin.value(), 2),
                duck_under_commentary=self.music_duck_check.isChecked(),
                enabled=self.music_enabled.isChecked(),
            ),
            ColorAdjustmentOperation(
                operation_id="ui_color",
                preset=ColorPreset(self.color_preset_combo.currentData()),
                contrast=round(self.contrast_spin.value(), 3),
                brightness=round(self.brightness_spin.value(), 3),
                saturation=round(self.saturation_spin.value(), 3),
                enabled=self.color_enabled.isChecked(),
            ),
            *self._extra_text_overlays,
        ]
        return EditPlan(
            operations=tuple(ops),
            zoom_preset=ZoomIntensityPreset(self.zoom_preset_combo.currentData()),
            slowmo_preset=SlowMoFrequencyPreset(self.slowmo_preset_combo.currentData()),
        )

    # ------------------------------------------------------------------
    # Event handlers & Live Before/After Preview
    # ------------------------------------------------------------------
    def _title_template_changed(self, *_args) -> None:
        tmpl = TextTemplate(self.title_template_combo.currentData())
        defaults = {
            TextTemplate.TOP_HEADLINE: (50.0, 12.0),
            TextTemplate.LOWER_THIRD: (50.0, 80.0),
            TextTemplate.CALLOUT: (50.0, 24.0),
            TextTemplate.PLAYER_LABEL: (50.0, 76.0),
        }
        ax, ay = defaults[tmpl]
        self.title_x_spin.blockSignals(True)
        self.title_y_spin.blockSignals(True)
        self.title_x_spin.setValue(ax)
        self.title_y_spin.setValue(ay)
        self.title_x_spin.blockSignals(False)
        self.title_y_spin.blockSignals(False)
        self._refresh_preview()

    def _color_preset_changed(self, *_args) -> None:
        preset = ColorPreset(self.color_preset_combo.currentData())
        from sports_shorts.editing.models import COLOR_PRESET_VALUES

        if preset in COLOR_PRESET_VALUES:
            c, b, s = COLOR_PRESET_VALUES[preset]
            self.contrast_spin.blockSignals(True)
            self.brightness_spin.blockSignals(True)
            self.saturation_spin.blockSignals(True)
            self.contrast_spin.setValue(c)
            self.brightness_spin.setValue(b)
            self.saturation_spin.setValue(s)
            self.contrast_spin.blockSignals(False)
            self.brightness_spin.blockSignals(False)
            self.saturation_spin.blockSignals(False)
        self._refresh_preview()

    def _import_subtitles(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Subtitle Transcript",
            "",
            "Subtitles (*.srt *.vtt *.txt);;All files (*.*)",
        )
        if not path:
            return
        try:
            cues = load_subtitle_file(path)
            cues = clip_cues_to_duration(cues, self._preview_duration_ms)
            if not cues:
                raise EditingError("Imported cues fall outside this Short's duration.")
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Could not import subtitles", str(exc))
            return
        self._cues = list(cues)
        self.captions_enabled.setChecked(True)
        self._refresh_cue_list()
        self._refresh_preview()

    def _upsert_cue(self) -> None:
        text = self.cue_text_input.text().strip()
        start_ms = self.cue_start_ms.value()
        end_ms = self.cue_end_ms.value()
        try:
            new_cue = CaptionCue(uuid.uuid4().hex[:8], start_ms, end_ms, text)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid caption cue", str(exc))
            return
        # Replace overlapping cue if editing, else append
        filtered = [c for c in self._cues if c.end_ms <= start_ms or c.start_ms >= end_ms]
        filtered.append(new_cue)
        filtered.sort(key=lambda c: (c.start_ms, c.end_ms))
        self._cues = filtered
        self.captions_enabled.setChecked(True)
        self._refresh_cue_list()
        self._refresh_preview()

    def _remove_selected_cue(self) -> None:
        row = self.cue_list.currentRow()
        if 0 <= row < len(self._cues):
            self._cues.pop(row)
            self._refresh_cue_list()
            self._refresh_preview()

    def _cue_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        idx = self.cue_list.row(current)
        if 0 <= idx < len(self._cues):
            cue = self._cues[idx]
            self.cue_start_ms.setValue(cue.start_ms)
            self.cue_end_ms.setValue(cue.end_ms)
            self.cue_text_input.setText(cue.text)
            self.timeline_slider.setValue(min(self._preview_duration_ms, (cue.start_ms + cue.end_ms) // 2))

    def _refresh_cue_list(self) -> None:
        self.cue_list.blockSignals(True)
        self.cue_list.clear()
        for cue in self._cues:
            self.cue_list.addItem(f"{_clock(cue.start_ms)}–{_clock(cue.end_ms)} · {cue.text}")
        self.cue_list.blockSignals(False)

    def _choose_music_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Licensed Audio File",
            "",
            "Audio files (*.mp3 *.wav *.m4a *.aac *.flac *.ogg);;All files (*.*)",
        )
        if selected:
            self.music_path_input.setText(str(Path(selected).resolve()))
            self.music_enabled.setChecked(True)

    def _seed_fallback_frame(self) -> None:
        src_w = self.source.metadata.width if self.source.metadata else 640
        src_h = self.source.metadata.height if self.source.metadata else 360
        img = QImage(src_w, src_h, QImage.Format.Format_RGB32)
        img.fill(QColor("#1e3a5f"))
        p = QPainter(img)
        p.setPen(QPen(QColor("#38bdf8"), 3))
        p.drawRect(int(src_w * 0.12), int(src_h * 0.18), int(src_w * 0.76), int(src_h * 0.64))
        p.setPen(QColor("#e2e8f0"))
        p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, self.source.display_name)
        p.end()
        self._raw_source_frame = img

    def _media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            seek_ms = self.candidates[0].start_ms if self.candidates else 0
            self.preview_player.setPosition(seek_ms)
            self.preview_player.play()

    def _source_frame_decoded(self, frame: QVideoFrame) -> None:
        image = frame.toImage()
        if not image.isNull():
            if image.width() > 1280 or image.height() > 720:
                image = image.scaled(1280, 720, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            self._raw_source_frame = image
            self.preview_player.pause()
            self._refresh_preview()

    def _compose_before_frame(self) -> tuple[QImage, int, int]:
        src_img = self._raw_source_frame
        src_w = max(2, src_img.width())
        src_h = max(2, src_img.height())
        out_w, out_h = output_dimensions(
            src_w,
            src_h,
            self.composition_config.aspect_ratio,
            output_width=540,  # Half-res preview keeps UI instant while preserving exact aspect & layout math
        )
        if self.composition_config.framing_mode is FramingMode.COURT_FIT:
            canvas = QImage(out_w, out_h, QImage.Format.Format_RGB32)
            canvas.fill(QColor("#0f172a"))
            cbox = court_fit_crop_box(src_w, src_h)
            fitted = src_img.copy(QRect(cbox.x, cbox.y, cbox.width, cbox.height)).scaled(
                out_w, out_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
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

    def _preview_composition_stub(self, out_w: int, out_h: int) -> ShortComposition:
        if self.candidates:
            segs = tuple(
                ClipSegment(c.source_id, c.start_ms, c.end_ms, idx, c.candidate_id)
                for idx, c in enumerate(self.candidates)
            )
        else:
            segs = (ClipSegment(self.source.source_id, 0, self._preview_duration_ms, 0, None),)
        prot = self.composition_config.protected_region
        transforms = [
            {
                "mode": "fit" if self.composition_config.framing_mode is FramingMode.FIT_BACKGROUND else "crop",
                "source_width": self.source.metadata.width if self.source.metadata else 1280,
                "source_height": self.source.metadata.height if self.source.metadata else 720,
                "output_width": out_w,
                "output_height": out_h,
                "crop_width": (self.source.metadata.width if self.source.metadata else 1280) // 2,
                "crop_height": self.source.metadata.height if self.source.metadata else 720,
                "protected_region": (
                    {"left": prot.left, "top": prot.top, "right": prot.right, "bottom": prot.bottom}
                    if prot
                    else None
                ),
            }
            for _ in segs
        ]
        return ShortComposition(
            composition_id="preview-comp",
            title="Preview Short",
            segments=segs,
            target_duration_ms=self._preview_duration_ms,
            output_profile={
                "width": out_w,
                "height": out_h,
                "safe_area_percent": self.composition_config.safe_area_percent,
                "segment_transforms": transforms,
            },
            output_order=0,
        )

    def _refresh_preview(self, *_args) -> None:
        ts = self.timeline_slider.value()
        self.timeline_label.setText(_clock(ts))
        before_img, out_w, out_h = self._compose_before_frame()
        try:
            plan = self._build_plan()
            stub = self._preview_composition_stub(out_w, out_h)
            cands_map = {c.candidate_id: c for c in self.candidates}
            prepared = prepare_composition_edits(
                self.source,
                stub,
                plan,
                candidates_by_id=cands_map,
            )
            after_img = apply_preview_effects_to_qimage(
                before_img,
                timestamp_ms=min(ts, prepared.final_duration_ms),
                zoom_ops=prepared.zoom_operations,
                color_ops=prepared.color_operations,
                placed_overlays=prepared.placed_overlays,
            )
            active_count = len(prepared.effective_plan.enabled_operations())
            notes = "; ".join(prepared.warnings) if prepared.warnings else "All enabled operations validated cleanly."
            self.diagnostics_label.setText(f"{active_count} active operation(s) · {notes}")
            self.diagnostics_label.setStyleSheet("color: #166534;" if not prepared.warnings else "color: #92400e;")
        except (ValueError, SportsShortsError) as exc:
            after_img = before_img
            self.diagnostics_label.setText(f"Validation check: {exc}")
            self.diagnostics_label.setStyleSheet("color: #991b1b;")

        self.preview_canvas.set_frames(
            before=before_img,
            after=after_img,
            safe_area_percent=self.composition_config.safe_area_percent,
            show_safe_area=self.safe_overlay_check.isChecked(),
        )

    def _open_visual_guide(self) -> None:
        from sports_shorts.ui.visual_guide_dialog import VisualGuideDialog

        VisualGuideDialog(initial_tab="motion", parent=self).exec()

    def _open_text_overlay_editor(self) -> None:
        from sports_shorts.ui.text_overlay_editor_dialog import TextOverlayEditorDialog

        current_plan = self._build_plan()
        dialog = TextOverlayEditorDialog(
            source=self.source,
            candidates=self.candidates,
            composition_config=self.composition_config,
            initial_plan=current_plan,
            allow_apply=True,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            updated_text_ops = [
                op for op in dialog.edit_plan.operations if isinstance(op, TextOverlayOperation)
            ]
            self._extra_text_overlays = [op for op in updated_text_ops if op.operation_id != "ui_title"]
            ui_title = next((op for op in updated_text_ops if op.operation_id == "ui_title"), None)
            if ui_title is not None:
                self.title_enabled.setChecked(ui_title.enabled)
                self.title_text_input.setText(ui_title.text)
                self.title_start_ms.setValue(ui_title.timeline_start_ms)
                self.title_end_ms.setValue(ui_title.timeline_end_ms)
                self.title_font_size.setValue(ui_title.font_size)
                self.title_color_input.setText(ui_title.text_color)
                self.title_stroke_spin.setValue(ui_title.stroke_width)
                self.title_x_spin.setValue((ui_title.anchor_x or 0.5) * 100.0)
                self.title_y_spin.setValue((ui_title.anchor_y or 0.12) * 100.0)
            else:
                self.title_enabled.setChecked(False)
            self._refresh_preview()

    def _accept_plan(self) -> None:
        try:
            plan = self._build_plan()
            _, out_w, out_h = self._compose_before_frame()
            stub = self._preview_composition_stub(out_w, out_h)
            prepare_composition_edits(
                self.source,
                stub,
                plan,
                candidates_by_id={c.candidate_id: c for c in self.candidates},
            )
        except (ValueError, SportsShortsError) as exc:
            QMessageBox.warning(self, "Check editing settings", str(exc))
            return
        self.edit_plan = plan
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        self.accept()

    def reject(self) -> None:
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        event.accept()


def _clock(milliseconds: int) -> str:
    seconds, remainder = divmod(max(0, milliseconds), 1_000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}.{remainder // 100:01d}"
