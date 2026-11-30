"""Application service coordinating signal extraction, scoring, and persistence."""

from __future__ import annotations

import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from sports_shorts.core.errors import AnalysisCancelled, AnalysisError
from sports_shorts.highlights.badminton_rally import BadmintonRallyAnalysisService
from sports_shorts.highlights.engine import rank_signals
from sports_shorts.highlights.models import AnalysisConfig, AnalysisRun, HighlightCandidate
from sports_shorts.highlights.profiles import profile_for
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.semantic_models import HighlightRequest
from sports_shorts.highlights.signals import FfmpegSignalExtractor, SignalExtractor
from sports_shorts.media.models import MediaSource, SourceType
from sports_shorts.projects.repository import ProjectRepository

AnalysisProgress = Callable[[int, str], None]


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    run: AnalysisRun
    candidates: tuple[HighlightCandidate, ...]


class HighlightAnalysisService:
    def __init__(
        self,
        extractor: SignalExtractor | None = None,
        rally_service: BadmintonRallyAnalysisService | None = None,
    ) -> None:
        self.extractor = extractor or FfmpegSignalExtractor()
        self.rally_service = rally_service or BadmintonRallyAnalysisService()

    def analyze(
        self,
        project_repository: ProjectRepository,
        source: MediaSource,
        config: AnalysisConfig,
        progress: AnalysisProgress | None = None,
        cancel_event: threading.Event | None = None,
        request: HighlightRequest | None = None,
    ) -> AnalysisResult:
        if request is not None and request.mode_id == "badminton.rally":
            rally_res = self.rally_service.analyze(
                project_repository,
                source,
                request=request,
                progress=progress,
                cancel_event=cancel_event,
            )
            return AnalysisResult(rally_res.run, rally_res.candidates)
        if source.source_type is not SourceType.LOCAL_FILE or not source.local_path:
            raise AnalysisError("Highlight analysis requires an imported local video source.")
        if source.metadata is None:
            raise AnalysisError("Source metadata is missing. Re-import this local video before analyzing it.")
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Highlight analysis was cancelled. No results were saved.")

        profile = profile_for(config.sport)
        signals = self.extractor.extract(
            source.local_path,
            source.metadata.duration_ms,
            source.metadata.audio_stream_count,
            config.sample_interval_ms,
            progress=progress,
            cancel_event=cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Highlight analysis was cancelled. No results were saved.")
        if progress:
            progress(86, "Ranking and grouping candidate moments…")

        detector_versions = {
            "analysis_engine": "heuristic-ranking-v2",
            "signal_extractor": getattr(self.extractor, "version", type(self.extractor).__name__),
        }
        configuration: dict[str, Any] = asdict(config)
        configuration["sport"] = config.sport.value
        configuration["sensitivity"] = config.sensitivity.value
        configuration["profile_weights"] = dict(profile.weights)
        configuration["heuristic_signals"] = list(profile.heuristic_signals)
        configuration["unavailable_detectors"] = list(profile.unavailable_detectors)
        configuration["score_interpretation"] = "ranking aid, not calibrated probability"
        run = AnalysisRun(
            run_id=uuid.uuid4().hex,
            source_id=source.source_id,
            sport=config.sport,
            sensitivity=config.sensitivity,
            source_duration_ms=source.metadata.duration_ms,
            configuration=configuration,
            detector_versions=detector_versions,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        candidates = rank_signals(
            signals,
            run.source_duration_ms,
            source.source_id,
            run.run_id,
            config,
            profile,
            detector_versions,
        )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Highlight analysis was cancelled. No results were saved.")
        if progress:
            progress(95, "Saving this analysis run without replacing earlier reviews…")
        AnalysisRepository(project_repository).save_run_and_candidates(run, candidates)
        if progress:
            progress(100, f"Analysis complete. {len(candidates)} candidate(s) found.")
        return AnalysisResult(run, tuple(candidates))


def new_manual_run(source: MediaSource, config: AnalysisConfig) -> AnalysisRun:
    """Create a persisted-run envelope for a reviewer-added missed moment."""
    if source.metadata is None:
        raise AnalysisError("Source metadata is missing. Re-import this local video before reviewing it.")
    profile = profile_for(config.sport)
    return AnalysisRun(
        run_id=uuid.uuid4().hex,
        source_id=source.source_id,
        sport=config.sport,
        sensitivity=config.sensitivity,
        source_duration_ms=source.metadata.duration_ms,
        configuration={
            "kind": "manual-review",
            "sample_interval_ms": config.sample_interval_ms,
            "pre_roll_ms": config.pre_roll_ms,
            "post_roll_ms": config.post_roll_ms,
            "profile_weights": dict(profile.weights),
        },
        detector_versions={"analysis_engine": "manual-review"},
        created_at=datetime.now(timezone.utc).isoformat(),
    )
