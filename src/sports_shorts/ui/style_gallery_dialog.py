"""Phase 6 Style Gallery, Editor, Reference Video Analysis, and Auto Style UI."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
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

from sports_shorts.clips.models import OutputMode
from sports_shorts.composition.models import AspectRatio, BackgroundStyle, FramingMode
from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.i18n import tr, translate_widget_tree
from sports_shorts.editing.models import (
    ColorPreset,
    SlowMoFrequencyPreset,
    TextTemplate,
    TransitionType,
    ZoomIntensityPreset,
)
from sports_shorts.highlights.models import HighlightCandidate, Sport
from sports_shorts.media.models import MediaSource
from sports_shorts.styles.models import (
    AudioStyleConfig,
    ColorTheme,
    CompositionPreferences,
    PacingConfig,
    SlowMoConfig,
    StyleCategory,
    StyleProfile,
    TargetPlatform,
    TransitionConfig,
    TypographyTheme,
    ZoomMotionConfig,
    slugify_style_id,
)
from sports_shorts.styles.recommender import StyleRecommendation, recommend_style
from sports_shorts.styles.reference_analyzer import ReferenceAnalysisReport, ReferenceStyleAnalyzer
from sports_shorts.styles.registry import StyleRegistry
from sports_shorts.styles.thumbnails import render_style_thumbnail_qimage


class ReferenceAnalysisWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        file_path: str,
        authorized: bool,
        sport: Sport,
        analyzer: ReferenceStyleAnalyzer | None = None,
    ) -> None:
        super().__init__()
        self.file_path = file_path
        self.authorized = authorized
        self.sport = sport
        self.analyzer = analyzer or ReferenceStyleAnalyzer()
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            report = self.analyzer.analyze(
                self.file_path,
                authorized=self.authorized,
                sport=self.sport,
                cancel_event=self.cancel_event,
            )
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.succeeded.emit(report)


class StyleGalleryDialog(QDialog):
    """Browse built-in and custom styles, run Auto Style, analyze authorized references, and edit profiles."""

    def __init__(
        self,
        registry: StyleRegistry,
        source: MediaSource,
        candidates: list[HighlightCandidate],
        initial_style_id: str | None = None,
        initial_intensity: float = 1.0,
        parent: QWidget | None = None,
        reference_analyzer: ReferenceStyleAnalyzer | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.source = source
        self.candidates = list(candidates)
        self.reference_analyzer = reference_analyzer or ReferenceStyleAnalyzer()
        self._ref_worker: ReferenceAnalysisWorker | None = None
        self._current_profile: StyleProfile | None = None
        self._proposed_report: ReferenceAnalysisReport | None = None
        self.selected_profile: StyleProfile | None = None
        self.selected_intensity: float = initial_intensity

        self._default_sport = candidates[0].sport if candidates else Sport.GENERAL

        self.setWindowTitle("Style Gallery, Editor & Reference Analysis")
        self.resize(1180, 860)

        root = QVBoxLayout(self)

        # Auto Style recommendation strip
        auto_box = QGroupBox("Auto Style Recommendation (local & overridable)")
        auto_layout = QHBoxLayout(auto_box)
        self.platform_combo = QComboBox()
        for label, plat in (
            ("YouTube Shorts", TargetPlatform.YOUTUBE_SHORTS),
            ("TikTok", TargetPlatform.TIKTOK),
            ("Instagram Reels", TargetPlatform.REELS),
            ("General vertical", TargetPlatform.GENERAL),
        ):
            self.platform_combo.addItem(label, plat.value)
        self.auto_scoreboard_check = QCheckBox("Broadcast scoreboard present")
        self.auto_recommend_btn = QPushButton("Auto Recommend Style")
        self.auto_recommend_btn.clicked.connect(self._run_auto_recommend)
        self.auto_reason_label = QLabel("Click Auto Recommend to score available styles for this sport, pacing, and platform.")
        self.auto_reason_label.setWordWrap(True)
        self.auto_reason_label.setStyleSheet("color: #374151;")
        auto_layout.addWidget(QLabel("Target"))
        auto_layout.addWidget(self.platform_combo)
        auto_layout.addWidget(self.auto_scoreboard_check)
        auto_layout.addWidget(self.auto_recommend_btn)
        auto_layout.addWidget(self.auto_reason_label, 1)
        root.addWidget(auto_box)

        body = QHBoxLayout()

        # Left column: filters + visual thumbnail gallery + profile management actions
        left = QVBoxLayout()
        filter_row = QHBoxLayout()
        self.sport_filter = QComboBox()
        self.sport_filter.addItem("All sports", None)
        for sp in Sport:
            self.sport_filter.addItem(sp.value.title(), sp.value)
        self.sport_filter.currentIndexChanged.connect(self._populate_gallery)
        self.category_filter = QComboBox()
        self.category_filter.addItem("All categories", None)
        for cat in StyleCategory:
            if cat is StyleCategory.REFERENCE_PROPOSED:
                continue
            self.category_filter.addItem(cat.value.replace("_", " ").title(), cat.value)
        self.category_filter.currentIndexChanged.connect(self._populate_gallery)
        filter_row.addWidget(QLabel("Sport"))
        filter_row.addWidget(self.sport_filter)
        filter_row.addWidget(QLabel("Category"))
        filter_row.addWidget(self.category_filter)
        left.addLayout(filter_row)

        self.gallery_list = QListWidget()
        self.gallery_list.setIconSize(QSize(72, 104))
        self.gallery_list.setSpacing(4)
        self.gallery_list.currentItemChanged.connect(self._gallery_item_selected)
        left.addWidget(self.gallery_list, 1)

        manage_row1 = QHBoxLayout()
        self.duplicate_btn = QPushButton("Duplicate")
        self.duplicate_btn.clicked.connect(self._duplicate_selected)
        self.rename_btn = QPushButton("Rename")
        self.rename_btn.clicked.connect(self._rename_selected)
        self.reset_btn = QPushButton("Reset Default")
        self.reset_btn.clicked.connect(self._reset_selected)
        manage_row1.addWidget(self.duplicate_btn)
        manage_row1.addWidget(self.rename_btn)
        manage_row1.addWidget(self.reset_btn)
        left.addLayout(manage_row1)

        manage_row2 = QHBoxLayout()
        self.import_btn = QPushButton("Import JSON…")
        self.import_btn.clicked.connect(self._import_style)
        self.export_btn = QPushButton("Export JSON…")
        self.export_btn.clicked.connect(self._export_style)
        self.delete_btn = QPushButton("Delete Custom")
        self.delete_btn.clicked.connect(self._delete_selected)
        manage_row2.addWidget(self.import_btn)
        manage_row2.addWidget(self.export_btn)
        manage_row2.addWidget(self.delete_btn)
        left.addLayout(manage_row2)
        body.addLayout(left, 2)

        # Right column: Tabs for Style Editor + Reference Video Analysis
        self.right_tabs = QTabWidget()
        self.right_tabs.addTab(self._build_editor_tab(), "Style Editor")
        self.right_tabs.addTab(self._build_reference_tab(), "Reference Video Analysis")
        body.addWidget(self.right_tabs, 3)
        root.addLayout(body, 1)

        # Bottom intensity control & Apply/Cancel buttons
        footer = QHBoxLayout()
        footer.addWidget(QLabel("Style intensity"))
        self.intensity_slider = QSlider(Qt.Orientation.Horizontal)
        self.intensity_slider.setRange(0, 150)
        self.intensity_slider.setValue(round(initial_intensity * 100))
        self.intensity_slider.setMaximumWidth(220)
        self.intensity_slider.valueChanged.connect(self._intensity_changed)
        self.intensity_label = QLabel(f"{round(initial_intensity * 100)}%")
        footer.addWidget(self.intensity_slider)
        footer.addWidget(self.intensity_label)
        footer.addStretch(1)
        self.guide_btn = QPushButton("? Visual Guide")
        self.guide_btn.clicked.connect(self._open_visual_guide)
        self.apply_btn = QPushButton("Apply Style to Export")
        self.apply_btn.clicked.connect(self._accept_style)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.guide_btn)
        footer.addWidget(self.apply_btn)
        footer.addWidget(self.cancel_btn)
        root.addLayout(footer)

        self._populate_gallery(select_id=initial_style_id)
        translate_widget_tree(self)

    # ------------------------------------------------------------------
    # Tab builders
    # ------------------------------------------------------------------
    def _build_editor_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        header = QHBoxLayout()
        self.thumb_preview = QLabel()
        self.thumb_preview.setFixedSize(126, 180)
        self.thumb_preview.setStyleSheet("border: 1px solid #334155; background: #0f172a;")
        header.addWidget(self.thumb_preview)

        meta_form = QFormLayout()
        self.name_input = QLineEdit()
        meta_form.addRow("Style name", self.name_input)
        self.desc_input = QLineEdit()
        meta_form.addRow("Description", self.desc_input)
        self.version_label = QLabel("v1.0.0")
        meta_form.addRow("Version & source", self.version_label)
        self.fallback_notes_label = QLabel("")
        self.fallback_notes_label.setWordWrap(True)
        self.fallback_notes_label.setStyleSheet("color: #6b7280;")
        meta_form.addRow("Fallback behavior", self.fallback_notes_label)
        header.addLayout(meta_form, 1)
        layout.addLayout(header)

        params = QFormLayout()
        row_comp = QHBoxLayout()
        self.framing_combo = QComboBox()
        for fm in FramingMode:
            self.framing_combo.addItem(fm.value.replace("_", " ").title(), fm.value)
        self.aspect_combo = QComboBox()
        for ar in AspectRatio:
            self.aspect_combo.addItem(ar.value, ar.value)
        self.scoreboard_check = QCheckBox("Auto scoreboard")
        row_comp.addWidget(self.aspect_combo)
        row_comp.addWidget(self.framing_combo)
        row_comp.addWidget(self.scoreboard_check)
        params.addRow("Composition", row_comp)

        row_pace = QHBoxLayout()
        self.output_mode_combo = QComboBox()
        for om in OutputMode:
            self.output_mode_combo.addItem(om.value.replace("_", " ").title(), om.value)
        self.target_dur_spin = QSpinBox()
        self.target_dur_spin.setRange(5, 180)
        self.target_dur_spin.setSuffix(" s target")
        self.preroll_spin = QSpinBox()
        self.preroll_spin.setRange(0, 5_000)
        self.preroll_spin.setSuffix(" ms pre")
        row_pace.addWidget(self.output_mode_combo)
        row_pace.addWidget(self.target_dur_spin)
        row_pace.addWidget(self.preroll_spin)
        params.addRow("Pacing", row_pace)

        row_fx = QHBoxLayout()
        self.trans_combo = QComboBox()
        self.trans_combo.addItem("Hard cuts", TransitionType.HARD_CUT.value)
        self.trans_combo.addItem("Crossfade", TransitionType.CROSSFADE.value)
        self.zoom_combo = QComboBox()
        for zp in ZoomIntensityPreset:
            self.zoom_combo.addItem(f"Zoom: {zp.value}", zp.value)
        self.slowmo_combo = QComboBox()
        for sp in SlowMoFrequencyPreset:
            self.slowmo_combo.addItem(f"Slow-mo: {sp.value}", sp.value)
        row_fx.addWidget(self.trans_combo)
        row_fx.addWidget(self.zoom_combo)
        row_fx.addWidget(self.slowmo_combo)
        params.addRow("Motion & cuts", row_fx)

        row_color = QHBoxLayout()
        self.color_enabled_check = QCheckBox("Color grade")
        self.contrast_spin = QDoubleSpinBox()
        self.contrast_spin.setRange(0.75, 1.40)
        self.contrast_spin.setSingleStep(0.02)
        self.contrast_spin.setPrefix("C ")
        self.sat_spin = QDoubleSpinBox()
        self.sat_spin.setRange(0.60, 1.50)
        self.sat_spin.setSingleStep(0.02)
        self.sat_spin.setPrefix("S ")
        row_color.addWidget(self.color_enabled_check)
        row_color.addWidget(self.contrast_spin)
        row_color.addWidget(self.sat_spin)
        params.addRow("Color tokens", row_color)

        row_typo = QHBoxLayout()
        self.title_default_check = QCheckBox("Auto headline")
        self.title_text_edit = QLineEdit("Match Highlight")
        self.title_template_combo = QComboBox()
        for tmpl in (TextTemplate.TOP_HEADLINE, TextTemplate.LOWER_THIRD, TextTemplate.CALLOUT):
            self.title_template_combo.addItem(tmpl.value.replace("_", " ").title(), tmpl.value)
        row_typo.addWidget(self.title_default_check)
        row_typo.addWidget(self.title_template_combo)
        row_typo.addWidget(self.title_text_edit, 1)
        params.addRow("Typography", row_typo)

        row_audio = QHBoxLayout()
        self.loudnorm_check = QCheckBox("Loudness normalize")
        self.lufs_spin = QDoubleSpinBox()
        self.lufs_spin.setRange(-24.0, -12.0)
        self.lufs_spin.setSuffix(" LUFS")
        row_audio.addWidget(self.loudnorm_check)
        row_audio.addWidget(self.lufs_spin)
        params.addRow("Audio balance", row_audio)

        layout.addLayout(params)

        self.setting_hint_label = QLabel("")
        self.setting_hint_label.setProperty("_i18n_skip", True)
        self.setting_hint_label.setWordWrap(True)
        self.setting_hint_label.setStyleSheet(
            "background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 6px; padding: 6px 8px; color: #0c4a6e;"
        )
        layout.addWidget(self.setting_hint_label)
        self.framing_combo.currentIndexChanged.connect(lambda: self._show_setting_hint(str(self.framing_combo.currentData())))
        self.output_mode_combo.currentIndexChanged.connect(lambda: self._show_setting_hint(str(self.output_mode_combo.currentData())))
        self.slowmo_combo.currentIndexChanged.connect(lambda: self._show_setting_hint(f"slowmo_{self.slowmo_combo.currentData()}"))
        self.zoom_combo.currentIndexChanged.connect(lambda: self._show_setting_hint("zoom_demo"))
        self._show_setting_hint("smart_track")

        save_row = QHBoxLayout()
        self.save_custom_btn = QPushButton("Save Style Profile")
        self.save_custom_btn.clicked.connect(self._save_editor_profile)
        save_row.addStretch(1)
        save_row.addWidget(self.save_custom_btn)
        layout.addLayout(save_row)
        layout.addStretch(1)
        return tab

    def _show_setting_hint(self, demo_key: str) -> None:
        from sports_shorts.ui.visual_guide_dialog import short_hint_for

        hint = short_hint_for(demo_key)
        if hint:
            self.setting_hint_label.setText(hint)

    def _open_visual_guide(self) -> None:
        from sports_shorts.ui.visual_guide_dialog import VisualGuideDialog

        VisualGuideDialog(initial_tab="framing", parent=self).exec()

    def _build_reference_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(
            QLabel(
                "Analyze an authorized local reference video to extract descriptive editing parameters "
                "(pacing, transitions, color balance, overlay bands, loudness). No footage, logos, or audio "
                "assets are copied; review and edit the proposed style before saving."
            )
        )

        file_row = QHBoxLayout()
        self.ref_path_input = QLineEdit()
        self.ref_path_input.setPlaceholderText("Select an authorized local reference video (.mp4, .mov, .mkv)…")
        self.ref_browse_btn = QPushButton("Browse…")
        self.ref_browse_btn.clicked.connect(self._browse_reference)
        file_row.addWidget(self.ref_path_input, 1)
        file_row.addWidget(self.ref_browse_btn)
        layout.addLayout(file_row)

        self.ref_auth_check = QCheckBox(
            "I own or am authorized to analyze this reference video for descriptive style parameters"
        )
        layout.addWidget(self.ref_auth_check)

        act_row = QHBoxLayout()
        self.ref_sport_combo = QComboBox()
        for sp in Sport:
            self.ref_sport_combo.addItem(sp.value.title(), sp.value)
        self.ref_sport_combo.setCurrentIndex(self.ref_sport_combo.findData(self._default_sport.value))
        self.ref_analyze_btn = QPushButton("Analyze Reference Video")
        self.ref_analyze_btn.clicked.connect(self._start_reference_analysis)
        self.ref_load_proposal_btn = QPushButton("Review Proposal in Editor")
        self.ref_load_proposal_btn.setEnabled(False)
        self.ref_load_proposal_btn.clicked.connect(self._load_reference_proposal)
        act_row.addWidget(QLabel("Sport tag"))
        act_row.addWidget(self.ref_sport_combo)
        act_row.addWidget(self.ref_analyze_btn)
        act_row.addWidget(self.ref_load_proposal_btn)
        layout.addLayout(act_row)

        self.ref_status_label = QLabel("Ready to analyze a bounded sample (<=60s) of an authorized local reference clip.")
        self.ref_status_label.setWordWrap(True)
        self.ref_status_label.setStyleSheet("color: #374151;")
        layout.addWidget(self.ref_status_label)
        layout.addStretch(1)
        return tab

    # ------------------------------------------------------------------
    # Gallery & Editor logic
    # ------------------------------------------------------------------
    def _populate_gallery(self, *_args, select_id: str | None = None) -> None:
        sport_data = self.sport_filter.currentData()
        cat_data = self.category_filter.currentData()
        sport_val = Sport(sport_data) if sport_data else None
        cat_val = StyleCategory(cat_data) if cat_data else None
        styles = self.registry.list_styles(sport=sport_val, category=cat_val)

        target_id = select_id or (self._current_profile.style_id if self._current_profile else None)
        self.gallery_list.blockSignals(True)
        self.gallery_list.clear()
        selected_row = 0
        for row, profile in enumerate(styles):
            tag = "Built-in" if profile.is_builtin else "Custom"
            sports_txt = ", ".join(s.value for s in profile.supported_sports[:3])
            item = QListWidgetItem(
                f"{profile.name} (v{profile.version} · {tag})\n"
                f"{profile.category.value.replace('_', ' ')} · {sports_txt}\n"
                f"{profile.description[:76]}"
            )
            thumb = render_style_thumbnail_qimage(profile, width=72, height=104)
            item.setIcon(QIcon(QPixmap.fromImage(thumb)))
            item.setData(Qt.ItemDataRole.UserRole, profile.style_id)
            self.gallery_list.addItem(item)
            if target_id and profile.style_id == target_id:
                selected_row = row
        self.gallery_list.blockSignals(False)
        if self.gallery_list.count() > 0:
            self.gallery_list.setCurrentRow(selected_row)
            self._gallery_item_selected(self.gallery_list.currentItem(), None)

    def _gallery_item_selected(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        style_id = str(current.data(Qt.ItemDataRole.UserRole))
        try:
            profile = self.registry.get(style_id)
        except SportsShortsError:
            return
        self._load_into_editor(profile)

    def _load_into_editor(self, profile: StyleProfile) -> None:
        self._current_profile = profile
        thumb = render_style_thumbnail_qimage(profile, width=126, height=180)
        self.thumb_preview.setPixmap(QPixmap.fromImage(thumb))
        self.name_input.setText(profile.name)
        self.desc_input.setText(profile.description)
        self.version_label.setText(f"v{profile.version} · schema v{profile.schema_version} · {profile.source_note}")
        self.fallback_notes_label.setText(profile.fallback_notes)

        self.aspect_combo.setCurrentIndex(self.aspect_combo.findData(profile.composition.aspect_ratio.value))
        self.framing_combo.setCurrentIndex(self.framing_combo.findData(profile.composition.framing_mode.value))
        self.scoreboard_check.setChecked(profile.composition.auto_detect_scoreboard)
        self.output_mode_combo.setCurrentIndex(self.output_mode_combo.findData(profile.pacing.output_mode.value))
        self.target_dur_spin.setValue(max(5, round(profile.pacing.target_duration_ms / 1_000)))
        self.preroll_spin.setValue(profile.pacing.pre_roll_ms)

        t_val = profile.transitions.transition_type.value if profile.transitions.enabled else TransitionType.HARD_CUT.value
        self.trans_combo.setCurrentIndex(self.trans_combo.findData(t_val))
        self.zoom_combo.setCurrentIndex(self.zoom_combo.findData(profile.zoom.intensity_preset.value))
        self.slowmo_combo.setCurrentIndex(self.slowmo_combo.findData(profile.slow_motion.frequency_preset.value))

        self.color_enabled_check.setChecked(profile.color.enabled)
        self.contrast_spin.setValue(profile.color.contrast)
        self.sat_spin.setValue(profile.color.saturation)

        self.title_default_check.setChecked(profile.typography.enable_title_by_default)
        idx_t = self.title_template_combo.findData(profile.typography.title_template.value)
        if idx_t >= 0:
            self.title_template_combo.setCurrentIndex(idx_t)
        self.title_text_edit.setText(profile.typography.default_title_text)

        self.loudnorm_check.setChecked(profile.audio.loudness_normalize)
        self.lufs_spin.setValue(profile.audio.target_lufs)

        is_custom = not profile.is_builtin
        self.rename_btn.setEnabled(is_custom)
        self.delete_btn.setEnabled(is_custom)
        self.reset_btn.setEnabled(self.registry.has_builtin_default(profile.style_id))

    def _build_profile_from_editor(self) -> StyleProfile:
        base = self._current_profile or self.registry.list_styles()[0]
        trans_type = TransitionType(self.trans_combo.currentData())
        name = self.name_input.text().strip() or base.name
        style_id = base.style_id
        if base.category is StyleCategory.REFERENCE_PROPOSED:
            style_id = slugify_style_id(name)
        return replace(
            base,
            style_id=style_id,
            name=name,
            description=self.desc_input.text().strip(),
            category=StyleCategory.CUSTOM if base.category is StyleCategory.REFERENCE_PROPOSED else base.category,
            pacing=replace(
                base.pacing,
                output_mode=OutputMode(self.output_mode_combo.currentData()),
                target_duration_ms=self.target_dur_spin.value() * 1_000,
                pre_roll_ms=self.preroll_spin.value(),
            ),
            transitions=TransitionConfig(
                enabled=trans_type is TransitionType.CROSSFADE,
                transition_type=trans_type,
                duration_ms=350 if trans_type is TransitionType.CROSSFADE else 0,
            ),
            zoom=replace(base.zoom, intensity_preset=ZoomIntensityPreset(self.zoom_combo.currentData())),
            slow_motion=replace(base.slow_motion, frequency_preset=SlowMoFrequencyPreset(self.slowmo_combo.currentData())),
            typography=replace(
                base.typography,
                title_template=TextTemplate(self.title_template_combo.currentData()),
                enable_title_by_default=self.title_default_check.isChecked(),
                default_title_text=self.title_text_edit.text().strip() or "Match Highlight",
            ),
            color=ColorTheme(
                enabled=self.color_enabled_check.isChecked(),
                preset=ColorPreset.CUSTOM if self.color_enabled_check.isChecked() else ColorPreset.NONE,
                contrast=round(self.contrast_spin.value(), 3),
                brightness=base.color.brightness,
                saturation=round(self.sat_spin.value(), 3),
            ),
            audio=replace(
                base.audio,
                loudness_normalize=self.loudnorm_check.isChecked(),
                target_lufs=round(self.lufs_spin.value(), 1),
            ),
            composition=replace(
                base.composition,
                aspect_ratio=AspectRatio(self.aspect_combo.currentData()),
                framing_mode=FramingMode(self.framing_combo.currentData()),
                auto_detect_scoreboard=self.scoreboard_check.isChecked(),
            ),
            intensity=round(self.intensity_slider.value() / 100.0, 2),
        )

    def _save_editor_profile(self) -> None:
        try:
            updated = self._build_profile_from_editor()
            self.registry.save_custom(updated)
        except (ValueError, SportsShortsError) as exc:
            QMessageBox.warning(self, "Could not save style", str(exc))
            return
        self._populate_gallery(select_id=updated.style_id)

    def _duplicate_selected(self) -> None:
        if self._current_profile is None:
            return
        new_name, ok = QInputDialog.getText(
            self, "Duplicate Style", "New style name:", text=f"{self._current_profile.name} Copy"
        )
        if not ok or not new_name.strip():
            return
        try:
            dup = self.registry.duplicate(self._current_profile.style_id, new_name)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Duplicate failed", str(exc))
            return
        self._populate_gallery(select_id=dup.style_id)

    def _rename_selected(self) -> None:
        if self._current_profile is None:
            return
        new_name, ok = QInputDialog.getText(
            self, "Rename Custom Style", "Style name:", text=self._current_profile.name
        )
        if not ok or not new_name.strip():
            return
        try:
            renamed = self.registry.rename(self._current_profile.style_id, new_name)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Rename failed", str(exc))
            return
        self._populate_gallery(select_id=renamed.style_id)

    def _reset_selected(self) -> None:
        if self._current_profile is None:
            return
        try:
            restored = self.registry.reset_to_default(self._current_profile.style_id)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Reset failed", str(exc))
            return
        self._populate_gallery(select_id=restored.style_id)

    def _delete_selected(self) -> None:
        if self._current_profile is None:
            return
        try:
            self.registry.delete_custom(self._current_profile.style_id)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Delete failed", str(exc))
            return
        self._current_profile = None
        self._populate_gallery()

    def _import_style(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Style Profile", "", "Style JSON (*.json);;All files (*.*)")
        if not path:
            return
        try:
            imported = self.registry.import_style(path)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        self._populate_gallery(select_id=imported.style_id)

    def _export_style(self) -> None:
        if self._current_profile is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Style Profile",
            f"{self._current_profile.style_id}.style.json",
            "Style JSON (*.json)",
        )
        if not path:
            return
        try:
            self.registry.export_style(self._current_profile.style_id, path)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))

    # ------------------------------------------------------------------
    # Auto Style & Reference Analysis handlers
    # ------------------------------------------------------------------
    def _run_auto_recommend(self) -> StyleRecommendation:
        rec = recommend_style(
            self.registry,
            sport=self._default_sport,
            source=self.source,
            candidates=self.candidates,
            target_platform=TargetPlatform(self.platform_combo.currentData()),
            has_broadcast_scoreboard=self.auto_scoreboard_check.isChecked(),
        )
        self.auto_reason_label.setText(
            f"Recommended: {rec.profile.name} (score {rec.score:.0f}) — {' '.join(rec.reasons)} "
            "(You can override by picking any style below.)"
        )
        # Clear filters so the recommended style is visible and selected
        self.sport_filter.blockSignals(True)
        self.category_filter.blockSignals(True)
        self.sport_filter.setCurrentIndex(0)
        self.category_filter.setCurrentIndex(0)
        self.sport_filter.blockSignals(False)
        self.category_filter.blockSignals(False)
        self._populate_gallery(select_id=rec.profile.style_id)
        return rec

    def _browse_reference(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Authorized Reference Video",
            "",
            "Video files (*.mp4 *.mov *.mkv *.webm *.m4v);;All files (*.*)",
        )
        if selected:
            self.ref_path_input.setText(str(Path(selected).resolve()))

    def _start_reference_analysis(self) -> None:
        if self._ref_worker is not None:
            return
        path = self.ref_path_input.text().strip()
        if not path:
            QMessageBox.warning(self, "Select reference video", "Choose a local authorized reference video first.")
            return
        if not self.ref_auth_check.isChecked():
            QMessageBox.warning(
                self,
                "Authorization required",
                "Confirm that you own or are authorized to analyze this reference video.",
            )
            return
        self.ref_analyze_btn.setEnabled(False)
        self.ref_load_proposal_btn.setEnabled(False)
        self.ref_status_label.setText("Analyzing bounded reference clip sample locally…")
        self._ref_worker = ReferenceAnalysisWorker(
            path,
            authorized=True,
            sport=Sport(self.ref_sport_combo.currentData()),
            analyzer=self.reference_analyzer,
        )
        self._ref_worker.succeeded.connect(self._reference_succeeded)
        self._ref_worker.failed.connect(self._reference_failed)
        self._ref_worker.finished.connect(self._reference_finished)
        self._ref_worker.start()

    def _reference_succeeded(self, report: ReferenceAnalysisReport) -> None:
        self._proposed_report = report
        c = report.characteristics
        self.ref_load_proposal_btn.setEnabled(True)
        self.ref_status_label.setText(
            f"Reference analyzed ({c.width}×{c.height}, sampled {c.sampled_seconds:.1f}s, confidence {report.confidence:.0%}): "
            f"~{c.estimated_shot_duration_ms / 1000:.1f}s shot rhythm, {c.cut_frequency_per_min:.1f} cuts/min, "
            f"{c.transition_style.value.replace('_', ' ')}, contrast {c.estimated_contrast:.2f}, sat {c.estimated_saturation:.2f}.\n"
            + " ".join(report.disclosures)
        )

    def _reference_failed(self, message: str) -> None:
        self.ref_status_label.setText(f"Reference analysis failed: {message}")

    def _reference_finished(self) -> None:
        worker = self._ref_worker
        self._ref_worker = None
        self.ref_analyze_btn.setEnabled(True)
        if worker:
            worker.deleteLater()

    def _load_reference_proposal(self) -> None:
        if self._proposed_report is None:
            return
        self._load_into_editor(self._proposed_report.proposed_style)
        self.right_tabs.setCurrentIndex(0)

    def _intensity_changed(self, value: int) -> None:
        self.intensity_label.setText(f"{value}%")

    def _accept_style(self) -> None:
        try:
            self.selected_profile = self._build_profile_from_editor()
        except (ValueError, SportsShortsError) as exc:
            QMessageBox.warning(self, "Invalid style settings", str(exc))
            return
        self.selected_intensity = round(self.intensity_slider.value() / 100.0, 2)
        self.accept()

    def reject(self) -> None:
        if self._ref_worker is not None:
            self._ref_worker.cancel()
            self._ref_worker.wait(3_000)
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt virtual method name
        if self._ref_worker is not None:
            self._ref_worker.cancel()
            self._ref_worker.wait(3_000)
        event.accept()
