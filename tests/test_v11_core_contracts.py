"""Tests for V1.1 Core Contracts: MediaTime, VFR/Rotation/HDR probing, OutputProfile, Piecewise Map, and Batch Manifests."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sports_shorts.clips.models import ClipSegment, OutputMode, RenderConfig
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.composition.models import AspectRatio, CompositionConfig, FramingMode
from sports_shorts.core.contracts import (
    AspectPolicy,
    AudioMode,
    FrameRateMode,
    FrameRateType,
    MappingKind,
    MediaClock,
    MediaTime,
    OutputProfile,
    RenderJobManifest,
    build_piecewise_timeline_map,
)
from sports_shorts.editing.models import (
    EditPlan,
    FreezeFrameOperation,
    MusicTrackOperation,
    SpeedChangeOperation,
    TransitionOperation,
)
from sports_shorts.editing.planner import prepare_composition_edits
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.media.probe import MediaProbe
from sports_shorts.production.batch_queue import (
    BatchJobStatus,
    BatchQueueManager,
    BatchQueueRepository,
    BatchRenderJob,
)
from sports_shorts.production.naming import DEFAULT_NAMING_TEMPLATE
from sports_shorts.production.timeline import TimelineDocument, TimelineEditor
from sports_shorts.projects.repository import ProjectRepository, SCHEMA_VERSION
from sports_shorts.quality.validator import ExportQualityValidator, IssueSeverity


def _make_source(root: Path, *, audio_streams: int = 1, vfr: bool = False, rotation: int = 0) -> MediaSource:
    vid = root / "match.mp4"
    vid.write_bytes(b"source-video-content")
    meta = MediaMetadata(
        duration_ms=20_000,
        width=1920,
        height=1080,
        frame_rate_numerator=30_000,
        frame_rate_denominator=1001,
        video_codec="h264",
        audio_codec="aac" if audio_streams else None,
        audio_stream_count=audio_streams,
        pixel_format="yuv420p",
        bit_rate=4_000_000,
        file_size_bytes=20,
        container_format="mov,mp4",
        time_base_num=1,
        time_base_den=90_000,
        frame_rate_type=FrameRateType.VFR if vfr else FrameRateType.CFR,
        rotation_degrees=rotation,
        audio_sample_rate=48_000 if audio_streams else None,
    )
    return MediaSource(
        source_id="src-v11",
        source_type=SourceType.LOCAL_FILE,
        display_name="match.mp4",
        local_path=str(vid),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-11-28T10:00:00+00:00",
        sha256="deadbeef0123456789",
        metadata=meta,
    )


def _cand(cid: str, start_ms: int, end_ms: int) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id=cid,
        run_id="run-1",
        source_id="src-v11",
        start_ms=start_ms,
        end_ms=end_ms,
        sport=Sport.BADMINTON,
        overall_score=85.0,
        confidence_label="high",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
    )


class V11CoreContractsTests(unittest.TestCase):
    def test_media_time_rational_accuracy_and_round_trip(self) -> None:
        t = MediaTime(value=90_000, time_base_num=1, time_base_den=90_000, clock=MediaClock.SOURCE_VIDEO, stream_id="video_stream_0")
        self.assertEqual(t.as_fraction(), Fraction(1, 1))
        self.assertEqual(t.to_ms(), 1_000)
        restored = MediaTime.from_dict(t.to_dict())
        self.assertEqual(restored, t)

        # Fractional 29.97 fps exact tick conversion
        t_ntsc = MediaTime.from_fraction(Fraction(1001, 30_000), time_base_num=1, time_base_den=90_000)
        self.assertEqual(t_ntsc.value, 3_003)
        self.assertEqual(t_ntsc.as_fraction(), Fraction(1001, 30_000))

        with self.assertRaises(ValueError):
            MediaTime(value=10, time_base_num=0, time_base_den=1000)
        with self.assertRaises(ValueError):
            MediaTime(value=10, time_base_num=1, time_base_den=0)

    def test_media_probe_detects_vfr_rotation_hdr_and_capability_separation(self) -> None:
        # 1. Phone VFR + Display Matrix -90 (90° CW) + HDR PQ 10-bit + 5.1 audio
        vfr_hdr_payload = {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "hevc",
                    "width": 3840,
                    "height": 2160,
                    "avg_frame_rate": "2997/100",
                    "r_frame_rate": "1000/1",
                    "time_base": "1/90000",
                    "start_time": "0.033",
                    "pix_fmt": "yuv420p10le",
                    "color_transfer": "smpte2084",
                    "color_primaries": "bt2020",
                    "color_space": "bt2020nc",
                    "bits_per_raw_sample": "10",
                    "duration": "15.0",
                    "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}],
                },
                {
                    "index": 1,
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "sample_rate": "48000",
                    "channels": 6,
                    "channel_layout": "5.1",
                },
            ],
            "format": {"format_name": "mov,mp4", "duration": "15.0", "bit_rate": "18000000"},
        }
        meta = MediaProbe.parse_metadata(vfr_hdr_payload, file_size_bytes=50_000_000)
        self.assertIs(meta.frame_rate_type, FrameRateType.VFR)
        self.assertEqual((meta.time_base_num, meta.time_base_den), (1, 90_000))
        self.assertEqual(meta.start_time_ms, 33)
        self.assertEqual(meta.rotation_degrees, 90)
        self.assertEqual(meta.oriented_dimensions, (2160, 3840))
        self.assertTrue(meta.is_hdr)
        self.assertEqual(meta.bit_depth, 10)
        self.assertEqual(meta.audio_channels, 6)
        self.assertTrue(meta.capability.probeable)
        self.assertTrue(meta.capability.renderable)
        joined_warnings = " ".join(meta.capability.warnings).lower()
        self.assertIn("vfr", joined_warnings)
        self.assertIn("rotation", joined_warnings)
        self.assertIn("hdr", joined_warnings)
        self.assertIn("multichannel", joined_warnings)

        # 2. ProRes codec: probeable & renderable, NOT natively previewable in QMediaPlayer
        prores_payload = {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "codec_name": "prores",
                    "width": 1920,
                    "height": 1080,
                    "avg_frame_rate": "30/1",
                    "r_frame_rate": "30/1",
                    "time_base": "1/30000",
                    "pix_fmt": "yuv422p10le",
                    "duration": "10.0",
                }
            ],
            "format": {"format_name": "mov", "duration": "10.0"},
        }
        prores = MediaProbe.parse_metadata(prores_payload, file_size_bytes=100_000)
        self.assertIs(prores.frame_rate_type, FrameRateType.CFR)
        self.assertTrue(prores.capability.probeable)
        self.assertFalse(prores.capability.previewable)
        self.assertTrue(prores.capability.renderable)

    def test_project_repository_persists_v11_metadata_sidecar_preserving_schema_version_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = ProjectRepository.create("V11 Sidecar", root / "proj")
            src = _make_source(root, vfr=True, rotation=270)
            repo.add_source(src)

            # SQLite schema invariant preserved (user_version == 3)
            conn = sqlite3.connect(repo.database_path)
            try:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
                self.assertEqual(SCHEMA_VERSION, 3)
            finally:
                conn.close()

            reopened = ProjectRepository.open(root / "proj")
            loaded = reopened.list_sources()[0]
            assert loaded.metadata is not None
            self.assertIs(loaded.metadata.frame_rate_type, FrameRateType.VFR)
            self.assertEqual(loaded.metadata.rotation_degrees, 270)
            self.assertEqual((loaded.metadata.time_base_num, loaded.metadata.time_base_den), (1, 90_000))

    def test_output_profile_piecewise_map_and_validator_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _make_source(root, audio_streams=0)  # video-only source!
            cfg = RenderConfig(
                root / "exports",
                mode=OutputMode.COMBINED,
                composition=CompositionConfig(aspect_ratio=AspectRatio.VERTICAL, framing_mode=FramingMode.SMART_TRACK),
                edit_plan=EditPlan(
                    operations=(
                        SpeedChangeOperation(
                            operation_id="sp1",
                            timeline_start_ms=1_000,
                            timeline_end_ms=3_000,
                            factor=0.5,
                        ),
                        FreezeFrameOperation(
                            operation_id="fr1",
                            timeline_start_ms=4_000,
                            timeline_end_ms=4_500,
                        ),
                    )
                ),
            )
            comp = plan_compositions(src, [_cand("c1", 1_000, 7_000)], cfg)[0]
            self.assertEqual(comp.segments[0].source_start.time_base_den, 90_000)
            self.assertTrue(comp.segments[0].segment_id.startswith("seg_"))

            prepared = prepare_composition_edits(src, comp, cfg.edit_plan)
            pw = build_piecewise_timeline_map(
                comp.segments,
                source_time_base_num=1,
                source_time_base_den=90_000,
                prepared_edits=prepared,
            )
            kinds = {item.mapping_kind for item in pw}
            self.assertIn(MappingKind.SPEED_RAMP, kinds)
            self.assertIn(MappingKind.FREEZE_HOLD, kinds)
            freeze_entries = [m for m in pw if m.mapping_kind is MappingKind.FREEZE_HOLD]
            self.assertEqual(freeze_entries[0].source_in, freeze_entries[0].source_out)

            # Video-only OutputProfile does NOT fabricate audio and reports fallback
            profile = OutputProfile.from_render_context(
                source_metadata=src.metadata,
                output_frame_rate=30,
                width=1080,
                height=1920,
                framing_mode="smart_track",
                aspect_ratio="9:16",
            )
            self.assertIs(profile.audio_mode, AudioMode.NONE)
            self.assertIsNone(profile.audio_codec)
            self.assertIs(profile.frame_rate_mode, FrameRateMode.CONSTANT)
            self.assertEqual((profile.frame_rate_num, profile.frame_rate_den), (30, 1))
            self.assertIs(profile.aspect_policy, AspectPolicy.CROP)
            self.assertTrue(profile.fallback_notes)
            self.assertEqual(OutputProfile.from_dict(profile.to_dict()), profile)

            # Validator validates against immutable OutputProfile snapshot
            out_file = root / "exports" / "short_001.mp4"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(b"x" * 200_000)
            out_meta = MediaMetadata(
                duration_ms=prepared.final_duration_ms,
                width=1080,
                height=1920,
                frame_rate_numerator=30,
                frame_rate_denominator=1,
                video_codec="h264",
                audio_codec=None,
                audio_stream_count=0,
                pixel_format="yuv420p",
                bit_rate=2_000_000,
                file_size_bytes=200_000,
                container_format="mp4",
            )
            report = ExportQualityValidator().validate(
                out_file,
                out_meta,
                source=src,
                composition=comp,
                config=cfg,
                prepared_edits=prepared,
                run_media_scans=False,
                output_profile=profile,
            )
            self.assertTrue(report.passed)
            self.assertIsNotNone(report.output_profile_snapshot)
            self.assertEqual(report.actual_properties["width"], 1080)
            self.assertTrue(any(i.check == "profile_fallback" and i.severity is IssueSeverity.INFO for i in report.issues))

    def test_batch_manifest_immutability_and_interrupted_crash_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = ProjectRepository.create("Batch V11", root / "proj")
            src = _make_source(root)
            repo.add_source(src)
            music = root / "licensed.mp3"
            music.write_bytes(b"licensed-audio-bytes")
            c1 = _cand("c1", 1_000, 6_000)
            doc = TimelineDocument.from_candidates(
                src,
                [c1],
                edit_plan=EditPlan(
                    operations=(
                        MusicTrackOperation(
                            operation_id="m1",
                            asset_path=str(music),
                            license_attested=True,
                            timeline_start_ms=0,
                            timeline_end_ms=5_000,
                        ),
                    )
                ),
            )
            export_dir = root / "exports"
            mgr = BatchQueueManager(repo, {src.source_id: src}, max_concurrency=1)
            try:
                job = mgr.enqueue(doc, export_dir, output_frame_rate=30, auto_start=False)
                self.assertIsNotNone(job.manifest)
                manifest = RenderJobManifest.from_dict(job.manifest)
                self.assertEqual(manifest.source_fingerprint, src.sha256)
                self.assertEqual(manifest.output_profile.frame_rate_num, 30)
                self.assertEqual(len(manifest.resolved_assets), 1)
                self.assertIsNotNone(manifest.resolved_assets[0]["sha256"])

                # Mutating the editor document after queueing MUST NOT change queued job manifest
                editor = TimelineEditor(doc)
                editor.set_title("Edited Later Title")
                editor.trim(0, 2_000, 5_000, src.metadata.duration_ms)
                reloaded_job = mgr.get_job(job.job_id)
                self.assertEqual(reloaded_job.manifest["edl_snapshot"]["title"], "Short 001")
                self.assertEqual(reloaded_job.manifest["edl_snapshot"]["segments"][0]["source_start_ms"], 1_000)
            finally:
                mgr.shutdown()

            # Simulate crash while RUNNING + stale staging directory left behind
            stale_staging = export_dir / ".sports_shorts_crashed_tmp"
            stale_staging.mkdir(parents=True, exist_ok=True)
            (stale_staging / "partial.mp4").write_bytes(b"partial")

            qrepo = BatchQueueRepository(repo)
            running_job = replace(job, status=BatchJobStatus.RUNNING, progress=55, attempts=1, attempt_id="att-001-crash")
            qrepo.save_jobs([running_job])

            mgr2 = BatchQueueManager(repo, {src.source_id: src}, max_concurrency=1)
            try:
                recovered = mgr2.get_job(job.job_id)
                self.assertIs(recovered.status, BatchJobStatus.INTERRUPTED)
                self.assertFalse(stale_staging.exists())
                self.assertIn("no mid-render checkpoint", recovered.status_message.lower())

                # Retrying interrupted job creates a brand-new attempt_id without mutating EDL/profile
                retried = mgr2.retry_job(job.job_id, auto_start=False)
                self.assertIs(retried.status, BatchJobStatus.QUEUED)
                self.assertNotEqual(retried.attempt_id, "att-001-crash")
                self.assertEqual(retried.manifest["attempt_id"], retried.attempt_id)
                self.assertEqual(retried.manifest["edl_snapshot"], job.manifest["edl_snapshot"])
                self.assertEqual(retried.manifest["output_profile"], job.manifest["output_profile"])
            finally:
                mgr2.shutdown()


if __name__ == "__main__":
    unittest.main()
