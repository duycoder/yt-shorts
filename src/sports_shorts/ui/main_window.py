"""Phase 1 project, media import, metadata, and source preview interface."""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
    QFileDialog,
)
from typing import Any

from sports_shorts.app.import_worker import ImportWorker
from sports_shorts.app.analysis_worker import AnalysisWorker
from sports_shorts.ui.clip_generation_dialog import ClipGenerationDialog
from sports_shorts.core.errors import AnalysisError, SportsShortsError
from sports_shorts.core.i18n import SUPPORTED_LANGUAGES, get_language, set_language, tr, translate_widget_tree
from sports_shorts.core.runtime_config import RuntimeSettingsStore
from sports_shorts.highlights.models import (
    AnalysisConfig,
    AnalysisRun,
    CandidateStatus,
    HighlightCandidate,
    Sensitivity,
    SignalEvidence,
    Sport,
)
from sports_shorts.highlights.profiles import PROFILES, profile_for
from sports_shorts.highlights.registry import SportRegistry, default_sport_registry
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.semantic_models import (
    CandidateSemanticLink,
    GenerationUiState,
    HighlightModeDescriptor,
    HighlightRequest,
    ModeAvailabilityStatus,
    OptionDescriptor,
    OptionType,
    SubjectType,
)
from sports_shorts.highlights.semantic_repository import SemanticHighlightRepository
from sports_shorts.highlights.semantic_selector import persist_semantic_selection_run, validate_highlight_request
from sports_shorts.highlights.service import AnalysisResult, HighlightAnalysisService, new_manual_run
from sports_shorts.media.models import MediaMetadata, MediaSource
from sports_shorts.media.probe import discover_toolchain
from sports_shorts.media.source_adapters.authorized_url import UnavailableAuthorizedUrlAdapter
from sports_shorts.media.url_validation import validate_youtube_url
from sports_shorts.projects.project_service import ProjectService, ProjectSession
from sports_shorts.ui.candidate_timeline import CandidateTimeline

logger = logging.getLogger(__name__)


_PROGRESS_BAR_STYLE = (
    "QProgressBar {"
    "  border: 1px solid #bae6fd;"
    "  border-radius: 8px;"
    "  background-color: #f0f9ff;"
    "  text-align: center;"
    "  color: #0f172a;"
    "  font-weight: 600;"
    "  min-height: 20px;"
    "}"
    "QProgressBar::chunk {"
    "  background-color: #0284c7;"
    "  border-radius: 7px;"
    "}"
)


class MainWindow(QMainWindow):
    def __init__(
        self,
        project_service: ProjectService | None = None,
        *,
        sport_registry: SportRegistry | None = None,
        include_test_sports: bool = False,
    ) -> None:
        super().__init__()
        self.project_service = project_service or ProjectService()
        self.sport_registry = sport_registry or default_sport_registry()
        self._include_test_sports = bool(include_test_sports)
        self.session: ProjectSession | None = None
        self.import_worker: ImportWorker | None = None
        self.analysis_worker: AnalysisWorker | None = None
        self._seek_dragging = False
        self._candidate_autostop_armed = False
        self._sources: dict[str, MediaSource] = {}
        self._analysis_run: AnalysisRun | None = None
        self._analysis_candidates: dict[str, HighlightCandidate] = {}
        self._selected_candidate_id: str | None = None
        self._option_widgets: dict[str, QWidget] = {}
        self._option_containers: dict[str, QWidget] = {}
        self._mode_option_values: dict[str, Any] = {}
        self._unsupported_saved_state: GenerationUiState | None = None
        self._active_analysis_snapshot: tuple[str, str, str] | None = None
        self._restoring_generation_state: bool = False
        self.setWindowTitle("AI Sports Shorts Generator")
        self.resize(1260, 960)
        self._build_ui()
        self._build_player()
        self._refresh_tool_status()
        self._update_project_controls()
        translate_widget_tree(self)
        self._refresh_semantic_dropdown_labels()

    def _build_ui(self) -> None:
        root = QWidget(self)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(16, 14, 16, 14)
        root_layout.setSpacing(10)

        project_bar = QHBoxLayout()
        project_text = QVBoxLayout()
        self.project_name_label = QLabel("No project open")
        self.project_name_label.setStyleSheet("font-size: 20px; font-weight: 600;")
        self.project_path_label = QLabel("Create a project folder or open an existing project.")
        self.project_path_label.setStyleSheet("color: #6b7280;")
        project_text.addWidget(self.project_name_label)
        project_text.addWidget(self.project_path_label)
        project_bar.addLayout(project_text, 1)
        self.create_project_button = QPushButton("Create Project")
        self.open_project_button = QPushButton("Open Project")
        self.recent_projects_button = QPushButton("Recent Projects")
        self.recent_projects_menu = QMenu(self)
        self.recent_projects_menu.setProperty("_i18n_skip", True)
        self.recent_projects_button.setMenu(self.recent_projects_menu)
        self.language_combo = QComboBox()
        self.language_combo.setProperty("_i18n_skip", True)
        self.language_combo.setToolTip("Interface language / Ngôn ngữ giao diện")
        for code, label in SUPPORTED_LANGUAGES:
            self.language_combo.addItem(label, code)
        lang_idx = self.language_combo.findData(get_language())
        self.language_combo.setCurrentIndex(max(0, lang_idx))
        self.language_combo.currentIndexChanged.connect(self._language_changed)
        self.settings_button = QPushButton("Settings & Diagnostics")
        self.create_project_button.clicked.connect(self._create_project)
        self.open_project_button.clicked.connect(self._open_project)
        self.settings_button.clicked.connect(self._open_settings_diagnostics)
        project_bar.addWidget(self.create_project_button)
        project_bar.addWidget(self.open_project_button)
        project_bar.addWidget(self.recent_projects_button)
        project_bar.addWidget(self.language_combo)
        project_bar.addWidget(self.settings_button)
        root_layout.addLayout(project_bar)

        import_row = QHBoxLayout()
        self.import_local_button = QPushButton("Import Local Video")
        self.import_local_button.clicked.connect(self._choose_local_video)
        import_row.addWidget(self.import_local_button)
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("YouTube video URL (authorization required)")
        import_row.addWidget(self.url_input, 1)
        self.authorized_checkbox = QCheckBox("I own or am authorized to process this video")
        self.authorized_checkbox.setToolTip("Confirm you have permission to process the video.")
        import_row.addWidget(self.authorized_checkbox)
        self.validate_url_button = QPushButton("Validate URL")
        self.validate_url_button.clicked.connect(self._validate_url)
        import_row.addWidget(self.validate_url_button)
        root_layout.addLayout(import_row)

        self.url_status_label = QLabel(
            "URL validation is offline. This build does not retrieve or download online video."
        )
        self.url_status_label.setWordWrap(True)
        self.url_status_label.setStyleSheet("color: #6b7280;")
        root_layout.addWidget(self.url_status_label)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.source_list = QListWidget()
        self.source_list.setMinimumWidth(220)
        self.source_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.source_list.currentItemChanged.connect(self._source_selected)
        splitter.addWidget(self.source_list)

        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        player_panel = QWidget(content)
        player_layout = QVBoxLayout(player_panel)
        player_layout.setContentsMargins(0, 0, 0, 0)
        self.video_widget = QVideoWidget(player_panel)
        self.video_widget.setMinimumSize(420, 280)
        self.video_widget.setStyleSheet("background: #111827;")
        player_layout.addWidget(self.video_widget, 1)

        playback_row = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self._toggle_playback)
        playback_row.addWidget(self.play_button)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderPressed.connect(self._seek_started)
        self.seek_slider.sliderReleased.connect(self._seek_finished)
        playback_row.addWidget(self.seek_slider, 1)
        self.playback_time_label = QLabel("00:00 / 00:00")
        playback_row.addWidget(self.playback_time_label)
        self.candidate_autostop_checkbox = QCheckBox("Auto-stop at end")
        self.candidate_autostop_checkbox.setChecked(True)
        self.candidate_autostop_checkbox.setEnabled(False)
        self.candidate_autostop_checkbox.setToolTip(
            "Automatically pause playback when reaching the end of the selected highlight."
        )
        playback_row.addWidget(self.candidate_autostop_checkbox)
        self.candidate_loop_checkbox = QCheckBox("Loop candidate")
        self.candidate_loop_checkbox.setEnabled(False)
        playback_row.addWidget(self.candidate_loop_checkbox)
        player_layout.addLayout(playback_row)

        self.candidate_timeline = CandidateTimeline()
        player_layout.addWidget(self.candidate_timeline)
        content_layout.addWidget(player_panel, 1)

        metadata_frame = QFrame()
        metadata_frame.setFrameShape(QFrame.Shape.StyledPanel)
        metadata_frame.setMinimumWidth(205)
        metadata_frame.setMaximumWidth(250)
        metadata_layout = QFormLayout(metadata_frame)
        self.metadata_labels: dict[str, QLabel] = {}
        for key, label in (
            ("duration", "Duration"),
            ("resolution", "Resolution"),
            ("frame_rate", "Frame rate"),
            ("video_codec", "Video codec"),
            ("audio", "Audio streams"),
            ("container", "Container"),
            ("file_size", "File size"),
            ("bit_rate", "Bit rate"),
        ):
            value = QLabel("—")
            self.metadata_labels[key] = value
            metadata_layout.addRow(label, value)
        content_layout.addWidget(metadata_frame)
        splitter.addWidget(content)
        splitter.setSizes([250, 850])
        root_layout.addWidget(splitter, 1)

        self._build_analysis_panel(root_layout)

        self.progress_row = QHBoxLayout()
        self.import_progress = QProgressBar()
        self.import_progress.setRange(0, 100)
        self.import_progress.setValue(0)
        self.import_progress.setTextVisible(True)
        self.import_progress.setFormat("%p%")
        self.import_progress.setStyleSheet(_PROGRESS_BAR_STYLE)
        self.import_progress.hide()
        self.cancel_import_button = QPushButton("Cancel Import")
        self.cancel_import_button.clicked.connect(self._cancel_import)
        self.cancel_import_button.hide()
        self.progress_row.addWidget(self.import_progress, 1)
        self.progress_row.addWidget(self.cancel_import_button)
        root_layout.addLayout(self.progress_row)

        self.status_label = QLabel("Create or open a project to begin.")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #374151;")
        root_layout.addWidget(self.status_label)
        self.setCentralWidget(root)

        file_menu = self.menuBar().addMenu("Project")
        self.create_project_action = file_menu.addAction("Create Project…", self._create_project)
        self.open_project_action = file_menu.addAction("Open Project…", self._open_project)
        self.recent_menu_bar = file_menu.addMenu("Recent Projects")
        file_menu.addSeparator()
        self.visual_guide_action = file_menu.addAction("Visual Guide (Stick-Man)…", self._open_visual_guide)
        self.settings_action = file_menu.addAction("Settings, Privacy & Diagnostics…", self._open_settings_diagnostics)
        self._refresh_recent_projects_ui()

    def _build_analysis_panel(self, root_layout: QVBoxLayout) -> None:
        panel = QGroupBox("Highlight review · heuristic ranking aid, not probability")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setSpacing(6)

        # Row 1: Registry-driven Sport, Highlight Mode, Subject & Participant controls
        semantic_row = QHBoxLayout()
        semantic_row.addWidget(QLabel("Sport"))
        self.sport_combo = QComboBox()
        self.sport_combo.setProperty("_i18n_skip", True)
        self.sport_combo.setAccessibleName("Sport selector")
        for sport_profile in self.sport_registry.list_sports(include_test_only=self._include_test_sports):
            self.sport_combo.addItem(tr(sport_profile.display_name), sport_profile.sport_id)
        semantic_row.addWidget(self.sport_combo)

        semantic_row.addWidget(QLabel("Highlight type"))
        self.mode_combo = QComboBox()
        self.mode_combo.setProperty("_i18n_skip", True)
        self.mode_combo.setAccessibleName("Highlight mode selector")
        self.mode_combo.setMinimumWidth(205)
        semantic_row.addWidget(self.mode_combo)

        semantic_row.addWidget(QLabel("Subject"))
        self.subject_combo = QComboBox()
        self.subject_combo.setProperty("_i18n_skip", True)
        self.subject_combo.setAccessibleName("Subject filter selector")
        semantic_row.addWidget(self.subject_combo)

        self.participant_combo = QComboBox()
        self.participant_combo.setProperty("_i18n_skip", True)
        self.participant_combo.setAccessibleName("Participant selector")
        self.participant_combo.setMinimumWidth(145)
        self.participant_combo.hide()
        semantic_row.addWidget(self.participant_combo)

        self.participants_button = QPushButton("Participants & Tagging…")
        self.participants_button.clicked.connect(self._open_participants_dialog)
        semantic_row.addWidget(self.participants_button)

        self.build_semantic_button = QPushButton("Build from Tags")
        self.build_semantic_button.clicked.connect(self._build_candidates_from_tags)
        semantic_row.addWidget(self.build_semantic_button)
        semantic_row.addStretch(1)
        panel_layout.addLayout(semantic_row)

        # Row 2: Dynamically populated profile-driven mode options (data-only OptionDescriptors)
        self.mode_options_container = QWidget()
        self.mode_options_layout = QHBoxLayout(self.mode_options_container)
        self.mode_options_layout.setContentsMargins(0, 0, 0, 0)
        self.mode_options_layout.setSpacing(10)
        self.mode_options_container.hide()
        panel_layout.addWidget(self.mode_options_container)

        # Row 3: Heuristic analysis settings + Action buttons
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Sensitivity"))
        self.sensitivity_combo = QComboBox()
        for sensitivity, label in (
            (Sensitivity.CONSERVATIVE, "Conservative"),
            (Sensitivity.BALANCED, "Balanced"),
            (Sensitivity.EXPLORATORY, "Exploratory"),
        ):
            self.sensitivity_combo.addItem(label, sensitivity.value)
        toolbar.addWidget(self.sensitivity_combo)
        toolbar.addWidget(QLabel("Frame interval"))
        self.sample_interval_combo = QComboBox()
        self.sample_interval_combo.addItem("0.5 s", 500)
        self.sample_interval_combo.addItem("1 s", 1_000)
        self.sample_interval_combo.addItem("2 s", 2_000)
        self.sample_interval_combo.setCurrentIndex(1)
        toolbar.addWidget(self.sample_interval_combo)
        self.analyze_button = QPushButton("Analyze Highlights")
        self.analyze_button.clicked.connect(self._start_analysis)
        toolbar.addWidget(self.analyze_button)
        self.generate_shorts_button = QPushButton("Generate Shorts")
        self.generate_shorts_button.clicked.connect(self._open_clip_generation)
        toolbar.addWidget(self.generate_shorts_button)
        self.production_studio_button = QPushButton("Timeline & Batch Studio")
        self.production_studio_button.clicked.connect(self._open_production_studio)
        toolbar.addWidget(self.production_studio_button)
        self.text_overlay_button = QPushButton("Text Overlay Editor")
        self.text_overlay_button.clicked.connect(self._open_text_overlay_editor)
        toolbar.addWidget(self.text_overlay_button)
        self.cancel_analysis_button = QPushButton("Cancel Analysis")
        self.cancel_analysis_button.clicked.connect(self._cancel_analysis)
        self.cancel_analysis_button.hide()
        toolbar.addWidget(self.cancel_analysis_button)
        toolbar.addStretch(1)
        panel_layout.addLayout(toolbar)

        self.profile_capabilities_label = QLabel()
        self.profile_capabilities_label.setProperty("_i18n_skip", True)
        self.profile_capabilities_label.setWordWrap(True)
        self.profile_capabilities_label.setStyleSheet("color: #6b7280;")
        self.sport_combo.currentIndexChanged.connect(self._sport_changed)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.subject_combo.currentIndexChanged.connect(self._subject_changed)
        self.participant_combo.currentIndexChanged.connect(self._participant_changed)
        self.sensitivity_combo.currentIndexChanged.connect(self._persist_generation_state)
        self.sample_interval_combo.currentIndexChanged.connect(self._persist_generation_state)
        panel_layout.addWidget(self.profile_capabilities_label)

        self.analysis_progress = QProgressBar()
        self.analysis_progress.setRange(0, 100)
        self.analysis_progress.setValue(0)
        self.analysis_progress.setTextVisible(True)
        self.analysis_progress.setFormat("%p%")
        self.analysis_progress.setStyleSheet(_PROGRESS_BAR_STYLE)
        self.analysis_progress.hide()
        panel_layout.addWidget(self.analysis_progress)

        review_row = QHBoxLayout()
        self.candidate_list = QListWidget()
        self.candidate_list.setMinimumWidth(285)
        self.candidate_list.setMinimumHeight(112)
        self.candidate_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.candidate_list.currentItemChanged.connect(self._candidate_selected)
        self.candidate_list.itemDoubleClicked.connect(self._play_selected_candidate)
        review_row.addWidget(self.candidate_list, 1)

        detail_panel = QWidget()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.candidate_details_label = QLabel("Analyze a source or add a missed moment for review.")
        self.candidate_details_label.setWordWrap(True)
        self.candidate_details_label.setMinimumHeight(55)
        detail_layout.addWidget(self.candidate_details_label)

        boundary_row = QHBoxLayout()
        boundary_row.addWidget(QLabel("Start"))
        self.candidate_start_input = QDoubleSpinBox()
        self.candidate_start_input.setRange(0.0, 86_400.0)
        self.candidate_start_input.setDecimals(3)
        self.candidate_start_input.setSuffix(" s")
        boundary_row.addWidget(self.candidate_start_input)
        boundary_row.addWidget(QLabel("End"))
        self.candidate_end_input = QDoubleSpinBox()
        self.candidate_end_input.setRange(0.0, 86_400.0)
        self.candidate_end_input.setDecimals(3)
        self.candidate_end_input.setSuffix(" s")
        boundary_row.addWidget(self.candidate_end_input)
        self.save_boundaries_button = QPushButton("Save Boundaries")
        self.save_boundaries_button.clicked.connect(self._save_candidate_boundaries)
        boundary_row.addWidget(self.save_boundaries_button)
        detail_layout.addLayout(boundary_row)

        action_row = QHBoxLayout()
        self.accept_candidate_button = QPushButton("Accept")
        self.accept_candidate_button.clicked.connect(lambda: self._set_candidate_status(CandidateStatus.ACCEPTED))
        action_row.addWidget(self.accept_candidate_button)
        self.accept_all_button = QPushButton("Accept All")
        self.accept_all_button.clicked.connect(self._accept_all_proposed)
        action_row.addWidget(self.accept_all_button)
        self.reject_candidate_button = QPushButton("Reject")
        self.reject_candidate_button.clicked.connect(lambda: self._set_candidate_status(CandidateStatus.REJECTED))
        action_row.addWidget(self.reject_candidate_button)
        self.reject_all_button = QPushButton("Reject All")
        self.reject_all_button.clicked.connect(self._reject_all_candidates)
        action_row.addWidget(self.reject_all_button)
        self.add_manual_candidate_button = QPushButton("Add Missed Moment")
        self.add_manual_candidate_button.clicked.connect(self._add_manual_candidate)
        action_row.addWidget(self.add_manual_candidate_button)
        self.merge_candidates_button = QPushButton("Merge Selected")
        self.merge_candidates_button.clicked.connect(self._merge_selected_candidates)
        action_row.addWidget(self.merge_candidates_button)
        self.split_candidate_button = QPushButton("Split at Playhead")
        self.split_candidate_button.clicked.connect(self._split_candidate_at_playhead)
        action_row.addWidget(self.split_candidate_button)
        detail_layout.addLayout(action_row)
        review_row.addWidget(detail_panel, 3)
        panel_layout.addLayout(review_row)
        panel.setMaximumHeight(385)
        root_layout.addWidget(panel)
        self._populate_modes_for_current_sport()
        self._set_candidate_controls_enabled(False)

    def _build_player(self) -> None:
        self.media_player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.media_player.setAudioOutput(self.audio_output)
        self.media_player.setVideoOutput(self.video_widget)
        self.media_player.positionChanged.connect(self._position_changed)
        self.media_player.durationChanged.connect(self._duration_changed)
        self.media_player.playbackStateChanged.connect(self._playback_state_changed)
        self.media_player.errorOccurred.connect(self._playback_error)
        self.media_player.positionChanged.connect(self.candidate_timeline.set_position)
        self.candidate_timeline.seek_requested.connect(self.media_player.setPosition)

    def _refresh_tool_status(self) -> None:
        status = discover_toolchain()
        if status.ready:
            message = f"FFmpeg: {status.ffmpeg.version} · ffprobe: {status.ffprobe.version}"
            color = "#166534"
        elif status.ffprobe.available:
            message = (
                f"ffprobe ready for local import: {status.ffprobe.version}. "
                f"FFmpeg is unavailable ({status.ffmpeg.error}); import inspection can still run."
            )
            color = "#92400e"
        else:
            missing = [tool.name for tool in (status.ffmpeg, status.ffprobe) if not tool.available]
            details = " ".join(tool.error or "" for tool in (status.ffmpeg, status.ffprobe) if not tool.available)
            message = f"Local video inspection is unavailable ({', '.join(missing)}). Install FFmpeg with ffprobe on PATH. {details}"
            color = "#92400e"
        self.status_label.setText(message)
        self.status_label.setStyleSheet(f"color: {color};")

    def _preferred_project_browse_dir(self) -> str:
        if self.session is not None:
            parent = self.session.project.location.parent
            if parent.is_dir():
                return str(parent)
        try:
            settings = RuntimeSettingsStore().load()
            if settings.last_project_dir and Path(settings.last_project_dir).is_dir():
                return settings.last_project_dir
            for item in settings.recent_projects:
                parent = Path(item.path).parent
                if parent.is_dir():
                    return str(parent)
        except OSError:
            pass
        return ""

    def _preferred_import_dir(self) -> str:
        try:
            settings = RuntimeSettingsStore().load()
            if settings.last_import_dir and Path(settings.last_import_dir).is_dir():
                return settings.last_import_dir
        except OSError:
            pass
        if self.session is not None and self.session.project.location.is_dir():
            return str(self.session.project.location)
        return ""

    def _refresh_recent_projects_ui(self) -> None:
        try:
            recent = RuntimeSettingsStore().load().recent_projects
        except OSError:
            recent = ()

        for menu in (self.recent_projects_menu, self.recent_menu_bar):
            menu.clear()
            if not recent:
                empty_act = menu.addAction(tr("No recent projects yet"))
                empty_act.setEnabled(False)
                continue
            for item in recent:
                exists = (Path(item.path) / "project.sqlite3").is_file()
                suffix = "" if exists else f"  [{tr('missing')}]"
                label = f"{item.name}  —  {item.path}{suffix}"
                act = menu.addAction(label)
                act.setProperty("_i18n_skip", True)
                act.triggered.connect(lambda _checked=False, p=item.path: self._open_project_path(p))
            menu.addSeparator()
            clear_act = menu.addAction(tr("Clear recent projects"))
            clear_act.triggered.connect(self._clear_recent_projects)

    def _clear_recent_projects(self) -> None:
        try:
            RuntimeSettingsStore().clear_recent_projects()
        except OSError:
            pass
        self._refresh_recent_projects_ui()

    def _open_project_path(self, directory: str) -> None:
        if self.import_worker is not None or self.analysis_worker is not None:
            return
        target = Path(directory)
        if not target.is_dir() or not (target / "project.sqlite3").is_file():
            answer = QMessageBox.question(
                self,
                tr("Project folder not found"),
                tr(
                    f"The project folder '{directory}' was moved or deleted. "
                    "Remove it from Recent Projects?"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                try:
                    RuntimeSettingsStore().remove_recent_project(directory)
                except OSError:
                    pass
                self._refresh_recent_projects_ui()
            return
        try:
            self._set_session(self.project_service.open(directory))
        except SportsShortsError as exc:
            self._show_error("Could not open project", str(exc))

    def reopen_last_project_if_available(self) -> bool:
        """Reopen the most recent valid project automatically on desktop startup."""
        try:
            recent = RuntimeSettingsStore().load().recent_projects
        except OSError:
            return False
        for item in recent:
            target = Path(item.path)
            if target.is_dir() and (target / "project.sqlite3").is_file():
                try:
                    self._set_session(self.project_service.open(target))
                    return True
                except SportsShortsError:
                    continue
        return False

    def _create_project(self) -> None:
        if self.import_worker is not None or self.analysis_worker is not None:
            return
        start_dir = self._preferred_project_browse_dir()
        directory = QFileDialog.getExistingDirectory(self, tr("Choose Project Folder"), start_dir)
        if not directory:
            return
        default_name = Path(directory).name or "Sports Shorts Project"
        name, accepted = QInputDialog.getText(self, tr("Create Project"), tr("Project name:"), text=default_name)
        if not accepted:
            return
        try:
            self._set_session(self.project_service.create(name, directory))
        except SportsShortsError as exc:
            self._show_error("Could not create project", str(exc))

    def _open_project(self) -> None:
        if self.import_worker is not None or self.analysis_worker is not None:
            return
        start_dir = self._preferred_project_browse_dir()
        directory = QFileDialog.getExistingDirectory(self, tr("Open Project Folder"), start_dir)
        if not directory:
            return
        try:
            self._set_session(self.project_service.open(directory))
        except SportsShortsError as exc:
            self._show_error("Could not open project", str(exc))

    def _set_session(self, session: ProjectSession) -> None:
        self.media_player.stop()
        self.media_player.setSource(QUrl())
        self.session = session
        self._analysis_run = None
        self._analysis_candidates.clear()
        self._selected_candidate_id = None
        self.project_name_label.setText(session.project.name)
        self.project_path_label.setText(str(session.project.location))
        try:
            RuntimeSettingsStore().record_recent_project(session.project.name, session.project.location)
        except OSError:
            pass
        self._refresh_recent_projects_ui()
        self._restore_generation_state_for_session(session)
        self._populate_source_list()
        self._update_project_controls()
        missing = session.repository.find_missing_sources()
        if missing:
            self.status_label.setText(
                tr(f"Project opened · {len(missing)} moved/missing source file(s). Open Settings & Diagnostics to relink.")
            )
            self.status_label.setStyleSheet("color: #92400e;")
        else:
            self.status_label.setText(tr(f"Project ready · {session.project.location}"))
            self.status_label.setStyleSheet("color: #166534;")

    def _language_changed(self, *_args) -> None:
        code = str(self.language_combo.currentData() or "en")
        set_language(code)
        try:
            store = RuntimeSettingsStore()
            cur = store.load()
            if cur.language != code:
                store.save(replace(cur, language=code))
        except (ValueError, OSError):
            pass
        translate_widget_tree(self)
        self._refresh_recent_projects_ui()
        self._refresh_semantic_dropdown_labels()

    def _open_visual_guide(self) -> None:
        from sports_shorts.ui.visual_guide_dialog import VisualGuideDialog

        VisualGuideDialog(initial_tab="framing", parent=self).exec()

    def _open_settings_diagnostics(self) -> None:
        from sports_shorts.ui.settings_diagnostics_dialog import SettingsDiagnosticsDialog

        dlg = SettingsDiagnosticsDialog(
            project_repository=self.session.repository if self.session else None,
            parent=self,
        )
        dlg.exec()
        idx = self.language_combo.findData(get_language())
        if idx >= 0 and idx != self.language_combo.currentIndex():
            self.language_combo.blockSignals(True)
            self.language_combo.setCurrentIndex(idx)
            self.language_combo.blockSignals(False)
        translate_widget_tree(self)
        if dlg.sources_relinked and self.session is not None:
            self._populate_source_list()
            self._update_project_controls()
            self.status_label.setText(tr("Relinked missing source files cleanly."))
            self.status_label.setStyleSheet("color: #166534;")

    def _populate_source_list(self) -> None:
        self.source_list.clear()
        self._sources.clear()
        if not self.session:
            self._show_metadata(None)
            return
        try:
            sources = self.session.repository.list_sources()
        except SportsShortsError as exc:
            self._show_error("Could not load sources", str(exc))
            return
        for source in sources:
            self._add_source_item(source)
        if self.source_list.count():
            self.source_list.setCurrentRow(0)
        else:
            self._show_metadata(None)

    def _add_source_item(self, source: MediaSource) -> None:
        label = source.display_name
        if source.metadata:
            label += f"\n{source.metadata.width} × {source.metadata.height} · {_format_duration(source.metadata.duration_ms)}"
        if source.local_path and not Path(source.local_path).is_file():
            label += " · MISSING FILE"
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, source.source_id)
        item.setToolTip(source.local_path or source.source_uri or source.display_name)
        self.source_list.addItem(item)
        self._sources[source.source_id] = source

    def _choose_local_video(self) -> None:
        if not self.session:
            self._show_error("No project open", "Create or open a project before importing a video.")
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            tr("Import Local Video"),
            self._preferred_import_dir(),
            "Video files (*.mp4 *.mov *.mkv *.webm *.m4v *.avi *.wmv *.mpg *.mpeg);;All files (*.*)",
        )
        if not file_path:
            return
        try:
            RuntimeSettingsStore().remember_import_dir(file_path)
        except OSError:
            pass
        self._start_import(file_path)

    def _start_import(self, file_path: str) -> None:
        if not self.session or self.import_worker is not None or self.analysis_worker is not None:
            return
        self.import_progress.setValue(0)
        self.import_progress.show()
        self.cancel_import_button.show()
        self.status_label.setText(tr("Starting media inspection…"))
        self.status_label.setStyleSheet("color: #0369a1; font-weight: 500;")
        self.import_worker = ImportWorker(self.session.repository, file_path)
        self.import_worker.progress_changed.connect(self._import_progress_changed)
        self.import_worker.import_succeeded.connect(self._import_succeeded)
        self.import_worker.import_failed.connect(self._import_failed)
        self.import_worker.import_cancelled.connect(self._import_cancelled)
        self.import_worker.finished.connect(self._import_worker_finished)
        self.import_worker.start()
        self._update_project_controls()

    def _import_progress_changed(self, percent: int, message: str) -> None:
        self.import_progress.setValue(percent)
        self.status_label.setText(tr(message))
        self.status_label.setStyleSheet("color: #0369a1; font-weight: 500;")

    def _import_succeeded(self, source: MediaSource) -> None:
        self._add_source_item(source)
        self.source_list.setCurrentRow(self.source_list.count() - 1)
        self.status_label.setText(tr("Video imported. The original file remains in its current location and was not modified."))
        self.status_label.setStyleSheet("color: #166534;")

    def _import_failed(self, message: str) -> None:
        logger.info("Local media import failed", extra={"event": "source_import_failed"})
        localized = tr(message)
        self.status_label.setText(localized)
        self.status_label.setStyleSheet("color: #991b1b;")
        QMessageBox.warning(self, tr("Video import failed"), localized)

    def _import_cancelled(self) -> None:
        self.status_label.setText(tr("Import cancelled. No project record was saved."))
        self.status_label.setStyleSheet("color: #6b7280;")

    def _import_worker_finished(self) -> None:
        worker = self.import_worker
        self.import_worker = None
        self.import_progress.hide()
        self.cancel_import_button.hide()
        self._update_project_controls()
        if worker:
            worker.deleteLater()

    def _cancel_import(self) -> None:
        if self.import_worker:
            self.cancel_import_button.setEnabled(False)
            self.status_label.setText(tr("Cancelling import safely…"))
            self.status_label.setStyleSheet("color: #92400e;")
            self.import_worker.cancel()

    def _current_source(self) -> MediaSource | None:
        item = self.source_list.currentItem()
        if item is None:
            return None
        return self._sources.get(item.data(Qt.ItemDataRole.UserRole))

    def _current_sport_id(self) -> str:
        val = self.sport_combo.currentData()
        return str(val) if val else "badminton"

    def _current_mode_id(self) -> str:
        val = self.mode_combo.currentData()
        if val:
            return str(val)
        sport = self.sport_registry.get_sport(self._current_sport_id())
        return sport.default_mode_id if sport else "badminton.general"

    def _current_mode(self) -> HighlightModeDescriptor | None:
        return self.sport_registry.get_mode(self._current_mode_id())

    def _current_subject_type(self) -> SubjectType:
        val = self.subject_combo.currentData()
        try:
            return SubjectType(str(val))
        except ValueError:
            return SubjectType.ALL

    def _current_participant_id(self) -> str | None:
        if self._current_subject_type() is SubjectType.ALL:
            return None
        val = self.participant_combo.currentData()
        return str(val) if val else None

    def _current_subject_label(self) -> str:
        subj = self._current_subject_type()
        if subj is SubjectType.ALL:
            return tr("All eligible")
        if self.participant_combo.currentData():
            return self.participant_combo.currentText()
        return f"{tr(subj.value.title())} (unassigned)"

    def _current_mode_options(self) -> dict[str, Any]:
        mode = self._current_mode()
        if mode is None:
            return {}
        result: dict[str, Any] = {}
        for opt in mode.options:
            widget = self._option_widgets.get(opt.key)
            if widget is None:
                result[opt.key] = self._mode_option_values.get(opt.key, opt.default)
            elif isinstance(widget, QCheckBox):
                result[opt.key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                result[opt.key] = widget.currentData()
            elif isinstance(widget, QSpinBox):
                result[opt.key] = int(widget.value())
            elif isinstance(widget, QDoubleSpinBox):
                result[opt.key] = float(widget.value())
            elif isinstance(widget, QLineEdit):
                result[opt.key] = widget.text()
        return result

    def _current_config(self) -> AnalysisConfig:
        return AnalysisConfig(
            sport=self.sport_registry.resolve_legacy_sport(self._current_sport_id()),
            sensitivity=Sensitivity(self.sensitivity_combo.currentData()),
            sample_interval_ms=int(self.sample_interval_combo.currentData()),
        )

    def _build_current_request(self, source: MediaSource) -> HighlightRequest:
        mode = self._current_mode()
        return HighlightRequest(
            request_id=f"req_{uuid.uuid4().hex[:10]}",
            project_id=self.session.project.project_id if self.session else "preview",
            source_id=source.source_id,
            sport_id=self._current_sport_id(),
            mode_id=self._current_mode_id(),
            subject_type=self._current_subject_type(),
            participant_id=self._current_participant_id(),
            participant_role=mode.default_participant_role if mode else None,
            mode_options=self._current_mode_options(),
            sensitivity=str(self.sensitivity_combo.currentData() or Sensitivity.BALANCED.value),
            created_at=datetime.now(timezone.utc).isoformat(),
        )

    def _status_badge_text(self, status: ModeAvailabilityStatus) -> str:
        mapping = {
            ModeAvailabilityStatus.AVAILABLE: tr("Available"),
            ModeAvailabilityStatus.EXPERIMENTAL: tr("Experimental"),
            ModeAvailabilityStatus.HEURISTIC: tr("Heuristic"),
            ModeAvailabilityStatus.MANUAL_ONLY: tr("Manual only"),
            ModeAvailabilityStatus.UNAVAILABLE: tr("Unavailable"),
        }
        return mapping.get(status, status.value)

    def _refresh_semantic_dropdown_labels(self) -> None:
        self.sport_combo.blockSignals(True)
        for idx in range(self.sport_combo.count()):
            sid = str(self.sport_combo.itemData(idx) or "")
            sp = self.sport_registry.get_sport(sid)
            if sp is not None:
                self.sport_combo.setItemText(idx, tr(sp.display_name))
        self.sport_combo.blockSignals(False)

        self.mode_combo.blockSignals(True)
        for idx in range(self.mode_combo.count()):
            mid = str(self.mode_combo.itemData(idx) or "")
            mode = self.sport_registry.get_mode(mid)
            if mode is not None:
                assess = self.sport_registry.assess_mode(mid)
                self.mode_combo.setItemText(
                    idx,
                    f"{tr(mode.display_name)} [{self._status_badge_text(assess.status)}]",
                )
        self.mode_combo.blockSignals(False)

        self.subject_combo.blockSignals(True)
        for idx in range(self.subject_combo.count()):
            val = str(self.subject_combo.itemData(idx) or "all")
            lbl = tr("All eligible") if val == SubjectType.ALL.value else tr(val.title())
            self.subject_combo.setItemText(idx, lbl)
        self.subject_combo.blockSignals(False)

        self._rebuild_mode_options_ui(preserve_values=self._current_mode_options())
        self._analysis_profile_changed()

    def _populate_modes_for_current_sport(
        self,
        preferred_mode_id: str | None = None,
        *,
        reset_subject_to_default: bool = False,
    ) -> None:
        sport_id = self._current_sport_id()
        modes = self.sport_registry.list_modes(sport_id)
        self.mode_combo.blockSignals(True)
        self.mode_combo.clear()
        for mode in modes:
            assess = self.sport_registry.assess_mode(mode.mode_id)
            label = f"{tr(mode.display_name)} [{self._status_badge_text(assess.status)}]"
            self.mode_combo.addItem(label, mode.mode_id)
        target_idx = 0
        if preferred_mode_id:
            found = self.mode_combo.findData(preferred_mode_id)
            if found >= 0:
                target_idx = found
        if self.mode_combo.count():
            self.mode_combo.setCurrentIndex(target_idx)
        self.mode_combo.blockSignals(False)
        mode = self._current_mode()
        self._populate_subjects_for_current_mode(
            preferred_subject=mode.default_subject_type if (reset_subject_to_default and mode) else None,
            preferred_participant_id=None if reset_subject_to_default else self._current_participant_id(),
        )
        self._rebuild_mode_options_ui()
        self._analysis_profile_changed()

    def _populate_subjects_for_current_mode(
        self,
        preferred_subject: SubjectType | None = None,
        preferred_participant_id: str | None = None,
    ) -> None:
        mode = self._current_mode()
        prev_subject = preferred_subject if preferred_subject is not None else self._current_subject_type()
        prev_pid = preferred_participant_id if preferred_participant_id is not None else self._current_participant_id()
        allowed = mode.allowed_subject_types if mode else (SubjectType.ALL,)

        self.subject_combo.blockSignals(True)
        self.subject_combo.clear()
        for st in allowed:
            lbl = tr("All eligible") if st is SubjectType.ALL else tr(st.value.title())
            self.subject_combo.addItem(lbl, st.value)
        if prev_subject in allowed:
            idx = self.subject_combo.findData(prev_subject.value)
        else:
            idx = self.subject_combo.findData(mode.default_subject_type.value if mode else SubjectType.ALL.value)
        self.subject_combo.setCurrentIndex(max(0, idx))
        self.subject_combo.blockSignals(False)
        self._populate_participants_combo(preferred_participant_id=prev_pid)

    def _populate_participants_combo(self, preferred_participant_id: str | None = None) -> None:
        subj = self._current_subject_type()
        if subj is SubjectType.ALL:
            self.participant_combo.blockSignals(True)
            self.participant_combo.clear()
            self.participant_combo.hide()
            self.participant_combo.blockSignals(False)
            return

        sport_id = self._current_sport_id()
        source = self._current_source()
        participants = []
        if self.session is not None:
            try:
                participants = [
                    p
                    for p in SemanticHighlightRepository(self.session.repository).list_participants(
                        sport_id=sport_id,
                        source_id=source.source_id if source else None,
                    )
                    if p.participant_type.value == subj.value
                ]
            except SportsShortsError:
                participants = []

        self.participant_combo.blockSignals(True)
        self.participant_combo.clear()
        self.participant_combo.addItem(f"— {tr(subj.value.title())} —", None)
        for p in participants:
            self.participant_combo.addItem(p.label, p.participant_id)
        if preferred_participant_id:
            idx = self.participant_combo.findData(preferred_participant_id)
            if idx >= 0:
                self.participant_combo.setCurrentIndex(idx)
        self.participant_combo.show()
        self.participant_combo.blockSignals(False)

    def _rebuild_mode_options_ui(self, preserve_values: dict[str, Any] | None = None) -> None:
        while self.mode_options_layout.count():
            item = self.mode_options_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._option_widgets.clear()
        self._option_containers.clear()

        mode = self._current_mode()
        if mode is None or not mode.options:
            self.mode_options_container.hide()
            self._mode_option_values = {}
            return

        incoming = dict(preserve_values or {})
        new_values: dict[str, Any] = {}
        for opt in mode.options:
            val = incoming.get(opt.key, opt.default)
            if opt.validate_value(val) is not None:
                val = opt.default
            new_values[opt.key] = val

            holder = QWidget(self.mode_options_container)
            h_layout = QHBoxLayout(holder)
            h_layout.setContentsMargins(0, 0, 0, 0)
            h_layout.setSpacing(4)
            widget = self._create_option_widget(opt, val)
            if isinstance(widget, QCheckBox):
                h_layout.addWidget(widget)
            else:
                lbl = QLabel(tr(opt.label))
                lbl.setProperty("_i18n_skip", True)
                h_layout.addWidget(lbl)
                h_layout.addWidget(widget)
            if opt.description:
                holder.setToolTip(tr(opt.description))
            self._option_widgets[opt.key] = widget
            self._option_containers[opt.key] = holder
            self.mode_options_layout.addWidget(holder)

        self.mode_options_layout.addStretch(1)
        self._mode_option_values = new_values
        self._apply_option_visibility_rules()
        self.mode_options_container.show()

    def _create_option_widget(self, opt: OptionDescriptor, value: Any) -> QWidget:
        if opt.option_type is OptionType.BOOLEAN:
            box = QCheckBox(tr(opt.label))
            box.setProperty("_i18n_skip", True)
            box.setChecked(bool(value))
            box.toggled.connect(self._mode_option_changed)
            return box
        if opt.option_type is OptionType.CHOICE:
            combo = QComboBox()
            combo.setProperty("_i18n_skip", True)
            for choice in opt.choices:
                combo.addItem(tr(choice.label), choice.value)
            idx = combo.findData(str(value))
            combo.setCurrentIndex(max(0, idx))
            combo.currentIndexChanged.connect(self._mode_option_changed)
            return combo
        if opt.option_type is OptionType.INTEGER:
            spin = QSpinBox()
            spin.setRange(
                int(opt.min_value) if opt.min_value is not None else -1_000_000,
                int(opt.max_value) if opt.max_value is not None else 1_000_000,
            )
            if opt.step is not None:
                spin.setSingleStep(int(opt.step))
            spin.setValue(int(value))
            spin.valueChanged.connect(self._mode_option_changed)
            return spin
        if opt.option_type is OptionType.FLOAT:
            dspin = QDoubleSpinBox()
            dspin.setRange(
                float(opt.min_value) if opt.min_value is not None else -1_000_000.0,
                float(opt.max_value) if opt.max_value is not None else 1_000_000.0,
            )
            if opt.step is not None:
                dspin.setSingleStep(float(opt.step))
            dspin.setValue(float(value))
            dspin.valueChanged.connect(self._mode_option_changed)
            return dspin
        edit = QLineEdit(str(value))
        edit.textChanged.connect(self._mode_option_changed)
        return edit

    def _apply_option_visibility_rules(self) -> None:
        mode = self._current_mode()
        if mode is None:
            return
        values = self._current_mode_options()
        self._mode_option_values = values
        for opt in mode.options:
            holder = self._option_containers.get(opt.key)
            if holder is not None:
                holder.setVisible(opt.is_visible(values))

    def _sport_changed(self, *_args) -> None:
        if self._restoring_generation_state:
            return
        self._unsupported_saved_state = None
        self._populate_modes_for_current_sport(reset_subject_to_default=True)
        self._persist_generation_state()
        self._update_project_controls()

    def _mode_changed(self, *_args) -> None:
        if self._restoring_generation_state:
            return
        self._unsupported_saved_state = None
        self._populate_subjects_for_current_mode()
        self._rebuild_mode_options_ui(preserve_values=self._mode_option_values)
        self._analysis_profile_changed()
        self._persist_generation_state()
        self._update_project_controls()

    def _subject_changed(self, *_args) -> None:
        if self._restoring_generation_state:
            return
        self._populate_participants_combo()
        self._analysis_profile_changed()
        self._persist_generation_state()
        self._update_project_controls()

    def _participant_changed(self, *_args) -> None:
        if self._restoring_generation_state:
            return
        self._analysis_profile_changed()
        self._persist_generation_state()
        self._update_project_controls()

    def _mode_option_changed(self, *_args) -> None:
        if self._restoring_generation_state:
            return
        self._apply_option_visibility_rules()
        self._analysis_profile_changed()
        self._persist_generation_state()
        self._update_project_controls()
        # Live re-sorting when user switches between Chronological and Best Ranked First
        if self._analysis_run is not None and self._analysis_candidates:
            self._show_analysis(
                self._analysis_run,
                list(self._analysis_candidates.values()),
                self._selected_candidate_id,
            )

    def _analysis_profile_changed(self, *_args) -> None:
        if self._unsupported_saved_state is not None:
            st = self._unsupported_saved_state
            self.profile_capabilities_label.setText(
                f"[{tr('Unavailable')}] Unsupported saved sport/mode '{st.sport_id}' / '{st.mode_id}'. "
                "Automatic analysis is disabled; select a supported sport and mode to continue."
            )
            self.profile_capabilities_label.setStyleSheet("color: #991b1b; font-weight: 500;")
            return

        mode = self._current_mode()
        if mode is None:
            self.profile_capabilities_label.setText(f"[{tr('Unavailable')}] Unsupported highlight mode.")
            self.profile_capabilities_label.setStyleSheet("color: #991b1b;")
            return

        assess = self.sport_registry.assess_mode(mode.mode_id)
        badge = self._status_badge_text(assess.status)
        validation_notes: list[str] = []
        subj = self._current_subject_type()
        if subj is not SubjectType.ALL and not self._current_participant_id():
            validation_notes.append(
                f"Assign or select a {subj.value} via '{tr('Participants & Tagging…')}' "
                "(specific subject filters are never silently reset to All)."
            )

        if assess.status is ModeAvailabilityStatus.HEURISTIC:
            profile = profile_for(self.sport_registry.resolve_legacy_sport(mode.sport_id))
            heuristics = ", ".join(profile.heuristic_signals)
            unavailable = ", ".join(profile.unavailable_detectors)
            text = (
                f"[{badge}] {tr(f'Available heuristics: {heuristics}. Not implemented: {unavailable}.')}"
            )
            color = "#374151"
        elif assess.status is ModeAvailabilityStatus.UNAVAILABLE:
            reasons = " ".join(assess.missing_required_reasons)
            text = f"[{badge}] {reasons} {tr('Automatic detection unavailable; use Participants & Tagging to tag events manually.')}"
            color = "#92400e"
        elif assess.status is ModeAvailabilityStatus.MANUAL_ONLY:
            text = f"[{badge}] {tr(assess.summary_text)}"
            color = "#0369a1"
        else:
            text = f"[{badge}] {tr(assess.summary_text)}"
            color = "#166534"

        if validation_notes:
            text += " " + " ".join(validation_notes)
            color = "#92400e"

        self.profile_capabilities_label.setText(text)
        self.profile_capabilities_label.setStyleSheet(f"color: {color};")

    def _persist_generation_state(self, *_args) -> None:
        if self._restoring_generation_state or self.session is None or self._unsupported_saved_state is not None:
            return
        source = self._current_source()
        state = GenerationUiState(
            source_id=source.source_id if source else None,
            sport_id=self._current_sport_id(),
            mode_id=self._current_mode_id(),
            subject_type=self._current_subject_type().value,
            participant_id=self._current_participant_id(),
            participant_role=self._current_mode().default_participant_role if self._current_mode() else None,
            mode_options=self._current_mode_options(),
            sensitivity=str(self.sensitivity_combo.currentData() or Sensitivity.BALANCED.value),
            sample_interval_ms=int(self.sample_interval_combo.currentData() or 1_000),
        )
        try:
            SemanticHighlightRepository(self.session.repository).save_generation_state(state)
        except SportsShortsError:
            pass

    def _restore_generation_state_for_session(self, session: ProjectSession) -> None:
        self._unsupported_saved_state = None
        try:
            state = SemanticHighlightRepository(session.repository).load_generation_state()
        except SportsShortsError:
            state = None
        if state is None:
            self._populate_participants_combo()
            self._analysis_profile_changed()
            return

        sport = self.sport_registry.get_sport(state.sport_id)
        mode = self.sport_registry.get_mode(state.mode_id)
        if sport is None or mode is None or mode.sport_id != sport.sport_id:
            # Spec §6.2: Unrecognized future IDs -> explicit unsupported-state behavior, NEVER silent remap!
            self._unsupported_saved_state = state
            self._analysis_profile_changed()
            return

        self._restoring_generation_state = True
        try:
            s_idx = self.sport_combo.findData(state.sport_id)
            if s_idx >= 0:
                self.sport_combo.setCurrentIndex(s_idx)
            self._populate_modes_for_current_sport(preferred_mode_id=state.mode_id)
            try:
                subj = SubjectType(state.subject_type)
            except ValueError:
                subj = SubjectType.ALL
            self._populate_subjects_for_current_mode(
                preferred_subject=subj,
                preferred_participant_id=state.participant_id,
            )
            self._rebuild_mode_options_ui(preserve_values=state.mode_options)
            sens_idx = self.sensitivity_combo.findData(state.sensitivity)
            if sens_idx >= 0:
                self.sensitivity_combo.setCurrentIndex(sens_idx)
            iv_idx = self.sample_interval_combo.findData(state.sample_interval_ms)
            if iv_idx >= 0:
                self.sample_interval_combo.setCurrentIndex(iv_idx)
        finally:
            self._restoring_generation_state = False
        self._analysis_profile_changed()

    def _open_participants_dialog(self) -> None:
        if self.session is None:
            return
        sport = self.sport_registry.get_sport(self._current_sport_id())
        mode = self._current_mode()
        if sport is None or mode is None:
            return
        from sports_shorts.ui.participants_dialog import ParticipantsAndTaggingDialog

        dlg = ParticipantsAndTaggingDialog(
            self.session.repository,
            self.sport_registry,
            sport,
            mode,
            self._current_source(),
            playhead_ms=self.media_player.position(),
            active_subject_type=self._current_subject_type(),
            active_participant_id=self._current_participant_id(),
            active_mode_options=self._current_mode_options(),
            parent=self,
        )
        dlg.exec()
        self._populate_participants_combo(preferred_participant_id=self._current_participant_id())
        self._analysis_profile_changed()
        self._update_project_controls()
        if dlg.generated_result is not None:
            res = dlg.generated_result
            self._show_analysis(res.run, res.outcome.candidates)
            self.status_label.setText(
                res.outcome.shortage_notice
                or f"Built {len(res.outcome.candidates)} semantic candidate(s) for {tr(mode.display_name)}."
            )
            self.status_label.setStyleSheet("color: #166534;" if res.outcome.candidates else "color: #92400e;")

    def _build_candidates_from_tags(self) -> None:
        source = self._current_source()
        if self.session is None or source is None or source.metadata is None:
            return
        if self._unsupported_saved_state is not None:
            self._show_error("Unsupported highlight mode", "Select a supported sport and highlight mode first.")
            return
        request = self._build_current_request(source)
        try:
            result = persist_semantic_selection_run(
                self.session.repository,
                self.sport_registry,
                source,
                request,
            )
        except SportsShortsError as exc:
            self._show_error("Could not build semantic candidates", str(exc))
            return
        self._show_analysis(result.run, result.outcome.candidates)
        count = len(result.outcome.candidates)
        uncertain = len(result.outcome.uncertain_review_events)
        msg = result.outcome.shortage_notice or f"Built {count} candidate(s) from tagged events."
        if uncertain and not result.outcome.shortage_notice:
            msg += f" ({uncertain} uncertain-identity event(s) held in separate review queue.)"
        self.status_label.setText(msg)
        self.status_label.setStyleSheet("color: #166534;" if count else "color: #92400e;")

    def _set_candidate_controls_enabled(self, enabled: bool) -> None:
        has_candidate = enabled and self._selected_candidate_id in self._analysis_candidates
        for control in (
            self.candidate_start_input,
            self.candidate_end_input,
            self.save_boundaries_button,
            self.accept_candidate_button,
            self.reject_candidate_button,
            self.split_candidate_button,
        ):
            control.setEnabled(has_candidate)
        has_acceptable = bool(
            enabled
            and any(
                c.status in {CandidateStatus.PROPOSED, CandidateStatus.REJECTED}
                for c in self._analysis_candidates.values()
            )
        )
        has_rejectable = bool(
            enabled
            and any(c.status is not CandidateStatus.REJECTED for c in self._analysis_candidates.values())
        )
        self.accept_all_button.setEnabled(has_acceptable)
        self.reject_all_button.setEnabled(has_rejectable)
        self.candidate_autostop_checkbox.setEnabled(bool(has_candidate))
        self.candidate_loop_checkbox.setEnabled(bool(has_candidate))
        self.merge_candidates_button.setEnabled(
            bool(enabled and len(self.candidate_list.selectedItems()) >= 2)
        )

    def _accept_all_proposed(self) -> None:
        if not self.session or not self._analysis_run:
            return
        targets = [
            c
            for c in self._analysis_candidates.values()
            if c.status in {CandidateStatus.PROPOSED, CandidateStatus.REJECTED}
        ]
        if not targets:
            return
        updated_items = [replace(c, status=CandidateStatus.ACCEPTED) for c in targets]
        try:
            repo = AnalysisRepository(self.session.repository)
            repo.save_review_changes(self._analysis_run.run_id, [], updated_items)
        except SportsShortsError as exc:
            self._show_error("Could not accept candidates", str(exc))
            return
        by_id = {c.candidate_id: c for c in self._analysis_candidates.values()}
        for item in updated_items:
            by_id[item.candidate_id] = item
        self._show_analysis(self._analysis_run, list(by_id.values()), self._selected_candidate_id)
        self.status_label.setText(tr("All proposed highlights accepted for export."))
        self.status_label.setStyleSheet("color: #166534;")

    def _reject_all_candidates(self) -> None:
        if not self.session or not self._analysis_run:
            return
        targets = [c for c in self._analysis_candidates.values() if c.status is not CandidateStatus.REJECTED]
        if not targets:
            return
        has_reviewed = any(c.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED} for c in targets)
        if has_reviewed:
            answer = QMessageBox.question(
                self,
                tr("Reject all highlights?"),
                tr("Mark all highlights in this list as Rejected? You can still accept any of them again."),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        updated_items = [replace(c, status=CandidateStatus.REJECTED) for c in targets]
        try:
            repo = AnalysisRepository(self.session.repository)
            repo.save_review_changes(self._analysis_run.run_id, [], updated_items)
        except SportsShortsError as exc:
            self._show_error("Could not reject candidates", str(exc))
            return
        by_id = {c.candidate_id: c for c in self._analysis_candidates.values()}
        for item in updated_items:
            by_id[item.candidate_id] = item
        self._show_analysis(self._analysis_run, list(by_id.values()), self._selected_candidate_id)
        self.status_label.setText(tr("All highlights marked as Rejected."))
        self.status_label.setStyleSheet("color: #6b7280;")

    def _clear_analysis_view(self) -> None:
        self._analysis_run = None
        self._analysis_candidates.clear()
        self._selected_candidate_id = None
        self.candidate_list.blockSignals(True)
        self.candidate_list.clear()
        self.candidate_list.blockSignals(False)
        self.candidate_details_label.setText("Analyze a source or add a missed moment for review.")
        self.candidate_start_input.setValue(0.0)
        self.candidate_end_input.setValue(0.0)
        source = self._current_source()
        duration_ms = source.metadata.duration_ms if source and source.metadata else 0
        self.candidate_timeline.set_data(duration_ms, self.media_player.position(), [])
        self._set_candidate_controls_enabled(False)

    def _load_latest_analysis(self, source: MediaSource) -> None:
        if not self.session or not source.local_path:
            self._clear_analysis_view()
            return
        try:
            repository = AnalysisRepository(self.session.repository)
            run = repository.latest_run(source.source_id)
            if run is None:
                self._clear_analysis_view()
                self.candidate_details_label.setText("No saved analysis for this source. Choose a sport profile and analyze it.")
                return
            candidates = repository.list_candidates(run.run_id)
            try:
                candidates = SemanticHighlightRepository(self.session.repository).hydrate_candidates(candidates)
            except SportsShortsError:
                pass
        except SportsShortsError as exc:
            self._clear_analysis_view()
            self.candidate_details_label.setText(str(exc))
            return
        self._show_analysis(run, candidates)

    def _show_analysis(
        self,
        run: AnalysisRun,
        candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
        selected_id: str | None = None,
    ) -> None:
        self._analysis_run = run
        use_chronological = False
        if run.configuration.get("kind") == "badminton-rally-segmentation":
            order_pref = str(
                self._current_mode_options().get(
                    "clip_ordering",
                    run.configuration.get("ordering", "chronological"),
                )
            )
            use_chronological = order_pref == "chronological"
        elif str(self._current_mode_options().get("clip_ordering", "")) == "chronological":
            use_chronological = True

        if use_chronological:
            ordered_candidates = sorted(
                candidates,
                key=lambda candidate: (candidate.start_ms, -candidate.overall_score, candidate.candidate_id),
            )
        else:
            ordered_candidates = sorted(
                candidates,
                key=lambda candidate: (-candidate.overall_score, candidate.start_ms, candidate.candidate_id),
            )
        self._analysis_candidates = {candidate.candidate_id: candidate for candidate in ordered_candidates}
        self._selected_candidate_id = None
        self.candidate_list.blockSignals(True)
        self.candidate_list.clear()
        for candidate in ordered_candidates:
            status_text = tr(candidate.status.value.title())
            item = QListWidgetItem(
                f"{_format_timestamp(candidate.start_ms)}–{_format_timestamp(candidate.end_ms)}  ·  "
                f"{(candidate.end_ms - candidate.start_ms) / 1000:.1f}s  ·  "
                f"rank {candidate.overall_score:.0f}/100  ·  {status_text}"
            )
            item.setData(Qt.ItemDataRole.UserRole, candidate.candidate_id)
            item.setToolTip("Ranking score is a review aid, not a probability.")
            self.candidate_list.addItem(item)
        if candidates:
            row = next(
                (index for index in range(self.candidate_list.count())
                 if self.candidate_list.item(index).data(Qt.ItemDataRole.UserRole) == selected_id),
                0,
            )
            self.candidate_list.setCurrentRow(row)
        self.candidate_list.blockSignals(False)
        self.candidate_timeline.set_data(
            run.source_duration_ms, self.media_player.position(), ordered_candidates
        )
        self.merge_candidates_button.setEnabled(False)
        if candidates:
            self._candidate_selected(self.candidate_list.currentItem(), None)
        else:
            self.candidate_details_label.setText(
                "No moments passed this sensitivity threshold. Try Exploratory or mark a missed moment manually."
            )
            self._set_candidate_controls_enabled(False)

    def _candidate_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            self._selected_candidate_id = None
            self._set_candidate_controls_enabled(False)
            self.merge_candidates_button.setEnabled(len(self.candidate_list.selectedItems()) >= 2)
            return
        candidate_id = current.data(Qt.ItemDataRole.UserRole)
        candidate = self._analysis_candidates.get(candidate_id)
        if candidate is None:
            return
        self._selected_candidate_id = candidate_id
        evidence_lines = [
            f"{item.name}: {'unavailable' if item.value is None else f'{item.value:.2f}'} — {item.explanation}"
            for item in candidate.evidence
        ]
        details = (
            f"{_format_timestamp(candidate.start_ms)}–{_format_timestamp(candidate.end_ms)} · "
            f"Rank score {candidate.overall_score:.1f}/100 · {candidate.confidence_label} · {candidate.status.value}. "
            "This is not a probability."
        )
        if candidate.mode_id or candidate.provenance:
            meta_parts = [f"Provenance: {candidate.provenance}"]
            if candidate.mode_id:
                meta_parts.append(f"Mode: {candidate.mode_id}")
            if candidate.detection_confidence is not None:
                meta_parts.append(f"Det conf: {candidate.detection_confidence:.0%}")
            if candidate.duplicate_group_id:
                meta_parts.append(f"Group: {candidate.duplicate_group_id}")
            details += "\n" + " · ".join(meta_parts)
        if candidate.selection_explanation:
            details += f"\n{candidate.selection_explanation}"
        if evidence_lines:
            details += "\n" + "\n".join(evidence_lines)
        if candidate.user_notes:
            details += f"\nReviewer notes: {candidate.user_notes}"
        self.candidate_details_label.setText(details)
        self.candidate_start_input.setValue(candidate.start_ms / 1000.0)
        self.candidate_end_input.setValue(candidate.end_ms / 1000.0)
        self._set_candidate_controls_enabled(True)
        self.merge_candidates_button.setEnabled(len(self.candidate_list.selectedItems()) >= 2)
        self.candidate_loop_checkbox.setChecked(False)
        self._candidate_autostop_armed = True
        self.media_player.setPosition(candidate.start_ms)
        self.candidate_timeline.set_data(
            self.media_player.duration(), self.media_player.position(), list(self._analysis_candidates.values())
        )

    def _start_analysis(self) -> None:
        if self.import_worker is not None or self.analysis_worker is not None:
            return
        source = self._current_source()
        if not self.session or not source or not source.local_path or not source.metadata:
            return
        if self._unsupported_saved_state is not None:
            self._show_error(
                "Could not start analysis",
                "This project references an unsupported sport or highlight mode. Choose a supported mode first.",
            )
            return
        mode = self._current_mode()
        assess = self.sport_registry.assess_mode(self._current_mode_id())
        has_implemented_auto_runner = bool(
            mode is not None and (mode.is_heuristic_legacy or mode.mode_id == "badminton.rally")
        )
        if mode is None or not assess.automatic_analysis_enabled or not has_implemented_auto_runner:
            reason = " ".join(assess.missing_required_reasons) or (
                "Automatic detection is unavailable for this mode; use Participants & Tagging for manual tagging."
            )
            self._show_error("Could not start analysis", reason)
            return
        participants = SemanticHighlightRepository(self.session.repository).list_participants(
            sport_id=self._current_sport_id(),
            source_id=source.source_id,
        )
        request = self._build_current_request(source)
        validation = validate_highlight_request(
            self.sport_registry,
            request,
            participants,
            require_automatic_detector=True,
        )
        if not validation.is_valid:
            self._show_error("Could not start analysis", " ".join(validation.errors))
            return
        try:
            repository = AnalysisRepository(self.session.repository)
            if repository.has_reviewed_candidates(source.source_id):
                answer = QMessageBox.question(
                    self,
                    "Run analysis again?",
                    "This creates a new analysis run. Earlier accepted and edited candidates will be preserved. Continue?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
        except SportsShortsError as exc:
            self._show_error("Could not start analysis", str(exc))
            return

        self._active_analysis_snapshot = (source.source_id, self._current_sport_id(), self._current_mode_id())
        self.analysis_progress.setValue(0)
        self.analysis_progress.show()
        self.cancel_analysis_button.show()
        self.status_label.setText(tr("Starting local highlight analysis…"))
        self.status_label.setStyleSheet("color: #0369a1; font-weight: 500;")
        self.analysis_worker = AnalysisWorker(
            self.session.repository,
            source,
            self._current_config(),
            request=request,
        )
        self.analysis_worker.progress_changed.connect(self._analysis_progress_changed)
        self.analysis_worker.analysis_succeeded.connect(self._analysis_succeeded)
        self.analysis_worker.analysis_failed.connect(self._analysis_failed)
        self.analysis_worker.analysis_cancelled.connect(self._analysis_cancelled)
        self.analysis_worker.finished.connect(self._analysis_worker_finished)
        self.analysis_worker.start()
        self._update_project_controls()

    def _open_clip_generation(self) -> None:
        if not self.session or self.import_worker is not None or self.analysis_worker is not None:
            return
        source = self._current_source()
        if not source or not source.local_path or not source.metadata:
            return
        dialog = ClipGenerationDialog(
            self.session.repository,
            source,
            list(self._analysis_candidates.values()),
            self,
        )
        dialog.exec()
        self._load_latest_analysis(source)
        self.status_label.setText(tr("Clip generation panel closed."))
        self.status_label.setStyleSheet("color: #374151;")

    def _open_production_studio(self) -> None:
        if not self.session or self.import_worker is not None or self.analysis_worker is not None:
            return
        source = self._current_source()
        if not source or not source.local_path or not source.metadata:
            return
        from sports_shorts.ui.production_studio_dialog import ProductionStudioDialog

        try:
            dialog = ProductionStudioDialog(
                self.session.repository,
                source,
                list(self._analysis_candidates.values()),
                parent=self,
                highlight_mode_id=self._current_mode_id(),
                subject_label=self._current_subject_label(),
            )
        except SportsShortsError as exc:
            QMessageBox.information(self, tr("Timeline & Batch Studio"), tr(str(exc)))
            return
        dialog.exec()
        self.status_label.setText(tr("Timeline & Batch Studio closed."))
        self.status_label.setStyleSheet("color: #374151;")

    def _open_text_overlay_editor(self) -> None:
        if self.import_worker is not None or self.analysis_worker is not None:
            return
        from sports_shorts.composition.models import AspectRatio, CompositionConfig, FramingMode
        from sports_shorts.composition.policies import apply_policy_defaults
        from sports_shorts.editing.models import EditPlan
        from sports_shorts.editing.repository import EditPlanRepository
        from sports_shorts.ui.text_overlay_editor_dialog import TextOverlayEditorDialog

        source = self._current_source()
        repo = self.session.repository if self.session is not None else None
        initial_plan = EditPlan()
        if repo is not None and source is not None:
            try:
                initial_plan = EditPlanRepository(repo).load(source.source_id) or EditPlan()
            except SportsShortsError:
                initial_plan = EditPlan()
        selected_cands = [
            c
            for c in self._analysis_candidates.values()
            if c.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}
        ]
        default_sport = selected_cands[0].sport if selected_cands else None
        if default_sport in {Sport.BADMINTON, Sport.TENNIS}:
            default_comp = apply_policy_defaults(CompositionConfig(aspect_ratio=AspectRatio.VERTICAL), default_sport)
        else:
            default_comp = CompositionConfig(aspect_ratio=AspectRatio.VERTICAL, framing_mode=FramingMode.FIT_BACKGROUND)
        dialog = TextOverlayEditorDialog(
            source=source if (source and source.local_path and source.metadata) else None,
            candidates=selected_cands if (source and source.metadata and source.metadata.width >= source.metadata.height) else (),
            composition_config=default_comp,
            initial_plan=initial_plan,
            project_repository=repo,
            initial_candidate_id=self._selected_candidate_id,
            allow_apply=bool(repo is not None and source is not None),
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted and repo is not None and source is not None:
            try:
                EditPlanRepository(repo).save(source.source_id, dialog.edit_plan)
            except SportsShortsError:
                pass
        self.status_label.setText(tr("Text Overlay Editor closed."))
        self.status_label.setStyleSheet("color: #374151;")

    def _analysis_progress_changed(self, percent: int, message: str) -> None:
        self.analysis_progress.setValue(percent)
        self.status_label.setText(tr(message))
        self.status_label.setStyleSheet("color: #0369a1; font-weight: 500;")

    def _analysis_succeeded(self, result: AnalysisResult) -> None:
        # Preserve original running-request snapshot so mid-run UI changes NEVER relabel results (Spec §6.2)
        snapshot = self._active_analysis_snapshot
        snap_sport_id = snapshot[1] if snapshot else result.run.sport.value
        snap_mode_id = snapshot[2] if snapshot else f"{result.run.sport.value}.general"
        is_semantic_auto = result.run.configuration.get("kind") == "badminton-rally-segmentation"
        if is_semantic_auto:
            tagged_candidates = tuple(result.candidates)
        else:
            tagged_candidates = tuple(
                replace(
                    c,
                    sport_id=snap_sport_id,
                    mode_id=snap_mode_id,
                    provenance="heuristic",
                )
                for c in result.candidates
            )
            if self.session is not None and tagged_candidates:
                try:
                    SemanticHighlightRepository(self.session.repository).save_candidate_links(
                        [
                            CandidateSemanticLink(
                                candidate_id=c.candidate_id,
                                sport_id=snap_sport_id,
                                mode_id=snap_mode_id,
                                provenance="heuristic",
                                selection_explanation=f"Heuristic run ({snap_mode_id}).",
                            )
                            for c in tagged_candidates
                        ]
                    )
                except SportsShortsError:
                    pass
        self._show_analysis(result.run, tagged_candidates)
        if snapshot and (snap_sport_id != self._current_sport_id() or snap_mode_id != self._current_mode_id()):
            self.status_label.setText(
                f"Completed earlier {snap_mode_id} run ({len(tagged_candidates)} candidate(s)); "
                "results stayed tagged to the original request."
            )
        else:
            self.status_label.setText(
                tr(f"Analysis complete · {len(tagged_candidates)} candidate(s). Review the evidence and timestamps.")
            )
        self.status_label.setStyleSheet("color: #166534;")

    def _analysis_failed(self, message: str) -> None:
        localized = tr(message)
        self.status_label.setText(localized)
        self.status_label.setStyleSheet("color: #991b1b;")
        QMessageBox.warning(self, tr("Highlight analysis failed"), localized)

    def _analysis_cancelled(self) -> None:
        self.status_label.setText(tr("Analysis cancelled safely. No partial run or candidate was saved."))
        self.status_label.setStyleSheet("color: #6b7280;")

    def _analysis_worker_finished(self) -> None:
        worker = self.analysis_worker
        self.analysis_worker = None
        self._active_analysis_snapshot = None
        self.analysis_progress.hide()
        self.cancel_analysis_button.hide()
        self._update_project_controls()
        if worker:
            worker.deleteLater()

    def _cancel_analysis(self) -> None:
        if self.analysis_worker:
            self.cancel_analysis_button.setEnabled(False)
            self.status_label.setText(tr("Cancelling analysis safely…"))
            self.status_label.setStyleSheet("color: #92400e;")
            self.analysis_worker.cancel()

    def _save_candidate_boundaries(self) -> None:
        candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
        if not candidate or not self.session:
            return
        start_ms = round(self.candidate_start_input.value() * 1_000)
        end_ms = round(self.candidate_end_input.value() * 1_000)
        try:
            duration_ms = self._analysis_run.source_duration_ms if self._analysis_run else 0
            if start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms:
                raise AnalysisError("Enter boundaries with 0 ≤ start < end ≤ source duration.")
            updated = replace(
                candidate,
                start_ms=start_ms,
                end_ms=end_ms,
                status=CandidateStatus.EDITED,
                user_notes=_append_note(candidate.user_notes, "Boundaries edited by reviewer."),
            )
            AnalysisRepository(self.session.repository).update_candidate(updated)
        except SportsShortsError as exc:
            self._show_error("Could not save candidate", str(exc))
            return
        self._analysis_candidates[updated.candidate_id] = updated
        self._show_analysis(self._analysis_run, list(self._analysis_candidates.values()), updated.candidate_id)

    def _set_candidate_status(self, status: CandidateStatus) -> None:
        candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
        if not candidate or not self.session:
            return
        updated = replace(candidate, status=status)
        try:
            AnalysisRepository(self.session.repository).update_candidate(updated)
        except SportsShortsError as exc:
            self._show_error("Could not update candidate", str(exc))
            return
        self._analysis_candidates[updated.candidate_id] = updated
        self._show_analysis(self._analysis_run, list(self._analysis_candidates.values()), updated.candidate_id)

    def _add_manual_candidate(self) -> None:
        source = self._current_source()
        if not self.session or not source or not source.local_path or not source.metadata:
            return
        duration_ms = source.metadata.duration_ms
        position_ms = self.media_player.position()
        start_ms = max(0, position_ms - 2_000)
        end_ms = min(duration_ms, position_ms + 2_000)
        if end_ms <= start_ms:
            start_ms = max(0, duration_ms - 4_000)
            end_ms = duration_ms
        if end_ms <= start_ms:
            self._show_error("Cannot add candidate", "The source duration is too short to create a candidate range.")
            return
        try:
            analysis_repository = AnalysisRepository(self.session.repository)
            run = self._analysis_run or analysis_repository.latest_run(source.source_id)
            if run is None:
                run = new_manual_run(source, self._current_config())
            candidate = HighlightCandidate(
                candidate_id=uuid.uuid4().hex,
                run_id=run.run_id,
                source_id=source.source_id,
                start_ms=start_ms,
                end_ms=end_ms,
                sport=run.sport,
                overall_score=0.0,
                confidence_label="Manual review",
                evidence=(SignalEvidence("manual_review", 1.0, "Reviewer marked this interval as a missed highlight."),),
                detector_versions=dict(run.detector_versions),
                status=CandidateStatus.EDITED,
                user_notes="Manually added; no detector evidence is claimed.",
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            candidate.validate_duration(duration_ms)
            if analysis_repository.get_run(run.run_id) is None:
                analysis_repository.save_run_and_candidates(run, [candidate])
            else:
                analysis_repository.save_candidates(run.run_id, [candidate])
            self._show_analysis(run, [*analysis_repository.list_candidates(run.run_id)], candidate.candidate_id)
            self.status_label.setText("Missed moment added for human review.")
        except SportsShortsError as exc:
            self._show_error("Could not add missed moment", str(exc))

    def _merge_selected_candidates(self) -> None:
        if not self.session or not self._analysis_run:
            return
        selected = [
            self._analysis_candidates[item.data(Qt.ItemDataRole.UserRole)]
            for item in self.candidate_list.selectedItems()
            if item.data(Qt.ItemDataRole.UserRole) in self._analysis_candidates
        ]
        if len(selected) < 2:
            return
        if any(candidate.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED} for candidate in selected):
            answer = QMessageBox.question(
                self,
                "Merge reviewed candidates?",
                "Merging changes the selected candidates to Rejected and adds one merged candidate. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        new_candidate_id = uuid.uuid4().hex
        evidence_by_key = {
            (item.name, item.value, item.explanation): item
            for candidate in selected
            for item in candidate.evidence
        }
        merged = HighlightCandidate(
            candidate_id=new_candidate_id,
            run_id=self._analysis_run.run_id,
            source_id=self._analysis_run.source_id,
            start_ms=min(candidate.start_ms for candidate in selected),
            end_ms=max(candidate.end_ms for candidate in selected),
            sport=self._analysis_run.sport,
            overall_score=max(candidate.overall_score for candidate in selected),
            confidence_label="Reviewer merged",
            evidence=tuple(evidence_by_key.values()),
            detector_versions=dict(self._analysis_run.detector_versions),
            status=CandidateStatus.EDITED,
            user_notes=f"Merged by reviewer from {len(selected)} candidates.",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        updates = [
            replace(candidate, status=CandidateStatus.REJECTED, user_notes=_append_note(candidate.user_notes, f"Merged into {new_candidate_id}."))
            for candidate in selected
        ]
        try:
            AnalysisRepository(self.session.repository).save_review_changes(self._analysis_run.run_id, [merged], updates)
            all_candidates = [candidate for candidate in self._analysis_candidates.values() if candidate.candidate_id not in {item.candidate_id for item in selected}]
            self._show_analysis(self._analysis_run, [*all_candidates, *updates, merged], merged.candidate_id)
        except SportsShortsError as exc:
            self._show_error("Could not merge candidates", str(exc))

    def _split_candidate_at_playhead(self) -> None:
        candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
        if not self.session or not self._analysis_run or not candidate:
            return
        split_ms = self.media_player.position()
        if not candidate.start_ms < split_ms < candidate.end_ms:
            self._show_error("Cannot split candidate", "Move the playhead strictly between this candidate's start and end times.")
            return
        if candidate.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}:
            answer = QMessageBox.question(
                self,
                "Split reviewed candidate?",
                "This marks the selected candidate Rejected and adds two proposed candidates. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        timestamp = datetime.now(timezone.utc).isoformat()
        common = {
            "run_id": candidate.run_id,
            "source_id": candidate.source_id,
            "sport": candidate.sport,
            "overall_score": candidate.overall_score,
            "confidence_label": candidate.confidence_label,
            "evidence": candidate.evidence,
            "detector_versions": dict(candidate.detector_versions),
            "status": CandidateStatus.PROPOSED,
            "created_at": timestamp,
        }
        left = HighlightCandidate(
            candidate_id=uuid.uuid4().hex,
            start_ms=candidate.start_ms,
            end_ms=split_ms,
            user_notes=f"Split from {candidate.candidate_id}.",
            **common,
        )
        right = HighlightCandidate(
            candidate_id=uuid.uuid4().hex,
            start_ms=split_ms,
            end_ms=candidate.end_ms,
            user_notes=f"Split from {candidate.candidate_id}.",
            **common,
        )
        updated = replace(candidate, status=CandidateStatus.REJECTED, user_notes=_append_note(candidate.user_notes, "Split into two proposed candidates."))
        try:
            repo = AnalysisRepository(self.session.repository)
            repo.save_review_changes(candidate.run_id, [left, right], [updated])
            candidates = [item for item in self._analysis_candidates.values() if item.candidate_id != candidate.candidate_id]
            self._show_analysis(self._analysis_run, [*candidates, updated, left, right], left.candidate_id)
        except SportsShortsError as exc:
            self._show_error("Could not split candidate", str(exc))

    def _validate_url(self) -> None:
        try:
            source = validate_youtube_url(
                self.url_input.text(),
                authorization_confirmed=self.authorized_checkbox.isChecked(),
            )
        except SportsShortsError as exc:
            self.url_status_label.setText(tr(str(exc)))
            self.url_status_label.setStyleSheet("color: #991b1b;")
            return
        try:
            UnavailableAuthorizedUrlAdapter().acquire(source, Path("."))
        except SportsShortsError as exc:
            self.url_status_label.setText(tr(str(exc)))
            self.url_status_label.setStyleSheet("color: #92400e;")

    def _source_selected(self, current: QListWidgetItem | None, previous: QListWidgetItem | None) -> None:
        del previous
        if current is None:
            self.media_player.stop()
            self.media_player.setSource(QUrl())
            self.play_button.setEnabled(False)
            self.candidate_autostop_checkbox.setEnabled(False)
            self.candidate_loop_checkbox.setEnabled(False)
            self._show_metadata(None)
            self._clear_analysis_view()
            return
        source = self._sources.get(current.data(Qt.ItemDataRole.UserRole))
        if source is None:
            return
        self._show_metadata(source.metadata)
        if source.local_path and Path(source.local_path).is_file():
            self.media_player.setSource(QUrl.fromLocalFile(source.local_path))
            self.play_button.setEnabled(True)
            self.status_label.setText("Source selected. Use Play or the timeline slider to preview and seek.")
            self.status_label.setStyleSheet("color: #374151;")
            self._load_latest_analysis(source)
        elif source.local_path:
            self.media_player.stop()
            self.media_player.setSource(QUrl())
            self.play_button.setEnabled(False)
            self.candidate_autostop_checkbox.setEnabled(False)
            self.candidate_loop_checkbox.setEnabled(False)
            self._load_latest_analysis(source)
            self.status_label.setText(
                "Source file was moved or deleted on disk. Open Settings & Diagnostics to relink it."
            )
            self.status_label.setStyleSheet("color: #92400e;")
        else:
            self.media_player.stop()
            self.media_player.setSource(QUrl())
            self.play_button.setEnabled(False)
            self.candidate_autostop_checkbox.setEnabled(False)
            self.candidate_loop_checkbox.setEnabled(False)
            self._clear_analysis_view()
            self.status_label.setText("This URL has no locally acquired media. Import an authorized local video to preview it.")

    def _show_metadata(self, metadata: MediaMetadata | None) -> None:
        if metadata is None:
            values = {key: "—" for key in self.metadata_labels}
        else:
            res_text = f"{metadata.width} × {metadata.height}"
            if metadata.rotation_degrees:
                res_text += f" · {metadata.rotation_degrees}°"
            fps_text = f"{metadata.frame_rate:.3f} fps" if metadata.frame_rate is not None else "Unavailable"
            if metadata.frame_rate_type.value != "unknown":
                fps_text += f" ({metadata.frame_rate_type.value.upper()})"
            codec_text = metadata.video_codec
            if metadata.is_hdr:
                codec_text += " · HDR"
            if metadata.bit_depth and metadata.bit_depth > 8:
                codec_text += f" {metadata.bit_depth}-bit"
            if not metadata.capability.previewable:
                codec_text += " · preview limited"
            values = {
                "duration": _format_duration(metadata.duration_ms),
                "resolution": res_text,
                "frame_rate": fps_text,
                "video_codec": codec_text,
                "audio": (
                    f"{metadata.audio_stream_count} · {metadata.audio_codec or 'codec unavailable'}"
                    if metadata.audio_stream_count
                    else "None"
                ),
                "container": metadata.container_format,
                "file_size": _format_bytes(metadata.file_size_bytes),
                "bit_rate": f"{metadata.bit_rate / 1000:.0f} kb/s" if metadata.bit_rate else "Unavailable",
            }
        for key, text in values.items():
            self.metadata_labels[key].setText(text)
            if metadata is not None and metadata.capability.warnings:
                self.metadata_labels[key].setToolTip("\n".join(metadata.capability.warnings))
            else:
                self.metadata_labels[key].setToolTip("")

    def _play_selected_candidate(self, item: QListWidgetItem | None = None) -> None:
        del item
        candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
        if candidate is None or not self.play_button.isEnabled():
            return
        self._candidate_autostop_armed = True
        self.media_player.setPosition(candidate.start_ms)
        self.media_player.play()

    def _toggle_playback(self) -> None:
        if self.media_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        else:
            candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
            if candidate is not None and self.candidate_autostop_checkbox.isChecked():
                pos = self.media_player.position()
                if pos >= candidate.end_ms or pos < candidate.start_ms:
                    self.media_player.setPosition(candidate.start_ms)
                self._candidate_autostop_armed = True
            self.media_player.play()

    def _playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_button.setText(tr("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play"))

    def _position_changed(self, position_ms: int) -> None:
        candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
        if candidate is not None and position_ms >= candidate.end_ms:
            if self.candidate_loop_checkbox.isChecked():
                self.media_player.setPosition(candidate.start_ms)
                return
            if self.candidate_autostop_checkbox.isChecked() and self._candidate_autostop_armed:
                self._candidate_autostop_armed = False
                self.media_player.pause()
                if position_ms > candidate.end_ms:
                    self.media_player.setPosition(candidate.end_ms)
                if not self._seek_dragging:
                    self.seek_slider.setValue(candidate.end_ms)
                self._update_playback_time(candidate.end_ms, self.media_player.duration())
                self.candidate_timeline.set_position(candidate.end_ms)
                self.status_label.setText(tr("Paused at end of selected highlight."))
                self.status_label.setStyleSheet("color: #374151;")
                return
        if not self._seek_dragging:
            self.seek_slider.setValue(position_ms)
        self._update_playback_time(position_ms, self.media_player.duration())
        self.candidate_timeline.set_position(position_ms)

    def _duration_changed(self, duration_ms: int) -> None:
        self.seek_slider.setRange(0, max(0, duration_ms))
        source = self._current_source()
        if source and source.metadata:
            self.candidate_timeline.set_data(duration_ms, self.media_player.position(), list(self._analysis_candidates.values()))
            self.candidate_start_input.setMaximum(duration_ms / 1000.0)
            self.candidate_end_input.setMaximum(duration_ms / 1000.0)
        self._update_playback_time(self.media_player.position(), duration_ms)

    def _seek_started(self) -> None:
        self._seek_dragging = True

    def _seek_finished(self) -> None:
        pos = self.seek_slider.value()
        candidate = self._analysis_candidates.get(self._selected_candidate_id or "")
        self._candidate_autostop_armed = bool(
            candidate is not None and candidate.start_ms <= pos < candidate.end_ms
        )
        self.media_player.setPosition(pos)
        self._seek_dragging = False

    def _update_playback_time(self, position: int, duration: int) -> None:
        self.playback_time_label.setText(f"{_format_duration(position)} / {_format_duration(duration)}")

    def _playback_error(self, error: QMediaPlayer.Error, error_string: str) -> None:
        del error
        if error_string:
            self.status_label.setText(tr(f"Preview could not play this file: {error_string}"))
            self.status_label.setStyleSheet("color: #991b1b;")

    def _update_project_controls(self) -> None:
        has_project = self.session is not None
        busy = self.import_worker is not None or self.analysis_worker is not None
        self.source_list.setEnabled(not busy)
        self.import_local_button.setEnabled(has_project and not busy)
        self.create_project_button.setEnabled(not busy)
        self.open_project_button.setEnabled(not busy)
        self.create_project_action.setEnabled(not busy)
        self.open_project_action.setEnabled(not busy)
        self.validate_url_button.setEnabled(not busy)
        self.candidate_list.setEnabled(not busy)
        self.sport_combo.setEnabled(not busy)
        self.mode_combo.setEnabled(not busy)
        self.subject_combo.setEnabled(not busy)
        self.participant_combo.setEnabled(not busy)
        self.mode_options_container.setEnabled(not busy)
        self.sensitivity_combo.setEnabled(not busy)
        self.sample_interval_combo.setEnabled(not busy)
        self.cancel_import_button.setEnabled(self.import_worker is not None)
        source = self._current_source()
        mode = self._current_mode()
        assess = self.sport_registry.assess_mode(self._current_mode_id()) if mode else None
        subject_ok = self._current_subject_type() is SubjectType.ALL or bool(self._current_participant_id())
        options_ok = True
        if mode is not None:
            _cleaned, opt_errors = self.sport_registry.validate_mode_options(
                mode.mode_id, self._current_mode_options()
            )
            options_ok = len(opt_errors) == 0
        auto_ready = bool(
            self._unsupported_saved_state is None
            and mode is not None
            and assess is not None
            and assess.automatic_analysis_enabled
            and subject_ok
            and options_ok
        )
        can_analyze = bool(
            has_project
            and source
            and source.local_path
            and source.metadata
            and auto_ready
            and not busy
        )
        self.analyze_button.setEnabled(can_analyze)
        self.participants_button.setEnabled(bool(has_project and not busy))
        can_build_semantic = bool(
            has_project
            and source
            and source.metadata
            and self._unsupported_saved_state is None
            and mode is not None
            and assess is not None
            and assess.manual_workflow_enabled
            and subject_ok
            and options_ok
            and not busy
        )
        self.build_semantic_button.setEnabled(can_build_semantic)
        can_export = bool(has_project and source and source.local_path and source.metadata and not busy)
        self.generate_shorts_button.setEnabled(can_export)
        self.production_studio_button.setEnabled(can_export)
        self.text_overlay_button.setEnabled(not busy)
        self.add_manual_candidate_button.setEnabled(
            bool(source and source.local_path and source.metadata and not busy)
        )
        self.cancel_analysis_button.setEnabled(self.analysis_worker is not None)
        if busy:
            self._set_candidate_controls_enabled(False)
        elif source and self._selected_candidate_id:
            self._set_candidate_controls_enabled(True)

    def _show_error(self, title: str, message: str) -> None:
        logger.info("Application action failed", extra={"event": "ui_action_failed", "operation": title})
        QMessageBox.warning(self, tr(title), tr(message))

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        workers = (self.import_worker, self.analysis_worker)
        active_workers = [worker for worker in workers if worker is not None]
        if active_workers:
            if self.import_worker is not None:
                self.import_worker.cancel()
            if self.analysis_worker is not None:
                self.analysis_worker.cancel()
            if any(not worker.wait(5000) for worker in active_workers):
                self.status_label.setText("Cancellation is still finishing. Close the app again in a moment.")
                event.ignore()
                return
        self.media_player.stop()
        self.media_player.setSource(QUrl())
        event.accept()


def _format_duration(duration_ms: int) -> str:
    total_seconds = max(0, duration_ms // 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def _format_timestamp(timestamp_ms: int) -> str:
    total_seconds, milliseconds = divmod(max(0, timestamp_ms), 1_000)
    hours, remainder = divmod(total_seconds, 3_600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds:02}.{milliseconds:03}"
    return f"{minutes:02}:{seconds:02}.{milliseconds:03}"


def _append_note(existing: str, note: str) -> str:
    cleaned_note = note.strip()
    if not cleaned_note:
        return existing
    existing = existing.rstrip()
    return f"{existing}\n{cleaned_note}" if existing else cleaned_note


def _format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"
