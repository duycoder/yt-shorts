from __future__ import annotations

import array
import hashlib
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from sports_shorts.core.errors import AnalysisCancelled, AnalysisError
from sports_shorts.highlights.engine import rank_signals
from sports_shorts.highlights.models import (
    AnalysisConfig,
    CandidateStatus,
    HighlightCandidate,
    Sensitivity,
    SignalEvidence,
    Sport,
)
from sports_shorts.highlights.profiles import profile_for
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.service import HighlightAnalysisService
from sports_shorts.highlights.signals import (
    FRAME_BYTES,
    AudioSignal,
    FfmpegSignalExtractor,
    SignalSet,
    VisualSignal,
    _audio_signals,
)
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository


def _visuals(*rows: tuple[int, float, float, float]) -> tuple[VisualSignal, ...]:
    return tuple(VisualSignal(*row) for row in rows)


class FakeExtractor:
    version = "test-extractor-1"

    def __init__(self, signals: SignalSet, cancel_during_extract: bool = False) -> None:
        self.signals = signals
        self.cancel_during_extract = cancel_during_extract

    def extract(self, file_path, duration_ms, audio_stream_count, sample_interval_ms, progress=None, cancel_event=None):
        if self.cancel_during_extract and cancel_event:
            cancel_event.set()
        return self.signals


class HighlightEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = AnalysisConfig(
            sport=Sport.GENERAL,
            sensitivity=Sensitivity.BALANCED,
            sample_interval_ms=1_000,
            pre_roll_ms=1_000,
            post_roll_ms=1_000,
            merge_gap_ms=500,
        )
        self.versions = {"analysis_engine": "test"}

    def test_candidate_timestamp_bounds_are_validated(self) -> None:
        with self.assertRaisesRegex(ValueError, "start < end"):
            HighlightCandidate(
                "candidate", "run", "source", 20, 20, Sport.GENERAL, 1.0,
                "Some signal", (), {},
            )
        candidate = HighlightCandidate(
            "candidate", "run", "source", 100, 300, Sport.GENERAL, 1.0,
            "Some signal", (), {},
        )
        with self.assertRaisesRegex(ValueError, "source duration"):
            candidate.validate_duration(250)

    def test_frame_signals_keep_ffmpeg_source_timestamps(self) -> None:
        extractor = FfmpegSignalExtractor()
        decoded_frames = bytes(FRAME_BYTES) + bytes([128]) * FRAME_BYTES
        ffmpeg_log = b"[Parsed_showinfo_0] pts_time:0.000000\n[Parsed_showinfo_0] pts_time:0.500000\n"
        with patch.object(extractor, "_run", return_value=(decoded_frames, ffmpeg_log)):
            signals = extractor._extract_visuals(
                "ffmpeg", Path("synthetic.mp4"), 1_000, 500, None
            )
        self.assertEqual([signal.timestamp_ms for signal in signals], [0, 500])
        self.assertGreater(signals[1].motion, 0.0)

    def test_frame_motion_gain_preserves_localized_movement_signal(self) -> None:
        extractor = FfmpegSignalExtractor()
        changed_pixels = 250
        decoded_frames = (
            bytes(FRAME_BYTES)
            + bytes([255]) * changed_pixels
            + bytes(FRAME_BYTES - changed_pixels)
        )
        ffmpeg_log = b"[Parsed_showinfo_0] pts_time:0.000000\n[Parsed_showinfo_0] pts_time:0.500000\n"
        with patch.object(extractor, "_run", return_value=(decoded_frames, ffmpeg_log)):
            signals = extractor._extract_visuals(
                "ffmpeg", Path("synthetic.mp4"), 1_000, 500, None
            )
        self.assertAlmostEqual(signals[1].motion, 250 / FRAME_BYTES * 18.0)

    def test_video_only_signal_set_ranks_candidate_without_audio_weight(self) -> None:
        signals = SignalSet(
            visuals=_visuals(
                (0, 0.0, 0.0, 0.0),
                (1_000, 0.9, 0.9, 0.1),
                (2_000, 0.85, 0.2, 0.0),
                (3_000, 0.0, 0.0, 0.0),
            ),
            audio=(),
            audio_present=False,
        )
        candidates = rank_signals(signals, 4_000, "source", "run", self.config, profile_for(Sport.GENERAL), self.versions)
        self.assertEqual(len(candidates), 1)
        self.assertLessEqual(candidates[0].start_ms, 1_000)
        self.assertGreaterEqual(candidates[0].end_ms, 3_000)
        audio_evidence = next(item for item in candidates[0].evidence if item.name == "audio_peak")
        self.assertIsNone(audio_evidence.value)
        self.assertIn("no audio", audio_evidence.explanation)

    def test_empty_audio_stream_does_not_create_a_false_candidate(self) -> None:
        signals = SignalSet(
            visuals=_visuals(*[(time_ms, 0.0, 0.0, 0.0) for time_ms in (0, 1_000, 2_000, 3_000)]),
            audio=(),
            audio_present=True,
        )
        self.assertEqual(
            rank_signals(signals, 4_000, "source", "run", self.config, profile_for(Sport.GENERAL), self.versions),
            [],
        )
        self.assertEqual(_audio_signals(b"", 1_000), ())

    def test_empty_decoded_audio_is_disclosed_and_does_not_penalize_visual_ranking(self) -> None:
        visuals = _visuals(
            (0, 0.0, 0.0, 0.0),
            (1_000, 0.9, 0.9, 0.1),
            (2_000, 0.85, 0.2, 0.0),
            (3_000, 0.0, 0.0, 0.0),
        )
        video_only = rank_signals(
            SignalSet(visuals, (), False), 4_000, "source", "run", self.config,
            profile_for(Sport.GENERAL), self.versions,
        )
        empty_audio = rank_signals(
            SignalSet(visuals, (), True), 4_000, "source", "run", self.config,
            profile_for(Sport.GENERAL), self.versions,
        )
        self.assertEqual([candidate.overall_score for candidate in empty_audio], [candidate.overall_score for candidate in video_only])
        audio_evidence = next(item for item in empty_audio[0].evidence if item.name == "audio_peak")
        self.assertIsNone(audio_evidence.value)
        self.assertIn("no decodable samples", audio_evidence.explanation)

    def test_uninformative_audio_does_not_dilute_visual_ranking(self) -> None:
        visuals = _visuals(
            (0, 0.0, 0.0, 0.0),
            (1_000, 0.9, 0.9, 0.1),
            (2_000, 0.85, 0.2, 0.0),
            (3_000, 0.0, 0.0, 0.0),
        )
        video_only = rank_signals(
            SignalSet(visuals, (), False), 4_000, "source", "run", self.config,
            profile_for(Sport.GENERAL), self.versions,
        )
        steady_audio = rank_signals(
            SignalSet(visuals, tuple(AudioSignal(t, 0.0) for t in (0, 1_000, 2_000, 3_000)), True),
            4_000, "source", "run", self.config, profile_for(Sport.GENERAL), self.versions,
        )
        self.assertEqual(
            [candidate.overall_score for candidate in steady_audio],
            [candidate.overall_score for candidate in video_only],
        )

    def test_audio_samples_follow_the_selected_interval_and_rank_relative_peaks(self) -> None:
        pcm = array.array("h", [1_000] * 8_000 + [1_000] * 8_000 + [12_000] * 8_000).tobytes()
        samples = _audio_signals(pcm, 1_000)
        self.assertEqual([sample.timestamp_ms for sample in samples], [0, 1_000, 2_000])
        self.assertEqual(samples[0].peak_intensity, 0.0)
        self.assertEqual(samples[1].peak_intensity, 0.0)
        self.assertGreater(samples[2].peak_intensity, 0.5)

    def test_short_clip_boundaries_clamp_to_source_duration(self) -> None:
        signals = SignalSet(
            visuals=_visuals((0, 1.0, 1.0, 0.0)),
            audio=(),
            audio_present=False,
        )
        candidates = rank_signals(signals, 800, "source", "run", self.config, profile_for(Sport.GENERAL), self.versions)
        self.assertEqual(len(candidates), 1)
        self.assertEqual((candidates[0].start_ms, candidates[0].end_ms), (0, 800))

    def test_static_silent_source_returns_no_candidate(self) -> None:
        signals = SignalSet(
            visuals=_visuals(*[(time_ms, 0.0, 0.0, 0.0) for time_ms in range(0, 5_000, 1_000)]),
            audio=(),
            audio_present=False,
        )
        self.assertEqual(
            rank_signals(signals, 5_000, "source", "run", self.config, profile_for(Sport.GENERAL), self.versions),
            [],
        )

    def test_signal_timestamps_outside_duration_are_rejected(self) -> None:
        signals = SignalSet(_visuals((1_001, 1.0, 1.0, 0.0)), (), False)
        with self.assertRaisesRegex(ValueError, "within the source duration"):
            rank_signals(signals, 1_000, "source", "run", self.config, profile_for(Sport.GENERAL), self.versions)

    def test_sensitivity_changes_candidate_count(self) -> None:
        signals = SignalSet(
            visuals=_visuals(
                (0, 0.0, 0.0, 0.0),
                (1_000, 0.45, 0.4, 0.0),
                (2_000, 0.0, 0.4, 0.0),
            ),
            audio=(),
            audio_present=False,
        )
        conservative = rank_signals(
            signals, 3_000, "source", "run", replace(self.config, sensitivity=Sensitivity.CONSERVATIVE),
            profile_for(Sport.GENERAL), self.versions,
        )
        exploratory = rank_signals(
            signals, 3_000, "source", "run", replace(self.config, sensitivity=Sensitivity.EXPLORATORY),
            profile_for(Sport.GENERAL), self.versions,
        )
        self.assertEqual(conservative, [])
        self.assertEqual(len(exploratory), 1)

    def test_profiles_change_weights_and_disclose_unavailable_detectors(self) -> None:
        football = profile_for(Sport.FOOTBALL)
        badminton = profile_for(Sport.BADMINTON)
        self.assertNotEqual(football.weights, badminton.weights)
        self.assertTrue(any("goal" in detector for detector in football.unavailable_detectors))
        self.assertTrue(any("shuttle" in detector for detector in badminton.unavailable_detectors))
        self.assertTrue(all("heuristic" in label for label in profile_for(Sport.GENERAL).heuristic_signals))

    def test_documented_synthetic_evaluation_ranges(self) -> None:
        fixture_path = Path(__file__).parents[1] / "evaluation" / "phase2_signals.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        config = AnalysisConfig(
            sport=Sport(fixture["analysis"]["sport"]),
            sensitivity=Sensitivity(fixture["analysis"]["sensitivity"]),
            sample_interval_ms=fixture["analysis"]["sample_interval_ms"],
            pre_roll_ms=fixture["analysis"]["pre_roll_ms"],
            post_roll_ms=fixture["analysis"]["post_roll_ms"],
            merge_gap_ms=fixture["analysis"]["merge_gap_ms"],
        )
        for case in fixture["cases"]:
            signals = SignalSet(
                visuals=tuple(VisualSignal(**row) for row in case["visuals"]),
                audio=tuple(AudioSignal(**row) for row in case["audio"]),
                audio_present=case["audio_present"],
            )
            candidates = rank_signals(
                signals, fixture["duration_ms"], case["id"], "run", config,
                profile_for(config.sport), self.versions,
            )
            ranges = [[candidate.start_ms, candidate.end_ms] for candidate in candidates]
            self.assertEqual(ranges, case["expected_ranges_ms"], case["id"])


class HighlightServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.project_location = self.root / "project"
        self.project_location.mkdir()
        self.project = ProjectRepository.create("Analysis Test", self.project_location)
        self.source_path = self.root / "match source.mp4"
        self.source_path.write_bytes(b"original source bytes")
        self.source = MediaSource(
            source_id="source-1",
            source_type=SourceType.LOCAL_FILE,
            display_name=self.source_path.name,
            local_path=str(self.source_path),
            source_uri=None,
            authorization_status=AuthorizationStatus.NOT_REQUIRED,
            import_status=ImportStatus.IMPORTED,
            created_at="2026-11-28T00:00:00+00:00",
            sha256=hashlib.sha256(self.source_path.read_bytes()).hexdigest(),
            metadata=MediaMetadata(
                duration_ms=5_000,
                width=640,
                height=360,
                frame_rate_numerator=30,
                frame_rate_denominator=1,
                video_codec="h264",
                audio_codec=None,
                audio_stream_count=0,
                pixel_format="yuv420p",
                bit_rate=100_000,
                file_size_bytes=self.source_path.stat().st_size,
                container_format="mp4",
            ),
        )
        self.project.add_source(self.source)
        self.signals = SignalSet(
            visuals=_visuals(
                (0, 0.0, 0.0, 0.0),
                (1_000, 0.9, 0.9, 0.1),
                (2_000, 0.85, 0.2, 0.0),
                (3_000, 0.0, 0.0, 0.0),
                (4_000, 0.0, 0.0, 0.0),
            ),
            audio=(),
            audio_present=False,
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_analysis_does_not_modify_source_and_persists_ranked_result(self) -> None:
        before = hashlib.sha256(self.source_path.read_bytes()).hexdigest()
        service = HighlightAnalysisService(FakeExtractor(self.signals))
        result = service.analyze(self.project, self.source, AnalysisConfig())
        after = hashlib.sha256(self.source_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertTrue(result.candidates)
        repository = AnalysisRepository(self.project)
        reopened_run = repository.latest_run(self.source.source_id)
        self.assertEqual(reopened_run, result.run)
        self.assertEqual(repository.list_candidates(result.run.run_id), list(result.candidates))
        self.assertEqual(result.run.configuration["score_interpretation"], "ranking aid, not calibrated probability")

    def test_cancelled_analysis_saves_no_partial_run(self) -> None:
        event = threading.Event()
        service = HighlightAnalysisService(FakeExtractor(self.signals, cancel_during_extract=True))
        with self.assertRaises(AnalysisCancelled):
            service.analyze(self.project, self.source, AnalysisConfig(), cancel_event=event)
        self.assertIsNone(AnalysisRepository(self.project).latest_run(self.source.source_id))

    def test_rerun_preserves_prior_accepted_candidate(self) -> None:
        service = HighlightAnalysisService(FakeExtractor(self.signals))
        first = service.analyze(self.project, self.source, AnalysisConfig())
        old_candidate = first.candidates[0]
        analysis_repository = AnalysisRepository(self.project)
        analysis_repository.update_candidate(replace(old_candidate, status=CandidateStatus.ACCEPTED))
        second = service.analyze(
            self.project,
            self.source,
            AnalysisConfig(sport=Sport.FOOTBALL, sensitivity=Sensitivity.EXPLORATORY),
        )
        saved_old = analysis_repository.list_candidates(first.run.run_id)[0]
        self.assertNotEqual(first.run.run_id, second.run.run_id)
        self.assertEqual(saved_old.status, CandidateStatus.ACCEPTED)
        self.assertEqual(saved_old.start_ms, old_candidate.start_ms)
        self.assertTrue(analysis_repository.has_reviewed_candidates(self.source.source_id))

    def test_review_changes_are_atomic_when_a_new_candidate_conflicts(self) -> None:
        result = HighlightAnalysisService(FakeExtractor(self.signals)).analyze(
            self.project, self.source, AnalysisConfig()
        )
        repository = AnalysisRepository(self.project)
        original = result.candidates[0]
        marked_rejected = replace(original, status=CandidateStatus.REJECTED)
        with self.assertRaises(AnalysisError):
            repository.save_review_changes(result.run.run_id, [original], [marked_rejected])
        saved = repository.list_candidates(result.run.run_id)
        self.assertEqual(saved, list(result.candidates))

    def test_analysis_records_selected_sport_profile_and_heuristic_limitations(self) -> None:
        result = HighlightAnalysisService(FakeExtractor(self.signals)).analyze(
            self.project,
            self.source,
            AnalysisConfig(sport=Sport.FOOTBALL),
        )
        self.assertEqual(result.run.configuration["sport"], "football")
        self.assertIn("ball/player tracking", result.run.configuration["unavailable_detectors"])


if __name__ == "__main__":
    unittest.main()
