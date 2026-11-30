"""Offscreen Qt UI and visual regression tests for the Phase 4 composition dialog."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from sports_shorts.clips.models import ClipSegment
from sports_shorts.composition.geometry import evaluate_transform_at
from sports_shorts.composition.models import (
    AspectRatio,
    CompositionConfig,
    CropKeyframe,
    DetectedRegion,
    FallbackBehavior,
    FramingMode,
    NormalizedRect,
    TrackingPoint,
    TrackingResult,
)
from sports_shorts.composition.service import CompositionService
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.ui.composition_dialog import CompositionDialog, CropPreviewCanvas


def _synthetic_image(width: int = 640, height: int = 360) -> QImage:
    """Create a landscape RGB test frame with a distinct mid-blue field so overlays stand out."""
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(40, 90, 160))
    return image


def _has_color_near(image: QImage, x: int, y: int, target: QColor, radius: int = 2, tolerance: int = 40) -> bool:
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            px = x + dx
            py = y + dy
            if 0 <= px < image.width() and 0 <= py < image.height():
                c = image.pixelColor(px, py)
                if (
                    abs(c.red() - target.red()) <= tolerance
                    and abs(c.green() - target.green()) <= tolerance
                    and abs(c.blue() - target.blue()) <= tolerance
                ):
                    return True
    return False


def _source() -> MediaSource:
    return MediaSource(
        source_id="src-ui-1",
        source_type=SourceType.LOCAL_FILE,
        display_name="court.mp4",
        local_path="court.mp4",
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        metadata=MediaMetadata(
            duration_ms=20_000,
            width=640,
            height=360,
            frame_rate_numerator=30,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=1_000_000,
            file_size_bytes=200_000,
            container_format="mp4",
        ),
    )


def _candidate(sport: Sport = Sport.BADMINTON) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id="cand-ui-1",
        run_id="run-1",
        source_id="src-ui-1",
        start_ms=2_000,
        end_ms=10_000,
        sport=sport,
        overall_score=75.0,
        confidence_label="review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
    )


class CompositionDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_defaults_modes_sport_policy_and_manual_keyframes(self) -> None:
        source = _source()
        candidate = _candidate(Sport.BADMINTON)
        dialog = CompositionDialog(source, [candidate], CompositionConfig())
        try:
            cfg = dialog._config()
            self.assertIs(cfg.aspect_ratio, AspectRatio.VERTICAL)
            self.assertEqual(dialog.mode_combo.count(), 6)
            self.assertIs(cfg.sport_policy, Sport.BADMINTON)

            # Applying Badminton defaults selects 9:16 close-up Smart Tracking with Center Crop fallback
            # (keeps full-height 9:16 vertical video and tracks shuttle direction without letterbox blur).
            dialog._apply_sport_defaults()
            badminton_cfg = dialog._config()
            self.assertIs(badminton_cfg.framing_mode, FramingMode.SMART_TRACK)
            self.assertIs(badminton_cfg.low_confidence_fallback, FallbackBehavior.CENTER_CROP)
            self.assertEqual(badminton_cfg.tracking_sample_rate_hz, 5)
            self.assertEqual(dialog.preview.effective_mode, "crop")
            self.assertIsNotNone(dialog.preview.box)

            # Switching from Fit with background (e.g. Clean Professional style) to Smart tracking
            # automatically switches fallback from Fit with background -> Center crop (no surprise letterbox!).
            dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData(FramingMode.FIT_BACKGROUND.value))
            dialog.fallback_combo.setCurrentIndex(dialog.fallback_combo.findData(FallbackBehavior.FIT_BACKGROUND.value))
            dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData(FramingMode.SMART_TRACK.value))
            self.assertIs(dialog._config().low_confidence_fallback, FallbackBehavior.CENTER_CROP)

            # Switch to Football and apply sport defaults.
            dialog.sport_combo.setCurrentIndex(dialog.sport_combo.findData(Sport.FOOTBALL.value))
            dialog._apply_sport_defaults()
            fb_cfg = dialog._config()
            self.assertIs(fb_cfg.framing_mode, FramingMode.SMART_TRACK)
            self.assertAlmostEqual(fb_cfg.max_movement_per_second, 0.30, places=2)
            self.assertEqual(fb_cfg.look_ahead_ms, 650)

            # Switch to Manual mode, adjust Focus X/Y -> preview updates immediately!
            dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData(FramingMode.MANUAL.value))
            dialog.center_x.setValue(80.0)
            self.assertEqual(dialog.preview.effective_mode, "crop")
            self.assertIsNotNone(dialog.preview.box)
            self.assertGreater(dialog.preview.box.x, 300)

            # Save keyframe, move slider, add second keyframe, verify interpolation matches renderer!
            dialog._set_keyframe()
            self.assertEqual(dialog.keyframe_list.count(), 1)
            dialog.position_slider.setValue(6_000)
            dialog.center_x.setValue(20.0)
            dialog._set_keyframe()
            self.assertEqual(dialog.keyframe_list.count(), 2)

            # Seek to midpoint 4_000 ms -> preview crop must match CompositionService transform!
            dialog.position_slider.setValue(4_000)
            segment = ClipSegment(source.source_id, candidate.start_ms, candidate.end_ms, 0, candidate.candidate_id)
            manual_cfg = dialog._config()
            transform = CompositionService().plan_segment_transform_from_tracking(
                640, 360, segment, manual_cfg, Sport.FOOTBALL
            )
            mode_eval, box_eval = evaluate_transform_at(transform, 2_000)
            self.assertEqual(dialog.preview.effective_mode, mode_eval)
            self.assertEqual(dialog.preview.box, box_eval)

            # Delete keyframe and clear keyframes.
            dialog.keyframe_list.setCurrentRow(0)
            dialog._delete_selected_keyframe()
            self.assertEqual(dialog.keyframe_list.count(), 1)
            dialog._clear_keyframes()
            self.assertEqual(dialog.keyframe_list.count(), 0)
        finally:
            dialog.close()

    def test_tracking_result_conversion_and_fallback_preview(self) -> None:
        source = _source()
        candidate = _candidate(Sport.BASKETBALL)
        dialog = CompositionDialog(
            source,
            [candidate],
            CompositionConfig(framing_mode=FramingMode.BROADCAST_AWARE),
        )
        try:
            detected = DetectedRegion(
                rect=NormalizedRect(0.02, 0.02, 0.22, 0.14),
                confidence=0.82,
                label="top-left scoreboard",
                reason="Static overlay heuristic.",
            )
            track_result = TrackingResult(
                points=(
                    TrackingPoint(2_000, 0.25, 0.50, 0.72),
                    TrackingPoint(6_000, 0.70, 0.50, 0.78),
                    TrackingPoint(10_000, 0.80, 0.50, 0.75),
                ),
                mean_confidence=0.75,
                used_fallback=False,
                tracker_name="test-tracker",
                detected_regions=(detected,),
            )
            dialog._tracking_succeeded(track_result)
            self.assertEqual(dialog.confidence_bar.value(), 75)
            self.assertTrue(dialog.convert_track_button.isEnabled())
            # Scoreboard protection should be active on the preview!
            self.assertIsNotNone(dialog.preview.protected_region)
            self.assertTrue(dialog.preview.box.contains_rect(640, 360, detected.rect))

            # Convert track to manual keyframes for user correction before render.
            dialog._convert_track_to_manual()
            self.assertIs(dialog._config().framing_mode, FramingMode.MANUAL)
            self.assertEqual(dialog.keyframe_list.count(), 3)

            # Now simulate low-confidence fallback in Smart Tracking -> preview switches to fit!
            dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData(FramingMode.SMART_TRACK.value))
            fallback_result = TrackingResult(
                points=(TrackingPoint(2_000, 0.5, 0.5, 0.05),),
                mean_confidence=0.05,
                used_fallback=True,
                fallback_reason="Low confidence; full-frame fit is safer.",
                tracker_name="test-tracker",
                fallback_mode=FallbackBehavior.FIT_BACKGROUND,
            )
            dialog._tracking_succeeded(fallback_result)
            self.assertEqual(dialog.preview.effective_mode, "fit")
            self.assertTrue(dialog.preview.fallback_active)
        finally:
            dialog.close()

    def test_visual_regression_preview_canvas_overlays_and_crop_bounds(self) -> None:
        """Render CropPreviewCanvas offscreen and verify crop border, shading, safe area, and scoreboard pixels."""
        canvas = CropPreviewCanvas()
        canvas.resize(640, 360)
        canvas.set_image(_synthetic_image(640, 360))

        segment = ClipSegment("src-ui-1", 0, 5_000, 0, "cand-1")
        protected = NormalizedRect(0.03, 0.04, 0.25, 0.16)
        cfg = CompositionConfig(
            aspect_ratio=AspectRatio.VERTICAL,
            framing_mode=FramingMode.MANUAL,
            manual_keyframes=(CropKeyframe(0, 0.16, 0.50),),
            protected_region=protected,
            safe_area_percent=10,
            show_safe_area=True,
        )
        transform = CompositionService().plan_segment_transform_from_tracking(640, 360, segment, cfg)
        effective_mode, box = evaluate_transform_at(transform, 0)
        self.assertEqual(effective_mode, "crop")
        self.assertIsNotNone(box)

        canvas.configure(
            box=box,
            effective_mode=effective_mode,
            mode=cfg.framing_mode,
            safe_area_percent=cfg.safe_area_percent,
            show_safe_area=True,
            protected_region=protected,
            confidence=0.88,
        )
        rendered = canvas.grab().toImage()
        self.assertEqual(rendered.width(), 640)
        self.assertEqual(rendered.height(), 360)

        # 1. Yellow crop boundary (#facc15) must appear on the right vertical edge of box!
        yellow = QColor("#facc15")
        self.assertTrue(_has_color_near(rendered, box.x + box.width, box.height // 2, yellow))

        # 2. Pixel inside crop center should be brighter than pixel outside crop (which is shaded).
        inside = rendered.pixelColor(box.x + box.width // 2, box.height // 2)
        outside = rendered.pixelColor(min(630, box.x + box.width + 120), box.height // 2)
        self.assertGreater(inside.blue(), outside.blue() + 40)

        # 3. Cyan safe area (#67e8f9) must appear on inset boundary when show_safe_area=True.
        cyan = QColor("#67e8f9")
        safe_x = int(round(box.x + box.width * 0.10))
        safe_y = int(round(box.y + box.height * 0.10))
        # Sample along top safe line (dashed pen, so scan a short horizontal span).
        found_cyan = any(_has_color_near(rendered, safe_x + dx, safe_y, cyan, radius=1) for dx in range(0, 40, 2))
        self.assertTrue(found_cyan, "Expected cyan safe-area dashed border inside crop.")

        # 4. Green dotted protected scoreboard border (#4ade80) must appear on protected rect edge.
        green = QColor("#4ade80")
        prot_bottom_y = int(round(protected.bottom * 360))
        prot_left_x = int(round(protected.left * 640))
        found_green = any(_has_color_near(rendered, prot_left_x + dx, prot_bottom_y, green, radius=1) for dx in range(0, 40, 2))
        self.assertTrue(found_green, "Expected green protected-region overlay.")

        # 5. Turning off safe-area overlay removes cyan border, and FIT mode removes outer shading.
        canvas.configure(
            box=None,
            effective_mode="fit",
            mode=FramingMode.FIT_BACKGROUND,
            safe_area_percent=10,
            show_safe_area=False,
            protected_region=None,
            confidence=None,
        )
        fit_image = canvas.grab().toImage()
        fit_right = fit_image.pixelColor(min(630, box.x + box.width + 120), 180)
        self.assertGreater(fit_right.blue(), outside.blue() + 40)

        # 6. COURT_FIT mode highlights centered 62% court window and shades outer spectator edges.
        court_cfg = CompositionConfig(
            aspect_ratio=AspectRatio.VERTICAL,
            framing_mode=FramingMode.COURT_FIT,
            safe_area_percent=8,
            show_safe_area=True,
        )
        court_transform = CompositionService().plan_segment_transform_from_tracking(640, 360, segment, court_cfg)
        court_mode, court_box = evaluate_transform_at(court_transform, 0)
        self.assertEqual(court_mode, "court_fit")
        self.assertIsNotNone(court_box)
        canvas.configure(
            box=court_box,
            effective_mode=court_mode,
            mode=FramingMode.COURT_FIT,
            safe_area_percent=8,
            show_safe_area=True,
            protected_region=None,
            confidence=None,
        )
        court_img = canvas.grab().toImage()
        court_center = court_img.pixelColor(320, 180)
        court_edge = court_img.pixelColor(10, 180)
        self.assertGreater(court_center.blue(), court_edge.blue() + 40)


if __name__ == "__main__":
    unittest.main()
