from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from sports_shorts.clips.models import OutputMode, OverlapHandling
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


class ClipGenerationDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_mode_and_overlap_settings_return_valid_enums(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = ProjectRepository.create("Dialog test", root / "project")
            source = MediaSource(
                source_id="source-1",
                source_type=SourceType.LOCAL_FILE,
                display_name="source.mp4",
                local_path=str(root / "source.mp4"),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=30_000,
                    width=640,
                    height=360,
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
            repository.add_source(source)
            candidate = HighlightCandidate(
                candidate_id="candidate-1",
                run_id="run-1",
                source_id=source.source_id,
                start_ms=5_000,
                end_ms=10_000,
                sport=Sport.BADMINTON,
                overall_score=80.0,
                confidence_label="review aid",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.ACCEPTED,
            )
            dialog = ClipGenerationDialog(repository, source, [candidate])
            try:
                default_cfg = dialog._config()
                self.assertIs(default_cfg.mode, OutputMode.PER_CANDIDATE)
                self.assertIs(default_cfg.overlap_handling, OverlapHandling.REQUIRE_REVIEW)
                self.assertTrue(dialog.max_outputs.isEnabled())
                self.assertFalse(dialog.target_seconds.isEnabled())

                comb_index = dialog.mode_combo.findData(OutputMode.COMBINED.value)
                dialog.mode_combo.setCurrentIndex(comb_index)
                self.assertIs(dialog._config().mode, OutputMode.COMBINED)

                index = dialog.mode_combo.findData(OutputMode.MULTIPLE_SHORTS.value)
                dialog.mode_combo.setCurrentIndex(index)
                self.assertTrue(dialog.target_seconds.isEnabled())
                self.assertIs(dialog._config().mode, OutputMode.MULTIPLE_SHORTS)
            finally:
                dialog.close()

    def test_checking_proposed_candidate_approves_and_selects_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = ProjectRepository.create("Proposed check test", root / "project")
            source = MediaSource(
                source_id="source-1",
                source_type=SourceType.LOCAL_FILE,
                display_name="source.mp4",
                local_path=str(root / "source.mp4"),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=30_000,
                    width=640,
                    height=360,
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
            repository.add_source(source)
            proposed = HighlightCandidate(
                candidate_id="cand-prop-1",
                run_id="run-1",
                source_id=source.source_id,
                start_ms=5_000,
                end_ms=10_000,
                sport=Sport.BADMINTON,
                overall_score=80.0,
                confidence_label="review aid",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.PROPOSED,
            )
            dialog = ClipGenerationDialog(repository, source, [proposed])
            try:
                self.assertFalse(dialog.style_button.isEnabled())
                self.assertEqual(dialog._selected_candidates(), [])

                # Clicking the checkbox directly approves and selects the Proposed candidate
                check_item = dialog.candidate_table.item(0, 0)
                check_item.setCheckState(Qt.CheckState.Checked)
                self.assertEqual(len(dialog._selected_candidates()), 1)
                self.assertEqual(dialog._selected_candidates()[0].status, CandidateStatus.ACCEPTED)
                self.assertTrue(dialog.style_button.isEnabled())
                self.assertTrue(dialog.studio_button.isEnabled())

                # Clear selection and test Select & Approve All
                dialog._clear_selection()
                self.assertEqual(dialog._selected_candidates(), [])
                dialog._approve_and_select_all()
                self.assertEqual(len(dialog._selected_candidates()), 1)
            finally:
                dialog.close()

    def test_delete_selected_clip_removes_file_and_history_in_app(self) -> None:
        from unittest.mock import patch
        from PySide6.QtWidgets import QMessageBox
        from sports_shorts.clips.models import ClipSegment, RenderJob, RenderOutput
        from sports_shorts.clips.repository import RenderRepository

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = ProjectRepository.create("Delete test", root / "project")
            source_file = root / "source.mp4"
            source_file.write_bytes(b"original source")
            source = MediaSource(
                source_id="source-del",
                source_type=SourceType.LOCAL_FILE,
                display_name="source.mp4",
                local_path=str(source_file),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=30_000,
                    width=640,
                    height=360,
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
            repository.add_source(source)
            exports_dir = root / "project" / "exports"
            exports_dir.mkdir(parents=True, exist_ok=True)
            exported_file = exports_dir / "short_001.mp4"
            exported_file.write_bytes(b"exported mp4")

            history = RenderRepository(repository)
            job = RenderJob(
                job_id="job-1",
                project_id=repository.project.project_id,
                source_id=source.source_id,
                status="running",
                output_directory=exports_dir,
                configuration={},
                created_at="2026-01-01T00:00:00+00:00",
            )
            history.create_job(job)
            seg = ClipSegment(source.source_id, 1_000, 4_000, 0, "c1")
            history.complete_job(
                job.job_id,
                (
                    RenderOutput(
                        output_id="out-1",
                        job_id=job.job_id,
                        output_order=0,
                        file_path=exported_file,
                        duration_ms=3_000,
                        width=1080,
                        height=1920,
                        frame_rate=30.0,
                        video_codec="h264",
                        audio_codec="aac",
                        file_size_bytes=12,
                        segment_mapping=(seg,),
                        created_at="2026-01-01T00:00:01+00:00",
                    ),
                ),
                "2026-01-01T00:00:02+00:00",
            )

            dialog = ClipGenerationDialog(repository, source, [])
            try:
                self.assertEqual(dialog.output_list.count(), 1)
                dialog.output_list.setCurrentRow(0)
                self.assertTrue(dialog.delete_output_button.isEnabled())
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    dialog._delete_selected_output()
                self.assertEqual(dialog.output_list.count(), 0)
                self.assertFalse(exported_file.exists())
                self.assertTrue(source_file.is_file())
                self.assertEqual(history.list_outputs(source.source_id), [])
            finally:
                dialog.close()

    def test_export_plan_preview_and_one_per_highlight_auto_bumps_max_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = ProjectRepository.create("Multi Short Plan", root / "project")
            source_file = root / "source.mp4"
            source_file.write_bytes(b"source")
            source = MediaSource(
                source_id="src-plan",
                source_type=SourceType.LOCAL_FILE,
                display_name="source.mp4",
                local_path=str(source_file),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=200_000,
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
            repository.add_source(source)
            cands = [
                HighlightCandidate(
                    candidate_id=f"cand-{i:02d}",
                    run_id="run-1",
                    source_id=source.source_id,
                    start_ms=i * 15_000 + 1_000,
                    end_ms=i * 15_000 + 6_000,
                    sport=Sport.BADMINTON,
                    overall_score=80.0 - i,
                    confidence_label="review aid",
                    evidence=(),
                    detector_versions={"test": "1"},
                    status=CandidateStatus.ACCEPTED,
                )
                for i in range(10)
            ]
            dialog = ClipGenerationDialog(repository, source, cands)
            try:
                # Default One per highlight auto-raises max_outputs from 3 to 10 and previews 10 files
                self.assertEqual(dialog.max_outputs.value(), 10)
                self.assertIn("10 separate Short MP4 files", dialog.export_plan_label.text())

                # Switching to Combine selected clearly warns it produces 1 MP4 combining all 10 highlights
                comb_idx = dialog.mode_combo.findData(OutputMode.COMBINED.value)
                dialog.mode_combo.setCurrentIndex(comb_idx)
                self.assertIn("1 Short MP4", dialog.export_plan_label.text())
                self.assertIn("10 highlights", dialog.export_plan_label.text())

                # Switching to Multiple Shorts with 15s target packs 10 × 5s highlights into 4 Shorts
                multi_idx = dialog.mode_combo.findData(OutputMode.MULTIPLE_SHORTS.value)
                dialog.mode_combo.setCurrentIndex(multi_idx)
                dialog.target_seconds.setValue(15.0)
                self.assertIn("4 Short MP4", dialog.export_plan_label.text())
            finally:
                dialog.close()

    def test_keep_exact_clips_hides_advanced_timing_preserves_long_rallies_and_help_buttons_work(self) -> None:
        from unittest.mock import patch
        from PySide6.QtWidgets import QMessageBox
        from sports_shorts.core.i18n import set_language
        from sports_shorts.ui.clip_generation_dialog import SETTING_HELP_DOCS

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = ProjectRepository.create("Exact Timing & Help", root / "project")
            source_file = root / "source.mp4"
            source_file.write_bytes(b"source")
            source = MediaSource(
                source_id="src-long",
                source_type=SourceType.LOCAL_FILE,
                display_name="badminton.mp4",
                local_path=str(source_file),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=MediaMetadata(
                    duration_ms=120_000,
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
            repository.add_source(source)
            # 45-second badminton rally (longer than legacy 30s default max_segment)
            long_rally = HighlightCandidate(
                candidate_id="rally-45s",
                run_id="run-1",
                source_id=source.source_id,
                start_ms=10_000,
                end_ms=55_000,
                sport=Sport.BADMINTON,
                overall_score=95.0,
                confidence_label="review aid",
                evidence=(),
                detector_versions={"badminton_rally": "1"},
                status=CandidateStatus.ACCEPTED,
            )

            set_language("vi")
            try:
                dialog = ClipGenerationDialog(repository, source, [long_rally])
                try:
                    # Advanced settings panel is always visible (no toggle hiding needed) while
                    # keep exact timings remains checked to preserve long 45s rallies.
                    self.assertTrue(dialog.keep_exact_timings_checkbox.isChecked())
                    self.assertFalse(dialog.advanced_timing_container.isHidden())
                    self.assertTrue(dialog.advanced_timing_toggle_button.isHidden())
                    self.assertIn("45.0s", dialog.export_plan_label.text())
                    cfg = dialog._config()
                    self.assertEqual(cfg.min_segment_duration_ms, 1_000)
                    self.assertGreaterEqual(cfg.max_segment_duration_ms, 45_000)
                    self.assertEqual(cfg.pre_roll_ms, 0)
                    self.assertEqual(cfg.post_roll_ms, 0)

                    # Every documented setting has a '?' help button with Vietnamese tooltip and click popup
                    self.assertEqual(set(dialog.help_buttons.keys()), set(SETTING_HELP_DOCS.keys()))
                    for key, btn in dialog.help_buttons.items():
                        self.assertEqual(btn.text(), "?")
                        self.assertTrue(btn.toolTip().strip(), f"Empty tooltip for {key}")

                    with patch.object(QMessageBox, "information") as info_mock:
                        dialog.help_buttons["max_segment"].click()
                        info_mock.assert_called_once()
                        _parent, title, body = info_mock.call_args.args
                        self.assertEqual(title, "Đoạn tối đa")
                        self.assertIn("42 giây", body)

                        dialog.help_buttons["min_segment"].click()
                        self.assertEqual(info_mock.call_count, 2)
                        _parent, title2, body2 = info_mock.call_args.args
                        self.assertEqual(title2, "Đoạn tối thiểu")
                        self.assertIn("nới thêm", body2)

                    # Unchecking keep_exact_timings expands advanced timing and applies manual 30s ceiling
                    dialog.keep_exact_timings_checkbox.setChecked(False)
                    self.assertFalse(dialog.advanced_timing_container.isHidden())
                    self.assertEqual(dialog._config().max_segment_duration_ms, 30_000)
                    self.assertIn("30.0s", dialog.export_plan_label.text())

                    # Re-checking restores full 45s rally; editing a timing spinbox auto-unchecks it
                    dialog.keep_exact_timings_checkbox.setChecked(True)
                    self.assertIn("45.0s", dialog.export_plan_label.text())
                    dialog.pre_roll.setValue(2.0)
                    self.assertFalse(dialog.keep_exact_timings_checkbox.isChecked())
                    self.assertEqual(dialog._config().pre_roll_ms, 2_000)
                finally:
                    dialog.close()
            finally:
                set_language("en")

    def test_60fps_export_from_25fps_source_uses_smooth_interpolation_with_real_ffmpeg(self) -> None:
        import shutil
        import subprocess
        from sports_shorts.clips.models import ClipSegment, RenderConfig, ShortComposition
        from sports_shorts.clips.renderer import FfmpegRenderer
        from sports_shorts.editing.models import EditPlan, TextOverlayOperation
        from sports_shorts.media.probe import MediaProbe

        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        if not ffmpeg_path or not ffprobe_path:
            self.skipTest("FFmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src_mp4 = root / "match_25fps.mp4"
            # 25 fps moving target (bright box sweeping smoothly across court)
            subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#1e293b:s=640x360:r=25:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#facc15:s=80x80:r=25:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=44100:cl=stereo",
                    "-filter_complex",
                    "[0:v][1:v]overlay=x='180+85*t':y=140[v]",
                    "-map",
                    "[v]",
                    "-map",
                    "2:a",
                    "-t",
                    "3.0",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(src_mp4),
                ],
                check=True,
                capture_output=True,
            )
            meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(src_mp4)
            self.assertAlmostEqual(meta.frame_rate or 0.0, 25.0, places=1)
            source = MediaSource(
                source_id="src-25",
                source_type=SourceType.LOCAL_FILE,
                display_name=src_mp4.name,
                local_path=str(src_mp4),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=meta,
            )
            comp = ShortComposition(
                composition_id="comp-60",
                title="Smooth 60fps",
                segments=(ClipSegment("src-25", 0, 2_800, 0, "cand-1"),),
                target_duration_ms=2_800,
                output_profile={
                    "width": 540,
                    "height": 960,
                    "segment_transforms": [
                        {
                            "mode": "crop",
                            "source_width": 640,
                            "source_height": 360,
                            "output_width": 540,
                            "output_height": 960,
                            "crop_width": 202,
                            "crop_height": 360,
                            "keyframes": [{"timestamp_ms": 0, "center_x": 0.5, "center_y": 0.5}],
                        }
                    ],
                },
                output_order=0,
            )
            plan = EditPlan(
                operations=(
                    TextOverlayOperation(
                        operation_id="title-1",
                        text="SMOOTH 60 FPS",
                        timeline_start_ms=0,
                        timeline_end_ms=2_800,
                    ),
                )
            )
            cfg = RenderConfig(
                output_directory=root / "exports",
                output_frame_rate=60,
                edit_plan=plan,
            )
            artifacts = FfmpegRenderer(ffmpeg_path=ffmpeg_path).render(source, (comp,), cfg)
            out_path = artifacts[0].file_path
            out_meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(out_path)
            self.assertAlmostEqual(out_meta.frame_rate or 0.0, 60.0, places=1)

            # Verify truly smooth interpolated 60fps motion (>50/60 unique moving frames/sec, NOT 25/60 repeated!)
            raw = subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    "0.5",
                    "-i",
                    str(out_path),
                    "-t",
                    "1.0",
                    "-vf",
                    "scale=160:90,format=gray",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                check=True,
                capture_output=True,
            ).stdout
            sz = 160 * 90
            n = len(raw) // sz
            diffs = [
                sum(abs(a - b) for a, b in zip(raw[i * sz : (i + 1) * sz], raw[(i + 1) * sz : (i + 2) * sz])) / sz
                for i in range(n - 1)
            ]
            unique_moving = sum(1 for d in diffs if d > 0.10)
            self.assertGreaterEqual(
                unique_moving,
                50,
                f"Expected smooth interpolated 60fps motion (>=50/60 moving frames), got {unique_moving}/{len(diffs)}",
            )

    def test_optical_flow_60fps_and_120fps_ui_and_real_ffmpeg_export(self) -> None:
        import shutil
        import subprocess
        from sports_shorts.clips.models import (
            ClipSegment,
            MotionInterpolationMode,
            RenderConfig,
            ShortComposition,
        )
        from sports_shorts.clips.renderer import FfmpegRenderer
        from sports_shorts.core.i18n import set_language
        from sports_shorts.editing.models import EditPlan, TextOverlayOperation
        from sports_shorts.media.probe import MediaProbe

        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        if not ffmpeg_path or not ffprobe_path:
            self.skipTest("FFmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src_mp4 = root / "match_25fps_of.mp4"
            subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#1e293b:s=480x270:r=25:d=1.6",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#facc15:s=60x60:r=25:d=1.6",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=44100:cl=stereo",
                    "-filter_complex",
                    "[0:v][1:v]overlay=x='150+90*t':y=105[v]",
                    "-map",
                    "[v]",
                    "-map",
                    "2:a",
                    "-t",
                    "1.6",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(src_mp4),
                ],
                check=True,
                capture_output=True,
            )
            meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(src_mp4)
            repository = ProjectRepository.create("OF Test", root / "project")
            source = MediaSource(
                source_id="src-of",
                source_type=SourceType.LOCAL_FILE,
                display_name=src_mp4.name,
                local_path=str(src_mp4),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=meta,
            )
            repository.add_source(source)
            cand = HighlightCandidate(
                candidate_id="cand-of",
                run_id="run-1",
                source_id="src-of",
                start_ms=0,
                end_ms=1_500,
                sport=Sport.BADMINTON,
                overall_score=90.0,
                confidence_label="ok",
                evidence=(),
                detector_versions={"t": "1"},
                status=CandidateStatus.ACCEPTED,
            )

            # 1. Verify UI combo exposes both 60fps & 120fps Optical Flow options cleanly in Vietnamese
            set_language("vi")
            try:
                dlg = ClipGenerationDialog(repository, source, [cand])
                try:
                    idx60 = dlg.frame_rate_combo.findData("60:optical_flow")
                    idx120 = dlg.frame_rate_combo.findData("120:optical_flow")
                    self.assertGreaterEqual(idx60, 0)
                    self.assertGreaterEqual(idx120, 0)
                    dlg.frame_rate_combo.setCurrentIndex(idx60)
                    self.assertIn("Optical Flow", dlg.frame_rate_combo.currentText())
                    cfg60 = dlg._config()
                    self.assertEqual(cfg60.output_frame_rate, 60)
                    self.assertIs(cfg60.motion_interpolation, MotionInterpolationMode.OPTICAL_FLOW)
                    dlg.frame_rate_combo.setCurrentIndex(idx120)
                    cfg120 = dlg._config()
                    self.assertEqual(cfg120.output_frame_rate, 120)
                    self.assertIs(cfg120.motion_interpolation, MotionInterpolationMode.OPTICAL_FLOW)
                finally:
                    dlg.close()
            finally:
                set_language("en")

            # 2. Verify real multi-core Optical Flow render for BOTH 60fps & 120fps with crisp text overlay
            for target_fps in (60, 120):
                comp = ShortComposition(
                    composition_id=f"comp-of-{target_fps}",
                    title=f"OF {target_fps}",
                    segments=(ClipSegment("src-of", 0, 1_500, 0, "cand-of"),),
                    target_duration_ms=1_500,
                    output_profile={
                        "width": 360,
                        "height": 640,
                        "segment_transforms": [
                            {
                                "mode": "crop",
                                "source_width": 480,
                                "source_height": 270,
                                "output_width": 360,
                                "output_height": 640,
                                "crop_width": 152,
                                "crop_height": 270,
                                "keyframes": [{"timestamp_ms": 0, "center_x": 0.5, "center_y": 0.5}],
                            }
                        ],
                    },
                    output_order=0,
                )
                plan = EditPlan(
                    operations=(
                        TextOverlayOperation(
                            operation_id=f"t-{target_fps}",
                            text=f"OPTICAL FLOW {target_fps}",
                            timeline_start_ms=0,
                            timeline_end_ms=1_500,
                        ),
                    )
                )
                rc = RenderConfig(
                    output_directory=root / f"exports_{target_fps}",
                    output_frame_rate=target_fps,
                    motion_interpolation=MotionInterpolationMode.OPTICAL_FLOW,
                    edit_plan=plan,
                )
                artifacts = FfmpegRenderer(ffmpeg_path=ffmpeg_path).render(source, (comp,), rc)
                out_meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(artifacts[0].file_path)
                self.assertEqual((out_meta.width, out_meta.height), (360, 640))
                self.assertAlmostEqual(out_meta.frame_rate or 0.0, float(target_fps), places=1)
                self.assertEqual(out_meta.audio_stream_count, 1)
                self.assertLessEqual(abs(out_meta.duration_ms - 1_500), 150)


if __name__ == "__main__":
    unittest.main()
