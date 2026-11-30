"""Phase 7 automated tests: export naming, timeline editor, undo/redo, revisions, preview helpers, and batch queue."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sports_shorts.clips.models import RenderConfig, RenderJob, RenderOutput
from sports_shorts.clips.service import ClipGenerationService, RenderResult
from sports_shorts.core.errors import ProductionError, RenderCancelled
from sports_shorts.editing.models import (
    AudioGainOperation,
    EditPlan,
    FreezeFrameOperation,
    MusicTrackOperation,
    SlowMoFrequencyPreset,
    TransitionOperation,
    TransitionType,
    ZoomIntensityPreset,
)
from sports_shorts.editing.planner import prepare_composition_edits
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, SignalEvidence, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.production.batch_queue import (
    BatchJobStatus,
    BatchQueueManager,
    BatchQueueRepository,
    BatchRenderJob,
    max_concurrency_limit,
    recommended_max_concurrency,
)
from sports_shorts.production.naming import (
    DEFAULT_NAMING_TEMPLATE,
    render_output_filename,
    resolve_safe_output_path,
    sanitize_token,
    validate_naming_template,
)
from sports_shorts.production.preview import (
    preview_limitations_for,
    segment_start_on_timeline,
    timeline_position_to_segment,
)
from sports_shorts.production.timeline import (
    RevisionRepository,
    TimelineDocument,
    TimelineEditor,
)
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.styles.registry import StyleRegistry


def _make_source(
    tmp_dir: Path,
    name: str = "match.mp4",
    *,
    source_id: str = "src-1",
    create_file: bool = True,
) -> MediaSource:
    video_path = tmp_dir / name
    if create_file:
        video_path.write_bytes(b"fake-mp4-bytes")
    return MediaSource(
        source_id=source_id,
        source_type=SourceType.LOCAL_FILE,
        display_name=name,
        local_path=str(video_path),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        metadata=MediaMetadata(
            duration_ms=60_000,
            width=1920,
            height=1080,
            frame_rate_numerator=30,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=5_000_000,
            file_size_bytes=14,
            container_format="mp4",
        ),
    )


def _make_candidate(
    cand_id: str,
    start_ms: int,
    end_ms: int,
    *,
    status: CandidateStatus = CandidateStatus.ACCEPTED,
    sport: Sport = Sport.BADMINTON,
    source_id: str = "src-1",
) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id=cand_id,
        run_id="run-1",
        source_id=source_id,
        start_ms=start_ms,
        end_ms=end_ms,
        sport=sport,
        overall_score=0.85,
        confidence_label="High",
        evidence=(SignalEvidence("motion_spike", 0.9, "Fast rally"),),
        detector_versions={"motion": "1.0"},
        status=status,
    )


class ExportNamingTests(unittest.TestCase):
    def test_default_template_renders_sanitized_filename(self) -> None:
        name = render_output_filename(
            DEFAULT_NAMING_TEMPLATE,
            project_name="Badminton Finals / 2026!",
            sport="badminton",
            style_id="badminton_rally_reference",
            sequence=3,
            date_str="20261128",
        )
        self.assertEqual(name, "Badminton_Finals_2026_badminton_badminton_rally_reference_003_20261128.mp4")

    def test_sanitize_token_blocks_reserved_windows_names_and_traversal(self) -> None:
        self.assertEqual(sanitize_token("CON"), "clip")
        self.assertEqual(sanitize_token("NUL", fallback="safe"), "safe")
        self.assertEqual(sanitize_token("../evil/path"), "evil_path")
        self.assertEqual(sanitize_token("   ...   ", fallback="clip"), "clip")

    def test_validate_naming_template_rejects_traversal_and_bad_tokens(self) -> None:
        bad_templates = [
            "",
            "../{project}.mp4",
            "sub/{project}.mp4",
            r"sub\{project}.mp4",
            "C:{project}.mp4",
            "{project}.mkv",
            "{unknown_token}.mp4",
            "{unbalanced.mp4",
        ]
        for bad in bad_templates:
            with self.subTest(template=bad):
                with self.assertRaises(ProductionError):
                    validate_naming_template(bad)

    def test_resolve_safe_output_path_prevents_traversal_and_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "exports"
            out_dir.mkdir()
            with self.assertRaises(ProductionError):
                resolve_safe_output_path(out_dir, "../escape.mp4")
            with self.assertRaises(ProductionError):
                resolve_safe_output_path(out_dir, "nested/clip.mp4")

            first = resolve_safe_output_path(out_dir, "short_001.mp4")
            self.assertEqual(first, out_dir.resolve() / "short_001.mp4")
            first.write_bytes(b"existing-video")

            second = resolve_safe_output_path(out_dir, "short_001.mp4", avoid_collisions=True)
            self.assertEqual(second, out_dir.resolve() / "short_001_002.mp4")

            third = resolve_safe_output_path(
                out_dir,
                "short_001.mp4",
                reserved_paths={second},
                avoid_collisions=True,
            )
            self.assertEqual(third, out_dir.resolve() / "short_001_003.mp4")

            with self.assertRaises(ProductionError):
                resolve_safe_output_path(out_dir, "short_001.mp4", avoid_collisions=False)


class TimelineEditorAndRevisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.project_repo = ProjectRepository.create("Badminton Cup", self.tmp_path / "proj")
        self.source = _make_source(self.tmp_path)
        self.c1 = _make_candidate("cand-1", 2_000, 8_000)
        self.c2 = _make_candidate("cand-2", 12_000, 20_000, status=CandidateStatus.EDITED)
        self.c3 = _make_candidate("cand-3", 25_000, 32_000)
        self.c_proposed = _make_candidate("cand-prop", 35_000, 40_000, status=CandidateStatus.PROPOSED)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_timeline_operations_undo_redo_and_edl_compilation(self) -> None:
        doc = TimelineDocument.from_candidates(self.source, [self.c1, self.c2, self.c_proposed])
        self.assertEqual(len(doc.segments), 2)
        editor = TimelineEditor(doc)
        self.assertFalse(editor.can_undo)
        self.assertFalse(editor.can_redo)

        # Reorder
        editor.reorder(0, 1)
        self.assertEqual(editor.document.segments[0].linked_candidate_id, "cand-2")
        self.assertTrue(editor.can_undo)

        # Trim within bounds
        editor.trim(0, 13_000, 19_000, self.source.metadata.duration_ms)
        self.assertEqual(editor.document.segments[0].source_start_ms, 13_000)
        self.assertEqual(editor.document.segments[0].source_end_ms, 19_000)

        with self.assertRaises(ProductionError):
            editor.trim(0, 13_000, 13_100, self.source.metadata.duration_ms)  # < MIN_SEGMENT_MS
        with self.assertRaises(ProductionError):
            editor.trim(0, -100, 15_000, self.source.metadata.duration_ms)

        # Split
        editor.split(0, 16_000)
        self.assertEqual(len(editor.document.segments), 3)
        self.assertEqual(editor.document.segments[0].duration_ms, 3_000)
        self.assertEqual(editor.document.segments[1].duration_ms, 3_000)

        # Merge adjacent
        editor.merge(0, 1)
        self.assertEqual(len(editor.document.segments), 2)
        self.assertEqual(editor.document.segments[0].source_start_ms, 13_000)
        self.assertEqual(editor.document.segments[0].source_end_ms, 19_000)

        # Replace with another accepted candidate (and reject proposed)
        with self.assertRaises(ProductionError):
            editor.replace_with_candidate(1, self.c_proposed)
        editor.replace_with_candidate(1, self.c3)
        self.assertEqual(editor.document.segments[1].linked_candidate_id, "cand-3")

        # Toggle per-segment effects and verify EDL output_profile carries the flag
        editor.toggle_segment_effects(1, False)
        comp = editor.document.to_short_composition(self.source, output_frame_rate=30)
        self.assertEqual(comp.output_profile["segment_effects_enabled"], [True, False])
        self.assertEqual(len(comp.segments), 2)

        # Remove segment (and refuse removing last segment)
        editor.remove(1)
        self.assertEqual(len(editor.document.segments), 1)
        with self.assertRaises(ProductionError):
            editor.remove(0)

        # Undo & Redo multi-step
        editor.undo()  # undo remove
        self.assertEqual(len(editor.document.segments), 2)
        editor.undo()  # undo toggle_segment_effects
        self.assertTrue(editor.document.segments[1].effects_enabled)
        self.assertTrue(editor.can_redo)

        editor.redo()  # redo toggle_segment_effects
        self.assertFalse(editor.document.segments[1].effects_enabled)

        # New edit after undo clears redo stack
        editor.set_title("Finals Smash Reel")
        self.assertFalse(editor.can_redo)
        self.assertEqual(editor.document.title, "Finals Smash Reel")

        # Regenerate restores all eligible candidates
        editor.regenerate_from_candidates([self.c1, self.c2, self.c3])
        self.assertEqual(len(editor.document.segments), 3)

    def test_revisions_are_non_destructive_and_restorable(self) -> None:
        repo = RevisionRepository(self.project_repo)
        doc = TimelineDocument.from_candidates(self.source, [self.c1, self.c2])
        editor = TimelineEditor(doc)

        rev1 = repo.save_revision(editor.document, label="Initial cut")
        self.assertEqual(rev1.revision_number, 1)
        rev1_bytes_before = rev1.file_path.read_bytes()

        editor.trim(0, 3_000, 7_500, 60_000)
        editor.set_title("Trimmed cut")
        rev2 = repo.save_revision(editor.document, label="Tighter intro")
        self.assertEqual(rev2.revision_number, 2)

        # Prior revision file must be untouched
        self.assertEqual(rev1.file_path.read_bytes(), rev1_bytes_before)
        listed = repo.list_revisions(self.source.source_id)
        self.assertEqual([r.revision_number for r in listed], [1, 2])

        loaded_v1 = repo.load_revision(self.source.source_id, 1)
        self.assertEqual(loaded_v1.segments[0].source_start_ms, 2_000)
        self.assertEqual(loaded_v1.title, "Short 001")

        loaded_v2 = repo.load_revision(self.source.source_id, 2)
        self.assertEqual(loaded_v2.segments[0].source_start_ms, 3_000)
        self.assertEqual(loaded_v2.title, "Trimmed cut")

    def test_style_switch_without_rerunning_highlights_and_preview_limitations(self) -> None:
        registry = StyleRegistry(self.project_repo.project.location / "styles")
        doc = TimelineDocument.from_candidates(self.source, [self.c1, self.c2])
        editor = TimelineEditor(doc)

        before_cand_tuples = [(c.candidate_id, c.start_ms, c.end_ms, c.status) for c in (self.c1, self.c2)]
        rally = registry.get("badminton_rally_reference")
        viral = registry.get("viral_highlights")

        editor.apply_style(rally, self.source, [self.c1, self.c2], self.tmp_path / "exports", intensity=1.0)
        self.assertEqual(editor.document.style_metadata["style_id"], "badminton_rally_reference")

        editor.apply_style(viral, self.source, [self.c1, self.c2], self.tmp_path / "exports", intensity=0.8)
        self.assertEqual(editor.document.style_metadata["style_id"], "viral_highlights")
        self.assertAlmostEqual(editor.document.style_metadata["intensity"], 0.8)

        after_cand_tuples = [(c.candidate_id, c.start_ms, c.end_ms, c.status) for c in (self.c1, self.c2)]
        self.assertEqual(before_cand_tuples, after_cand_tuples)

        # Round-trip JSON serialization
        restored = TimelineDocument.from_dict(editor.document.to_dict())
        self.assertEqual(restored.style_metadata["style_id"], "viral_highlights")
        self.assertEqual(len(restored.segments), 2)

        # Preview mapping and honest disclosures
        idx, seg, src_ms = timeline_position_to_segment(editor.document.segments, 7_000)
        self.assertEqual(idx, 1)
        self.assertEqual(seg.source_start_ms, 12_000)
        self.assertEqual(src_ms, 13_000)
        self.assertEqual(segment_start_on_timeline(editor.document.segments, 1), 6_000)

        bg_music = self.tmp_path / "bg.mp3"
        bg_music.write_bytes(b"fake-mp3")
        heavy_plan = EditPlan(
            operations=(
                TransitionOperation(
                    operation_id="tr-1",
                    transition_type=TransitionType.CROSSFADE,
                    duration_ms=350,
                ),
                FreezeFrameOperation(
                    operation_id="ff-1",
                    timeline_start_ms=2_000,
                    timeline_end_ms=2_600,
                ),
                AudioGainOperation(
                    operation_id="ag-1",
                    loudness_normalize=True,
                ),
                MusicTrackOperation(
                    operation_id="mt-1",
                    asset_path=str(bg_music),
                    license_attested=True,
                ),
            ),
            slowmo_preset=SlowMoFrequencyPreset.SELECTIVE,
        )
        notes = preview_limitations_for(heavy_plan, editor.document.segments)
        joined = " ".join(notes).lower()
        self.assertIn("crossfade", joined)
        self.assertIn("slow-motion", joined)
        self.assertIn("freeze-frame", joined)
        self.assertIn("loudness", joined)
        self.assertIn("ducked", joined)

    def test_per_segment_effects_toggle_propagates_to_editing_planner(self) -> None:
        doc = TimelineDocument.from_candidates(
            self.source,
            [self.c1, self.c2],
            edit_plan=EditPlan(
                zoom_preset=ZoomIntensityPreset.MODERATE,
                slowmo_preset=SlowMoFrequencyPreset.SELECTIVE,
            ),
        )
        editor = TimelineEditor(doc)
        editor.toggle_segment_effects(0, False)
        comp = editor.document.to_short_composition(self.source)
        prepared = prepare_composition_edits(
            self.source,
            comp,
            editor.document.edit_plan,
            candidates_by_id={self.c1.candidate_id: self.c1, self.c2.candidate_id: self.c2},
        )
        # Segment 0 (0..6000ms) has effects disabled, so zoom/speed ops should only target Segment 1 (>= 6000ms).
        self.assertTrue(prepared.zoom_operations)
        for op in prepared.zoom_operations:
            self.assertGreaterEqual(op.timeline_start_ms, 6_000)
        speed_slices = [s for s in prepared.timing_slices if s.kind == "speed"]
        self.assertTrue(speed_slices)
        for sl in speed_slices:
            self.assertGreaterEqual(sl.start_ms, 6_000)


class _StubClipService(ClipGenerationService):
    """Controllable stand-in for ClipGenerationService to verify queue state transitions without FFmpeg."""

    def __init__(self, *, delay_s: float = 0.03, fail_first_n: int = 0) -> None:
        self.delay_s = delay_s
        self.fail_remaining = fail_first_n
        self.lock = threading.Lock()
        self.active = 0
        self.peak_active = 0
        self.calls: list[dict] = []

    def generate(
        self,
        project_repository: ProjectRepository,
        source: MediaSource,
        candidates,
        config: RenderConfig,
        *,
        progress=None,
        cancel_event: threading.Event | None = None,
        preplanned_compositions=None,
    ) -> RenderResult:
        with self.lock:
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
            should_fail = self.fail_remaining > 0
            if should_fail:
                self.fail_remaining -= 1
            self.calls.append(
                {
                    "preplanned_count": len(preplanned_compositions or ()),
                    "filenames": config.output_filenames,
                    "style": config.style_metadata,
                }
            )
        try:
            steps = 8
            for step in range(1, steps + 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise RenderCancelled("Cancelled by batch queue test.")
                if progress is not None:
                    progress(int(step * 100 / steps), f"Step {step}/{steps}")
                time.sleep(self.delay_s / steps)
            if should_fail:
                raise ProductionError("Simulated encoder disk full error.")

            assert config.output_filenames and len(config.output_filenames) == 1
            out_dir = Path(config.output_directory)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / config.output_filenames[0]
            if out_file.exists():
                raise ProductionError(f"Refused to overwrite {out_file.name}")
            out_file.write_bytes(b"rendered-mp4")
            job = RenderJob(
                job_id="rj-1",
                project_id=project_repository.project.project_id,
                source_id=source.source_id,
                status="completed",
                output_directory=out_dir,
                configuration={},
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            segs = preplanned_compositions[0].segments if preplanned_compositions else ()
            output = RenderOutput(
                output_id="ro-1",
                job_id="rj-1",
                output_order=0,
                file_path=out_file,
                duration_ms=6_000,
                width=1080,
                height=1920,
                frame_rate=30.0,
                video_codec="h264",
                audio_codec="aac",
                file_size_bytes=12,
                segment_mapping=segs,
                created_at=datetime.now(timezone.utc).isoformat(),
            )
            return RenderResult(
                job=job,
                compositions=tuple(preplanned_compositions or ()),
                outputs=(output,),
                warnings=(),
            )
        finally:
            with self.lock:
                self.active -= 1


class BatchQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.project_repo = ProjectRepository.create("Sports Prod", self.tmp_path / "proj")
        self.source = _make_source(self.tmp_path)
        self.c1 = _make_candidate("cand-1", 1_000, 6_000)
        self.c2 = _make_candidate("cand-2", 8_000, 14_000)
        self.doc = TimelineDocument.from_candidates(self.source, [self.c1, self.c2])
        self.export_dir = self.tmp_path / "exports"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resource_based_concurrency_helpers(self) -> None:
        self.assertEqual(max_concurrency_limit(2), 1)
        self.assertEqual(max_concurrency_limit(4), 2)
        self.assertEqual(max_concurrency_limit(16), 4)
        self.assertEqual(recommended_max_concurrency(4), 1)
        self.assertEqual(recommended_max_concurrency(8), 2)

    def test_batch_queue_concurrency_collision_safety_and_single_path(self) -> None:
        stub = _StubClipService(delay_s=0.06)
        mgr = BatchQueueManager(
            self.project_repo,
            {self.source.source_id: self.source},
            candidates_by_source={self.source.source_id: [self.c1, self.c2]},
            clip_service=stub,
            max_concurrency=1,
        )
        try:
            j1 = mgr.enqueue(self.doc, self.export_dir, naming_template="{project}_{sport}_fixed.mp4")
            j2 = mgr.enqueue(self.doc, self.export_dir, naming_template="{project}_{sport}_fixed.mp4")
            self.assertNotEqual(j1.output_path, j2.output_path)
            self.assertTrue(j2.output_path.endswith("_002.mp4"))

            mgr.start_queue()
            mgr.wait_until_idle(timeout_seconds=10.0)

            self.assertEqual(stub.peak_active, 1)
            self.assertEqual(len(stub.calls), 2)
            self.assertTrue(all(call["preplanned_count"] == 1 for call in stub.calls))
            self.assertEqual(mgr.get_job(j1.job_id).status, BatchJobStatus.COMPLETED)
            self.assertEqual(mgr.get_job(j2.job_id).status, BatchJobStatus.COMPLETED)
            self.assertTrue(Path(j1.output_path).is_file())
            self.assertTrue(Path(j2.output_path).is_file())
        finally:
            mgr.shutdown()

    def test_pause_resume_cancel_fail_and_retry_transitions(self) -> None:
        stub = _StubClipService(delay_s=0.25, fail_first_n=1)
        mgr = BatchQueueManager(
            self.project_repo,
            {self.source.source_id: self.source},
            candidates_by_source={self.source.source_id: [self.c1, self.c2]},
            clip_service=stub,
            max_concurrency=1,
        )
        try:
            # 1) Pause & resume a queued job
            j_fail_then_retry = mgr.enqueue(self.doc, self.export_dir)
            paused = mgr.pause_job(j_fail_then_retry.job_id)
            self.assertEqual(paused.status, BatchJobStatus.PAUSED)
            mgr.resume_job(j_fail_then_retry.job_id, auto_start=True)
            mgr.wait_until_idle(timeout_seconds=10.0)

            failed = mgr.get_job(j_fail_then_retry.job_id)
            self.assertEqual(failed.status, BatchJobStatus.FAILED)
            self.assertIn("disk full", failed.error_details.lower())
            self.assertEqual(failed.attempts, 1)

            # Retry succeeds
            mgr.retry_job(j_fail_then_retry.job_id, auto_start=True)
            mgr.wait_until_idle(timeout_seconds=10.0)
            recovered = mgr.get_job(j_fail_then_retry.job_id)
            self.assertEqual(recovered.status, BatchJobStatus.COMPLETED)
            self.assertEqual(recovered.attempts, 2)

            # 2) Cancel a running job, then retry it cleanly
            j_cancel = mgr.enqueue(self.doc, self.export_dir, auto_start=True)
            time.sleep(0.04)
            mgr.cancel_job(j_cancel.job_id)
            mgr.wait_until_idle(timeout_seconds=10.0)
            self.assertEqual(mgr.get_job(j_cancel.job_id).status, BatchJobStatus.CANCELLED)

            mgr.retry_job(j_cancel.job_id, auto_start=True)
            mgr.wait_until_idle(timeout_seconds=10.0)
            self.assertEqual(mgr.get_job(j_cancel.job_id).status, BatchJobStatus.COMPLETED)

            # 3) Pause a RUNNING job and immediately resume (tests active_workers race guard)
            j_race = mgr.enqueue(self.doc, self.export_dir, auto_start=True)
            time.sleep(0.04)
            mgr.pause_job(j_race.job_id)
            mgr.resume_job(j_race.job_id, auto_start=True)
            mgr.wait_until_idle(timeout_seconds=10.0)
            self.assertEqual(mgr.get_job(j_race.job_id).status, BatchJobStatus.COMPLETED)
        finally:
            mgr.shutdown()

    def test_no_silent_overwrite_when_file_appears_before_render(self) -> None:
        stub = _StubClipService(delay_s=0.02)
        mgr = BatchQueueManager(
            self.project_repo,
            {self.source.source_id: self.source},
            clip_service=stub,
            max_concurrency=1,
        )
        try:
            job = mgr.enqueue(self.doc, self.export_dir)
            target = Path(job.output_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"PROTECTED-USER-FILE")

            mgr.start_queue()
            mgr.wait_until_idle(timeout_seconds=10.0)
            failed = mgr.get_job(job.job_id)
            self.assertEqual(failed.status, BatchJobStatus.FAILED)
            self.assertIn("not overwritten", failed.error_details.lower())
            self.assertEqual(target.read_bytes(), b"PROTECTED-USER-FILE")

            # Retry auto-resolves a non-colliding filename and preserves original file
            retried = mgr.retry_job(job.job_id, auto_start=True)
            self.assertNotEqual(retried.output_path, str(target))
            mgr.wait_until_idle(timeout_seconds=10.0)
            self.assertEqual(mgr.get_job(job.job_id).status, BatchJobStatus.COMPLETED)
            self.assertEqual(target.read_bytes(), b"PROTECTED-USER-FILE")
            self.assertTrue(Path(retried.output_path).is_file())
        finally:
            mgr.shutdown()

    def test_restart_recovery_requeues_recoverable_and_reports_unrecoverable_jobs(self) -> None:
        repo = BatchQueueRepository(self.project_repo)
        missing_source = _make_source(
            self.tmp_path,
            name="deleted.mp4",
            source_id="src-missing",
            create_file=False,
        )

        recoverable_job = BatchRenderJob(
            job_id="job-rec-1",
            project_id=self.project_repo.project.project_id,
            source_id=self.source.source_id,
            composition_id=self.doc.document_id,
            title="Recoverable Short",
            style_id="viral_highlights",
            style_version="1.0.0",
            style_intensity=1.0,
            output_directory=str(self.export_dir),
            naming_template=DEFAULT_NAMING_TEMPLATE,
            output_path=str(self.export_dir / "rec_001.mp4"),
            output_frame_rate=30,
            document_snapshot=self.doc.to_dict(),
            status=BatchJobStatus.RUNNING,
            progress=42,
            status_message="Rendering…",
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        missing_src_job = BatchRenderJob(
            job_id="job-miss-2",
            project_id=self.project_repo.project.project_id,
            source_id="src-missing",
            composition_id="comp-2",
            title="Missing Source Short",
            style_id=None,
            style_version=None,
            style_intensity=1.0,
            output_directory=str(self.export_dir),
            naming_template=DEFAULT_NAMING_TEMPLATE,
            output_path=str(self.export_dir / "miss_002.mp4"),
            output_frame_rate=None,
            document_snapshot=self.doc.to_dict(),
            status=BatchJobStatus.RUNNING,
            progress=15,
            status_message="Rendering…",
        )
        corrupt_snap_job = BatchRenderJob(
            job_id="job-bad-3",
            project_id=self.project_repo.project.project_id,
            source_id=self.source.source_id,
            composition_id="comp-3",
            title="Corrupt Snapshot Short",
            style_id=None,
            style_version=None,
            style_intensity=1.0,
            output_directory=str(self.export_dir),
            naming_template=DEFAULT_NAMING_TEMPLATE,
            output_path=str(self.export_dir / "corrupt_003.mp4"),
            output_frame_rate=None,
            document_snapshot={"schema_version": 999, "broken": True},
            status=BatchJobStatus.RUNNING,
            progress=10,
            status_message="Rendering…",
        )
        repo.save_jobs([recoverable_job, missing_src_job, corrupt_snap_job])
        self.assertTrue(repo.queue_path.is_file())
        self.assertEqual(len(json.loads(repo.queue_path.read_text(encoding="utf-8"))["jobs"]), 3)

        stub = _StubClipService(delay_s=0.02)
        restarted_mgr = BatchQueueManager(
            self.project_repo,
            {self.source.source_id: self.source, missing_source.source_id: missing_source},
            clip_service=stub,
            max_concurrency=1,
        )
        try:
            self.assertEqual(len(restarted_mgr.recovery_notes), 3)
            # V1.1 CORE_CONTRACTS.md §10: RUNNING at shutdown transitions explicitly to INTERRUPTED
            self.assertEqual(restarted_mgr.get_job("job-rec-1").status, BatchJobStatus.INTERRUPTED)
            self.assertEqual(restarted_mgr.get_job("job-miss-2").status, BatchJobStatus.FAILED)
            self.assertIn("missing", restarted_mgr.get_job("job-miss-2").error_details.lower())
            self.assertEqual(restarted_mgr.get_job("job-bad-3").status, BatchJobStatus.FAILED)
            self.assertIn("corrupt", restarted_mgr.get_job("job-bad-3").error_details.lower())

            # Starting queue restarts INTERRUPTED jobs cleanly from the beginning with a fresh attempt_id
            restarted_mgr.start_queue()
            restarted_mgr.wait_until_idle(timeout_seconds=10.0)
            completed_job = restarted_mgr.get_job("job-rec-1")
            self.assertEqual(completed_job.status, BatchJobStatus.COMPLETED)
            self.assertTrue(completed_job.attempt_id.startswith("att-"))
            self.assertTrue(Path(completed_job.output_path).is_file())
        finally:
            restarted_mgr.shutdown()


if __name__ == "__main__":
    unittest.main()
