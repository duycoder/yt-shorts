"""Comprehensive tests for Milestone 2: Automatic Badminton Rally Segmentation & Best Rallies Ranking.

Covers requirement §9:
- Rally boundary detection & broadcast camera filtering (close-ups, crowd, logo wipes, moppers excluded)
- Timestamp accuracy & VFR PTS preservation
- Multiple rallies & long pauses between points
- Duplicate / overlapping prevention & broadcast replay suppression
- Uncertain / partial boundary labeling
- Separate Best Rallies ranking (not simply longest rallies!)
- Candidate selection, boundary editing, live chronological/ranked sorting in MainWindow UI (EN/VI)
- EDL generation (chronological default, no duplicate footage), export & existing project compatibility
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication

from sports_shorts.clips.models import OutputMode, RenderConfig
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.core.errors import AnalysisCancelled
from sports_shorts.core.i18n import set_language
from sports_shorts.core.runtime_config import RuntimeSettingsStore
from sports_shorts.highlights.badminton_rally import (
    BadmintonMatchSignals,
    BadmintonRallyAnalysisService,
    DetectedRally,
    RallyAudioBin,
    RallyFrameSample,
    RallySegmentationConfig,
    rank_badminton_rallies,
    segment_badminton_rallies,
)
from sports_shorts.highlights.models import CandidateStatus, Sensitivity
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.semantic_models import (
    ClipOrdering,
    HighlightRequest,
    SegmentCompleteness,
)
from sports_shorts.highlights.semantic_repository import SemanticHighlightRepository
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.project_service import ProjectService
from sports_shorts.projects.repository import SCHEMA_VERSION
from sports_shorts.ui.main_window import MainWindow


_COURT_GRID = tuple(0.15 if i % 3 == 0 else (0.58 if i % 3 == 1 else 0.28) for i in range(36))
_CLOSEUP_GRID = tuple(0.62 if i % 3 == 0 else (0.20 if i % 3 == 1 else 0.18) for i in range(36))
_CROWD_GRID = tuple(0.12 if i % 3 == 0 else (0.14 if i % 3 == 1 else 0.48) for i in range(36))


def _build_synthetic_broadcast_signals() -> BadmintonMatchSignals:
    """Construct a realistic 140-second multi-camera badminton broadcast signal timeline:
    - 0..8s: Crowd / stadium intro (excluded)
    - 8..10s: Main court serve pause (quiet)
    - 10..24s (14s): RALLY 1 — intense, fast-paced, high shuttle hits + crowd cheer at 24.5s
    - 24.5..34s: Player close-up / walking (excluded)
    - 34..48s (14s): Slow-mo REPLAY of Rally 1 on main court angle with 0 hits & lower motion (deduped!)
    - 48..68s (20s): Long pause / umpire & moppers on main court with slow walking, 0 hits (excluded!)
    - 68..70s: Main court serve pause
    - 70..108s (38s): RALLY 2 — very long but slow-paced clearing rally, few hits, mild crowd response
    - 108..116s: Close-up break (excluded)
    - 116..126s (10s): RALLY 3 — cut-in mid-action (PARTIAL boundary!)
    - 126..140s: Crowd shot (excluded)
    """
    frames: list[RallyFrameSample] = []
    audio: list[RallyAudioBin] = []
    prev_kind = "crowd"

    for idx in range(560):  # 140s @ 4 fps (250ms steps)
        t_ms = idx * 250
        t_s = t_ms / 1_000.0
        # Slight realistic VFR jitter (+/- 8 ms) to test canonical timestamp preservation
        ts = max(0, t_ms + (5 if idx % 3 == 1 else (-4 if idx % 5 == 0 else 0)))
        if frames and ts <= frames[-1].timestamp_ms:
            ts = frames[-1].timestamp_ms + 1

        if t_s < 8.0:
            kind, grid = "crowd", _CROWD_GRID
            cm, nm, fm, bm, cells = 0.045, 0.045, 0.045, 0.048, 8
            br, bp, hits, pk = 0.05, 0.01, 0, 0.0
        elif t_s < 10.0:
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.0018, 0.0018, 0.0016, 0.0011, 0
            br, bp, hits, pk = 0.012, 0.004, 0, 0.0
        elif t_s < 24.0:
            kind, grid = "court", _COURT_GRID
            # High tempo with a strong late surge between 18s..24s
            surge = 1.65 if t_s >= 18.0 else 1.0
            cm = 0.016 * surge
            nm = 0.017 * surge
            fm = 0.015 * surge
            bm = 0.0014
            cells = 6
            br = 0.009
            bp = 0.025 * surge
            hits = 1 if idx % 2 == 0 else 0  # ~2 hits/sec!
            pk = 0.06 * surge if hits else 0.0
        elif t_s < 25.5:
            # Post-rally cheer still on main court
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.0020, 0.0022, 0.0018, 0.0012, 0
            br, bp, hits, pk = 0.065, 0.020, 0, 0.0
        elif t_s < 34.0:
            kind, grid = "closeup", _CLOSEUP_GRID
            cm, nm, fm, bm, cells = 0.092, 0.095, 0.088, 0.068, 10
            br, bp, hits, pk = 0.055, 0.015, 0, 0.0
        elif t_s < 46.0:
            # Slow-mo replay of Rally 1 on main court (0 hits, lower motion, shortly after Rally 1)
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.0075, 0.0080, 0.0070, 0.0015, 3
            br, bp, hits, pk = 0.032, 0.006, 0, 0.0
        elif t_s < 68.0:
            # Long pause: 46..58 close-up, 58..68 moppers walking very slowly on main court
            if t_s < 58.0:
                kind, grid = "closeup", _CLOSEUP_GRID
                cm, nm, fm, bm, cells = 0.075, 0.075, 0.075, 0.055, 9
            else:
                kind, grid = "court", _COURT_GRID
                cm, nm, fm, bm, cells = 0.0024, 0.0038, 0.0008, 0.0014, 0
            br, bp, hits, pk = 0.030, 0.005, 0, 0.0
        elif t_s < 70.0:
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.0015, 0.0015, 0.0015, 0.0010, 0
            br, bp, hits, pk = 0.012, 0.004, 0, 0.0
        elif t_s < 108.0:
            # RALLY 2: Long 38s slow clearing rally (steady low-moderate pace, sparse hits)
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.0082, 0.0090, 0.0074, 0.0014, 3
            br = 0.014
            bp = 0.012
            hits = 1 if idx % 8 == 0 else 0  # ~0.5 hits/sec
            pk = 0.022 if hits else 0.0
        elif t_s < 110.0:
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.0018, 0.0018, 0.0018, 0.0010, 0
            br, bp, hits, pk = 0.018, 0.005, 0, 0.0
        elif t_s < 116.0:
            kind, grid = "closeup", _CLOSEUP_GRID
            cm, nm, fm, bm, cells = 0.082, 0.085, 0.080, 0.062, 10
            br, bp, hits, pk = 0.045, 0.010, 0, 0.0
        elif t_s < 126.0:
            # RALLY 3: Abrupt cut directly into mid-rally active play AND cut away while still active -> PARTIAL!
            kind, grid = "court", _COURT_GRID
            cm, nm, fm, bm, cells = 0.017, 0.018, 0.016, 0.0014, 5
            br, bp, hits, pk = 0.011, 0.022, (1 if idx % 3 == 0 else 0), 0.04
        else:
            kind, grid = "crowd", _CROWD_GRID
            cm, nm, fm, bm, cells = 0.055, 0.055, 0.055, 0.052, 8
            br, bp, hits, pk = 0.040, 0.010, 0, 0.0

        shot_delta = 0.16 if kind != prev_kind else 0.003
        prev_kind = kind
        frames.append(
            RallyFrameSample(
                timestamp_ms=ts,
                grid_rgb=grid,
                court_motion=cm,
                near_court_motion=nm,
                far_court_motion=fm,
                border_motion=bm,
                shot_delta=shot_delta,
                active_court_cells=cells,
            )
        )
        audio.append(
            RallyAudioBin(
                timestamp_ms=ts,
                broadband_rms=br,
                bandpass_rms=bp,
                transient_hits=hits,
                peak_transient=pk,
            )
        )

    return BadmintonMatchSignals(
        frames=tuple(frames),
        audio_bins=tuple(audio),
        audio_present=True,
        source_duration_ms=140_000,
    )


class _FakeRallyExtractor:
    version = "fake-badminton-rally-extractor"

    def __init__(self, signals: BadmintonMatchSignals) -> None:
        self.signals = signals

    def extract(self, file_path, duration_ms, audio_stream_count, progress=None, cancel_event=None):
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")
        if progress:
            progress(50, "Scanning court camera angles & player movement…")
        return self.signals


def _make_source(root: Path, duration_ms: int = 140_000) -> MediaSource:
    import hashlib

    vpath = root / "badminton_match.mp4"
    payload = b"synthetic-badminton-bytes"
    vpath.write_bytes(payload)
    return MediaSource(
        source_id="src_rally_test",
        source_type=SourceType.LOCAL_FILE,
        display_name="badminton_match.mp4",
        local_path=str(vpath),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-11-28T00:00:00+00:00",
        sha256=hashlib.sha256(payload).hexdigest(),
        metadata=MediaMetadata(
            duration_ms=duration_ms,
            width=1920,
            height=1080,
            frame_rate_numerator=30,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=3_000_000,
            file_size_bytes=25,
            container_format="mp4",
        ),
    )


class BadmintonRallySegmentationAndRankingTests(unittest.TestCase):
    def test_segmentation_boundaries_pauses_replays_and_partial_uncertainty(self) -> None:
        signals = _build_synthetic_broadcast_signals()

        # Default config: excludes partial rallies, deduplicates probable replays
        rallies, replays, is_fixed, coverage, warnings = segment_badminton_rallies(
            signals,
            "src_1",
            RallySegmentationConfig(include_partial_rallies=False, deduplicate_replays=True),
        )
        self.assertFalse(is_fixed)
        self.assertGreater(coverage, 0.35)
        self.assertEqual(warnings, ())
        # Exactly Rally 1 (~10..24s) and Rally 2 (~70..108s); crowd/close-ups/moppers/replay/partial excluded!
        self.assertEqual(len(rallies), 2)
        self.assertGreaterEqual(len(replays), 1)
        self.assertTrue(all(r.is_replay and r.duplicate_group_id for r in replays))

        r1, r2 = rallies
        # Boundary accuracy within +/- 1.5s of ground truth (preserving serve/outcome context)
        self.assertTrue(8_500 <= r1.start_ms <= 11_000, f"Unexpected r1 start: {r1.start_ms}")
        self.assertTrue(23_500 <= r1.end_ms <= 26_000, f"Unexpected r1 end: {r1.end_ms}")
        self.assertTrue(68_500 <= r2.start_ms <= 71_500, f"Unexpected r2 start: {r2.start_ms}")
        self.assertTrue(107_000 <= r2.end_ms <= 110_500, f"Unexpected r2 end: {r2.end_ms}")
        self.assertEqual(r1.completeness, SegmentCompleteness.COMPLETE)
        self.assertEqual(r2.completeness, SegmentCompleteness.COMPLETE)
        # Non-overlapping & sorted
        self.assertLess(r1.end_ms, r2.start_ms)

        # Opting into partial rallies includes Rally 3 (~116..126s) explicitly labelled PARTIAL
        rallies_with_partial, _, _, _, _ = segment_badminton_rallies(
            signals,
            "src_1",
            RallySegmentationConfig(include_partial_rallies=True, deduplicate_replays=True),
        )
        self.assertEqual(len(rallies_with_partial), 3)
        self.assertEqual(rallies_with_partial[2].completeness, SegmentCompleteness.PARTIAL)
        self.assertTrue(any("partial rally" in n.lower() for n in rallies_with_partial[2].evidence_notes))

    def test_ranking_is_separate_and_does_not_merely_pick_longest_rally(self) -> None:
        signals = _build_synthetic_broadcast_signals()
        rallies, _, _, _, _ = segment_badminton_rallies(
            signals,
            "src_1",
            RallySegmentationConfig(include_partial_rallies=False, deduplicate_replays=True),
        )
        self.assertEqual(len(rallies), 2)
        ranked = rank_badminton_rallies(rallies)
        # Rally 1 (14s intense, high hit cadence, tempo surge, crowd climax) MUST outrank Rally 2 (38s slow clears)!
        self.assertEqual(ranked[0].rank_position, 1)
        self.assertLess(ranked[0].rally.duration_ms, ranked[1].rally.duration_ms)
        self.assertGreater(ranked[0].editorial_rank_score, ranked[1].editorial_rank_score)
        self.assertIn("shuttle hits", ranked[0].ranking_reason)
        self.assertIn("crowd cheer", ranked[0].ranking_reason)

    def test_video_only_match_segments_honestly_with_warning(self) -> None:
        base = _build_synthetic_broadcast_signals()
        video_only = BadmintonMatchSignals(
            frames=base.frames,
            audio_bins=(),
            audio_present=False,
            source_duration_ms=base.source_duration_ms,
        )
        rallies, _, _, _, warnings = segment_badminton_rallies(video_only, "src_vo")
        self.assertGreaterEqual(len(rallies), 1)
        self.assertTrue(any("audio" in w.lower() for w in warnings))

    def test_service_persistence_cancellation_edl_chronological_and_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session = ProjectService().create("Rally Service Test", root / "proj")
            source = _make_source(root)
            session.repository.add_source(source)

            svc = BadmintonRallyAnalysisService(extractor=_FakeRallyExtractor(_build_synthetic_broadcast_signals()))

            # Cancellation saves nothing
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(AnalysisCancelled):
                svc.analyze(session.repository, source, cancel_event=cancel)
            self.assertIsNone(AnalysisRepository(session.repository).latest_run(source.source_id))

            # Full run persists AnalysisRun, HighlightCandidates, TemporalEventSegments, SemanticEvents, and Cache
            res = svc.analyze(session.repository, source)
            self.assertEqual(len(res.candidates), 2)
            # Default ordering is chronological (start_ms ascending)
            self.assertLess(res.candidates[0].start_ms, res.candidates[1].start_ms)
            self.assertEqual(res.candidates[0].mode_id, "badminton.rally")
            self.assertEqual(res.candidates[0].provenance, "automatic")
            self.assertIsNotNone(res.candidates[0].detection_confidence)
            self.assertTrue(res.candidates[0].linked_context_ids)
            self.assertTrue(res.candidates[0].linked_event_ids)

            # SQLite schema v3 untouched & sidecar persisted
            conn = sqlite3.connect(session.repository.database_path)
            try:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            finally:
                conn.close()
            sem_repo = SemanticHighlightRepository(session.repository)
            self.assertEqual(len(sem_repo.list_context_segments(source.source_id, sport_id="badminton")), 2)
            self.assertEqual(len(sem_repo.list_events(source.source_id, sport_id="badminton")), 2)
            self.assertIsNotNone(
                sem_repo.find_reusable_cache(
                    source_id=source.source_id,
                    source_fingerprint=source.sha256 or "",
                    sport_id="badminton",
                    capability_id="badminton.rally.segmentation",
                    detector_version="badminton-rally-seg-v1",
                    preprocessing_signature="48x27@4fps+audio8000",
                )
            )

            # Accepted candidates compile into a chronological, non-overlapping Phase 3 EDL
            accepted = [
                c.__class__(**{**{f: getattr(c, f) for f in c.__dataclass_fields__}, "status": CandidateStatus.ACCEPTED})
                for c in res.candidates
            ]
            comps = plan_compositions(
                source,
                accepted,
                RenderConfig(
                    output_directory=root / "exports",
                    mode=OutputMode.COMBINED,
                    pre_roll_ms=0,
                    post_roll_ms=0,
                    max_segment_duration_ms=60_000,
                ),
            )
            self.assertEqual(len(comps), 1)
            self.assertEqual(len(comps[0].segments), 2)
            self.assertLess(comps[0].segments[0].source_end_ms, comps[0].segments[1].source_start_ms)

    def test_one_per_highlight_multi_short_with_slowmo_and_zoom_presets_varying_lengths(self) -> None:
        """Regression test: One per highlight across varying rally lengths (e.g. 21s, 7.5s, 6s)
        with peak_only slow-mo and subtle zoom MUST compute per-Short preset bounds cleanly
        and never bleed Short #1's preset_slowmo_0 (9562-11162 ms) into a 7.5s Short."""
        from sports_shorts.clips.renderer import FfmpegRenderer
        from sports_shorts.clips.service import ClipGenerationService
        from sports_shorts.editing.models import (
            EditPlan,
            SlowMoFrequencyPreset,
            TextOverlayOperation,
            TransitionOperation,
            ZoomIntensityPreset,
        )
        from sports_shorts.highlights.models import HighlightCandidate, Sport

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session = ProjectService().create("Multi Short Presets", root / "proj")
            source = _make_source(root, duration_ms=140_000)
            session.repository.add_source(source)

            cands = [
                HighlightCandidate(
                    candidate_id=f"rally_{idx}",
                    run_id="r1",
                    source_id=source.source_id,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    sport=Sport.BADMINTON,
                    overall_score=80.0 - idx * 5.0,
                    confidence_label="Rally",
                    evidence=(),
                    detector_versions={"rally_segmenter": "badminton-rally-seg-v1"},
                    status=CandidateStatus.ACCEPTED,
                )
                for idx, (start_ms, end_ms) in enumerate(
                    (
                        (10_000, 31_250),  # 21.25s -> preset_slowmo_0 at ~9562..11162 ms
                        (40_000, 47_500),  # 7.50s  -> previously crashed against 9562..11162 ms!
                        (55_000, 61_000),  # 6.00s
                        (70_000, 100_800), # 30.80s
                    )
                )
            ]

            plan = EditPlan(
                operations=(
                    TransitionOperation("ui_transition", duration_ms=350, enabled=True),
                    TextOverlayOperation("ui_title", 0, 3_000, "Best Rally", enabled=True),
                ),
                zoom_preset=ZoomIntensityPreset.SUBTLE,
                slowmo_preset=SlowMoFrequencyPreset.PEAK_ONLY,
            )

            seen_commands: list[list[str]] = []

            def fake_runner(command, _dur_ms, _timeout, _cancel, progress):
                seen_commands.append(list(command))
                out_path = Path(command[-1])
                out_path.write_bytes(b"fake-mp4-output-bytes")
                if progress:
                    progress(100, "done")

            class _FakeProbe:
                def inspect(self, path, cancel_event=None):
                    return MediaMetadata(
                        duration_ms=7_500,
                        width=1080,
                        height=1920,
                        frame_rate_numerator=30,
                        frame_rate_denominator=1,
                        video_codec="h264",
                        audio_codec="aac",
                        audio_stream_count=1,
                        pixel_format="yuv420p",
                        bit_rate=2_000_000,
                        file_size_bytes=Path(path).stat().st_size,
                        container_format="mp4",
                    )

            svc = ClipGenerationService(
                renderer=FfmpegRenderer("ffmpeg", command_runner=fake_runner),
                probe=_FakeProbe(),
            )
            cfg = RenderConfig(
                output_directory=root / "exports",
                mode=OutputMode.PER_CANDIDATE,
                max_segment_duration_ms=60_000,
                max_outputs=10,
                pre_roll_ms=0,
                post_roll_ms=0,
                edit_plan=plan,
            )
            res = svc.generate(session.repository, source, cands, cfg)
            self.assertEqual(len(res.outputs), 4)
            self.assertEqual(len(seen_commands), 4)


class BadmintonRallyMainWindowUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        set_language("en")

    def test_best_rallies_ui_enables_analyze_and_live_sorts_chronological_vs_ranked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_store = RuntimeSettingsStore(root / "settings.json")
            session = ProjectService().create("Best Rallies UI", root / "proj")
            source = _make_source(root)
            session.repository.add_source(source)

            svc = BadmintonRallyAnalysisService(extractor=_FakeRallyExtractor(_build_synthetic_broadcast_signals()))
            res = svc.analyze(session.repository, source)

            with patch("sports_shorts.ui.main_window.RuntimeSettingsStore", return_value=settings_store):
                win = MainWindow()
                try:
                    win._set_session(session)
                    win.mode_combo.setCurrentIndex(win.mode_combo.findData("badminton.rally"))
                    # Best Rallies mode now ENABLES automatic Analyze Highlights!
                    self.assertTrue(win.analyze_button.isEnabled())

                    # Candidates loaded in chronological order by default
                    self.assertEqual(win.candidate_list.count(), 2)
                    first_id = win.candidate_list.item(0).data(256)
                    second_id = win.candidate_list.item(1).data(256)
                    self.assertLess(
                        win._analysis_candidates[first_id].start_ms,
                        win._analysis_candidates[second_id].start_ms,
                    )
                    # Details display automatic provenance, detection confidence & ranking evidence
                    self.assertIn("automatic", win.candidate_details_label.text())
                    self.assertIn("badminton.rally", win.candidate_details_label.text())

                    # Switch clip_ordering option to 'ranked' -> live re-sorts highest-ranked first
                    order_combo = win._option_widgets["clip_ordering"]
                    order_combo.setCurrentIndex(order_combo.findData("ranked"))
                    top_id = win.candidate_list.item(0).data(256)
                    other_id = win.candidate_list.item(1).data(256)
                    self.assertGreaterEqual(
                        win._analysis_candidates[top_id].overall_score,
                        win._analysis_candidates[other_id].overall_score,
                    )

                    # Switch to Vietnamese and confirm localized Best Rallies labels
                    win.language_combo.setCurrentIndex(win.language_combo.findData("vi"))
                    self.assertIn("Pha cầu hay (Rally)", win.mode_combo.currentText())
                    self.assertEqual(win.reject_all_button.text(), "Từ chối tất cả")
                    self.assertEqual(win.candidate_autostop_checkbox.text(), "Tự dừng cuối đoạn")

                    # Reject All marks all proposed highlights as Rejected; Accept All can re-accept them
                    self.assertTrue(win.reject_all_button.isEnabled())
                    win._reject_all_candidates()
                    self.assertTrue(all(c.status is CandidateStatus.REJECTED for c in win._analysis_candidates.values()))
                    self.assertFalse(win.reject_all_button.isEnabled())
                    self.assertTrue(win.accept_all_button.isEnabled())
                    win._accept_all_proposed()
                    self.assertTrue(all(c.status is CandidateStatus.ACCEPTED for c in win._analysis_candidates.values()))
                    self.assertTrue(win.reject_all_button.isEnabled())

                    # Auto-stop at highlight end pauses playback cleanly when position reaches candidate.end_ms
                    selected_cand = win._analysis_candidates[win._selected_candidate_id]
                    self.assertTrue(win.candidate_autostop_checkbox.isChecked())
                    self.assertTrue(win._candidate_autostop_armed)
                    with patch.object(win.media_player, "pause") as mock_pause:
                        win._position_changed(selected_cand.end_ms + 120)
                        mock_pause.assert_called_once()
                    self.assertFalse(win._candidate_autostop_armed)
                    self.assertIn("tự động dừng", win.status_label.text().lower())
                finally:
                    win.close()
                    win.deleteLater()
                    self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
