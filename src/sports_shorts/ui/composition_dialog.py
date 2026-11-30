"""Live crop-boundary preview, sport policies, scoreboard protection, and manual keyframe controls."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from sports_shorts.clips.models import ClipSegment
from sports_shorts.composition.geometry import CropBox
from sports_shorts.composition.models import (
    AspectRatio,
    BackgroundStyle,
    CompositionConfig,
    CropKeyframe,
    FallbackBehavior,
    FramingMode,
    NormalizedRect,
    TrackingResult,
)
from sports_shorts.composition.policies import POLICIES, apply_policy_defaults, policy_for
from sports_shorts.composition.service import CompositionService
from sports_shorts.core.i18n import translate_widget_tree
from sports_shorts.highlights.models import HighlightCandidate, Sport
from sports_shorts.media.models import MediaSource


class CropPreviewCanvas(QWidget):
    focus_selected = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(520, 290)
        self.setStyleSheet("background: #111827;")
        self.image = QImage()
        self.source_width = 1
        self.source_height = 1
        self.box: CropBox | None = None
        self.effective_mode: str = "fit"
        self.safe_area_percent = 8
        self.show_safe_area = True
        self.protected_region: NormalizedRect | None = None
        self.framing_mode = FramingMode.FIT_BACKGROUND
        self.confidence: float | None = None
        self.fallback_active = False
        self.fallback_reason = ""
        self.interactive_focus = False
        self._dragging_focus = False
        self._last_image_rect = QRectF()

    def set_source_dimensions(self, width: int, height: int) -> None:
        if width > 0 and height > 0:
            self.source_width = width
            self.source_height = height
            self.update()

    def set_frame(self, frame: QVideoFrame) -> None:
        image = frame.toImage()
        if not image.isNull():
            self.source_width = image.width()
            self.source_height = image.height()
            # Keep display proxy <= 1280x720 so 4K video previews never stall the GUI thread.
            if image.width() > 1280 or image.height() > 720:
                self.image = image.scaled(1280, 720, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            else:
                self.image = image
            self.update()

    def set_image(self, image: QImage) -> None:
        if not image.isNull():
            self.source_width = image.width()
            self.source_height = image.height()
            if image.width() > 1280 or image.height() > 720:
                self.image = image.scaled(1280, 720, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            else:
                self.image = image
            self.update()

    def configure(
        self,
        box: CropBox | None,
        effective_mode: str,
        mode: FramingMode,
        safe_area_percent: int,
        show_safe_area: bool,
        protected_region: NormalizedRect | None,
        confidence: float | None,
        fallback_active: bool = False,
        fallback_reason: str = "",
    ) -> None:
        self.box = box
        self.effective_mode = effective_mode
        self.framing_mode = mode
        self.safe_area_percent = safe_area_percent
        self.show_safe_area = show_safe_area
        self.protected_region = protected_region
        self.confidence = confidence
        self.fallback_active = fallback_active
        self.fallback_reason = fallback_reason
        self.update()

    def _emit_focus_for_position(self, pos: QPointF) -> None:
        rect = self._last_image_rect
        if rect.width() <= 0 or rect.height() <= 0:
            return
        norm_x = max(0.0, min(1.0, (pos.x() - rect.left()) / rect.width()))
        norm_y = max(0.0, min(1.0, (pos.y() - rect.top()) / rect.height()))
        self.focus_selected.emit(norm_x, norm_y)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt virtual method name
        if self.interactive_focus and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_focus = True
            self._emit_focus_for_position(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt virtual method name
        if self._dragging_focus and self.interactive_focus:
            self._emit_focus_for_position(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt virtual method name
        if self._dragging_focus and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_focus = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt virtual method name
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111827"))
        if self.image.isNull():
            painter.setPen(QColor("#d1d5db"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Waiting for source preview…")
            return

        scaled = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        image_rect = QRectF(
            (self.width() - scaled.width()) / 2,
            (self.height() - scaled.height()) / 2,
            scaled.width(),
            scaled.height(),
        )
        self._last_image_rect = image_rect
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(image_rect, self.image)

        if self.effective_mode not in {"crop", "court_fit"} or self.box is None:
            crop_rect = image_rect
        else:
            crop_rect = QRectF(
                image_rect.left() + image_rect.width() * self.box.x / self.source_width,
                image_rect.top() + image_rect.height() * self.box.y / self.source_height,
                image_rect.width() * self.box.width / self.source_width,
                image_rect.height() * self.box.height / self.source_height,
            )
            shade = QColor(0, 0, 0, 125)
            painter.fillRect(
                QRectF(image_rect.left(), image_rect.top(), image_rect.width(), crop_rect.top() - image_rect.top()),
                shade,
            )
            painter.fillRect(
                QRectF(image_rect.left(), crop_rect.bottom(), image_rect.width(), image_rect.bottom() - crop_rect.bottom()),
                shade,
            )
            painter.fillRect(
                QRectF(image_rect.left(), crop_rect.top(), crop_rect.left() - image_rect.left(), crop_rect.height()),
                shade,
            )
            painter.fillRect(
                QRectF(crop_rect.right(), crop_rect.top(), image_rect.right() - crop_rect.right(), crop_rect.height()),
                shade,
            )

        painter.setPen(QPen(QColor("#facc15"), 2, Qt.PenStyle.SolidLine))
        painter.drawRect(crop_rect)

        if self.show_safe_area and self.safe_area_percent > 0:
            inset_x = crop_rect.width() * self.safe_area_percent / 100
            inset_y = crop_rect.height() * self.safe_area_percent / 100
            safe_rect = crop_rect.adjusted(inset_x, inset_y, -inset_x, -inset_y)
            painter.setPen(QPen(QColor("#67e8f9"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(safe_rect)

        if self.protected_region is not None:
            region = QRectF(
                image_rect.left() + image_rect.width() * self.protected_region.left,
                image_rect.top() + image_rect.height() * self.protected_region.top,
                image_rect.width() * self.protected_region.width,
                image_rect.height() * self.protected_region.height,
            )
            painter.setPen(QPen(QColor("#4ade80"), 2, Qt.PenStyle.DotLine))
            painter.drawRect(region)

        mode_name = self.framing_mode.value.replace("_", " ")
        parts = [mode_name]
        if self.effective_mode == "fit":
            parts.append("full frame fit")
        elif self.effective_mode == "court_fit":
            parts.append("zoomed full court (62%)")
        if self.confidence is not None:
            parts.append(f"tracking {self.confidence:.0%}")
        if self.fallback_active:
            parts.append("FALLBACK")
        badge = " · ".join(parts)
        badge_rect = QRectF(8, 8, min(self.width() - 16, max(240, len(badge) * 8)), 24)
        painter.fillRect(badge_rect, QColor(17, 24, 39, 190))
        painter.setPen(QColor("#fde047") if self.fallback_active else QColor("#ffffff"))
        painter.drawText(badge_rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, badge)


class TrackingPreviewWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        source: MediaSource,
        candidate: HighlightCandidate,
        config: CompositionConfig,
        service: CompositionService | None = None,
    ) -> None:
        super().__init__()
        self.source = source
        self.candidate = candidate
        self.config = config
        self.service = service or CompositionService()
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            segment = ClipSegment(
                self.candidate.source_id,
                self.candidate.start_ms,
                self.candidate.end_ms,
                0,
                self.candidate.candidate_id,
            )
            result = self.service.preview_track(
                self.source,
                segment,
                self.config,
                sport=self.config.sport_policy or self.candidate.sport,
                cancel_event=self.cancel_event,
            )
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.succeeded.emit(result)


class CompositionDialog(QDialog):
    def __init__(
        self,
        source: MediaSource,
        candidates: list[HighlightCandidate],
        initial_config: CompositionConfig,
        parent: QWidget | None = None,
        composition_service: CompositionService | None = None,
    ) -> None:
        super().__init__(parent)
        self.source = source
        self.candidates = list(candidates)
        self._candidate_by_id = {item.candidate_id: item for item in candidates}
        self.initial_config = initial_config
        self.composition_config = initial_config
        self.composition_service = composition_service or CompositionService()
        self._tracking_result: TrackingResult | None = None
        self._tracking_worker: TrackingPreviewWorker | None = None
        self._dragging = False
        self._manual_preview_override: tuple[float, float] | None = None
        self._last_transform: dict[str, object] | None = None
        self._last_framing_mode: FramingMode = initial_config.framing_mode

        default_sport = initial_config.sport_policy or (candidates[0].sport if candidates else Sport.GENERAL)

        self.setWindowTitle("Vertical Composition Preview")
        self.resize(1120, 880)
        root = QVBoxLayout(self)
        root.addWidget(
            QLabel(
                "Yellow: crop boundary · cyan dashed: title/caption safe area · "
                "green dotted: protected scoreboard region (click/drag canvas in Manual mode)"
            )
        )
        self.preview = CropPreviewCanvas(self)
        if source.metadata:
            self.preview.set_source_dimensions(source.metadata.width, source.metadata.height)
        self.preview.focus_selected.connect(self._canvas_focus_selected)
        root.addWidget(self.preview, 2)

        preview_controls = QHBoxLayout()
        self.candidate_combo = QComboBox()
        for candidate in self.candidates:
            self.candidate_combo.addItem(
                f"{_clock(candidate.start_ms)}–{_clock(candidate.end_ms)} · {candidate.candidate_id[:8]}",
                candidate.candidate_id,
            )
        self.candidate_combo.currentIndexChanged.connect(self._candidate_changed)
        preview_controls.addWidget(QLabel("Preview highlight"))
        preview_controls.addWidget(self.candidate_combo)
        self.play_button = QPushButton("Play source")
        self.play_button.clicked.connect(self._toggle_play)
        preview_controls.addWidget(self.play_button)
        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.sliderPressed.connect(self._slider_pressed)
        self.position_slider.sliderReleased.connect(self._slider_released)
        self.position_slider.valueChanged.connect(self._position_changed)
        preview_controls.addWidget(self.position_slider, 1)
        self.position_label = QLabel("00:00.0")
        preview_controls.addWidget(self.position_label)
        root.addLayout(preview_controls)

        self.preview_player = QMediaPlayer(self)
        self.preview_audio = QAudioOutput(self)
        self.preview_audio.setVolume(0.0)
        self.video_sink = QVideoSink(self)
        self.preview_player.setAudioOutput(self.preview_audio)
        self.preview_player.setVideoSink(self.video_sink)
        self.video_sink.videoFrameChanged.connect(self.preview.set_frame)
        self.preview_player.positionChanged.connect(self._player_position_changed)
        self.preview_player.playbackStateChanged.connect(self._playback_state_changed)
        self.preview_player.mediaStatusChanged.connect(self._media_status_changed)
        if source.local_path and Path(source.local_path).is_file():
            self.preview_player.setSource(QUrl.fromLocalFile(source.local_path))

        settings_row = QHBoxLayout()

        left_group = QGroupBox("Framing & Sport Policy")
        composition_form = QFormLayout(left_group)

        self.aspect_combo = QComboBox()
        for label, aspect in (
            ("9:16 vertical (Shorts)", AspectRatio.VERTICAL),
            ("16:9 landscape", AspectRatio.LANDSCAPE),
            ("1:1 square", AspectRatio.SQUARE),
            ("Source ratio", AspectRatio.SOURCE),
        ):
            self.aspect_combo.addItem(label, aspect.value)
        self.aspect_combo.setCurrentIndex(self.aspect_combo.findData(initial_config.aspect_ratio.value))
        self.aspect_combo.currentIndexChanged.connect(self._refresh_preview)
        composition_form.addRow("Aspect ratio", self.aspect_combo)

        self.mode_combo = QComboBox()
        for label, mode in (
            ("Smart tracking", FramingMode.SMART_TRACK),
            ("Center crop", FramingMode.CENTER_CROP),
            ("Court fit (zoomed full court)", FramingMode.COURT_FIT),
            ("Fit with background", FramingMode.FIT_BACKGROUND),
            ("Broadcast-aware crop", FramingMode.BROADCAST_AWARE),
            ("Manual keyframes", FramingMode.MANUAL),
        ):
            self.mode_combo.addItem(label, mode.value)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(initial_config.framing_mode.value))
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        composition_form.addRow("Framing mode", self.mode_combo)

        policy_row = QHBoxLayout()
        self.sport_combo = QComboBox()
        for policy in POLICIES.values():
            self.sport_combo.addItem(policy.display_name, policy.sport.value)
        self.sport_combo.setCurrentIndex(self.sport_combo.findData(default_sport.value))
        self.sport_combo.currentIndexChanged.connect(self._sport_policy_changed)
        policy_row.addWidget(self.sport_combo, 1)
        self.apply_policy_button = QPushButton("Apply sport defaults")
        self.apply_policy_button.clicked.connect(self._apply_sport_defaults)
        policy_row.addWidget(self.apply_policy_button)
        composition_form.addRow("Sport policy", policy_row)

        self.policy_guidance_label = QLabel()
        self.policy_guidance_label.setWordWrap(True)
        self.policy_guidance_label.setStyleSheet("color: #6b7280;")
        composition_form.addRow("", self.policy_guidance_label)

        self.fallback_combo = QComboBox()
        for label, fallback in (
            ("Center crop", FallbackBehavior.CENTER_CROP),
            ("Court fit (zoomed full court)", FallbackBehavior.COURT_FIT),
            ("Fit with background (full frame)", FallbackBehavior.FIT_BACKGROUND),
        ):
            self.fallback_combo.addItem(label, fallback.value)
        self.fallback_combo.setCurrentIndex(self.fallback_combo.findData(initial_config.low_confidence_fallback.value))
        self.fallback_combo.currentIndexChanged.connect(self._mode_changed)
        composition_form.addRow("Low-confidence fallback", self.fallback_combo)

        self.background_combo = QComboBox()
        for label, style in (("Blur fill", BackgroundStyle.BLUR), ("Solid black", BackgroundStyle.SOLID)):
            self.background_combo.addItem(label, style.value)
        self.background_combo.setCurrentIndex(self.background_combo.findData(initial_config.background_style.value))
        self.background_combo.currentIndexChanged.connect(self._refresh_preview)
        composition_form.addRow("Fit background", self.background_combo)

        safe_row = QHBoxLayout()
        self.show_safe_area_checkbox = QCheckBox("Overlay")
        self.show_safe_area_checkbox.setChecked(initial_config.show_safe_area)
        self.show_safe_area_checkbox.toggled.connect(self._refresh_preview)
        self.safe_area = QSpinBox()
        self.safe_area.setRange(0, 20)
        self.safe_area.setSuffix(" %")
        self.safe_area.setValue(initial_config.safe_area_percent)
        self.safe_area.valueChanged.connect(self._refresh_preview)
        safe_row.addWidget(self.show_safe_area_checkbox)
        safe_row.addWidget(self.safe_area)
        composition_form.addRow("Safe area inset", safe_row)

        tracking_params = QHBoxLayout()
        self.look_ahead_spin = QSpinBox()
        self.look_ahead_spin.setRange(0, 5_000)
        self.look_ahead_spin.setSingleStep(100)
        self.look_ahead_spin.setSuffix(" ms")
        self.look_ahead_spin.setValue(initial_config.look_ahead_ms)
        self.max_speed_spin = QDoubleSpinBox()
        self.max_speed_spin.setRange(0.05, 2.0)
        self.max_speed_spin.setDecimals(2)
        self.max_speed_spin.setSingleStep(0.05)
        self.max_speed_spin.setSuffix(" w/s")
        self.max_speed_spin.setValue(initial_config.max_movement_per_second)
        self.confidence_spin = QSpinBox()
        self.confidence_spin.setRange(0, 100)
        self.confidence_spin.setSuffix(" %")
        self.confidence_spin.setValue(round(initial_config.confidence_threshold * 100))
        tracking_params.addWidget(QLabel("Look-ahead"))
        tracking_params.addWidget(self.look_ahead_spin)
        tracking_params.addWidget(QLabel("Max pan"))
        tracking_params.addWidget(self.max_speed_spin)
        tracking_params.addWidget(QLabel("Min conf"))
        tracking_params.addWidget(self.confidence_spin)
        composition_form.addRow("Motion limits", tracking_params)

        settings_row.addWidget(left_group, 1)

        right_column = QVBoxLayout()

        manual_group = QGroupBox("Manual focus & keyframes")
        manual_layout = QVBoxLayout(manual_group)
        focus_row = QHBoxLayout()
        self.center_x = self._percent_spin(50.0)
        self.center_y = self._percent_spin(50.0)
        self.center_x.valueChanged.connect(self._manual_focus_changed)
        self.center_y.valueChanged.connect(self._manual_focus_changed)
        focus_row.addWidget(QLabel("Focus X"))
        focus_row.addWidget(self.center_x)
        focus_row.addWidget(QLabel("Y"))
        focus_row.addWidget(self.center_y)
        manual_layout.addLayout(focus_row)

        keyframe_buttons = QHBoxLayout()
        self.keyframe_button = QPushButton("Set keyframe")
        self.keyframe_button.clicked.connect(self._set_keyframe)
        self.delete_keyframe_button = QPushButton("Delete")
        self.delete_keyframe_button.clicked.connect(self._delete_selected_keyframe)
        self.clear_keyframes_button = QPushButton("Clear")
        self.clear_keyframes_button.clicked.connect(self._clear_keyframes)
        self.convert_track_button = QPushButton("Track → Manual")
        self.convert_track_button.setToolTip("Copy analyzed smart-tracking path into editable manual keyframes.")
        self.convert_track_button.setEnabled(False)
        self.convert_track_button.clicked.connect(self._convert_track_to_manual)
        keyframe_buttons.addWidget(self.keyframe_button)
        keyframe_buttons.addWidget(self.delete_keyframe_button)
        keyframe_buttons.addWidget(self.clear_keyframes_button)
        keyframe_buttons.addWidget(self.convert_track_button)
        manual_layout.addLayout(keyframe_buttons)

        self.keyframe_list = QListWidget()
        self.keyframe_list.setMaximumHeight(96)
        self.keyframe_list.currentItemChanged.connect(self._keyframe_selected)
        manual_layout.addWidget(self.keyframe_list)
        self._populate_keyframes(initial_config.manual_keyframes)
        right_column.addWidget(manual_group)

        protected_group = QGroupBox("Broadcast / scoreboard region protection")
        protected_layout = QVBoxLayout(protected_group)
        protect_checks = QHBoxLayout()
        self.protect_checkbox = QCheckBox("Manual protected region")
        self.protect_checkbox.setChecked(initial_config.protected_region is not None)
        self.protect_checkbox.toggled.connect(self._refresh_preview)
        self.auto_scoreboard_checkbox = QCheckBox("Auto-detect static scoreboard")
        self.auto_scoreboard_checkbox.setChecked(
            initial_config.auto_detect_scoreboard or initial_config.framing_mode is FramingMode.BROADCAST_AWARE
        )
        self.auto_scoreboard_checkbox.toggled.connect(self._refresh_preview)
        protect_checks.addWidget(self.protect_checkbox)
        protect_checks.addWidget(self.auto_scoreboard_checkbox)
        protected_layout.addLayout(protect_checks)

        bounds_row = QHBoxLayout()
        region = initial_config.protected_region or NormalizedRect(0.02, 0.02, 0.24, 0.15)
        self.region_left = self._percent_spin(region.left * 100)
        self.region_top = self._percent_spin(region.top * 100)
        self.region_right = self._percent_spin(region.right * 100)
        self.region_bottom = self._percent_spin(region.bottom * 100)
        for label, control in (
            ("L", self.region_left),
            ("T", self.region_top),
            ("R", self.region_right),
            ("B", self.region_bottom),
        ):
            bounds_row.addWidget(QLabel(label))
            bounds_row.addWidget(control)
            control.valueChanged.connect(self._refresh_preview)
        protected_layout.addLayout(bounds_row)
        right_column.addWidget(protected_group)

        settings_row.addLayout(right_column, 1)
        root.addLayout(settings_row)

        tracking_row = QHBoxLayout()
        self.track_button = QPushButton("Analyze tracking & scoreboard")
        self.track_button.clicked.connect(self._start_tracking_preview)
        tracking_row.addWidget(self.track_button)
        self.confidence_bar = QProgressBar()
        self.confidence_bar.setRange(0, 100)
        self.confidence_bar.setValue(0)
        self.confidence_bar.setMaximumWidth(140)
        self.confidence_bar.setFormat("Conf: %p%")
        tracking_row.addWidget(self.confidence_bar)
        self.confidence_label = QLabel(
            "Smart tracking uses local motion clustering; low confidence applies your fallback policy."
        )
        self.confidence_label.setWordWrap(True)
        tracking_row.addWidget(self.confidence_label, 1)
        root.addLayout(tracking_row)

        buttons = QHBoxLayout()
        self.guide_button = QPushButton("? Visual Guide")
        self.guide_button.clicked.connect(self._open_visual_guide)
        buttons.addWidget(self.guide_button)
        buttons.addStretch(1)
        self.save_button = QPushButton("Apply composition")
        self.save_button.clicked.connect(self._accept_config)
        self.close_button = QPushButton("Cancel")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.close_button)
        root.addLayout(buttons)

        self._sport_policy_changed()
        if self.candidates:
            self._select_candidate(self.candidates[0])
        translate_widget_tree(self)
        self._mode_changed()

    @staticmethod
    def _percent_spin(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 100.0)
        spin.setDecimals(1)
        spin.setSingleStep(1.0)
        spin.setSuffix(" %")
        spin.setValue(value)
        return spin

    def _current_sport(self) -> Sport:
        return Sport(self.sport_combo.currentData())

    def _sport_policy_changed(self, *_args) -> None:
        policy = policy_for(self._current_sport())
        self.policy_guidance_label.setText(policy.guidance)
        self._refresh_preview()

    def _apply_sport_defaults(self) -> None:
        updated = apply_policy_defaults(self._config_safe(), self._current_sport())
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(updated.framing_mode.value))
        self.fallback_combo.setCurrentIndex(self.fallback_combo.findData(updated.low_confidence_fallback.value))
        self.look_ahead_spin.setValue(updated.look_ahead_ms)
        self.max_speed_spin.setValue(updated.max_movement_per_second)
        self.confidence_spin.setValue(round(updated.confidence_threshold * 100))
        self._refresh_preview()

    def _select_candidate(self, candidate: HighlightCandidate) -> None:
        self._tracking_result = None
        self.convert_track_button.setEnabled(False)
        self.confidence_bar.setValue(0)
        self.position_slider.blockSignals(True)
        self.position_slider.setRange(candidate.start_ms, candidate.end_ms)
        self.position_slider.setValue(candidate.start_ms)
        self.position_slider.blockSignals(False)
        self.preview_player.setPosition(candidate.start_ms)
        self._refresh_preview()

    def _candidate_changed(self, *_args) -> None:
        candidate = self._candidate_by_id.get(self.candidate_combo.currentData())
        if candidate:
            self._select_candidate(candidate)

    def _current_candidate(self) -> HighlightCandidate | None:
        return self._candidate_by_id.get(self.candidate_combo.currentData())

    def _current_timestamp_ms(self) -> int:
        if self.position_slider.maximum() > self.position_slider.minimum():
            return self.position_slider.value()
        return self.preview_player.position()

    def _keyframes_from_list(self) -> tuple[CropKeyframe, ...]:
        return tuple(
            sorted(
                (
                    CropKeyframe(
                        int(item.data(Qt.ItemDataRole.UserRole)),
                        float(item.data(Qt.ItemDataRole.UserRole + 1)),
                        float(item.data(Qt.ItemDataRole.UserRole + 2)),
                    )
                    for index in range(self.keyframe_list.count())
                    if (item := self.keyframe_list.item(index)) is not None
                ),
                key=lambda point: point.timestamp_ms,
            )
        )

    def _config(self) -> CompositionConfig:
        keyframes = self._keyframes_from_list()
        protected = None
        if self.protect_checkbox.isChecked():
            protected = NormalizedRect(
                self.region_left.value() / 100,
                self.region_top.value() / 100,
                self.region_right.value() / 100,
                self.region_bottom.value() / 100,
            )
        mode = FramingMode(self.mode_combo.currentData())
        return CompositionConfig(
            aspect_ratio=AspectRatio(self.aspect_combo.currentData()),
            framing_mode=mode,
            background_style=BackgroundStyle(self.background_combo.currentData()),
            safe_area_percent=self.safe_area.value(),
            show_safe_area=self.show_safe_area_checkbox.isChecked(),
            manual_keyframes=keyframes,
            protected_region=protected,
            auto_detect_scoreboard=self.auto_scoreboard_checkbox.isChecked() or mode is FramingMode.BROADCAST_AWARE,
            low_confidence_fallback=FallbackBehavior(self.fallback_combo.currentData()),
            sport_policy=self._current_sport(),
            look_ahead_ms=self.look_ahead_spin.value(),
            max_movement_per_second=round(self.max_speed_spin.value(), 4),
            confidence_threshold=round(self.confidence_spin.value() / 100, 4),
            deadzone=self.initial_config.deadzone,
            tracking_sample_rate_hz=max(
                self.initial_config.tracking_sample_rate_hz,
                policy_for(self._current_sport()).sample_rate_hz,
            ),
            output_width=self.initial_config.output_width,
        )

    def _config_safe(self) -> CompositionConfig:
        try:
            return self._config()
        except ValueError:
            return self.initial_config

    def _mode_changed(self, *_args) -> None:
        mode = FramingMode(self.mode_combo.currentData())
        previous_mode = self._last_framing_mode
        self._last_framing_mode = mode
        if (
            previous_mode in {FramingMode.FIT_BACKGROUND, FramingMode.COURT_FIT}
            and mode is FramingMode.SMART_TRACK
        ):
            # Switching from a letterbox mode to 9:16 close-up Smart Tracking must NOT secretly
            # fall back to full-frame letterbox (e.g. left over from Clean Professional style).
            center_idx = self.fallback_combo.findData(FallbackBehavior.CENTER_CROP.value)
            if center_idx >= 0:
                self.fallback_combo.blockSignals(True)
                self.fallback_combo.setCurrentIndex(center_idx)
                self.fallback_combo.blockSignals(False)
            policy = policy_for(self._current_sport())
            if policy.shuttle_tracking:
                self.look_ahead_spin.setValue(policy.look_ahead_ms)
                self.max_speed_spin.setValue(policy.max_movement_per_second)
                self.confidence_spin.setValue(round(policy.confidence_threshold * 100))
        fallback = FallbackBehavior(self.fallback_combo.currentData())
        tracking_mode = mode in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE}
        manual_mode = mode is FramingMode.MANUAL
        self.track_button.setEnabled(tracking_mode)
        self.look_ahead_spin.setEnabled(tracking_mode)
        self.max_speed_spin.setEnabled(tracking_mode)
        self.confidence_spin.setEnabled(tracking_mode)
        self.fallback_combo.setEnabled(tracking_mode)
        if mode is FramingMode.BROADCAST_AWARE:
            self.auto_scoreboard_checkbox.setChecked(True)
        self.center_x.setEnabled(manual_mode)
        self.center_y.setEnabled(manual_mode)
        self.keyframe_button.setEnabled(manual_mode)
        self.delete_keyframe_button.setEnabled(manual_mode)
        self.clear_keyframes_button.setEnabled(manual_mode)
        self.keyframe_list.setEnabled(manual_mode)
        self.preview.interactive_focus = manual_mode
        self.background_combo.setEnabled(
            mode in {FramingMode.FIT_BACKGROUND, FramingMode.COURT_FIT}
            or (tracking_mode and fallback in {FallbackBehavior.FIT_BACKGROUND, FallbackBehavior.COURT_FIT})
        )
        self._refresh_preview()

    def _manual_focus_changed(self, *_args) -> None:
        self._manual_preview_override = (self.center_x.value() / 100.0, self.center_y.value() / 100.0)
        self._refresh_preview()

    def _canvas_focus_selected(self, norm_x: float, norm_y: float) -> None:
        self.center_x.blockSignals(True)
        self.center_y.blockSignals(True)
        self.center_x.setValue(round(norm_x * 100.0, 1))
        self.center_y.setValue(round(norm_y * 100.0, 1))
        self.center_x.blockSignals(False)
        self.center_y.blockSignals(False)
        self._manual_preview_override = (self.center_x.value() / 100.0, self.center_y.value() / 100.0)
        self._refresh_preview()

    def _refresh_preview(self, *_args) -> None:
        if not self.source.metadata:
            return
        try:
            config = self._config()
        except ValueError:
            return
        candidate = self._current_candidate()
        timestamp = self._current_timestamp_ms()
        segment = (
            ClipSegment(
                candidate.source_id,
                candidate.start_ms,
                candidate.end_ms,
                0,
                candidate.candidate_id,
            )
            if candidate is not None
            else ClipSegment(
                self.source.source_id,
                0,
                max(1, self.source.metadata.duration_ms),
                0,
                None,
            )
        )

        effective_config = config
        if config.framing_mode is FramingMode.MANUAL and self._manual_preview_override is not None:
            override_x, override_y = self._manual_preview_override
            merged = {item.timestamp_ms: item for item in config.manual_keyframes}
            merged[timestamp] = CropKeyframe(timestamp, override_x, override_y)
            effective_config = replace(
                config,
                manual_keyframes=tuple(merged[key] for key in sorted(merged)),
            )

        transform = self.composition_service.plan_segment_transform_from_tracking(
            source_width=self.source.metadata.width,
            source_height=self.source.metadata.height,
            segment=segment,
            config=effective_config,
            sport=self._current_sport(),
            tracking=self._tracking_result,
        )
        # In tracking modes before the user clicks "Analyze", show center preview crop rather than
        # locking the preview into fallback fit unless tracking has actually returned a fallback.
        if (
            config.framing_mode in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE}
            and self._tracking_result is None
            and transform.get("fallback_reason") == "Tracking was not run."
        ):
            preview_config = replace(effective_config, framing_mode=FramingMode.CENTER_CROP)
            transform = self.composition_service.plan_segment_transform_from_tracking(
                source_width=self.source.metadata.width,
                source_height=self.source.metadata.height,
                segment=segment,
                config=preview_config,
                sport=self._current_sport(),
                tracking=None,
            )

        self._last_transform = transform
        effective_mode, box = self.composition_service.evaluate_preview(transform, segment, timestamp)
        protected_dict = transform.get("protected_region")
        protected_region = (
            NormalizedRect(**protected_dict) if isinstance(protected_dict, dict) else config.protected_region
        )
        confidence = self._tracking_result.mean_confidence if self._tracking_result else None
        fallback_active = bool(transform.get("tracking_fallback"))
        fallback_reason = str(transform.get("fallback_reason") or "")
        self.preview.configure(
            box=box,
            effective_mode=effective_mode,
            mode=config.framing_mode,
            safe_area_percent=config.safe_area_percent,
            show_safe_area=config.show_safe_area,
            protected_region=protected_region,
            confidence=confidence,
            fallback_active=fallback_active,
            fallback_reason=fallback_reason,
        )
        self.position_label.setText(_clock(timestamp))

    def _set_keyframe(self) -> None:
        timestamp = self._current_timestamp_ms()
        point = CropKeyframe(timestamp, self.center_x.value() / 100.0, self.center_y.value() / 100.0)
        existing_index = next(
            (
                index
                for index in range(self.keyframe_list.count())
                if self.keyframe_list.item(index).data(Qt.ItemDataRole.UserRole) == timestamp
            ),
            None,
        )
        if existing_index is not None:
            self.keyframe_list.takeItem(existing_index)
        self._append_keyframe_item(point)
        self._sort_keyframe_list()
        self._manual_preview_override = None
        self._refresh_preview()

    def _delete_selected_keyframe(self) -> None:
        row = self.keyframe_list.currentRow()
        if row >= 0:
            self.keyframe_list.takeItem(row)
            self._manual_preview_override = None
            self._refresh_preview()

    def _clear_keyframes(self) -> None:
        self.keyframe_list.clear()
        self._manual_preview_override = None
        self._refresh_preview()

    def _convert_track_to_manual(self) -> None:
        if self._tracking_result is None or not self._tracking_result.points:
            return
        keyframes = tuple(
            CropKeyframe(point.timestamp_ms, round(point.center_x, 4), round(point.center_y, 4))
            for point in self._tracking_result.points
        )
        self._populate_keyframes(keyframes)
        self._manual_preview_override = None
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(FramingMode.MANUAL.value))
        self.confidence_label.setText(
            f"Copied {len(keyframes)} tracking points into editable manual keyframes. Adjust any timestamp and click Set keyframe."
        )

    def _append_keyframe_item(self, point: CropKeyframe) -> None:
        item = QListWidgetItem(f"{_clock(point.timestamp_ms)} · X {point.center_x:.0%} · Y {point.center_y:.0%}")
        item.setData(Qt.ItemDataRole.UserRole, point.timestamp_ms)
        item.setData(Qt.ItemDataRole.UserRole + 1, point.center_x)
        item.setData(Qt.ItemDataRole.UserRole + 2, point.center_y)
        self.keyframe_list.addItem(item)

    def _sort_keyframe_list(self) -> None:
        ordered = self._keyframes_from_list()
        self._populate_keyframes(ordered)

    def _populate_keyframes(self, keyframes: tuple[CropKeyframe, ...]) -> None:
        self.keyframe_list.blockSignals(True)
        self.keyframe_list.clear()
        for point in keyframes:
            self._append_keyframe_item(point)
        self.keyframe_list.blockSignals(False)

    def _keyframe_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        self.center_x.blockSignals(True)
        self.center_y.blockSignals(True)
        self.center_x.setValue(float(current.data(Qt.ItemDataRole.UserRole + 1)) * 100)
        self.center_y.setValue(float(current.data(Qt.ItemDataRole.UserRole + 2)) * 100)
        self.center_x.blockSignals(False)
        self.center_y.blockSignals(False)
        self._manual_preview_override = None
        timestamp = int(current.data(Qt.ItemDataRole.UserRole))
        self.position_slider.blockSignals(True)
        self.position_slider.setValue(timestamp)
        self.position_slider.blockSignals(False)
        self.preview_player.setPosition(timestamp)
        self._refresh_preview()

    def _start_tracking_preview(self) -> None:
        if self._tracking_worker is not None:
            return
        candidate = self._current_candidate()
        if candidate is None:
            return
        try:
            config = self._config()
        except ValueError as exc:
            QMessageBox.warning(self, "Check protected region", str(exc))
            return
        self.track_button.setEnabled(False)
        self.confidence_label.setText("Sampling motion clusters and checking for static scoreboards…")
        self._tracking_worker = TrackingPreviewWorker(
            self.source,
            candidate,
            config,
            service=self.composition_service,
        )
        self._tracking_worker.succeeded.connect(self._tracking_succeeded)
        self._tracking_worker.failed.connect(self._tracking_failed)
        self._tracking_worker.finished.connect(self._tracking_finished)
        self._tracking_worker.start()

    def _tracking_succeeded(self, result: TrackingResult) -> None:
        self._tracking_result = result
        self.confidence_bar.setValue(round(result.mean_confidence * 100))
        self.convert_track_button.setEnabled(bool(result.points))
        parts = [f"Mean confidence: {result.mean_confidence:.0%}."]
        if result.used_fallback:
            parts.append(result.fallback_reason)
        else:
            parts.append("Motion path ready; crop movement is smoothed and velocity-limited.")
        if result.detected_regions:
            top = result.detected_regions[0]
            parts.append(f"Detected {top.label} ({top.confidence:.0%}).")
            if not self.protect_checkbox.isChecked():
                self.region_left.blockSignals(True)
                self.region_top.blockSignals(True)
                self.region_right.blockSignals(True)
                self.region_bottom.blockSignals(True)
                self.region_left.setValue(round(top.rect.left * 100, 1))
                self.region_top.setValue(round(top.rect.top * 100, 1))
                self.region_right.setValue(round(top.rect.right * 100, 1))
                self.region_bottom.setValue(round(top.rect.bottom * 100, 1))
                self.region_left.blockSignals(False)
                self.region_top.blockSignals(False)
                self.region_right.blockSignals(False)
                self.region_bottom.blockSignals(False)
        self.confidence_label.setText(" ".join(parts))
        self._refresh_preview()

    def _tracking_failed(self, message: str) -> None:
        self.confidence_label.setText(f"Tracking preview failed: {message}")

    def _tracking_finished(self) -> None:
        worker = self._tracking_worker
        self._tracking_worker = None
        mode = FramingMode(self.mode_combo.currentData())
        self.track_button.setEnabled(mode in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE})
        if worker:
            worker.deleteLater()

    def _toggle_play(self) -> None:
        if self.preview_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.preview_player.pause()
        else:
            self.preview_player.play()

    def _playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_button.setText("Pause source" if state == QMediaPlayer.PlaybackState.PlayingState else "Play source")

    def _slider_pressed(self) -> None:
        self._dragging = True

    def _slider_released(self) -> None:
        self.preview_player.setPosition(self.position_slider.value())
        self._dragging = False
        self._refresh_preview()

    def _position_changed(self, position_ms: int) -> None:
        if not self._dragging:
            self.preview_player.setPosition(position_ms)
        self._manual_preview_override = None
        self._refresh_preview()

    def _player_position_changed(self, position_ms: int) -> None:
        if not self._dragging:
            self.position_slider.blockSignals(True)
            self.position_slider.setValue(position_ms)
            self.position_slider.blockSignals(False)
        self.position_label.setText(_clock(position_ms))
        self._refresh_preview()

    def _media_status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.candidates:
            self.preview_player.setPosition(self.candidates[0].start_ms)

    def _open_visual_guide(self) -> None:
        from sports_shorts.ui.visual_guide_dialog import VisualGuideDialog

        VisualGuideDialog(initial_tab="framing", parent=self).exec()

    def _accept_config(self) -> None:
        # If the user positioned manual focus interactively without clicking Set keyframe,
        # commit that keyframe so rendered output matches the previewed crop.
        if (
            FramingMode(self.mode_combo.currentData()) is FramingMode.MANUAL
            and self._manual_preview_override is not None
            and self.keyframe_list.count() == 0
        ):
            self._set_keyframe()
        try:
            self.composition_config = self._config()
        except ValueError as exc:
            QMessageBox.warning(self, "Check composition settings", str(exc))
            return
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        self.accept()

    def reject(self) -> None:
        if self._tracking_worker is not None:
            self._tracking_worker.cancel()
            if not self._tracking_worker.wait(3_000):
                QMessageBox.information(
                    self,
                    "Tracking is finishing",
                    "Wait for the tracking preview to stop, then close this panel.",
                )
                return
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        if self._tracking_worker is not None:
            self._tracking_worker.cancel()
            if not self._tracking_worker.wait(3_000):
                event.ignore()
                return
        self.preview_player.stop()
        self.preview_player.setSource(QUrl())
        event.accept()


def _clock(milliseconds: int) -> str:
    seconds, remainder = divmod(max(0, milliseconds), 1_000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    prefix = f"{hours:02}:" if hours else ""
    return f"{prefix}{minutes:02}:{seconds:02}.{remainder // 100:01}"
