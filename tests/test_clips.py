from __future__ import annotations

import hashlib
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from sports_shorts.clips.models import (
    ClipSegment,
    OutputMode,
    OverlapHandling,
    RenderConfig,
    RenderJob,
    RenderOutput,
    RenderedArtifact,
)
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.clips.repository import RenderRepository
from sports_shorts.clips.service import ClipGenerationService
from sports_shorts.core.errors import ClipGenerationError, RenderCancelled
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository


def _metadata(duration_ms: int = 60_000) -> MediaMetadata:
    return MediaMetadata(
        duration_ms=duration_ms,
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
        container_format="mov,mp4,m4a,3gp,3g2,mj2",
    )


def _source(path: Path | None = None, duration_ms: int = 60_000, sha256: str | None = None) -> MediaSource:
    return MediaSource(
        source_id="source-1",
        source_type=SourceType.LOCAL_FILE,
        display_name="authorized source video.mp4",
        local_path=str(path or Path("authorized source.mp4")),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        sha256=sha256,
        metadata=_metadata(duration_ms),
    )


def _candidate(
    candidate_id: str,
    start_ms: int,
    end_ms: int,
    status: CandidateStatus = CandidateStatus.ACCEPTED,
    source_id: str = "source-1",
) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id=candidate_id,
        run_id="run-1",
        source_id=source_id,
        start_ms=start_ms,
        end_ms=end_ms,
        sport=Sport.BADMINTON,
        overall_score=80.0,
        confidence_label="heuristic review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=status,
        created_at="2026-01-01T00:00:00+00:00",
    )


class ClipPlannerTests(unittest.TestCase):
    def test_combined_composition_respects_user_order_and_boundaries(self) -> None:
        config = RenderConfig(Path("exports"), mode=OutputMode.COMBINED)
        plan = plan_compositions(
            _source(),
            [_candidate("later", 20_000, 25_000), _candidate("earlier", 5_000, 10_000)],
            config,
        )
        self.assertEqual(len(plan), 1)
        self.assertEqual([item.linked_candidate_id for item in plan[0].segments], ["later", "earlier"])
        self.assertEqual([(item.source_start_ms, item.source_end_ms) for item in plan[0].segments], [(20_000, 25_000), (5_000, 10_000)])

    def test_multiple_shorts_packs_to_target_without_cutting_long_actions(self) -> None:
        config = RenderConfig(Path("exports"), mode=OutputMode.MULTIPLE_SHORTS, target_duration_ms=10_000)
        plan = plan_compositions(
            _source(),
            [
                _candidate("one", 0, 8_000),
                _candidate("two", 10_000, 18_000),
                _candidate("long", 20_000, 35_000),
            ],
            config,
        )
        self.assertEqual([len(item.segments) for item in plan], [1, 1, 1])
        self.assertEqual(plan[-1].duration_ms, 15_000)
        self.assertEqual(plan[-1].segments[0].linked_candidate_id, "long")

    def test_output_limit_is_enforced_after_packing(self) -> None:
        config = RenderConfig(Path("exports"), mode=OutputMode.PER_CANDIDATE, max_outputs=1)
        with self.assertRaisesRegex(ClipGenerationError, "above the maximum"):
            plan_compositions(_source(), [_candidate("one", 0, 2_000), _candidate("two", 3_000, 5_000)], config)

    def test_roll_is_clamped_and_short_ranges_expand_to_minimum(self) -> None:
        config = RenderConfig(
            Path("exports"),
            min_segment_duration_ms=4_000,
            max_segment_duration_ms=6_000,
            pre_roll_ms=3_000,
            post_roll_ms=3_000,
        )
        first = plan_compositions(_source(), [_candidate("near-start", 1_000, 2_000)], config)[0].segments[0]
        last = plan_compositions(_source(), [_candidate("near-end", 59_000, 60_000)], config)[0].segments[0]
        self.assertEqual((first.source_start_ms, first.source_end_ms), (0, 5_000))
        self.assertEqual((last.source_start_ms, last.source_end_ms), (56_000, 60_000))
        expanded = plan_compositions(
            _source(),
            [_candidate("short", 10_000, 12_000)],
            RenderConfig(Path("exports"), min_segment_duration_ms=4_000),
        )[0].segments[0]
        self.assertEqual((expanded.source_start_ms, expanded.source_end_ms), (9_000, 13_000))
        self.assertIn("minimum", expanded.trim_reason)

    def test_configured_maximum_uses_centered_trim(self) -> None:
        config = RenderConfig(Path("exports"), max_segment_duration_ms=5_000)
        segment = plan_compositions(_source(), [_candidate("long", 10_000, 20_000)], config)[0].segments[0]
        self.assertEqual((segment.source_start_ms, segment.source_end_ms), (12_500, 17_500))
        self.assertIn("centered trim", segment.trim_reason)

    def test_overlaps_require_review_merge_or_trim_by_explicit_policy(self) -> None:
        candidates = [_candidate("one", 1_000, 6_000), _candidate("two", 4_000, 9_000)]
        with self.assertRaisesRegex(ClipGenerationError, "overlap"):
            plan_compositions(_source(), candidates, RenderConfig(Path("exports")))

        merged = plan_compositions(
            _source(), candidates, RenderConfig(Path("exports"), overlap_handling=OverlapHandling.MERGE)
        )[0].segments[0]
        self.assertEqual((merged.source_start_ms, merged.source_end_ms), (1_000, 9_000))
        self.assertEqual(merged.linked_candidate_ids, ("one", "two"))

        trimmed = plan_compositions(
            _source(), candidates, RenderConfig(Path("exports"), overlap_handling=OverlapHandling.TRIM)
        )[0].segments
        self.assertEqual([(item.source_start_ms, item.source_end_ms) for item in trimmed], [(1_000, 6_000), (6_000, 9_000)])

    def test_rejects_empty_unreviewed_wrong_source_and_out_of_bounds_candidates(self) -> None:
        with self.assertRaisesRegex(ClipGenerationError, "No accepted"):
            plan_compositions(_source(), [], RenderConfig(Path("exports")))
        with self.assertRaisesRegex(ClipGenerationError, "Only accepted"):
            plan_compositions(
                _source(), [_candidate("proposed", 0, 5_000, CandidateStatus.PROPOSED)], RenderConfig(Path("exports"))
            )
        with self.assertRaisesRegex(ClipGenerationError, "current source"):
            plan_compositions(_source(), [_candidate("other", 0, 5_000, source_id="other")], RenderConfig(Path("exports")))
        with self.assertRaisesRegex(ClipGenerationError, "duration"):
            plan_compositions(_source(duration_ms=10_000), [_candidate("bad", 0, 11_000)], RenderConfig(Path("exports")))
        with self.assertRaises(ValueError):
            ClipSegment("source-1", 5_000, 5_000, 0, "broken")


class RendererTests(unittest.TestCase):
    def test_command_uses_single_argument_paths_h264_aac_and_accurate_filters(self) -> None:
        config = RenderConfig(Path("exports"))
        composition = plan_compositions(_source(), [_candidate("candidate", 1_250, 6_750)], config)[0]
        command = FfmpegRenderer.build_command(
            "C:/Program Files/ffmpeg/bin/ffmpeg.exe",
            Path("C:/authorized video/source with spaces.mp4"),
            composition,
            True,
            None,
            Path("C:/output folder/short_001.mp4"),
        )
        self.assertEqual(command[0], "C:/Program Files/ffmpeg/bin/ffmpeg.exe")
        self.assertEqual(command[command.index("-i") + 1], str(Path("C:/authorized video/source with spaces.mp4").resolve()))
        self.assertEqual(command[-1], str(Path("C:/output folder/short_001.mp4").resolve()))
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("trim=start=1.250:end=6.750", graph)
        self.assertIn("atrim=start=1.250:end=6.750", graph)
        self.assertIn("libx264", command)
        self.assertIn("aac", command)
        self.assertNotIn("-y", command)

        long_source = Path("C:/authorized media/") / ("badminton-match-" * 25 + "điểm quyết định.mp4")
        long_command = FfmpegRenderer.build_command(
            "ffmpeg", long_source, composition, True, None, Path("C:/export/short.mp4")
        )
        self.assertEqual(long_command[long_command.index("-i") + 1], str(long_source.resolve()))
        self.assertEqual(long_command.count(str(long_source.resolve())), 1)

        ordered = plan_compositions(
            _source(),
            [_candidate("later", 8_000, 10_000), _candidate("earlier", 1_000, 4_000)],
            RenderConfig(Path("exports"), mode=OutputMode.COMBINED),
        )[0]
        combined = FfmpegRenderer.build_command(
            "ffmpeg", Path("source.mp4"), ordered, True, 30, Path("short.mp4")
        )
        combined_graph = combined[combined.index("-filter_complex") + 1]
        self.assertIn("concat=n=2:v=1:a=1", combined_graph)
        self.assertLess(combined_graph.index("[v0]"), combined_graph.index("[v1]"))

    def test_publishes_output_and_never_overwrites_existing_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "source video.mp4"
            source_path.write_bytes(b"source")
            source = _source(source_path)
            config = RenderConfig(root / "exports")
            composition = plan_compositions(source, [_candidate("one", 1_000, 4_000)], config)
            captured: list[list[str]] = []

            def runner(args, _duration, _timeout, _cancel, _progress):
                captured.append(args)
                Path(args[-1]).write_bytes(b"playable fake mp4")

            renderer = FfmpegRenderer("ffmpeg", command_runner=runner)
            artifacts = renderer.render(source, composition, config)
            self.assertEqual(artifacts[0].file_path.read_bytes(), b"playable fake mp4")
            self.assertEqual(len(captured), 1)

            existing = artifacts[0].file_path
            existing.write_bytes(b"keep this output")
            with self.assertRaisesRegex(ClipGenerationError, "already exist"):
                renderer.render(source, composition, config)
            self.assertEqual(existing.read_bytes(), b"keep this output")

    def test_cancellation_removes_staged_file_without_publishing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "source.mp4"
            source_path.write_bytes(b"source")
            source = _source(source_path)
            config = RenderConfig(root / "exports")
            composition = plan_compositions(source, [_candidate("one", 1_000, 4_000)], config)
            cancel = threading.Event()

            def runner(args, _duration, _timeout, _cancel, _progress):
                Path(args[-1]).write_bytes(b"partial")
                cancel.set()

            with self.assertRaises(RenderCancelled):
                FfmpegRenderer("ffmpeg", command_runner=runner).render(
                    source, composition, config, cancel_event=cancel
                )
            self.assertEqual(list((root / "exports").glob("short_*.mp4")), [])
            self.assertEqual(list((root / "exports").glob(".sports_shorts_*")), [])

    def test_multiple_selected_candidates_publish_separate_files_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / "source.mp4"
            source_path.write_bytes(b"source")
            source = _source(source_path)
            config = RenderConfig(root / "exports", mode=OutputMode.PER_CANDIDATE, max_outputs=2)
            compositions = plan_compositions(
                source,
                [_candidate("first", 8_000, 10_000), _candidate("second", 1_000, 4_000)],
                config,
            )

            def runner(args, _duration, _timeout, _cancel, _progress):
                Path(args[-1]).write_bytes(Path(args[-1]).name.encode("ascii"))

            artifacts = FfmpegRenderer("ffmpeg", command_runner=runner).render(source, compositions, config)
            self.assertEqual([item.file_path.name for item in artifacts], ["short_001.mp4", "short_002.mp4"])
            self.assertEqual([item.composition.segments[0].linked_candidate_id for item in artifacts], ["first", "second"])
            self.assertEqual([item.file_path.read_bytes() for item in artifacts], [b"short_001.mp4", b"short_002.mp4"])


class RenderHistoryTests(unittest.TestCase):
    def _project_with_source(self, root: Path) -> tuple[ProjectRepository, MediaSource]:
        repository = ProjectRepository.create("Clip test", root)
        source_path = root / "source video.mp4"
        source_path.write_bytes(b"source video")
        source = _source(source_path, sha256=hashlib.sha256(b"source video").hexdigest())
        repository.add_source(source)
        return repository, source

    def test_schema_two_project_migrates_to_three_and_export_history_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            root.mkdir()
            repository, source = self._project_with_source(root)
            with ProjectRepository._raw_connect(repository.database_path) as connection:
                connection.execute("DROP TABLE render_outputs")
                connection.execute("DROP TABLE render_jobs")
                connection.execute("PRAGMA user_version = 2")

            reopened = ProjectRepository.open(root)
            with ProjectRepository._raw_connect(reopened.database_path) as connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 3)
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("render_jobs", tables)
            self.assertIn("render_outputs", tables)

            history = RenderRepository(reopened)
            job = RenderJob(
                job_id="job-1",
                project_id=reopened.project.project_id,
                source_id=source.source_id,
                status="running",
                output_directory=root / "exports",
                configuration={"mode": "combined", "preserve": True},
                created_at="2026-01-01T00:00:00+00:00",
            )
            history.create_job(job)
            segment = ClipSegment(source.source_id, 1_000, 4_000, 0, "candidate-1", linked_candidate_ids=("candidate-1",))
            output = RenderOutput(
                output_id="output-1",
                job_id=job.job_id,
                output_order=0,
                file_path=root / "exports" / "short_001.mp4",
                duration_ms=3_000,
                width=640,
                height=360,
                frame_rate=30.0,
                video_codec="h264",
                audio_codec="aac",
                file_size_bytes=100,
                segment_mapping=(segment,),
                created_at="2026-01-01T00:00:01+00:00",
            )
            history.complete_job(job.job_id, (output,), "2026-01-01T00:00:02+00:00")
            self.assertEqual(history.list_jobs(source.source_id)[0].status, "completed")
            self.assertEqual(history.list_outputs(source.source_id)[0].segment_mapping, (segment,))

    def test_service_completes_job_and_confirms_source_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository, source = self._project_with_source(root)
            config = RenderConfig(root / "exports")
            composition = plan_compositions(source, [_candidate("candidate", 1_000, 4_000)], config)[0]
            output_path = root / "exports" / "short_001.mp4"
            output_path.parent.mkdir()
            output_path.write_bytes(b"verified output")
            artifact = RenderedArtifact(composition, output_path, (output_path.stat().st_dev, output_path.stat().st_ino))

            class FakeRenderer:
                def render(self, *_args, **_kwargs):
                    return (artifact,)

                @staticmethod
                def remove_artifacts(_artifacts):
                    return None

            class FakeProbe:
                @staticmethod
                def inspect(path, **_kwargs):
                    return replace(_metadata(), duration_ms=3_000, file_size_bytes=Path(path).stat().st_size)

            result = ClipGenerationService(FakeRenderer(), FakeProbe()).generate(
                repository, source, [_candidate("candidate", 1_000, 4_000)], config
            )
            self.assertEqual(result.job.status, "completed")
            self.assertEqual(result.outputs[0].duration_ms, 3_000)
            self.assertEqual(RenderRepository(repository).list_jobs(source.source_id)[0].status, "completed")
            self.assertEqual(hashlib.sha256(Path(source.local_path).read_bytes()).hexdigest(), source.sha256)

    def test_same_exports_folder_auto_increments_and_handles_deleted_clip_without_unique_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository, source = self._project_with_source(root)
            exports_dir = root / "exports"
            config = RenderConfig(exports_dir)

            def fake_ffmpeg(args, _duration, _timeout, _cancel, _progress):
                Path(args[-1]).write_bytes(b"mp4-" + Path(args[-1]).name.encode("ascii"))

            class FakeProbe:
                @staticmethod
                def inspect(path, **_kwargs):
                    return replace(_metadata(), duration_ms=3_000, file_size_bytes=Path(path).stat().st_size)

            service = ClipGenerationService(FfmpegRenderer("ffmpeg", command_runner=fake_ffmpeg), FakeProbe())

            # First export creates short_001.mp4
            r1 = service.generate(repository, source, [_candidate("c1", 1_000, 4_000)], config)
            self.assertEqual(r1.outputs[0].file_path.name, "short_001.mp4")

            # Second export into the EXACT same exports folder auto-increments to short_002.mp4
            r2 = service.generate(repository, source, [_candidate("c2", 1_000, 4_000)], config)
            self.assertEqual(r2.outputs[0].file_path.name, "short_002.mp4")
            self.assertTrue((exports_dir / "short_001.mp4").is_file())
            self.assertTrue((exports_dir / "short_002.mp4").is_file())

            # Manually delete short_001.mp4 on disk (leaving stale DB row) and re-export:
            # must NOT fail with UNIQUE constraint failed: render_outputs.file_path!
            (exports_dir / "short_001.mp4").unlink()
            r3 = service.generate(repository, source, [_candidate("c3", 1_000, 4_000)], config)
            self.assertEqual(r3.outputs[0].file_path.name, "short_001.mp4")
            self.assertTrue((exports_dir / "short_001.mp4").is_file())

            # In-app delete removes both file and history row, never touches source
            history = RenderRepository(repository)
            deleted = history.delete_output(
                r3.outputs[0].output_id,
                delete_file=True,
                protected_paths=(Path(source.local_path).resolve(),),
            )
            self.assertEqual(deleted, (exports_dir / "short_001.mp4").resolve())
            self.assertFalse((exports_dir / "short_001.mp4").exists())
            self.assertTrue(Path(source.local_path).is_file())
            remaining_names = [o.file_path.name for o in history.list_outputs(source.source_id)]
            self.assertEqual(remaining_names, ["short_002.mp4"])


if __name__ == "__main__":
    unittest.main()
