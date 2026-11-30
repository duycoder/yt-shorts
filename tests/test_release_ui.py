"""Phase 8 offscreen Qt UI tests for SettingsDiagnosticsDialog and missing-source recovery."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication

from sports_shorts.core.runtime_config import EncoderPreference, RuntimeSettingsStore
from sports_shorts.core.secrets import OsSecretStore
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.quality.metrics import PerformanceMetric, PerformanceMetricsRecorder
from sports_shorts.ui.settings_diagnostics_dialog import SettingsDiagnosticsDialog


class SettingsDiagnosticsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_privacy_secrets_and_relink_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = ProjectRepository.create("Diagnostics UI Project", root / "proj")
            missing_src = MediaSource(
                source_id="src-miss",
                source_type=SourceType.LOCAL_FILE,
                display_name="moved_match.mp4",
                local_path=str(root / "old_folder" / "moved_match.mp4"),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-11-28T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=20_000,
                    width=1920,
                    height=1080,
                    frame_rate_numerator=30,
                    frame_rate_denominator=1,
                    video_codec="h264",
                    audio_codec="aac",
                    audio_stream_count=1,
                    pixel_format="yuv420p",
                    bit_rate=3_000_000,
                    file_size_bytes=5000,
                    container_format="mp4",
                ),
            )
            repo.add_source(missing_src)
            replacement = root / "new_folder" / "moved_match.mp4"
            replacement.parent.mkdir()
            replacement.write_bytes(b"relocated-video-bytes")

            settings_store = RuntimeSettingsStore(root / "settings.json")
            secret_store = OsSecretStore(root / "secrets.dpapi.json")
            metrics_rec = PerformanceMetricsRecorder(root / "metrics.jsonl")
            metrics_rec.record(PerformanceMetric("render_shorts", "completed", wall_ms=800, width=1080, height=1920, encoder="libx264"))

            dlg = SettingsDiagnosticsDialog(
                project_repository=repo,
                settings_store=settings_store,
                secret_store=secret_store,
                metrics_recorder=metrics_rec,
                probe_hardware_encoders=False,
            )
            try:
                self.assertFalse(dlg.external_ai_check.isChecked())
                self.assertEqual(dlg.missing_list.count(), 1)
                self.assertIn("OK", dlg.health_label.text())
                self.assertIn("render_shorts", dlg.metrics_label.text())

                # Update settings
                dlg.proxy_combo.setCurrentIndex(dlg.proxy_combo.findData(480))
                dlg.memory_spin.setValue(2048)
                dlg.encoder_combo.setCurrentIndex(dlg.encoder_combo.findData(EncoderPreference.CPU_ONLY.value))

                # Encrypt & store secret on Windows DPAPI
                if os.name == "nt":
                    dlg.secret_value_input.setText("sk-ui-secret-key-999999")
                    dlg._store_secret()
                    self.assertEqual(dlg.secret_value_input.text(), "")
                    self.assertNotIn("sk-ui-secret-key-999999", (root / "secrets.dpapi.json").read_text(encoding="utf-8"))
                    dlg._delete_secret()
                    self.assertIsNone(secret_store.get_secret("external_ai_api_key"))

                # Relink missing source
                dlg.missing_list.setCurrentRow(0)
                with patch(
                    "sports_shorts.ui.settings_diagnostics_dialog.QFileDialog.getOpenFileName",
                    return_value=(str(replacement), ""),
                ):
                    dlg._relink_selected()
                self.assertTrue(dlg.sources_relinked)
                self.assertEqual(dlg.missing_list.count(), 0)
                self.assertEqual(repo.find_missing_sources(), [])

                dlg._save_and_close()
                saved = settings_store.load()
                self.assertEqual(saved.preview_max_height, 480)
                self.assertEqual(saved.max_memory_mb, 2048)
                self.assertEqual(saved.encoder_preference, EncoderPreference.CPU_ONLY)
                self.assertFalse(saved.external_ai_opt_in)
            finally:
                dlg.deleteLater()
                self.app.processEvents()

    def test_recent_projects_remembered_listed_with_location_and_auto_reopened(self) -> None:
        from sports_shorts.projects.project_service import ProjectService
        from sports_shorts.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_store = RuntimeSettingsStore(root / "settings.json")
            p1_dir = root / "youtubes" / "short1"
            p2_dir = root / "youtubes" / "short2"
            ProjectService().create("short1", p1_dir)
            ProjectService().create("short2", p2_dir)

            with patch("sports_shorts.ui.main_window.RuntimeSettingsStore", return_value=settings_store):
                win = MainWindow()
                try:
                    # Open short1 then short2 -> both remembered newest-first with full path
                    win._open_project_path(str(p1_dir))
                    win._open_project_path(str(p2_dir))
                    recent = settings_store.load().recent_projects
                    self.assertEqual(len(recent), 2)
                    self.assertEqual(recent[0].name, "short2")
                    self.assertEqual(Path(recent[0].path).resolve(), p2_dir.resolve())
                    self.assertEqual(recent[1].name, "short1")
                    self.assertEqual(Path(settings_store.load().last_project_dir).resolve(), (root / "youtubes").resolve())

                    # Recent Projects menu lists BOTH project name and folder location
                    labels = [act.text() for act in win.recent_projects_menu.actions() if act.text()]
                    self.assertTrue(any("short2" in lbl and str(p2_dir.resolve()) in lbl for lbl in labels))
                    self.assertTrue(any("short1" in lbl and str(p1_dir.resolve()) in lbl for lbl in labels))

                    # Browse dialog remembers parent folder instead of resetting to app cwd
                    self.assertEqual(Path(win._preferred_project_browse_dir()).resolve(), (root / "youtubes").resolve())

                    # Saving SettingsDiagnosticsDialog preserves recent_projects & last_project_dir
                    dlg = SettingsDiagnosticsDialog(
                        settings_store=settings_store,
                        secret_store=OsSecretStore(root / "sec.dpapi.json"),
                        metrics_recorder=PerformanceMetricsRecorder(root / "m.jsonl"),
                        probe_hardware_encoders=False,
                        parent=win,
                    )
                    try:
                        dlg._save_and_close()
                    finally:
                        dlg.deleteLater()
                        self.app.processEvents()
                    self.assertEqual(len(settings_store.load().recent_projects), 2)
                finally:
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()

                # Simulated app restart automatically reopens the last opened project (short2)
                win2 = MainWindow()
                try:
                    self.assertIsNone(win2.session)
                    self.assertTrue(win2.reopen_last_project_if_available())
                    self.assertIsNotNone(win2.session)
                    self.assertEqual(win2.session.project.name, "short2")
                    self.assertEqual(win2.project_path_label.text(), str(p2_dir.resolve()))
                finally:
                    win2.close()
                    win2.deleteLater()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
