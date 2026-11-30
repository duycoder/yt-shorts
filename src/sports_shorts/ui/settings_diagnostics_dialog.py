"""Phase 8 Settings, Resource Limits, Security/Privacy, and Project Diagnostics dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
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
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from sports_shorts import __version__
from sports_shorts.clips.encoders import detect_supported_encoders
from sports_shorts.core.errors import SportsShortsError
from sports_shorts.core.i18n import SUPPORTED_LANGUAGES, set_language, translate_widget_tree
from sports_shorts.core.runtime_config import (
    EncoderPreference,
    RuntimeSettings,
    RuntimeSettingsStore,
)
from sports_shorts.core.secrets import OsSecretStore
from sports_shorts.media.probe import discover_toolchain
from sports_shorts.production.batch_queue import max_concurrency_limit
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.quality.metrics import PerformanceMetricsRecorder


class SettingsDiagnosticsDialog(QDialog):
    """Configure performance limits, encoder fallback, OS-protected secrets, and project recovery."""

    def __init__(
        self,
        *,
        project_repository: ProjectRepository | None = None,
        settings_store: RuntimeSettingsStore | None = None,
        secret_store: OsSecretStore | None = None,
        metrics_recorder: PerformanceMetricsRecorder | None = None,
        probe_hardware_encoders: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project_repository = project_repository
        self.settings_store = settings_store or RuntimeSettingsStore()
        self.secret_store = secret_store or OsSecretStore()
        self.metrics_recorder = metrics_recorder or PerformanceMetricsRecorder()
        self.settings = self.settings_store.load()
        self.sources_relinked = False

        self.setWindowTitle(f"Settings, Privacy & Diagnostics · v{__version__}")
        self.resize(780, 620)
        root = QVBoxLayout(self)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_performance_tab(probe_hardware_encoders), "Performance & Encoders")
        tabs.addTab(self._build_privacy_security_tab(), "Privacy & Secrets")
        tabs.addTab(self._build_diagnostics_tab(), "Diagnostics & Recovery")
        root.addWidget(tabs, 1)

        buttons = QHBoxLayout()
        self.status_label = QLabel("Local-first mode active. Settings save atomically outside project folders.")
        self.status_label.setWordWrap(True)
        self.save_btn = QPushButton("Save Settings")
        self.save_btn.clicked.connect(self._save_and_close)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.reject)
        buttons.addWidget(self.status_label, 1)
        buttons.addWidget(self.save_btn)
        buttons.addWidget(self.close_btn)
        root.addLayout(buttons)
        translate_widget_tree(self)

    def _build_performance_tab(self, probe_hw: bool) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        perf_group = QGroupBox("Resource Limits & Proxy Preview")
        form = QFormLayout(perf_group)

        self.language_combo = QComboBox()
        self.language_combo.setProperty("_i18n_skip", True)
        for code, label in SUPPORTED_LANGUAGES:
            self.language_combo.addItem(label, code)
        lang_idx = self.language_combo.findData(self.settings.language)
        self.language_combo.setCurrentIndex(max(0, lang_idx))
        form.addRow("Interface language", self.language_combo)

        self.proxy_combo = QComboBox()
        for h in (360, 480, 720, 1080):
            self.proxy_combo.addItem(f"Max {h}p preview proxy", h)
        idx = self.proxy_combo.findData(self.settings.preview_max_height)
        self.proxy_combo.setCurrentIndex(max(0, idx))
        form.addRow("Preview proxy resolution", self.proxy_combo)

        self.memory_spin = QSpinBox()
        self.memory_spin.setRange(256, 16_384)
        self.memory_spin.setSingleStep(256)
        self.memory_spin.setSuffix(" MB")
        self.memory_spin.setValue(self.settings.max_memory_mb)
        form.addRow("Memory budget limit", self.memory_spin)

        cap = max_concurrency_limit()
        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(1, cap)
        self.concurrency_spin.setValue(min(cap, self.settings.max_concurrent_renders))
        form.addRow(f"Max concurrent renders (host cap: {cap})", self.concurrency_spin)

        self.encoder_combo = QComboBox()
        for label, pref in (
            ("Auto (use verified GPU encoder, fall back to CPU libx264)", EncoderPreference.AUTO),
            ("CPU only (libx264 software encoder — most predictable)", EncoderPreference.CPU_ONLY),
            ("NVIDIA NVENC (h264_nvenc, CPU fallback on error)", EncoderPreference.NVENC),
            ("Intel Quick Sync (h264_qsv, CPU fallback on error)", EncoderPreference.QSV),
            ("AMD AMF (h264_amf, CPU fallback on error)", EncoderPreference.AMF),
        ):
            self.encoder_combo.addItem(label, pref.value)
        enc_idx = self.encoder_combo.findData(self.settings.encoder_preference.value)
        self.encoder_combo.setCurrentIndex(max(0, enc_idx))
        form.addRow("Video encoder", self.encoder_combo)
        layout.addWidget(perf_group)

        hw_group = QGroupBox("Detected Video Encoders")
        hw_layout = QVBoxLayout(hw_group)
        encoders = detect_supported_encoders(verify_runtime=probe_hw)
        lines = [
            f"• {enc.codec} ({'Hardware' if enc.is_hardware else 'CPU fallback'}): {enc.description}"
            for enc in encoders
        ]
        self.encoder_info_label = QLabel("\n".join(lines))
        self.encoder_info_label.setWordWrap(True)
        hw_layout.addWidget(self.encoder_info_label)
        layout.addWidget(hw_group)
        layout.addStretch(1)
        return tab

    def _build_privacy_security_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        ai_group = QGroupBox("External AI Processing & Privacy")
        ai_layout = QVBoxLayout(ai_group)
        self.external_ai_check = QCheckBox(
            "Enable optional external AI services (OFF by default — source videos, transcripts, and frames stay local)"
        )
        self.external_ai_check.setChecked(self.settings.external_ai_opt_in)
        ai_layout.addWidget(self.external_ai_check)
        disclosure = QLabel(
            "All Phases 1–8 highlight analysis, framing, effects, styles, quality validation, and rendering run 100% locally. "
            "No source video, extracted frame, or transcript is uploaded to any external service without explicit opt-in.\n\n"
            "Compliance reminder: Process only videos and audio you own or are authorized to use. "
            "This application does not bypass DRM, access controls, or platform protections, and does not claim copyright clearance, "
            "platform-policy compliance, or monetization eligibility."
        )
        disclosure.setWordWrap(True)
        disclosure.setStyleSheet("color: #374151;")
        ai_layout.addWidget(disclosure)
        layout.addWidget(ai_group)

        sec_group = QGroupBox("OS-Protected API Key Store (Windows DPAPI)")
        sec_form = QFormLayout(sec_group)
        self.secret_name_input = QLineEdit("external_ai_api_key")
        sec_form.addRow("Key name", self.secret_name_input)
        self.secret_value_input = QLineEdit()
        self.secret_value_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_value_input.setPlaceholderText("Enter secret to encrypt with Windows DPAPI (never stored in project files)")
        sec_form.addRow("Secret value", self.secret_value_input)

        sec_btns = QHBoxLayout()
        self.store_secret_btn = QPushButton("Encrypt & Save Key")
        self.store_secret_btn.clicked.connect(self._store_secret)
        self.clear_secret_btn = QPushButton("Delete Key")
        self.clear_secret_btn.clicked.connect(self._delete_secret)
        sec_btns.addWidget(self.store_secret_btn)
        sec_btns.addWidget(self.clear_secret_btn)
        sec_btns.addStretch(1)
        sec_form.addRow("", sec_btns)

        self.secret_status_label = QLabel("")
        self.secret_status_label.setWordWrap(True)
        sec_form.addRow("Stored keys", self.secret_status_label)
        self._refresh_secret_status()
        layout.addWidget(sec_group)
        layout.addStretch(1)
        return tab

    def _build_diagnostics_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        tools = discover_toolchain()
        tool_group = QGroupBox("Local Toolchain & Project Database Health")
        t_layout = QVBoxLayout(tool_group)
        ff_txt = f"FFmpeg: {tools.ffmpeg.version or tools.ffmpeg.error}\nffprobe: {tools.ffprobe.version or tools.ffprobe.error}"
        if self.project_repository is not None:
            ok, msg = self.project_repository.check_integrity()
            db_txt = f"Project DB ({self.project_repository.project.name}): {'OK' if ok else 'ERROR'} — {msg}"
        else:
            db_txt = "No project is currently open."
        self.health_label = QLabel(f"{ff_txt}\n{db_txt}")
        self.health_label.setWordWrap(True)
        t_layout.addWidget(self.health_label)
        layout.addWidget(tool_group)

        missing_group = QGroupBox("Missing or Moved Source Files")
        m_layout = QVBoxLayout(missing_group)
        self.missing_list = QListWidget()
        self.relink_btn = QPushButton("Relink Selected Missing Source…")
        self.relink_btn.clicked.connect(self._relink_selected)
        m_layout.addWidget(self.missing_list, 1)
        m_layout.addWidget(self.relink_btn)
        self._refresh_missing_sources()
        layout.addWidget(missing_group, 1)

        metrics_group = QGroupBox("Recent Anonymized Performance Metrics (no paths or video content)")
        met_layout = QVBoxLayout(metrics_group)
        recent = self.metrics_recorder.recent(limit=8)
        if recent:
            lines = [
                f"• {m.get('operation')} [{m.get('status')}] {m.get('wall_ms', 0)} ms · "
                f"{m.get('resolution') or '-'} · {m.get('encoder') or '-'} · RSS {m.get('peak_rss_mb') or '-'} MB"
                for m in reversed(recent)
            ]
            metrics_text = "\n".join(lines)
        else:
            metrics_text = "No local render performance metrics recorded yet."
        self.metrics_label = QLabel(metrics_text)
        self.metrics_label.setWordWrap(True)
        met_layout.addWidget(self.metrics_label)
        layout.addWidget(metrics_group)
        return tab

    def _refresh_secret_status(self) -> None:
        try:
            names = self.secret_store.list_secret_names()
            if names:
                self.secret_status_label.setText("Encrypted in Windows DPAPI: " + ", ".join(names))
            else:
                self.secret_status_label.setText("No external API keys stored.")
        except SportsShortsError as exc:
            self.secret_status_label.setText(str(exc))

    def _store_secret(self) -> None:
        name = self.secret_name_input.text().strip()
        val = self.secret_value_input.text()
        try:
            self.secret_store.set_secret(name, val)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Secret storage failed", str(exc))
            return
        self.secret_value_input.clear()
        self._refresh_secret_status()
        self.status_label.setText(f"Encrypted and stored '{name}' via Windows DPAPI.")

    def _delete_secret(self) -> None:
        name = self.secret_name_input.text().strip()
        try:
            removed = self.secret_store.delete_secret(name)
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Delete failed", str(exc))
            return
        self._refresh_secret_status()
        self.status_label.setText(f"Deleted stored key '{name}'." if removed else f"No stored key named '{name}'.")

    def _refresh_missing_sources(self) -> None:
        self.missing_list.clear()
        if self.project_repository is None:
            self.relink_btn.setEnabled(False)
            return
        missing = self.project_repository.find_missing_sources()
        for src in missing:
            item = QListWidgetItem(f"{src.display_name} (missing: {src.local_path})")
            item.setData(Qt.ItemDataRole.UserRole, src.source_id)
            self.missing_list.addItem(item)
        self.relink_btn.setEnabled(bool(missing))

    def _relink_selected(self) -> None:
        if self.project_repository is None:
            return
        item = self.missing_list.currentItem()
        if item is None:
            return
        source_id = str(item.data(Qt.ItemDataRole.UserRole))
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Locate Moved Source Video",
            "",
            "Video Files (*.mp4 *.mov *.mkv *.avi *.webm);;All Files (*.*)",
        )
        if not chosen:
            return
        try:
            self.project_repository.relink_source(source_id, Path(chosen))
        except SportsShortsError as exc:
            QMessageBox.warning(self, "Relink failed", str(exc))
            return
        self.sources_relinked = True
        self._refresh_missing_sources()
        self.status_label.setText("Relinked moved source video cleanly.")

    def _save_and_close(self) -> None:
        from dataclasses import replace as _replace

        try:
            existing = self.settings_store.load()
            updated = _replace(
                existing,
                preview_max_height=int(self.proxy_combo.currentData()),
                max_memory_mb=self.memory_spin.value(),
                max_concurrent_renders=self.concurrency_spin.value(),
                encoder_preference=EncoderPreference(str(self.encoder_combo.currentData())),
                external_ai_opt_in=self.external_ai_check.isChecked(),
                language=str(self.language_combo.currentData() or "en"),
            )
            self.settings_store.save(updated)
            set_language(updated.language)
            self.settings = updated
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, tr("Could not save settings"), tr(str(exc)))
            return
        self.accept()
