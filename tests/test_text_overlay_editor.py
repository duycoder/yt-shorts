"""Unit, UI, and real FFmpeg 9:16 export tests for the Simple Text Overlay Editor."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from sports_shorts.clips.models import ClipSegment, OutputMode, RenderConfig, ShortComposition
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.composition.models import AspectRatio, CompositionConfig, FramingMode
from sports_shorts.core.i18n import set_language
from sports_shorts.editing.models import (
    EditPlan,
    OperationType,
    TextAlignment,
    TextAnimation,
    TextOverlayOperation,
    TextTemplate,
    operation_from_dict,
)
from sports_shorts.editing.overlays import (
    apply_preview_effects_to_qimage,
    evaluate_overlay_animation,
    layout_overlays_for_composition,
)
from sports_shorts.editing.planner import prepare_composition_edits
from sports_shorts.editing.repository import EditPlanRepository
from sports_shorts.editing.text_presets import (
    DEFAULT_SEQUENCE_LINES,
    TEXT_LAYOUT_PRESETS,
    apply_preset_to_layers,
    build_text_sequence,
)
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.media.probe import MediaProbe
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.ui.effects_dialog import EffectsDialog
from sports_shorts.ui.text_overlay_editor_dialog import (
    CreateTextSequenceDialog,
    TextOverlayEditorDialog,
)


def _portrait_source(path: Path | None = None, duration_ms: int = 8_000) -> MediaSource:
    return MediaSource(
        source_id="src-portrait-1",
        source_type=SourceType.LOCAL_FILE,
        display_name=path.name if path else "short_9x16.mp4",
        local_path=str(path) if path else "short_9x16.mp4",
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        metadata=MediaMetadata(
            duration_ms=duration_ms,
            width=540,
            height=960,
            frame_rate_numerator=30,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=1_500_000,
            file_size_bytes=200_000,
            container_format="mp4",
        ),
    )


class TextOverlayEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        set_language("en")

    def test_serialization_roundtrip_and_legacy_backward_compatibility(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            project_repo = ProjectRepository.create("Text Roundtrip", root / "proj")
            edit_repo = EditPlanRepository(project_repo)

            op = TextOverlayOperation(
                operation_id="text_layer_001",
                timeline_start_ms=200,
                timeline_end_ms=3_800,
                text="US OPEN 2022",
                template=TextTemplate.TOP_HEADLINE,
                verified_by_user=True,
                font_family="Bahnschrift",
                font_size=52,
                text_color="#FACC15",
                stroke_color="#0F172A",
                stroke_width=4,
                shadow_color="#000000",
                shadow_offset=3,
                box_color="#111827",
                box_opacity=0.65,
                anchor_x=0.50,
                anchor_y=0.14,
                animation=TextAnimation.TYPEWRITER,
                enabled=True,
                bold=True,
                italic=True,
                alignment=TextAlignment.LEFT,
                letter_spacing=4.5,
                text_opacity=0.92,
                exit_animation=TextAnimation.SCALE,
                enter_duration_ms=450,
                exit_duration_ms=350,
                free_position=True,
                display_order=2,
            )
            plan = EditPlan(operations=(op,))
            edit_repo.save("src-1", plan)
            loaded = edit_repo.load("src-1")
            self.assertEqual(loaded, plan)

            # Legacy serialized JSON without new fields loads cleanly with safe defaults
            legacy = {
                "op_type": "text_overlay",
                "operation_id": "legacy_title",
                "timeline_start_ms": 0,
                "timeline_end_ms": 2_000,
                "text": "Legacy Title",
            }
            restored = operation_from_dict(legacy)
            self.assertIsInstance(restored, TextOverlayOperation)
            assert isinstance(restored, TextOverlayOperation)
            self.assertTrue(restored.bold)
            self.assertFalse(restored.italic)
            self.assertIs(restored.alignment, TextAlignment.CENTER)
            self.assertAlmostEqual(restored.text_opacity, 1.0)
            self.assertFalse(restored.free_position)
            self.assertIsNone(restored.exit_animation)

    def test_default_sequence_and_layout_presets_are_independent_and_upper_centered(self) -> None:
        self.assertEqual(
            DEFAULT_SEQUENCE_LINES,
            (
                "US OPEN 2022",
                "KENTO MOMOTA",
                "VS",
                "LIN DAN",
                "SET 1 · 20–10",
                "BEST RALLIES · EP. 03",
            ),
        )
        layers = build_text_sequence(DEFAULT_SEQUENCE_LINES, clip_duration_ms=10_000, preset_id="sports_broadcast")
        self.assertEqual(len(layers), 6)
        self.assertEqual([l.text for l in layers], list(DEFAULT_SEQUENCE_LINES))
        self.assertEqual(len({l.operation_id for l in layers}), 6)
        for idx, layer in enumerate(layers):
            self.assertEqual(layer.display_order, idx)
            self.assertIs(layer.alignment, TextAlignment.CENTER)
            self.assertAlmostEqual(layer.anchor_x or 0.0, 0.50, places=3)
            self.assertGreaterEqual(layer.anchor_y or 0.0, 0.06)
            self.assertLessEqual(layer.anchor_y or 1.0, 0.42)
            self.assertTrue(layer.free_position)

        # Overlapping stacked sequence: all 6 layers overlap at t = 2_600 ms
        active_at_mid = [l for l in layers if l.timeline_start_ms <= 2_600 <= l.timeline_end_ms]
        self.assertEqual(len(active_at_mid), 6)

        # Sequential non-overlapping mode places items one after another
        seq_only = build_text_sequence(
            ("LINE 1", "LINE 2", "LINE 3"),
            clip_duration_ms=9_000,
            stacked_overlap=False,
        )
        self.assertEqual(len(seq_only), 3)
        self.assertLessEqual(seq_only[0].timeline_end_ms, seq_only[1].timeline_start_ms)

        # All 3 required presets (Minimal, Sports Broadcast, Cinematic) exist and restyle cleanly
        self.assertEqual(set(TEXT_LAYOUT_PRESETS.keys()), {"minimal", "sports_broadcast", "cinematic"})
        # Default Sports Broadcast preset uses borderless Bahnschrift 60px headlines with 3px outline/shadow
        self.assertEqual(layers[1].font_family, "Bahnschrift")
        self.assertEqual(layers[1].font_size, 60)
        self.assertAlmostEqual(layers[1].box_opacity, 0.0)
        self.assertEqual(layers[1].stroke_width, 3)
        self.assertEqual(layers[1].shadow_offset, 3)
        self.assertIs(layers[1].animation, TextAnimation.SLIDE)
        self.assertIs(layers[1].exit_animation, TextAnimation.FADE)
        minimal = apply_preset_to_layers(layers, "minimal")
        self.assertAlmostEqual(minimal[0].box_opacity, 0.0)
        self.assertIs(minimal[0].animation, TextAnimation.FADE)
        cinematic = apply_preset_to_layers(layers, "cinematic")
        self.assertGreaterEqual(cinematic[1].letter_spacing, 4.0)
        self.assertIs(cinematic[1].animation, TextAnimation.SCALE)

    def test_editor_ui_add_sequence_style_drag_reorder_animations_and_effects_preservation(self) -> None:
        source = _portrait_source(duration_ms=10_000)
        set_language("vi")
        dlg = TextOverlayEditorDialog(source=source, allow_apply=True)
        try:
            self.assertEqual(dlg.layer_table.rowCount(), 0)

            # 1. Add individual text item, edit it, duplicate it, reorder, toggle enable, delete
            dlg._add_single_text()
            self.assertEqual(dlg.layer_table.rowCount(), 1)
            dlg.text_input.setText("MATCH POINT")
            dlg.font_combo.setCurrentIndex(dlg.font_combo.findData("Impact"))
            dlg.size_spin.setValue(64)
            dlg.bold_check.setChecked(True)
            dlg.italic_check.setChecked(True)
            dlg.align_combo.setCurrentIndex(dlg.align_combo.findData(TextAlignment.LEFT.value))
            dlg.letter_spacing_spin.setValue(3.0)
            dlg.text_opacity_spin.setValue(90)
            dlg.stroke_width_spin.setValue(5)
            dlg.shadow_offset_spin.setValue(4)
            dlg.box_opacity_spin.setValue(60)
            dlg.enter_anim_combo.setCurrentIndex(dlg.enter_anim_combo.findData(TextAnimation.TYPEWRITER.value))
            dlg.exit_anim_combo.setCurrentIndex(dlg.exit_anim_combo.findData(TextAnimation.SLIDE.value))
            dlg.enter_dur_spin.setValue(400)
            dlg.exit_dur_spin.setValue(300)

            dlg._duplicate_selected()
            self.assertEqual(dlg.layer_table.rowCount(), 2)
            dlg.text_input.setText("SECOND LINE")
            dlg._move_selected(-1)
            self.assertEqual(dlg._layers[0].text, "SECOND LINE")
            self.assertEqual(dlg._layers[1].text, "MATCH POINT")

            # Disable top item via checkbox
            dlg.layer_table.item(0, 1).setCheckState(Qt.CheckState.Unchecked)
            self.assertFalse(dlg._layers[0].enabled)
            dlg._delete_selected()
            self.assertEqual(dlg.layer_table.rowCount(), 1)

            # 2. Create Text Sequence dialog default lines & sequence creation
            seq_dlg = CreateTextSequenceDialog(10_000, parent=dlg)
            try:
                self.assertEqual(seq_dlg.lines(), list(DEFAULT_SEQUENCE_LINES))
            finally:
                seq_dlg.close()

            dlg._load_default_sequence()
            self.assertEqual(dlg.layer_table.rowCount(), 6)
            self.assertEqual(dlg._layers[5].text, "BEST RALLIES · EP. 03")
            self.assertAlmostEqual(dlg._layers[5].anchor_y or 0.0, 0.80, places=2)
            self.assertEqual(dlg._layers[1].font_size, 60)
            self.assertAlmostEqual(dlg._layers[1].box_opacity, 0.0)

            # 3. Drag on 9:16 preview moves exact position & Center X snaps back to 50%
            first_id = dlg._layers[0].operation_id
            dlg._on_canvas_layer_moved(first_id, 0.32, 0.25)
            self.assertAlmostEqual(dlg._layers[0].anchor_x or 0.0, 0.32, places=3)
            self.assertAlmostEqual(dlg._layers[0].anchor_y or 0.0, 0.25, places=3)
            self.assertAlmostEqual(dlg.pos_x_spin.value(), 32.0, places=1)
            dlg._center_selected_horizontally()
            self.assertAlmostEqual(dlg._layers[0].anchor_x or 0.0, 0.50, places=3)

            # 4. Apply Minimal preset and verify preview differs from raw background
            dlg.preset_combo.setCurrentIndex(dlg.preset_combo.findData("minimal"))
            dlg._apply_selected_preset()
            self.assertAlmostEqual(dlg._layers[0].box_opacity, 0.0)
            dlg.timeline_slider.setValue(2_600)
            frame = dlg.preview_canvas.frame_image
            self.assertFalse(frame.isNull())
            self.assertEqual(frame.width(), 540)
            self.assertEqual(frame.height(), 960)
            # Check bright text pixels present in upper-center zone (Y 6%..42%)
            bright_pixels = sum(
                1
                for y in range(int(frame.height() * 0.05), int(frame.height() * 0.45), 3)
                for x in range(int(frame.width() * 0.15), int(frame.width() * 0.85), 3)
                if QColor(frame.pixel(x, y)).lightness() > 160
            )
            self.assertGreater(bright_pixels, 150, "Expected rendered sequence text in upper-center of 9:16 preview.")

            plan = dlg.build_edit_plan()
            self.assertEqual(len(plan.enabled_operations(OperationType.TEXT_OVERLAY)), 6)
        finally:
            dlg.close()

        # 5. EffectsDialog preserves multi-layer text_layer_* ops instead of wiping them out
        set_language("en")
        cand = HighlightCandidate(
            candidate_id="c1",
            run_id="r1",
            source_id=source.source_id,
            start_ms=0,
            end_ms=8_000,
            sport=Sport.TENNIS,
            overall_score=85.0,
            confidence_label="review aid",
            evidence=(),
            detector_versions={"test": "1"},
            status=CandidateStatus.ACCEPTED,
        )
        fx_dlg = EffectsDialog(source, [cand], CompositionConfig(), plan)
        try:
            rebuilt = fx_dlg._build_plan()
            text_ops = [op for op in rebuilt.operations if isinstance(op, TextOverlayOperation) and op.enabled]
            self.assertEqual(len(text_ops), 6)
        finally:
            fx_dlg.close()

    def test_animation_curves_cover_all_five_modes_enter_and_exit(self) -> None:
        base_img = QImage(540, 960, QImage.Format.Format_RGB32)
        base_img.fill(QColor("#0b1220"))
        for anim in (
            TextAnimation.NONE,
            TextAnimation.FADE,
            TextAnimation.SLIDE,
            TextAnimation.SCALE,
            TextAnimation.TYPEWRITER,
        ):
            op = TextOverlayOperation(
                operation_id=f"text_layer_{anim.value}",
                timeline_start_ms=500,
                timeline_end_ms=3_500,
                text="CHAMPIONSHIP FINAL",
                animation=anim,
                exit_animation=anim,
                enter_duration_ms=400,
                exit_duration_ms=400,
                free_position=True,
                anchor_x=0.50,
                anchor_y=0.20,
            )
            placed = layout_overlays_for_composition(540, 960, 8, (op,), (), duration_ms=5_000)
            self.assertEqual(len(placed), 1)
            ov = placed[0]
            # Mid-hold state must be full alpha, zero dy, full scale, full reveal
            alpha, dy, scale, reveal = evaluate_overlay_animation(ov, 2_000)
            self.assertAlmostEqual(alpha, 1.0)
            self.assertAlmostEqual(dy, 0.0)
            self.assertAlmostEqual(scale, 1.0)
            self.assertAlmostEqual(reveal, 1.0)

            # During entrance (t = 600 ms, 25% into 400ms enter)
            e_alpha, e_dy, e_scale, e_reveal = evaluate_overlay_animation(ov, 600)
            if anim is TextAnimation.FADE:
                self.assertLess(e_alpha, 0.5)
            elif anim is TextAnimation.SLIDE:
                self.assertGreater(e_dy, 5.0)
            elif anim is TextAnimation.SCALE:
                self.assertLess(e_scale, 0.90)
            elif anim is TextAnimation.TYPEWRITER:
                self.assertLess(e_reveal, 0.5)

            # Verify preview renders visibly at mid-hold and cleanly absent before start
            img_before = apply_preview_effects_to_qimage(base_img, 200, (), (), placed)
            img_mid = apply_preview_effects_to_qimage(base_img, 2_000, (), (), placed)
            diff = sum(
                1
                for y in range(0, 960, 8)
                for x in range(0, 540, 8)
                if img_before.pixel(x, y) != img_mid.pixel(x, y)
            )
            self.assertGreater(diff, 30, f"Expected visible overlay pixels for animation={anim.value}")

    def test_real_ffmpeg_9x16_export_renders_actual_animated_text_overlays(self) -> None:
        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        if not ffmpeg_path or not ffprobe_path:
            self.skipTest("ffmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            clip_path = root / "input_9x16.mp4"
            # Generate a real 4.0-second 540x960 (9:16) dark-blue video clip with audio
            gen_cmd = [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=#0f172a:s=540x960:r=30:d=4",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=44100:duration=4",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(clip_path),
            ]
            subprocess.run(gen_cmd, check=True)
            orig_bytes = clip_path.read_bytes()

            # Open existing 9:16 clip in TextOverlayEditorDialog
            dlg = TextOverlayEditorDialog(allow_apply=False)
            try:
                dlg.open_clip_path(clip_path)
                self.assertIsNotNone(dlg.source)
                assert dlg.source is not None
                self.assertEqual(dlg.source.metadata.width, 540)
                self.assertEqual(dlg.source.metadata.height, 960)

                # Create 6-line default sequence ending at 3.2s, exercising ALL 5 animations
                created = dlg.create_sequence(
                    DEFAULT_SEQUENCE_LINES,
                    preset_id="sports_broadcast",
                    start_ms=100,
                    stagger_ms=200,
                    hold_duration_ms=3_100,
                    stacked_overlap=True,
                    replace_existing=True,
                )
                self.assertEqual(len(created), 6)
                anim_pairs = (
                    (TextAnimation.NONE, TextAnimation.NONE),
                    (TextAnimation.FADE, TextAnimation.FADE),
                    (TextAnimation.SLIDE, TextAnimation.SLIDE),
                    (TextAnimation.SCALE, TextAnimation.SCALE),
                    (TextAnimation.TYPEWRITER, TextAnimation.TYPEWRITER),
                    (TextAnimation.SLIDE, TextAnimation.FADE),
                )
                for idx, (en_a, ex_a) in enumerate(anim_pairs):
                    from dataclasses import replace as dc_replace

                    dlg._layers[idx] = dc_replace(
                        dlg._layers[idx],
                        animation=en_a,
                        exit_animation=ex_a,
                        enter_duration_ms=300,
                        exit_duration_ms=250,
                    )

                plan = dlg.build_edit_plan()
                out_dir = root / "exports"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_name = "short_with_text.mp4"
                comp = ShortComposition(
                    composition_id="comp-9x16-text",
                    title="Text Export Test",
                    segments=(ClipSegment(dlg.source.source_id, 0, dlg.source.metadata.duration_ms, 0, None),),
                    target_duration_ms=dlg.source.metadata.duration_ms,
                    output_profile={
                        "container": "mp4",
                        "video_codec": "h264",
                        "audio_codec": "aac",
                        "width": 540,
                        "height": 960,
                        "frame_rate": 30.0,
                        "safe_area_percent": 8,
                    },
                    output_order=0,
                )
                cfg = RenderConfig(
                    output_directory=out_dir,
                    mode=OutputMode.COMBINED,
                    target_duration_ms=4_000,
                    min_segment_duration_ms=1_000,
                    max_segment_duration_ms=600_000,
                    max_outputs=1,
                    composition=CompositionConfig(aspect_ratio=AspectRatio.VERTICAL, framing_mode=FramingMode.FIT_BACKGROUND),
                    edit_plan=plan,
                    output_filenames=(out_name,),
                )
                prepared = prepare_composition_edits(dlg.source, comp, plan)
                self.assertEqual(len(prepared.placed_overlays), 6)
                artifacts = FfmpegRenderer(ffmpeg_path=ffmpeg_path).render(
                    dlg.source,
                    (comp,),
                    cfg,
                    prepared_edits_by_comp_id={comp.composition_id: prepared},
                )
                self.assertEqual(len(artifacts), 1)
                exported = artifacts[0].file_path
                self.assertTrue(exported.is_file())
                self.assertGreater(exported.stat().st_size, 5_000)

                # Source video strictly unmodified
                self.assertEqual(clip_path.read_bytes(), orig_bytes)

                # Probe exported video dimensions & duration
                probed = MediaProbe(ffprobe_path=ffprobe_path).inspect(exported)
                self.assertEqual((probed.width, probed.height), (540, 960))
                self.assertGreaterEqual(probed.duration_ms, 3_500)

                # Extract frames at t=2.2s (all 6 overlays active) and t=3.8s (overlays exited)
                frame_active = root / "frame_active.png"
                frame_after = root / "frame_after.png"
                subprocess.run(
                    [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-ss", "2.2", "-i", str(exported), "-frames:v", "1", str(frame_active)],
                    check=True,
                )
                subprocess.run(
                    [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-ss", "3.8", "-i", str(exported), "-frames:v", "1", str(frame_after)],
                    check=True,
                )
                img_active = QImage(str(frame_active))
                img_after = QImage(str(frame_after))
                self.assertFalse(img_active.isNull())
                self.assertFalse(img_after.isNull())

                bright_active = sum(
                    1
                    for y in range(40, 460, 3)
                    for x in range(40, 500, 3)
                    if QColor(img_active.pixel(x, y)).lightness() > 140
                )
                bright_after = sum(
                    1
                    for y in range(40, 460, 3)
                    for x in range(40, 500, 3)
                    if QColor(img_after.pixel(x, y)).lightness() > 140
                )
                self.assertGreater(bright_active, 200, "Expected actual burned-in text pixels in exported MP4 at t=2.2s.")
                self.assertLess(bright_after, 10, "Expected text overlays to cleanly exit by t=3.8s.")
            finally:
                dlg.close()
                dlg.deleteLater()
                self.app.processEvents()

    def test_per_clip_independent_text_copy_real_frame_and_single_clip_export(self) -> None:
        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        if not ffmpeg_path or not ffprobe_path:
            self.skipTest("ffmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            match_path = root / "match_16x9.mp4"
            # 8s 16:9 match video (0-4s dark navy, 4-8s dark green) to verify real clip frame extraction
            subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#102a43:s=640x360:r=30:d=4",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#14532d:s=640x360:r=30:d=4",
                    "-filter_complex",
                    "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                    "-map",
                    "[v]",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(match_path),
                ],
                check=True,
            )
            meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(match_path)
            source = MediaSource(
                source_id="src-match-multi",
                source_type=SourceType.LOCAL_FILE,
                display_name=match_path.name,
                local_path=str(match_path),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=meta,
            )
            c1 = HighlightCandidate(
                candidate_id="cand-clip-1",
                run_id="r1",
                source_id=source.source_id,
                start_ms=500,
                end_ms=3_500,
                sport=Sport.BADMINTON,
                overall_score=92.0,
                confidence_label="high",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.ACCEPTED,
            )
            c2 = HighlightCandidate(
                candidate_id="cand-clip-2",
                run_id="r1",
                source_id=source.source_id,
                start_ms=4_500,
                end_ms=7_500,
                sport=Sport.BADMINTON,
                overall_score=89.0,
                confidence_label="high",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.ACCEPTED,
            )

            set_language("vi")
            dlg = TextOverlayEditorDialog(
                source=source,
                candidates=[c1, c2],
                composition_config=CompositionConfig(aspect_ratio=AspectRatio.VERTICAL, framing_mode=FramingMode.FIT_BACKGROUND),
                initial_candidate_id=c1.candidate_id,
                allow_apply=True,
            )
            try:
                # Clip selector visible with 2 clips + Combined; defaults to Clip 1 (3.0s, not 6.0s combined)
                self.assertFalse(dlg.clip_selector_bar.isHidden())
                self.assertEqual(dlg.clip_combo.count(), 3)
                self.assertEqual(dlg._clip_duration_ms, 3_000)
                self.assertIn("Xuất riêng Clip 1", dlg.export_btn.text())
                self.assertEqual(dlg.framing_combo.count(), 4)
                court_idx = dlg.framing_combo.findData(FramingMode.COURT_FIT.value)
                self.assertGreaterEqual(court_idx, 0)
                dlg.framing_combo.setCurrentIndex(court_idx)
                self.assertIs(dlg.composition_config.framing_mode, FramingMode.COURT_FIT)
                dlg.framing_combo.setCurrentIndex(dlg.framing_combo.findData(FramingMode.FIT_BACKGROUND.value))

                # Real video frame decoded from Clip 1 (navy blue #102a43, B > G)
                c1_px = QColor(dlg._raw_source_frame.pixel(dlg._raw_source_frame.width() // 2, dlg._raw_source_frame.height() // 2))
                self.assertGreater(c1_px.blue(), c1_px.green())

                # Add text ONLY to Clip 1
                dlg._add_single_text()
                dlg.text_input.setText("CLIP 1 · EP. 01")
                self.assertEqual(dlg._layers[0].source_reference, c1.candidate_id)

                # Switch to Clip 2 -> independent empty layer list, green frame (#14532d, G > B), Export Clip 2 button
                dlg._step_clip(1)
                self.assertEqual(dlg._active_scope, c2.candidate_id)
                self.assertEqual(dlg.layer_table.rowCount(), 0)
                self.assertIn("Xuất riêng Clip 2", dlg.export_btn.text())
                c2_px = QColor(dlg._raw_source_frame.pixel(dlg._raw_source_frame.width() // 2, dlg._raw_source_frame.height() // 2))
                self.assertGreater(c2_px.green(), c2_px.blue())

                # Copy text from Clip 1 into Clip 2, customize to EP. 02
                dlg._copy_text_from_previous_clip()
                self.assertEqual(dlg.layer_table.rowCount(), 1)
                self.assertEqual(dlg._layers[0].source_reference, c2.candidate_id)
                dlg.text_input.setText("CLIP 2 · EP. 02")

                # Full EditPlan contains BOTH per-clip layers; planner isolates them per clip cleanly!
                full_plan = dlg.build_edit_plan()
                comp1 = ShortComposition(
                    composition_id="comp-c1",
                    title="Clip 1",
                    segments=(ClipSegment(source.source_id, c1.start_ms, c1.end_ms, 0, c1.candidate_id),),
                    target_duration_ms=3_000,
                    output_profile={"width": 540, "height": 960, "safe_area_percent": 8},
                    output_order=0,
                )
                comp2 = ShortComposition(
                    composition_id="comp-c2",
                    title="Clip 2",
                    segments=(ClipSegment(source.source_id, c2.start_ms, c2.end_ms, 0, c2.candidate_id),),
                    target_duration_ms=3_000,
                    output_profile={"width": 540, "height": 960, "safe_area_percent": 8},
                    output_order=1,
                )
                prep1 = prepare_composition_edits(source, comp1, full_plan)
                prep2 = prepare_composition_edits(source, comp2, full_plan)
                self.assertEqual([ov.lines for ov in prep1.placed_overlays], [("CLIP 1 · EP. 01",)])
                self.assertEqual([ov.lines for ov in prep2.placed_overlays], [("CLIP 2 · EP. 02",)])

                # Verify single-clip direct export renders ONLY Clip 2 (~3.0s) in vertical 9:16 with its text!
                out_mp4 = root / "exports" / "clip_02_only.mp4"
                out_mp4.parent.mkdir(parents=True, exist_ok=True)
                dlg.start_export_to_path(out_mp4)
                assert dlg._export_worker is not None
                dlg._export_worker.wait(30_000)
                self.app.processEvents()
                self.assertTrue(out_mp4.is_file())
                probed = MediaProbe(ffprobe_path=ffprobe_path).inspect(out_mp4)
                self.assertLess(probed.width, probed.height)  # True 9:16 portrait
                self.assertGreaterEqual(probed.duration_ms, 2_700)
                self.assertLessEqual(probed.duration_ms, 3_400)  # ONLY Clip 2 (~3s), NOT combined 6s/8s!
            finally:
                dlg.close()
                dlg.deleteLater()
                self.app.processEvents()

    def test_copy_style_to_other_clips_preserves_target_text_and_supports_template_clone(self) -> None:
        source = _portrait_source(duration_ms=12_000)
        c1 = HighlightCandidate("c1", "r1", source.source_id, 0, 4_000, Sport.BADMINTON, 92.0, "high", (), {"t": "1"}, CandidateStatus.ACCEPTED)
        c2 = HighlightCandidate("c2", "r1", source.source_id, 4_000, 8_000, Sport.BADMINTON, 88.0, "high", (), {"t": "1"}, CandidateStatus.ACCEPTED)
        c3 = HighlightCandidate("c3", "r1", source.source_id, 8_000, 10_500, Sport.BADMINTON, 85.0, "high", (), {"t": "1"}, CandidateStatus.ACCEPTED)

        dlg = TextOverlayEditorDialog(source=source, candidates=[c1, c2, c3], allow_apply=True)
        try:
            # Style Clip 1 distinctly (Impact, gold text, bold+italic, Typewriter enter, Scale exit, custom Y=22%)
            dlg._add_single_text()
            dlg.text_input.setText("MATCH 1 · EP. 01")
            dlg.font_combo.setCurrentIndex(dlg.font_combo.findData("Impact"))
            dlg.size_spin.setValue(60)
            dlg.italic_check.setChecked(True)
            dlg._set_text_color("#FACC15")
            dlg.stroke_width_spin.setValue(6)
            dlg.box_opacity_spin.setValue(45)
            dlg.pos_y_spin.setValue(22.0)
            dlg.enter_anim_combo.setCurrentIndex(dlg.enter_anim_combo.findData(TextAnimation.TYPEWRITER.value))
            dlg.exit_anim_combo.setCurrentIndex(dlg.exit_anim_combo.findData(TextAnimation.SCALE.value))

            # Add different text & default styling on Clip 2; leave Clip 3 empty
            dlg.select_clip_scope("c2")
            dlg._add_single_text()
            dlg.text_input.setText("MATCH 2 · EP. 02")
            dlg.font_combo.setCurrentIndex(dlg.font_combo.findData("Arial"))
            dlg.size_spin.setValue(30)
            dlg._set_text_color("#FFFFFF")

            # Switch back to Clip 1 -> copy STYLE ONLY to c2 and c3
            dlg.select_clip_scope("c1")
            self.assertTrue(dlg.copy_style_to_clips_btn.isEnabled())
            updated, skipped = dlg.copy_style_to_clips(["c2", "c3"], style_only=True, include_position=True)
            self.assertEqual((updated, skipped), (1, 1))

            # Clip 2 kept its own text "MATCH 2 · EP. 02" while inheriting ALL Clip 1 styles & animations!
            c2_layer = dlg._layers_by_scope["c2"][0]
            self.assertEqual(c2_layer.text, "MATCH 2 · EP. 02")
            self.assertEqual(c2_layer.source_reference, "c2")
            self.assertEqual(c2_layer.font_family, "Impact")
            self.assertEqual(c2_layer.font_size, 60)
            self.assertTrue(c2_layer.italic)
            self.assertEqual(c2_layer.text_color, "#FACC15")
            self.assertEqual(c2_layer.stroke_width, 6)
            self.assertAlmostEqual(c2_layer.box_opacity, 0.45, places=2)
            self.assertAlmostEqual(c2_layer.anchor_y or 0.0, 0.22, places=3)
            self.assertIs(c2_layer.animation, TextAnimation.TYPEWRITER)
            self.assertIs(c2_layer.exit_animation, TextAnimation.SCALE)

            # Copy style + text template to empty Clip 3 (2.5s clip) -> clones cleanly & clamps end <= 2500ms
            updated2, skipped2 = dlg.copy_style_to_clips(["c3"], style_only=False)
            self.assertEqual((updated2, skipped2), (1, 0))
            c3_layer = dlg._layers_by_scope["c3"][0]
            self.assertEqual(c3_layer.text, "MATCH 1 · EP. 01")
            self.assertEqual(c3_layer.source_reference, "c3")
            self.assertEqual(c3_layer.font_family, "Impact")
            self.assertLessEqual(c3_layer.timeline_end_ms, 2_500)

            # Multi-select + Select All + Multi-Delete + Clone ONLY selected rows to another clip!
            dlg.select_clip_scope("c1")
            dlg._add_single_text()  # row 1: TEXT 2
            dlg._add_single_text()  # row 2: TEXT 3
            self.assertEqual(dlg.layer_table.rowCount(), 3)

            # Select rows 1 & 2 and delete both at once
            dlg.layer_table.clearSelection()
            from PySide6.QtCore import QItemSelectionModel
            for r in (1, 2):
                dlg.layer_table.selectionModel().select(
                    dlg.layer_table.model().index(r, 0),
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                )
            self.assertEqual(dlg._selected_rows(), [1, 2])
            dlg._delete_selected()
            self.assertEqual(dlg.layer_table.rowCount(), 1)
            self.assertEqual(dlg._layers[0].text, "MATCH 1 · EP. 01")

            # Add 2 more rows, select all, and verify Select All selects every row
            dlg._add_single_text()
            dlg._add_single_text()
            dlg._select_all_layers()
            self.assertEqual(dlg._selected_rows(), [0, 1, 2])
            # Clone ONLY rows [0, 2] to c3 (append mode)
            subset = [dlg._layers[0], dlg._layers[2]]
            dlg.copy_style_to_clips(["c3"], style_only=False, source_layers=subset, replace_existing=False)
            self.assertEqual(len(dlg._layers_by_scope["c3"]), 3)
            # Delete all selected rows at once
            dlg._select_all_layers()
            dlg._delete_selected()
            self.assertEqual(dlg.layer_table.rowCount(), 0)
        finally:
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
