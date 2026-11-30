"""Offscreen Qt UI and Before/After visual preview tests for Phase 5 EffectsDialog."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sports_shorts.composition.models import CompositionConfig
from sports_shorts.editing.models import (
    ColorPreset,
    EditPlan,
    OperationType,
    SlowMoFrequencyPreset,
    TextTemplate,
    ZoomIntensityPreset,
)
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
from sports_shorts.ui.effects_dialog import EffectsDialog


def _source() -> MediaSource:
    return MediaSource(
        source_id="src-fx-ui",
        source_type=SourceType.LOCAL_FILE,
        display_name="highlight.mp4",
        local_path="highlight.mp4",
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        metadata=MediaMetadata(
            duration_ms=20_000,
            width=1280,
            height=720,
            frame_rate_numerator=60,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=2_000_000,
            file_size_bytes=300_000,
            container_format="mp4",
        ),
    )


def _candidate() -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id="cand-fx-1",
        run_id="run-1",
        source_id="src-fx-ui",
        start_ms=2_000,
        end_ms=7_000,
        sport=Sport.BASKETBALL,
        overall_score=88.0,
        confidence_label="review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
    )


class EffectsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_toggles_presets_captions_before_after_preview_and_reset(self) -> None:
        dialog = EffectsDialog(_source(), [_candidate()], CompositionConfig(), EditPlan())
        try:
            # Default plan has 0 active operations
            self.assertFalse(dialog._build_plan().has_active_effects)

            # Enable title, color vibrant preset, zoom preset, and add a caption cue
            dialog.zoom_preset_combo.setCurrentIndex(dialog.zoom_preset_combo.findData(ZoomIntensityPreset.MODERATE.value))
            dialog.slowmo_preset_combo.setCurrentIndex(dialog.slowmo_preset_combo.findData(SlowMoFrequencyPreset.PEAK_ONLY.value))
            dialog.title_enabled.setChecked(True)
            dialog.title_text_input.setText("Buzzer Beater!")
            dialog.color_enabled.setChecked(True)
            dialog.color_preset_combo.setCurrentIndex(dialog.color_preset_combo.findData(ColorPreset.VIBRANT_COURT.value))

            dialog.cue_start_ms.setValue(200)
            dialog.cue_end_ms.setValue(2_000)
            dialog.cue_text_input.setText("Three-pointer from downtown!")
            dialog._upsert_cue()
            self.assertEqual(dialog.cue_list.count(), 1)

            # Scrub timeline into active window -> Before and After frames must visually differ!
            dialog.timeline_slider.setValue(800)
            before = dialog.preview_canvas.before_image
            after = dialog.preview_canvas.after_image
            self.assertFalse(before.isNull())
            self.assertFalse(after.isNull())
            self.assertEqual(before.size(), after.size())
            diff_pixels = sum(
                1
                for y in range(0, before.height(), 8)
                for x in range(0, before.width(), 8)
                if before.pixel(x, y) != after.pixel(x, y)
            )
            self.assertGreater(diff_pixels, 50, "Expected After preview to reflect active title/caption/color/zoom effects.")

            # Unverified player label surfaces validation error in diagnostics label
            dialog.title_template_combo.setCurrentIndex(dialog.title_template_combo.findData(TextTemplate.PLAYER_LABEL.value))
            dialog.title_verified_check.setChecked(False)
            self.assertIn("verification", dialog.diagnostics_label.text().lower())
            dialog.title_verified_check.setChecked(True)
            self.assertNotIn("verification", dialog.diagnostics_label.text().lower())

            # Reset All clears every enabled operation and preset cleanly
            dialog._reset_all()
            reset_plan = dialog._build_plan()
            self.assertFalse(reset_plan.has_active_effects)
            self.assertEqual(len(reset_plan.enabled_operations()), 0)
        finally:
            dialog.close()

    def test_clip_generation_dialog_exposes_effects_plan_in_render_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = ProjectRepository.create("Clip FX Dialog", Path(tmp) / "project")
            src = _source()
            repo.add_source(src)
            dlg = ClipGenerationDialog(repo, src, [_candidate()])
            try:
                self.assertTrue(dlg.effects_button.isEnabled())
                self.assertIn("Default", dlg.effects_button.text())
                self.assertFalse(dlg._config().edit_plan.has_active_effects)
            finally:
                dlg.close()


if __name__ == "__main__":
    unittest.main()
