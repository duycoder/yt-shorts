"""Tests for English / Vietnamese (Tiếng Việt) UI localization, filename transliteration, and Vietnamese overlays."""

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

from sports_shorts.core.i18n import get_language, set_language, tr
from sports_shorts.core.runtime_config import RuntimeSettings, RuntimeSettingsStore
from sports_shorts.core.secrets import OsSecretStore
from sports_shorts.editing.captions import parse_subtitle_text
from sports_shorts.editing.models import TextAnimation
from sports_shorts.editing.overlays import PlacedOverlay, render_overlay_card_qimage
from sports_shorts.production.naming import render_output_filename, sanitize_token
from sports_shorts.quality.metrics import PerformanceMetricsRecorder
from sports_shorts.ui.main_window import MainWindow
from sports_shorts.ui.settings_diagnostics_dialog import SettingsDiagnosticsDialog
from sports_shorts.ui.visual_guide_dialog import FEATURE_DEMOS, VisualGuideDialog, short_hint_for


class VietnameseLocalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        set_language("en")

    def test_runtime_settings_persists_vietnamese_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RuntimeSettingsStore(Path(tmp) / "settings.json")
            self.assertEqual(store.load().language, "en")
            store.save(RuntimeSettings(language="vi"))
            self.assertEqual(store.load().language, "vi")
            with self.assertRaises(ValueError):
                RuntimeSettings(language="fr")

    def test_translation_catalog_and_dynamic_patterns(self) -> None:
        set_language("vi")
        self.assertEqual(tr("Create Project"), "Tạo dự án")
        self.assertEqual(tr("Import Local Video"), "Nhập video từ máy")
        self.assertEqual(tr("Generate Shorts"), "Tạo Video Ngắn")
        self.assertEqual(tr("Timeline & Batch Studio"), "Dựng Timeline · Hàng loạt")
        self.assertIn("Phong cách:", tr("Style: None (manual settings)…"))
        self.assertIn("Chất lượng xem trước", tr("Preview quality (proxy <=1280×720) · 9:16 · Manual"))
        self.assertIn("30 khung/giây", tr("30 fps"))
        # Progress strings translated cleanly
        self.assertIn("khung dọc", tr("Preparing vertical crop and checking tracking confidence…"))
        self.assertIn("phân đoạn 2/18", tr("Preparing vertical crop (segment 2/18)…"))
        self.assertEqual(tr("Cancel export"), "Hủy xuất")
        # Dropdowns from Style Editor screenshots
        self.assertIn("Theo dõi thông minh", tr("Smart Track"))
        self.assertIn("Gộp thành 1 video", tr("Combined"))
        self.assertIn("Mỗi pha 1 video riêng", tr("Per Candidate"))
        self.assertIn("Chỉ pha đỉnh nhất", tr("Slow-mo: peak_only"))
        self.assertIn("Chọn lọc pha nổi bật", tr("Slow-mo: selective"))
        # Runtime errors translated cleanly
        self.assertIn("Không thể khởi chạy FFmpeg", tr("FFmpeg could not start: [WinError 206] Too long"))
        self.assertIn("chồng lấn thời gian", tr("Selected candidate windows overlap. Choose Merge overlaps or Trim overlap, or edit/deselect a candidate."))
        self.assertIn("đã tồn tại nên không bị ghi đè", tr("These output files already exist and were left unchanged: short_001.mp4"))
        self.assertIn("Xuất video hoàn tất", tr("Export complete · 2 MP4 file(s) saved · QA 2/2 passed."))

        set_language("en")
        self.assertEqual(tr("Create Project"), "Create Project")

    def test_stick_man_visual_guide_dialog_renders_all_demos_in_vi_and_en(self) -> None:
        set_language("vi")
        self.assertIn("Theo dõi thông minh", short_hint_for("smart_track"))
        dlg = VisualGuideDialog(initial_tab="framing")
        try:
            dlg.show()
            for spec in FEATURE_DEMOS:
                dlg.canvas.set_demo(spec.demo_id)
                dlg.canvas._tick()
                dlg.canvas.repaint()
            self.app.processEvents()
            self.assertEqual(dlg.close_btn.text(), "Đóng")
            self.assertIn("Khung hình dọc", dlg.tabs.tabText(0))
        finally:
            dlg.accept()
            dlg.deleteLater()
            self.app.processEvents()

    def test_vietnamese_filename_transliteration_and_overlay_rendering(self) -> None:
        self.assertEqual(sanitize_token("Giải Cầu Lông Đỉnh Cao 2026"), "Giai_Cau_Long_Dinh_Cao_2026")
        name = render_output_filename(
            "{project}_{sport}_{sequence}_{date}.mp4",
            project_name="Giải Cầu Lông Đỉnh Cao",
            sport="badminton",
            style_id=None,
            sequence=1,
            date_str="20261128",
        )
        self.assertEqual(name, "Giai_Cau_Long_Dinh_Cao_badminton_001_20261128.mp4")

        # UTF-8 Vietnamese .srt subtitle parsing
        srt = "1\n00:00:00,500 --> 00:00:02,500\nCú đập cầu đỉnh cao — Tuyệt vời!\n"
        cues = parse_subtitle_text(srt)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Cú đập cầu đỉnh cao — Tuyệt vời!")

        # Qt PNG plate rendering with Vietnamese diacritics
        ov = PlacedOverlay(
            overlay_id="vi-ov-1",
            kind="title",
            start_ms=0,
            end_ms=2_000,
            x=60,
            y=120,
            width=720,
            height=96,
            lines=("Cú đập cầu đỉnh cao — Tuyệt vời!",),
            font_family="Segoe UI",
            font_size=40,
            text_color="#FFFFFF",
            highlight_color=None,
            stroke_color="#111827",
            stroke_width=3,
            shadow_color="#000000",
            shadow_offset=2,
            box_color="#111827",
            box_opacity=0.75,
            animation=TextAnimation.FADE,
        )
        img = render_overlay_card_qimage(ov)
        self.assertFalse(img.isNull())
        self.assertEqual((img.width(), img.height()), (720, 96))

    def test_live_main_window_and_settings_dialog_switch_en_to_vi_and_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_store = RuntimeSettingsStore(root / "settings.json")
            with patch("sports_shorts.ui.main_window.RuntimeSettingsStore", return_value=settings_store):
                win = MainWindow()
                try:
                    self.assertEqual(win.create_project_button.text(), "Create Project")
                    # Switch live to Tiếng Việt via top-bar dropdown
                    vi_idx = win.language_combo.findData("vi")
                    self.assertGreaterEqual(vi_idx, 0)
                    win.language_combo.setCurrentIndex(vi_idx)
                    self.assertEqual(get_language(), "vi")
                    self.assertEqual(win.create_project_button.text(), "Tạo dự án")
                    self.assertEqual(win.import_local_button.text(), "Nhập video từ máy")
                    self.assertEqual(win.generate_shorts_button.text(), "Tạo Video Ngắn")
                    self.assertEqual(win.production_studio_button.text(), "Dựng Timeline · Hàng loạt")
                    self.assertEqual(settings_store.load().language, "vi")

                    # Child dialog opens directly in Vietnamese
                    dlg = SettingsDiagnosticsDialog(
                        settings_store=settings_store,
                        secret_store=OsSecretStore(root / "sec.dpapi.json"),
                        metrics_recorder=PerformanceMetricsRecorder(root / "metrics.jsonl"),
                        probe_hardware_encoders=False,
                        parent=win,
                    )
                    try:
                        self.assertEqual(dlg.save_btn.text(), "Lưu cài đặt")
                        self.assertEqual(dlg.language_combo.currentData(), "vi")
                    finally:
                        dlg.deleteLater()
                        self.app.processEvents()

                    # Switch back to English and verify exact original text restoration
                    en_idx = win.language_combo.findData("en")
                    win.language_combo.setCurrentIndex(en_idx)
                    self.assertEqual(get_language(), "en")
                    self.assertEqual(win.create_project_button.text(), "Create Project")
                    self.assertEqual(win.import_local_button.text(), "Import Local Video")
                finally:
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()


    def test_clip_dialog_progress_clears_prior_error_red_and_translates_vi(self) -> None:
        from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
        from sports_shorts.media.models import (
            AuthorizationStatus,
            ImportStatus,
            MediaMetadata,
            MediaSource,
            SourceType,
        )
        from sports_shorts.projects.repository import ProjectRepository
        from sports_shorts.ui.clip_generation_dialog import ClipGenerationDialog

        set_language("vi")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repository = ProjectRepository.create("Demo", root / "proj")
            src = MediaSource(
                source_id="s1",
                source_type=SourceType.LOCAL_FILE,
                display_name="match.mp4",
                local_path=str(root / "match.mp4"),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=30_000,
                    width=1920,
                    height=1080,
                    frame_rate_numerator=30,
                    frame_rate_denominator=1,
                    video_codec="h264",
                    audio_codec="aac",
                    audio_stream_count=1,
                    pixel_format="yuv420p",
                    bit_rate=1_000_000,
                    file_size_bytes=100_000,
                    container_format="mp4",
                ),
            )
            repository.add_source(src)
            cand = HighlightCandidate(
                candidate_id="c1",
                run_id="r1",
                source_id="s1",
                start_ms=1_000,
                end_ms=6_000,
                sport=Sport.BADMINTON,
                overall_score=80.0,
                confidence_label="review aid",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.ACCEPTED,
            )
            dlg = ClipGenerationDialog(repository, src, [cand])
            try:
                # Simulate an earlier error turning the status banner red
                dlg._generation_failed("FFmpeg could not start: [WinError 206] Too long")
                self.assertIn("#991b1b", dlg.status_label.styleSheet())
                self.assertIn("Không thể khởi chạy FFmpeg", dlg.status_label.text())

                # Starting/updating normal progress MUST clear red -> calm working blue & Vietnamese
                dlg._set_busy(True)
                self.assertEqual(dlg.cancel_button.text(), "Hủy xuất")
                dlg._progress_changed(12, "Preparing vertical crop (segment 2/18)…")
                self.assertEqual(dlg.progress.value(), 12)
                self.assertIn("#0369a1", dlg.status_label.styleSheet())
                self.assertNotIn("#991b1b", dlg.status_label.styleSheet())
                self.assertIn("phân đoạn 2/18", dlg.status_label.text())
                self.assertIn("#0284c7", dlg.progress.styleSheet())
            finally:
                dlg.close()
                dlg.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
