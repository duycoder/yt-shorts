"""Unit tests for Phase 5 Editing & Effects Engine operations, validation, layout, audio, and FFmpeg graphs."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from sports_shorts.clips.models import RenderConfig
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.composition.models import AspectRatio, CompositionConfig, FramingMode, NormalizedRect
from sports_shorts.composition.service import CompositionService
from sports_shorts.core.errors import EditingError
from sports_shorts.editing.audio import parse_astats_output, validate_audio_operations
from sports_shorts.editing.captions import clip_cues_to_duration, format_srt, load_subtitle_file, parse_subtitle_text
from sports_shorts.editing.models import (
    AudioFadeOperation,
    AudioGainOperation,
    CaptionCue,
    CaptionTrackOperation,
    ColorAdjustmentOperation,
    ColorPreset,
    CutOperation,
    EditPlan,
    FreezeFrameOperation,
    LowFpsSlowMoPolicy,
    MusicTrackOperation,
    OperationType,
    SlowMoFrequencyPreset,
    SpeedChangeOperation,
    SpeedCurve,
    TextAnimation,
    TextOverlayOperation,
    TextTemplate,
    TransitionOperation,
    TransitionType,
    ZoomDirection,
    ZoomIntensityPreset,
    ZoomOperation,
    default_operation,
    reset_operation,
)
from sports_shorts.editing.overlays import safe_output_rect
from sports_shorts.editing.planner import build_selective_effects, prepare_composition_edits
from sports_shorts.editing.repository import EditPlanRepository
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository


def _source(fps_num: int = 60, audio_streams: int = 1, duration_ms: int = 30_000) -> MediaSource:
    return MediaSource(
        source_id="src-edit-1",
        source_type=SourceType.LOCAL_FILE,
        display_name="match.mp4",
        local_path="match.mp4",
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        metadata=MediaMetadata(
            duration_ms=duration_ms,
            width=1920,
            height=1080,
            frame_rate_numerator=fps_num,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac" if audio_streams else None,
            audio_stream_count=audio_streams,
            pixel_format="yuv420p",
            bit_rate=2_500_000,
            file_size_bytes=500_000,
            container_format="mp4",
        ),
    )


def _cand(cid: str, start_ms: int, end_ms: int, score: float = 80.0) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id=cid,
        run_id="run-1",
        source_id="src-edit-1",
        start_ms=start_ms,
        end_ms=end_ms,
        sport=Sport.BASKETBALL,
        overall_score=score,
        confidence_label="review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
    )


class EditModelAndPersistenceTests(unittest.TestCase):
    def test_all_eleven_operations_round_trip_and_reset_to_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music_file = root / "licensed_beat.wav"
            music_file.write_bytes(b"RIFF....WAVE")

            ops = (
                CutOperation("op-cut", segment_index=0, trim_lead_ms=150, trim_tail_ms=100, enabled=True),
                TransitionOperation("op-trans", transition_type=TransitionType.CROSSFADE, duration_ms=300, enabled=True),
                ZoomOperation("op-zoom", 200, 1_800, ZoomDirection.PULSE, 1.18, 0.5, 0.45, enabled=True, source_reference="c1"),
                SpeedChangeOperation("op-speed", 500, 2_000, 0.65, SpeedCurve.EASE_IN_OUT, LowFpsSlowMoPolicy.CLAMP_SAFE, enabled=True),
                FreezeFrameOperation("op-freeze", 2_200, 2_600, enabled=False),
                TextOverlayOperation(
                    "op-title",
                    0,
                    2_500,
                    "Clutch Dunk!",
                    template=TextTemplate.TOP_HEADLINE,
                    font_size=48,
                    animation=TextAnimation.SLIDE_UP,
                    enabled=True,
                ),
                CaptionTrackOperation(
                    "op-cap",
                    cues=(
                        CaptionCue("q1", 100, 1_200, "Drives down the lane!"),
                        CaptionCue("q2", 1_300, 2_800, "Finishes at the rim!"),
                    ),
                    anchor_x=0.5,
                    anchor_y=0.82,
                    enabled=True,
                ),
                AudioGainOperation("op-gain", keep_commentary=True, gain_db=2.5, loudness_normalize=True, enabled=True),
                AudioFadeOperation("op-fade", fade_in_ms=200, fade_out_ms=400, enabled=True),
                MusicTrackOperation("op-music", asset_path=str(music_file), license_attested=True, gain_db=-16.0, enabled=True),
                ColorAdjustmentOperation("op-color", preset=ColorPreset.VIBRANT_COURT, enabled=True),
            )
            self.assertEqual(len(ops), len(OperationType))

            plan = EditPlan(
                operations=ops,
                zoom_preset=ZoomIntensityPreset.SUBTLE,
                slowmo_preset=SlowMoFrequencyPreset.PEAK_ONLY,
            )

            # Project repository serialization round-trip without altering SQLite schema v3!
            project_repo = ProjectRepository.create("Phase 5 Store", root / "project")
            edit_repo = EditPlanRepository(project_repo)
            saved_path = edit_repo.save("src-edit-1", plan)
            self.assertTrue(saved_path.is_file())
            loaded = edit_repo.load("src-edit-1")
            self.assertEqual(loaded, plan)
            self.assertEqual(json.loads(json.dumps(plan.to_dict()))["schema_version"], 1)

            # Verify SQLite schema version stayed strictly at 3
            with ProjectRepository._raw_connect(project_repo.database_path) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 3)

            # Reset-to-default preserves operation_id and disables operation cleanly
            for op in ops:
                reset_op = reset_operation(op, duration_ms=4_000)
                self.assertEqual(reset_op.operation_id, op.operation_id)
                self.assertIs(reset_op.op_type, op.op_type)
                self.assertFalse(reset_op.enabled)
                self.assertIsNotNone(default_operation(op.op_type))


class CaptionsAndOverlayLayoutTests(unittest.TestCase):
    def test_srt_and_vtt_parsing_formatting_and_overlap_trimming(self) -> None:
        srt_text = (
            "1\n00:00:00,200 --> 00:00:01,500\n<b>What a rally!</b>\n\n"
            "2\n00:00:01,300 --> 00:00:02,800\nCross-court winner — Điểm kết thúc!\n"
        )
        cues = parse_subtitle_text(srt_text)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].text, "What a rally!")
        self.assertGreaterEqual(cues[1].start_ms, cues[0].end_ms)
        exported = format_srt(cues)
        reparsed = parse_subtitle_text(exported)
        self.assertEqual([(c.start_ms, c.end_ms, c.text) for c in reparsed], [(c.start_ms, c.end_ms, c.text) for c in cues])

        vtt_text = "WEBVTT\n\n00:00.100 --> 00:01.200 align:middle\nFast break!\n"
        with tempfile.TemporaryDirectory() as tmp:
            vtt_path = Path(tmp) / "captions.vtt"
            vtt_path.write_text(vtt_text, encoding="utf-8")
            loaded = load_subtitle_file(vtt_path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(len(clip_cues_to_duration(loaded, 600)), 1)

    def test_title_and_caption_respect_safe_area_and_avoid_scoreboard_collision(self) -> None:
        source = _source()
        cand = _cand("c1", 0, 5_000)
        # Protect a top-center broadcast banner right where TOP_HEADLINE normally sits!
        comp_cfg = CompositionConfig(
            aspect_ratio=AspectRatio.VERTICAL,
            framing_mode=FramingMode.CENTER_CROP,
            safe_area_percent=10,
            protected_region=NormalizedRect(0.38, 0.04, 0.62, 0.20),
        )
        r_cfg = RenderConfig(Path("exports"), composition=comp_cfg)
        composed = CompositionService().prepare(
            source, plan_compositions(source, [cand], r_cfg), comp_cfg
        )[0]

        plan = EditPlan(
            operations=(
                TextOverlayOperation(
                    "t-edge",
                    0,
                    4_000,
                    "Championship Match Point",
                    template=TextTemplate.TOP_HEADLINE,
                    anchor_x=0.0,  # deliberately outside left safe area!
                    anchor_y=0.08,  # deliberately colliding with top broadcast banner!
                    enabled=True,
                ),
                CaptionTrackOperation(
                    "c-reposition",
                    cues=(CaptionCue("q1", 500, 3_500, "Unbelievable defense at the net!"),),
                    anchor_x=0.50,
                    anchor_y=0.99,  # deliberately outside bottom safe area!
                    enabled=True,
                ),
            )
        )
        prepared = prepare_composition_edits(source, composed, plan)
        safe = safe_output_rect(1080, 1920, 10)
        self.assertEqual(len(prepared.placed_overlays), 2)
        for ov in prepared.placed_overlays:
            self.assertGreaterEqual(ov.x, safe.x)
            self.assertGreaterEqual(ov.y, safe.y)
            self.assertLessEqual(ov.x + ov.width, safe.right)
            self.assertLessEqual(ov.y + ov.height, safe.bottom)
        title_ov = next(ov for ov in prepared.placed_overlays if ov.kind == "title")
        self.assertTrue(title_ov.avoided_collision)


class ValidationSlowMoAudioAndGraphTests(unittest.TestCase):
    def test_selective_presets_never_apply_effects_to_every_segment(self) -> None:
        source = _source(fps_num=60)
        cands = [
            _cand("c1", 0, 3_000, score=92.0),
            _cand("c2", 4_000, 7_000, score=75.0),
            _cand("c3", 8_000, 11_000, score=68.0),
        ]
        comp = plan_compositions(source, cands, RenderConfig(Path("exports")))[0]
        ops = build_selective_effects(
            comp,
            {c.candidate_id: c for c in cands},
            ZoomIntensityPreset.MODERATE,
            SlowMoFrequencyPreset.SELECTIVE,
            source_fps=60.0,
        )
        zooms = [op for op in ops if op.op_type is OperationType.ZOOM]
        speeds = [op for op in ops if op.op_type is OperationType.SPEED_CHANGE]
        self.assertEqual(len(zooms), 1)
        self.assertEqual(len(speeds), 1)
        self.assertEqual(zooms[0].source_reference, "c1")

    def test_slow_motion_low_fps_policies_are_documented_and_enforced(self) -> None:
        low_fps_source = _source(fps_num=24)
        cand = _cand("c1", 0, 4_000)
        comp = plan_compositions(low_fps_source, [cand], RenderConfig(Path("exports")))[0]

        # 1. CLAMP_SAFE clamps 0.5x on 24fps to 1.0x with documented warning
        clamp_plan = EditPlan(
            operations=(SpeedChangeOperation("s1", 500, 2_500, factor=0.50, low_fps_policy=LowFpsSlowMoPolicy.CLAMP_SAFE),)
        )
        prep_clamp = prepare_composition_edits(low_fps_source, comp, clamp_plan)
        self.assertEqual(prep_clamp.final_duration_ms, 4_000)
        self.assertTrue(any("clamped" in w.lower() for w in prep_clamp.warnings))

        # 2. SKIP_WITH_WARNING skips slow motion cleanly
        skip_plan = EditPlan(
            operations=(SpeedChangeOperation("s2", 500, 2_500, factor=0.50, low_fps_policy=LowFpsSlowMoPolicy.SKIP_WITH_WARNING),)
        )
        prep_skip = prepare_composition_edits(low_fps_source, comp, skip_plan)
        self.assertEqual(prep_skip.final_duration_ms, 4_000)
        self.assertTrue(any("skipped" in w.lower() for w in prep_skip.warnings))

        # 3. ALLOW_FRAME_HOLD stretches duration and documents frame duplication
        hold_plan = EditPlan(
            operations=(
                SpeedChangeOperation(
                    "s3", 1_000, 3_000, factor=0.50, curve=SpeedCurve.CONSTANT, low_fps_policy=LowFpsSlowMoPolicy.ALLOW_FRAME_HOLD
                ),
            )
        )
        prep_hold = prepare_composition_edits(low_fps_source, comp, hold_plan)
        self.assertEqual(prep_hold.final_duration_ms, 6_000)
        self.assertTrue(any("frame duplication" in w.lower() for w in prep_hold.warnings))

    def test_rejects_out_of_bounds_unverified_labels_missing_assets_and_clipping_detected(self) -> None:
        source = _source(fps_num=60)
        cand = _cand("c1", 0, 4_000)
        comp = plan_compositions(source, [cand], RenderConfig(Path("exports")))[0]

        # Out-of-bounds zoom
        with self.assertRaisesRegex(EditingError, "exceeds the Short timeline"):
            prepare_composition_edits(source, comp, EditPlan(operations=(ZoomOperation("z1", 1_000, 5_500),)))

        # Unverified player identity label
        with self.assertRaisesRegex(EditingError, "verification"):
            prepare_composition_edits(
                source,
                comp,
                EditPlan(
                    operations=(
                        TextOverlayOperation("p1", 0, 2_000, "Player Name", template=TextTemplate.PLAYER_LABEL, verified_by_user=False),
                    )
                ),
            )

        # Missing music asset
        with self.assertRaisesRegex(EditingError, "missing"):
            prepare_composition_edits(
                source,
                comp,
                EditPlan(
                    operations=(MusicTrackOperation("m1", asset_path="nonexistent_music_track.mp3", license_attested=True),)
                ),
            )

        # Unlicensed music asset
        with tempfile.TemporaryDirectory() as tmp:
            audio_file = Path(tmp) / "track.mp3"
            audio_file.write_bytes(b"fake-mp3")
            with self.assertRaisesRegex(EditingError, "license"):
                prepare_composition_edits(
                    source,
                    comp,
                    EditPlan(operations=(MusicTrackOperation("m2", asset_path=str(audio_file), license_attested=False),)),
                )

        # Pre-render high gain warning + post-render peak clipping detection
        warnings = validate_audio_operations(
            (AudioGainOperation("g1", gain_db=12.0, loudness_normalize=False, enabled=True),),
            has_source_audio=True,
        )
        self.assertTrue(any("clipping" in w.lower() for w in warnings))

        diag = parse_astats_output("[Parsed_astats_0] Peak level dB: -0.02\n[Parsed_astats_0] RMS level dB: -9.40\n")
        self.assertTrue(diag.clipped)
        self.assertTrue(any("clipping" in w.lower() for w in diag.warnings))

    def test_representative_combined_ffmpeg_filter_graph_compiles_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music_path = root / "bed.wav"
            music_path.write_bytes(b"RIFF....WAVE")
            ov1 = root / "ov0.png"
            ov2 = root / "ov1.png"
            ov1.write_bytes(b"png")
            ov2.write_bytes(b"png")

            source = _source(fps_num=60)
            cands = [_cand("c1", 0, 3_000), _cand("c2", 5_000, 8_000)]
            comp_cfg = CompositionConfig(aspect_ratio=AspectRatio.VERTICAL, framing_mode=FramingMode.CENTER_CROP)
            r_cfg = RenderConfig(root / "exports", composition=comp_cfg)
            composed = CompositionService().prepare(
                source, plan_compositions(source, cands, r_cfg), comp_cfg
            )[0]

            plan = EditPlan(
                operations=(
                    TransitionOperation("tr", transition_type=TransitionType.CROSSFADE, duration_ms=400),
                    SpeedChangeOperation("sp", 600, 1_800, factor=0.60, curve=SpeedCurve.EASE_IN_OUT),
                    FreezeFrameOperation("fr", 2_400, 2_800),
                    ZoomOperation("zm", 200, 1_600, ZoomDirection.IN, 1.15),
                    ColorAdjustmentOperation("cl", preset=ColorPreset.CRISP_CONTRAST),
                    TextOverlayOperation("tx", 0, 2_500, "Final Rally", template=TextTemplate.TOP_HEADLINE),
                    CaptionTrackOperation("cp", cues=(CaptionCue("q1", 300, 2_200, "Cross-court smash!"),)),
                    AudioGainOperation("ag", gain_db=1.5, loudness_normalize=True),
                    AudioFadeOperation("af", fade_in_ms=200, fade_out_ms=300),
                    MusicTrackOperation("mu", asset_path=str(music_path), license_attested=True, duck_under_commentary=True),
                )
            )
            prepared = prepare_composition_edits(source, composed, plan)
            cmd = FfmpegRenderer.build_command(
                "ffmpeg",
                Path("match.mp4"),
                prepared.composition,
                has_audio=True,
                output_frame_rate=30,
                output_path=root / "short_001.mp4",
                prepared_edits=prepared,
                overlay_png_paths=(ov1, ov2),
            )
            graph = cmd[cmd.index("-filter_complex") + 1]
            for expected_token in (
                "xfade=transition=fade",
                "acrossfade=",
                "atempo=",
                "tpad=stop_mode=clone",
                "eval=frame",
                "eq=contrast=",
                "overlay=x=",
                "loudnorm=",
                "sidechaincompress=",
                "afade=t=in",
                "afade=t=out",
            ):
                self.assertIn(expected_token, graph)


if __name__ == "__main__":
    unittest.main()
