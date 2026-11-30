"""Deterministic, explainable ranking from sampled local media signals."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sports_shorts.highlights.models import (
    AnalysisConfig,
    CandidateStatus,
    HighlightCandidate,
    SignalEvidence,
)
from sports_shorts.highlights.profiles import SportProfile
from sports_shorts.highlights.signals import SignalSet


SENSITIVITY_THRESHOLDS = {
    "conservative": 62.0,
    "balanced": 42.0,
    "exploratory": 25.0,
}


@dataclass(frozen=True, slots=True)
class RankedPoint:
    timestamp_ms: int
    score: float
    signals: dict[str, float]


def rank_signals(
    signal_set: SignalSet,
    source_duration_ms: int,
    source_id: str,
    run_id: str,
    config: AnalysisConfig,
    profile: SportProfile,
    detector_versions: dict[str, str],
) -> list[HighlightCandidate]:
    """Group thresholded signal peaks, rank them, and preserve per-signal evidence."""
    if source_duration_ms <= 0:
        raise ValueError("Source duration must be positive.")
    if not signal_set.visuals:
        return []

    timestamps = [sample.timestamp_ms for sample in signal_set.visuals]
    if any(t < 0 or t > source_duration_ms for t in timestamps):
        raise ValueError("Visual signal timestamps must be within the source duration.")
    if timestamps != sorted(timestamps):
        raise ValueError("Visual signals must be ordered by source timestamp.")

    audio_measured = signal_set.audio_present and bool(signal_set.audio)
    audio_contributes = audio_measured and any(sample.peak_intensity > 0.0 for sample in signal_set.audio)
    audio_by_video = [0.0] * len(signal_set.visuals)
    if audio_measured:
        origin = timestamps[0]
        for audio_sample in signal_set.audio:
            if audio_sample.timestamp_ms < 0:
                continue
            index = (audio_sample.timestamp_ms - origin) // config.sample_interval_ms
            if 0 <= index < len(audio_by_video):
                audio_by_video[index] = max(audio_by_video[index], audio_sample.peak_intensity)

    weights = {
        "motion": profile.weights["motion"],
        "motion_change": profile.weights["motion_change"],
        "scene_change": profile.weights["scene_change"],
    }
    if audio_contributes:
        weights["audio_peak"] = profile.weights["audio_peak"]
    total_weight = sum(weights.values())
    normalized_weights = {name: weight / total_weight for name, weight in weights.items()}

    points: list[RankedPoint] = []
    for index, visual in enumerate(signal_set.visuals):
        features = {
            "motion": visual.motion,
            "motion_change": visual.motion_change,
            "scene_change": visual.scene_change,
            "audio_peak": audio_by_video[index],
        }
        score = sum(features[name] * weight for name, weight in normalized_weights.items()) * 100.0
        points.append(RankedPoint(visual.timestamp_ms, round(score, 2), features))

    threshold = SENSITIVITY_THRESHOLDS[config.sensitivity.value]
    groups: list[list[RankedPoint]] = []
    for point in points:
        if point.score < threshold:
            continue
        if groups and point.timestamp_ms - groups[-1][-1].timestamp_ms <= config.sample_interval_ms + config.merge_gap_ms:
            groups[-1].append(point)
        else:
            groups.append([point])

    candidates: list[HighlightCandidate] = []
    created_at = datetime.now(timezone.utc).isoformat()
    for group in groups:
        start_ms = max(0, group[0].timestamp_ms - config.pre_roll_ms)
        end_ms = min(source_duration_ms, group[-1].timestamp_ms + config.sample_interval_ms + config.post_roll_ms)
        if end_ms <= start_ms:
            continue
        peaks = {
            name: max(point.signals[name] for point in group)
            for name in ("motion", "motion_change", "scene_change", "audio_peak")
        }
        evidence = (
            SignalEvidence("motion", peaks["motion"], "Sparse grayscale frame-difference heuristic; not player or ball tracking."),
            SignalEvidence("motion_change", peaks["motion_change"], "Change in sampled frame motion; heuristic, not an action label."),
            SignalEvidence("scene_change", peaks["scene_change"], "Large low-resolution frame difference; camera cuts can trigger it."),
            SignalEvidence(
                "audio_peak",
                peaks["audio_peak"] if audio_measured else None,
                "Relative loudness heuristic; it does not identify crowd noise or commentary."
                if audio_measured
                else (
                    "Unavailable because no audio stream was present."
                    if not signal_set.audio_present
                    else "Unavailable because the audio stream produced no decodable samples."
                ),
            ),
        )
        overall_score = round(max(point.score for point in group), 1)
        label = "Strong signal" if overall_score >= 75 else "Moderate signal" if overall_score >= 50 else "Exploratory signal"
        candidate = HighlightCandidate(
            candidate_id=uuid.uuid4().hex,
            run_id=run_id,
            source_id=source_id,
            start_ms=start_ms,
            end_ms=end_ms,
            sport=config.sport,
            overall_score=overall_score,
            confidence_label=label,
            evidence=evidence,
            detector_versions=dict(detector_versions),
            status=CandidateStatus.PROPOSED,
            user_notes="Ranking score is a review aid, not a calibrated probability.",
            created_at=created_at,
        )
        candidate.validate_duration(source_duration_ms)
        candidates.append(candidate)
    return sorted(candidates, key=lambda candidate: (-candidate.overall_score, candidate.start_ms))
