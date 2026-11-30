"""Typed configuration and result models for highlight analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Sport(StrEnum):
    GENERAL = "general"
    BADMINTON = "badminton"
    FOOTBALL = "football"
    BASKETBALL = "basketball"
    TENNIS = "tennis"


class Sensitivity(StrEnum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    EXPLORATORY = "exploratory"


class CandidateStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EDITED = "edited"


@dataclass(frozen=True, slots=True)
class AnalysisConfig:
    sport: Sport = Sport.GENERAL
    sensitivity: Sensitivity = Sensitivity.BALANCED
    sample_interval_ms: int = 1_000
    pre_roll_ms: int = 1_500
    post_roll_ms: int = 2_500
    merge_gap_ms: int = 1_000

    def __post_init__(self) -> None:
        if not 250 <= self.sample_interval_ms <= 10_000:
            raise ValueError("Analysis sample interval must be between 250 and 10,000 ms.")
        if self.pre_roll_ms < 0 or self.post_roll_ms < 0 or self.merge_gap_ms < 0:
            raise ValueError("Analysis window and merge settings cannot be negative.")


@dataclass(frozen=True, slots=True)
class SignalEvidence:
    name: str
    value: float | None
    explanation: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Evidence needs a signal name.")
        if self.value is not None and not 0.0 <= self.value <= 1.0:
            raise ValueError("Normalized evidence values must be between 0 and 1.")


@dataclass(frozen=True, slots=True)
class HighlightCandidate:
    candidate_id: str
    run_id: str
    source_id: str
    start_ms: int
    end_ms: int
    sport: Sport
    overall_score: float
    confidence_label: str
    evidence: tuple[SignalEvidence, ...]
    detector_versions: dict[str, str]
    status: CandidateStatus = CandidateStatus.PROPOSED
    user_notes: str = ""
    created_at: str = ""
    # Backward-compatible V1.2 semantic provenance fields (optional; defaults preserve V1/V1.1)
    sport_id: str | None = None
    mode_id: str | None = None
    request_id: str | None = None
    linked_event_ids: tuple[str, ...] = ()
    linked_context_ids: tuple[str, ...] = ()
    participant_ids: tuple[str, ...] = ()
    detection_confidence: float | None = None
    association_confidence: float | None = None
    provenance: str = "heuristic"
    duplicate_group_id: str | None = None
    selection_explanation: str = ""

    def __post_init__(self) -> None:
        if not self.candidate_id.strip() or not self.run_id.strip() or not self.source_id.strip():
            raise ValueError("Candidate, run, and source IDs cannot be empty.")
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError("Candidate timestamps must satisfy 0 <= start < end.")
        if not 0.0 <= self.overall_score <= 100.0:
            raise ValueError("Candidate ranking score must be between 0 and 100.")
        if not self.confidence_label.strip():
            raise ValueError("Candidate evidence label cannot be empty.")
        if self.detection_confidence is not None and not 0.0 <= self.detection_confidence <= 1.0:
            raise ValueError("Candidate detection_confidence must be between 0 and 1.")
        if self.association_confidence is not None and not 0.0 <= self.association_confidence <= 1.0:
            raise ValueError("Candidate association_confidence must be between 0 and 1.")

    @property
    def effective_sport_id(self) -> str:
        return self.sport_id or self.sport.value

    def validate_duration(self, source_duration_ms: int) -> None:
        if source_duration_ms <= 0 or self.end_ms > source_duration_ms:
            raise ValueError("Candidate end time must not exceed the source duration.")


@dataclass(frozen=True, slots=True)
class AnalysisRun:
    run_id: str
    source_id: str
    sport: Sport
    sensitivity: Sensitivity
    source_duration_ms: int
    configuration: dict[str, Any] = field(default_factory=dict)
    detector_versions: dict[str, str] = field(default_factory=dict)
    created_at: str = ""

    def __post_init__(self) -> None:
        if not self.run_id.strip() or not self.source_id.strip():
            raise ValueError("Analysis run and source IDs cannot be empty.")
        if self.source_duration_ms <= 0:
            raise ValueError("Analysis source duration must be positive.")
