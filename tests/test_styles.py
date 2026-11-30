"""Unit tests for Phase 6 Multi-Style Engine, Reference Analysis, Auto Style, and 4K/60m tuning."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from sports_shorts.clips.models import ClipSegment, OutputMode, RenderConfig, RenderedArtifact
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.renderer import FfmpegRenderer, _plan_source_inputs
from sports_shorts.clips.repository import RenderRepository
from sports_shorts.clips.service import ClipGenerationService
from sports_shorts.core.errors import StyleError
from sports_shorts.editing.models import (
    CaptionCue,
    CaptionTrackOperation,
    EditPlan,
    OperationType,
    TextOverlayOperation,
    TextTemplate,
    TransitionType,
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
from sports_shorts.styles.applicator import apply_style_to_configs
from sports_shorts.styles.models import (
    AudioStyleConfig,
    StyleCategory,
    StyleProfile,
    TargetPlatform,
    migrate_style_dict,
)
from sports_shorts.styles.recommender import recommend_style
from sports_shorts.styles.reference_analyzer import (
    ReferenceStyleAnalyzer,
    _plan_sample_windows_ms,
    build_reference_report_from_frames,
)
from sports_shorts.styles.registry import StyleRegistry


def _source(
    width: int = 1920,
    height: int = 1080,
    fps_num: int = 60,
    audio_streams: int = 1,
    duration_ms: int = 3_600_000,  # 60 minutes!
    path: Path | None = None,
    sha256: str | None = None,
) -> MediaSource:
    return MediaSource(
        source_id="src-style-1",
        source_type=SourceType.LOCAL_FILE,
        display_name="match_4k.mp4",
        local_path=str(path or Path("match_4k.mp4")),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        sha256=sha256,
        metadata=MediaMetadata(
            duration_ms=duration_ms,
            width=width,
            height=height,
            frame_rate_numerator=fps_num,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac" if audio_streams else None,
            audio_stream_count=audio_streams,
            pixel_format="yuv420p",
            bit_rate=18_000_000,
            file_size_bytes=5_000_000,
            container_format="mp4",
        ),
    )


def _cand(cid: str, start_ms: int, end_ms: int, sport: Sport = Sport.BADMINTON) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id=cid,
        run_id="run-1",
        source_id="src-style-1",
        start_ms=start_ms,
        end_ms=end_ms,
        sport=sport,
        overall_score=85.0,
        confidence_label="review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
    )


def _rgb_frame(w: int, h: int, r: int, g: int, b: int, top_box: bool = False) -> bytes:
    buf = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            idx = (y * w + x) * 3
            if top_box and 1 <= x < 48 and 1 <= y < 15:
                v = 240 if (x + y) % 2 == 0 else 15
                buf[idx] = v
                buf[idx + 1] = v
                buf[idx + 2] = v
            else:
                buf[idx] = r
                buf[idx + 1] = g
                buf[idx + 2] = b
    return bytes(buf)


class StyleSchemaRegistryAndMigrationTests(unittest.TestCase):
    def test_builtin_pack_loads_from_versioned_json_and_supports_full_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = StyleRegistry(root / "styles")
            styles = registry.list_styles()
            ids = {s.style_id for s in styles}
            self.assertGreaterEqual(len(styles), 10)
            for required in (
                "cinematic_sports",
                "viral_highlights",
                "sports_broadcast",
                "storytelling",
                "hyper_edit",
                "clean_professional",
                "badminton_rally_reference",
                "football_match_flow",
                "basketball_court_energy",
                "tennis_baseline_clean",
            ):
                self.assertIn(required, ids)
                self.assertTrue(registry.get(required).is_builtin)

            # Duplicate, rename, export, import, override + reset-to-default, delete
            dup = registry.duplicate("cinematic_sports", "My Night Match")
            self.assertFalse(dup.is_builtin)
            self.assertEqual(dup.category, StyleCategory.CUSTOM)
            renamed = registry.rename(dup.style_id, "My Renamed Match")
            self.assertEqual(renamed.name, "My Renamed Match")

            export_file = root / "shared_style.json"
            registry.export_style(renamed.style_id, export_file)
            self.assertTrue(export_file.is_file())

            # Reload in a fresh registry and import
            fresh = StyleRegistry(root / "styles_2")
            imported = fresh.import_style(export_file)
            self.assertEqual(imported.name, "My Renamed Match")
            self.assertFalse(imported.is_builtin)

            # Override a built-in profile and reset it back to factory default
            modified = replace(registry.get("clean_professional"), description="Modified description")
            registry.save_custom(modified)
            self.assertEqual(registry.get("clean_professional").description, "Modified description")
            restored = registry.reset_to_default("clean_professional")
            self.assertNotEqual(restored.description, "Modified description")
            self.assertTrue(restored.is_builtin)

            registry.delete_custom(renamed.style_id)
            with self.assertRaises(StyleError):
                registry.get(renamed.style_id)

    def test_legacy_v0_schema_migrates_to_v1_and_rejects_future_schema(self) -> None:
        legacy = {
            "schema_version": 0,
            "id": "legacy_pack",
            "name": "Legacy Pack",
            "sports": ["football"],
            "color_preset": "crisp_contrast",
            "framing_mode": "smart_track",
        }
        profile = StyleProfile.from_dict(legacy)
        self.assertEqual(profile.schema_version, 1)
        self.assertEqual(profile.style_id, "legacy_pack")
        self.assertEqual(profile.supported_sports, (Sport.FOOTBALL,))
        self.assertTrue(profile.color.enabled)

        with self.assertRaisesRegex(ValueError, "newer schema_version"):
            migrate_style_dict({"schema_version": 99, "style_id": "future", "name": "Future"})


class StyleApplicationFallbackAndPersistenceTests(unittest.TestCase):
    def test_applying_style_is_deterministic_preserves_highlights_and_handles_fallbacks(self) -> None:
        registry = StyleRegistry()
        cands = [_cand("c1", 10_000, 15_000, Sport.BADMINTON), _cand("c2", 22_000, 27_000, Sport.BADMINTON)]
        orig_bounds = [(c.start_ms, c.end_ms) for c in cands]

        # Low-FPS video-only source + missing music asset triggers clear fallbacks without crashing!
        src = _source(fps_num=24, audio_streams=0)
        custom = replace(
            registry.get("cinematic_sports"),
            audio=AudioStyleConfig(
                loudness_normalize=True,
                music_asset_path="missing_track_xyz.mp3",
                music_license_attested=True,
            ),
        )
        existing_plan = EditPlan(
            operations=(
                CaptionTrackOperation("user_caps", cues=(CaptionCue("q1", 100, 1_500, "User caption kept"),), enabled=True),
                TextOverlayOperation(
                    "user_id", 0, 2_000, "Verified Player", template=TextTemplate.PLAYER_LABEL, verified_by_user=True
                ),
            )
        )
        base_cfg = RenderConfig(Path("exports"))
        applied_a = apply_style_to_configs(custom, base_cfg, src, cands, existing_edit_plan=existing_plan)
        applied_b = apply_style_to_configs(custom, base_cfg, src, cands, existing_edit_plan=existing_plan)

        # Deterministic output
        self.assertEqual(applied_a.edit_plan, applied_b.edit_plan)
        self.assertEqual(applied_a.composition_config, applied_b.composition_config)
        # Highlight timestamps completely untouched
        self.assertEqual([(c.start_ms, c.end_ms) for c in cands], orig_bounds)
        # User captions and verified player label survived style switch!
        self.assertTrue(any(op.operation_id == "user_caps" for op in applied_a.edit_plan.operations))
        self.assertTrue(any(op.operation_id == "user_id" for op in applied_a.edit_plan.operations))
        # Clear fallbacks recorded for missing music, low FPS slow-mo, and missing audio!
        joined = " ".join(applied_a.fallback_warnings).lower()
        self.assertIn("missing", joined)
        self.assertIn("25 fps", joined)
        self.assertIn("no audio", joined)
        # No broken music op left in plan
        self.assertFalse(any(op.op_type is OperationType.MUSIC_TRACK for op in applied_a.edit_plan.operations))

        # Sports Broadcast prohibits zoom, speed_change, and freeze_frame
        bcast = registry.get("sports_broadcast")
        bcast_applied = apply_style_to_configs(bcast, base_cfg, _source(fps_num=60), cands)
        self.assertEqual(bcast_applied.edit_plan.zoom_preset.value, "off")
        self.assertEqual(bcast_applied.edit_plan.slowmo_preset.value, "off")
        self.assertEqual(bcast_applied.style_snapshot["style_id"], "sports_broadcast")
        self.assertEqual(bcast_applied.style_snapshot["version"], "1.0.0")

    def test_style_version_persists_in_render_job_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = ProjectRepository.create("Style Render History", root / "project")
            src_path = root / "clip.mp4"
            src_path.write_bytes(b"source-bytes")
            digest = hashlib.sha256(b"source-bytes").hexdigest()
            src = _source(duration_ms=30_000, path=src_path, sha256=digest)
            repo.add_source(src)

            registry = StyleRegistry(root / "project" / "styles")
            profile = registry.get("clean_professional")
            cand = _cand("c1", 1_000, 5_000, Sport.BADMINTON)
            applied = apply_style_to_configs(profile, RenderConfig(root / "exports"), src, [cand], intensity_override=0.8)

            out_path = root / "exports" / "short_001.mp4"
            out_path.parent.mkdir()
            out_path.write_bytes(b"rendered")

            class FakeRenderer:
                def render(self, _s, comps, _c, **_kw):
                    return (RenderedArtifact(comps[0], out_path, (out_path.stat().st_dev, out_path.stat().st_ino)),)

                @staticmethod
                def remove_artifacts(_arts):
                    return None

            class FakeProbe:
                @staticmethod
                def inspect(p, **_kw):
                    return replace(src.metadata, width=1080, height=1920, duration_ms=4_000, file_size_bytes=Path(p).stat().st_size)

            ClipGenerationService(FakeRenderer(), FakeProbe()).generate(repo, src, [cand], applied.render_config)
            job = RenderRepository(repo).list_jobs(src.source_id)[0]
            self.assertEqual(job.configuration["style_metadata"]["style_id"], "clean_professional")
            self.assertEqual(job.configuration["style_metadata"]["version"], "1.0.0")
            self.assertAlmostEqual(job.configuration["style_metadata"]["intensity"], 0.8, places=2)


class ReferenceAnalysisAutoStyleAnd4KTuningTests(unittest.TestCase):
    def test_reference_analyzer_requires_authorization_bounds_60m_windows_and_proposes_editable_style(self) -> None:
        with self.assertRaisesRegex(StyleError, "authorized"):
            ReferenceStyleAnalyzer().analyze("any.mp4", authorized=False)

        # 60-minute (3,600,000 ms) reference video must be bounded to <= 60s total sampled windows!
        windows = _plan_sample_windows_ms(3_600_000)
        self.assertEqual(len(windows), 3)
        self.assertLessEqual(sum(dur for _, dur in windows), 60_000)

        # Synthetic fast-cut sequence with alternating bright/dark scenes + top static overlay
        frames = [
            (i * 500, _rgb_frame(160, 90, 220 if i % 2 == 0 else 30, 60 if i % 2 == 0 else 190, 40, top_box=True))
            for i in range(12)
        ]
        report = build_reference_report_from_frames(
            rgb_frames=frames,
            frame_width=160,
            frame_height=90,
            source_width=1080,
            source_height=1920,
            duration_ms=15_000,
            frame_rate=60.0,
            sampled_seconds=6.0,
            audio_rms_db=-13.8,
            audio_peak_db=-1.2,
            sport=Sport.BADMINTON,
            style_name="Badminton Ref Sample",
        )
        self.assertGreater(report.characteristics.cut_frequency_per_min, 20.0)
        self.assertTrue(report.characteristics.has_top_overlay)
        self.assertEqual(report.proposed_style.category, StyleCategory.REFERENCE_PROPOSED)
        self.assertFalse(report.proposed_style.is_builtin)
        self.assertGreaterEqual(len(report.disclosures), 3)

    def test_auto_style_recommends_with_explanations_and_adapts_by_sport_and_broadcast(self) -> None:
        registry = StyleRegistry()
        bm_src = _source(width=3840, height=2160, fps_num=60)
        bm_rec = recommend_style(
            registry,
            sport=Sport.BADMINTON,
            source=bm_src,
            candidates=[_cand("c1", 10_000, 17_000, Sport.BADMINTON)],
            target_platform=TargetPlatform.YOUTUBE_SHORTS,
        )
        self.assertEqual(bm_rec.profile.style_id, "badminton_rally_reference")
        self.assertTrue(bm_rec.reasons)
        self.assertTrue(bm_rec.alternatives)

        fb_rec = recommend_style(
            registry,
            sport=Sport.FOOTBALL,
            source=bm_src,
            candidates=[_cand("c1", 10_000, 18_000, Sport.FOOTBALL)],
            has_broadcast_scoreboard=True,
        )
        self.assertIn(fb_rec.profile.style_id, {"football_match_flow", "sports_broadcast"})

    def test_60min_4k_fast_input_seek_avoids_decoding_preceding_minutes(self) -> None:
        # Single highlight at minute 52:30 (3,150,000 ms) of a 60-min 4K video
        late_seg = ClipSegment("src-4k", 3_150_000, 3_160_000, 0, "c-late")
        args_single, bindings_single, count_single = _plan_source_inputs(Path("match_4k.mp4"), (late_seg,))
        self.assertEqual(count_single, 1)
        self.assertIn("-ss", args_single)
        self.assertLess(args_single.index("-ss"), args_single.index("-i"))
        self.assertEqual(bindings_single[0], (0, 3_148_000))

        # Two highlights far apart: minute 3 (180s) and minute 54 (3240s) -> 2 independent fast-sought inputs!
        seg_early = ClipSegment("src-4k", 180_000, 186_000, 0, "c-early")
        seg_late = ClipSegment("src-4k", 3_240_000, 3_248_000, 1, "c-late")
        args_multi, bindings_multi, count_multi = _plan_source_inputs(Path("match_4k.mp4"), (seg_early, seg_late))
        self.assertEqual(count_multi, 2)
        self.assertEqual(args_multi.count("-i"), 2)
        self.assertEqual(args_multi.count("-ss"), 2)
        self.assertEqual(bindings_multi[0][0], 0)
        self.assertEqual(bindings_multi[1][0], 1)

        # Full built command uses -threads 0 and shifted local trim=start=2.000:end=12.000
        src4k = _source(width=3840, height=2160, duration_ms=3_600_000)
        comp = plan_compositions(src4k, [_cand("c-late", 3_150_000, 3_160_000)], RenderConfig(Path("exports")))[0]
        cmd = FfmpegRenderer.build_command("ffmpeg", Path("match_4k.mp4"), comp, True, None, Path("out.mp4"))
        self.assertIn("-threads", cmd)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        graph = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("trim=start=2.000:end=12.000", graph)


if __name__ == "__main__":
    unittest.main()
