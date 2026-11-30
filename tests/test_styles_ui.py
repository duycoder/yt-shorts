"""Offscreen Qt UI tests for Phase 6 Style Gallery, Editor, Auto Style, and 4K preview proxy."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.styles.models import StyleCategory
from sports_shorts.styles.registry import StyleRegistry
from sports_shorts.ui.clip_generation_dialog import ClipGenerationDialog
from sports_shorts.ui.composition_dialog import CropPreviewCanvas
from sports_shorts.ui.style_gallery_dialog import StyleGalleryDialog


def _source() -> MediaSource:
    return MediaSource(
        source_id="src-style-ui",
        source_type=SourceType.LOCAL_FILE,
        display_name="match_4k.mp4",
        local_path="match_4k.mp4",
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        metadata=MediaMetadata(
            duration_ms=30_000,
            width=3840,
            height=2160,
            frame_rate_numerator=60,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=20_000_000,
            file_size_bytes=50_000_000,
            container_format="mp4",
        ),
    )


def _cand(sport: Sport = Sport.BASKETBALL) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id="cand-ui-s1",
        run_id="run-1",
        source_id="src-style-ui",
        start_ms=4_000,
        end_ms=10_000,
        sport=sport,
        overall_score=89.0,
        confidence_label="review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
    )


class StyleGalleryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_gallery_filters_auto_recommend_intensity_and_clip_dialog_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = ProjectRepository.create("Style UI Project", root / "project")
            src = _source()
            cand = _cand(Sport.BASKETBALL)
            repo.add_source(src)
            registry = StyleRegistry(root / "project" / "styles")

            dlg = StyleGalleryDialog(registry, src, [cand])
            try:
                self.assertGreaterEqual(dlg.gallery_list.count(), 10)
                # Filter by Broadcast category
                dlg.category_filter.setCurrentIndex(dlg.category_filter.findData(StyleCategory.BROADCAST.value))
                self.assertEqual(dlg.gallery_list.count(), 1)

                # Auto Recommend clears filters, recommends basketball variant, and explains why
                rec = dlg._run_auto_recommend()
                self.assertEqual(rec.profile.style_id, "basketball_court_energy")
                self.assertIn("Basketball Court Energy", dlg.auto_reason_label.text())

                # Adjust intensity and accept
                dlg.intensity_slider.setValue(120)
                dlg._accept_style()
                self.assertIsNotNone(dlg.selected_profile)
                self.assertAlmostEqual(dlg.selected_intensity, 1.2, places=2)
            finally:
                dlg.close()
                dlg.deleteLater()
                self.app.processEvents()

            # Apply into ClipGenerationDialog and verify style_metadata is recorded in RenderConfig
            clip_dlg = ClipGenerationDialog(repo, src, [cand])
            try:
                clip_dlg.apply_style_profile(registry.get("viral_highlights"), intensity=0.9)
                cfg = clip_dlg._config()
                self.assertIsNotNone(cfg.style_metadata)
                self.assertEqual(cfg.style_metadata["style_id"], "viral_highlights")
                self.assertAlmostEqual(cfg.style_metadata["intensity"], 0.9, places=2)
                # Candidate timestamps untouched
                self.assertEqual((cand.start_ms, cand.end_ms), (4_000, 10_000))
            finally:
                clip_dlg.close()
                clip_dlg.deleteLater()
                self.app.processEvents()

    def test_4k_preview_canvas_downscales_display_proxy_while_keeping_4k_source_coords(self) -> None:
        canvas = CropPreviewCanvas()
        img_4k = QImage(3840, 2160, QImage.Format.Format_RGB32)
        img_4k.fill(QColor("#1e40af"))
        canvas.set_image(img_4k)
        self.assertEqual(canvas.source_width, 3840)
        self.assertEqual(canvas.source_height, 2160)
        self.assertLessEqual(canvas.image.width(), 1280)
        self.assertLessEqual(canvas.image.height(), 720)


if __name__ == "__main__":
    unittest.main()
