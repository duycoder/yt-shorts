"""Shared V1.2 multi-sport semantic highlight, capability, participant, and request contracts.

Follows `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` (§4, §5, §6) and reuses
V1.1 canonical `MediaTime` from `sports_shorts.core.contracts`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping

from sports_shorts.core.contracts import MediaTime
from sports_shorts.highlights.models import Sport

SEMANTIC_SCHEMA_VERSION = 1


class RuntimeReadiness(StrEnum):
    """Whether a detector/capability's runtime & dependencies are installed and ready."""

    READY = "ready"
    NOT_INSTALLED = "not_installed"
    UNAVAILABLE = "unavailable"


class EvaluationState(StrEnum):
    """Honest quality/evaluation status, kept separate from runtime readiness."""

    IMPLEMENTED_EVALUATED = "implemented_evaluated"
    IMPLEMENTED_NOT_YET_EVALUATED = "implemented_not_yet_evaluated"
    HEURISTIC = "heuristic"
    MANUAL_ONLY = "manual_only"
    UNAVAILABLE = "unavailable"


class ModeAvailabilityStatus(StrEnum):
    """User-facing capability status derived truthfully from required capabilities."""

    AVAILABLE = "available"
    EXPERIMENTAL = "experimental"
    HEURISTIC = "heuristic"
    MANUAL_ONLY = "manual_only"
    UNAVAILABLE = "unavailable"


class SubjectType(StrEnum):
    ALL = "all"
    PLAYER = "player"
    PAIR = "pair"
    TEAM = "team"


class ParticipantType(StrEnum):
    PLAYER = "player"
    PAIR = "pair"
    TEAM = "team"


class IdentityProvenance(StrEnum):
    USER_ASSIGNED = "user_assigned"
    USER_CONFIRMED = "user_confirmed"
    DETECTOR_INFERRED = "detector_inferred"
    UNKNOWN = "unknown"


class EvidenceProvenance(StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    MANUAL = "manual"


class SegmentCompleteness(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    AMBIGUOUS = "ambiguous"


class EventReviewStatus(StrEnum):
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"
    REJECTED = "rejected"


class OptionType(StrEnum):
    BOOLEAN = "boolean"
    CHOICE = "choice"
    INTEGER = "integer"
    FLOAT = "float"
    TEXT = "text"


class ClipOrdering(StrEnum):
    RANKED = "ranked"
    CHRONOLOGICAL = "chronological"


@dataclass(frozen=True, slots=True)
class DetectorCapability:
    """Typed declaration of an analysis capability separating readiness from evaluation."""

    capability_id: str
    implementation_version: str
    supported_inputs: tuple[str, ...]
    runtime_readiness: RuntimeReadiness
    evaluation_state: EvaluationState
    dependencies: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    failure_reason: str = ""

    def __post_init__(self) -> None:
        if not self.capability_id.strip():
            raise ValueError("DetectorCapability.capability_id cannot be empty.")
        if not self.implementation_version.strip():
            raise ValueError("DetectorCapability.implementation_version cannot be empty.")

    @property
    def is_automatic_ready(self) -> bool:
        return self.runtime_readiness is RuntimeReadiness.READY and self.evaluation_state in {
            EvaluationState.IMPLEMENTED_EVALUATED,
            EvaluationState.IMPLEMENTED_NOT_YET_EVALUATED,
            EvaluationState.HEURISTIC,
        }

    @property
    def is_manual_ready(self) -> bool:
        return (
            self.runtime_readiness is RuntimeReadiness.READY
            and self.evaluation_state is EvaluationState.MANUAL_ONLY
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "implementation_version": self.implementation_version,
            "supported_inputs": list(self.supported_inputs),
            "runtime_readiness": self.runtime_readiness.value,
            "evaluation_state": self.evaluation_state.value,
            "dependencies": list(self.dependencies),
            "limitations": list(self.limitations),
            "failure_reason": self.failure_reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DetectorCapability:
        return cls(
            capability_id=str(data["capability_id"]),
            implementation_version=str(data["implementation_version"]),
            supported_inputs=tuple(str(x) for x in data.get("supported_inputs", ())),
            runtime_readiness=RuntimeReadiness(str(data["runtime_readiness"])),
            evaluation_state=EvaluationState(str(data["evaluation_state"])),
            dependencies=tuple(str(x) for x in data.get("dependencies", ())),
            limitations=tuple(str(x) for x in data.get("limitations", ())),
            failure_reason=str(data.get("failure_reason", "")),
        )


@dataclass(frozen=True, slots=True)
class OptionChoice:
    value: str
    label: str
    localization_key: str = ""

    def __post_init__(self) -> None:
        if not self.value.strip() or not self.label.strip():
            raise ValueError("OptionChoice requires non-empty value and label.")


@dataclass(frozen=True, slots=True)
class OptionDependencyRule:
    """Data-only visibility/dependency predicate (no executable expressions)."""

    option_key: str
    expected_values: tuple[Any, ...]

    def __post_init__(self) -> None:
        if not self.option_key.strip() or not self.expected_values:
            raise ValueError("OptionDependencyRule requires option_key and at least one expected value.")

    def is_satisfied(self, option_values: Mapping[str, Any]) -> bool:
        return option_values.get(self.option_key) in self.expected_values


@dataclass(frozen=True, slots=True)
class OptionDescriptor:
    """Validated data-only UI descriptor for mode-specific controls."""

    key: str
    label: str
    localization_key: str
    option_type: OptionType
    default: Any
    choices: tuple[OptionChoice, ...] = ()
    min_value: float | int | None = None
    max_value: float | int | None = None
    step: float | int | None = None
    description: str = ""
    visible_when: tuple[OptionDependencyRule, ...] = ()

    def __post_init__(self) -> None:
        if not self.key.strip() or not self.label.strip():
            raise ValueError("OptionDescriptor requires non-empty key and label.")
        if self.option_type is OptionType.CHOICE and not self.choices:
            raise ValueError(f"Choice option {self.key!r} requires at least one choice.")
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError(f"Option {self.key!r} min_value cannot exceed max_value.")
        error = self.validate_value(self.default)
        if error:
            raise ValueError(f"Option {self.key!r} default is invalid: {error}")

    def is_visible(self, option_values: Mapping[str, Any]) -> bool:
        return all(rule.is_satisfied(option_values) for rule in self.visible_when)

    def validate_value(self, value: Any) -> str | None:
        if self.option_type is OptionType.BOOLEAN:
            if not isinstance(value, bool):
                return f"{self.label} must be true or false."
            return None
        if self.option_type is OptionType.CHOICE:
            allowed = {choice.value for choice in self.choices}
            if str(value) not in allowed:
                return f"{self.label} must be one of: {', '.join(sorted(allowed))}."
            return None
        if self.option_type is OptionType.INTEGER:
            if isinstance(value, bool) or not isinstance(value, int):
                return f"{self.label} must be an integer."
            if self.min_value is not None and value < self.min_value:
                return f"{self.label} must be at least {self.min_value}."
            if self.max_value is not None and value > self.max_value:
                return f"{self.label} must be at most {self.max_value}."
            return None
        if self.option_type is OptionType.FLOAT:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return f"{self.label} must be a number."
            fval = float(value)
            if self.min_value is not None and fval < float(self.min_value):
                return f"{self.label} must be at least {self.min_value}."
            if self.max_value is not None and fval > float(self.max_value):
                return f"{self.label} must be at most {self.max_value}."
            return None
        if self.option_type is OptionType.TEXT:
            if not isinstance(value, str):
                return f"{self.label} must be text."
            if self.max_value is not None and len(value) > int(self.max_value):
                return f"{self.label} exceeds maximum length of {int(self.max_value)}."
            return None
        return f"Unsupported option type for {self.label}."


@dataclass(frozen=True, slots=True)
class ClipContextPolicy:
    """Mode-specific clip boundary and editorial recommendation policy (no FFmpeg strings)."""

    policy_id: str
    context_priority: str
    default_pre_roll_ms: int = 1_500
    default_post_roll_ms: int = 2_000
    preserve_context_segment: bool = False
    allow_partial_context_excerpt: bool = False
    framing_recommendation: str = ""
    editing_recommendation: str = ""

    def __post_init__(self) -> None:
        if not self.policy_id.strip():
            raise ValueError("ClipContextPolicy.policy_id cannot be empty.")
        if self.default_pre_roll_ms < 0 or self.default_post_roll_ms < 0:
            raise ValueError("ClipContextPolicy pre/post roll cannot be negative.")


@dataclass(frozen=True, slots=True)
class HighlightModeDescriptor:
    """Typed descriptor for a registered highlight mode under a SportProfile."""

    mode_id: str
    sport_id: str
    display_name: str
    localization_key: str
    description: str
    qualifying_event_types: tuple[str, ...]
    context_segment_types: tuple[str, ...]
    required_capabilities: tuple[str, ...]
    optional_capabilities: tuple[str, ...] = ()
    supports_manual_tagging: bool = True
    allowed_subject_types: tuple[SubjectType, ...] = (SubjectType.ALL,)
    default_subject_type: SubjectType = SubjectType.ALL
    allowed_participant_roles: tuple[str, ...] = ("involved",)
    default_participant_role: str = "involved"
    options: tuple[OptionDescriptor, ...] = ()
    ranking_policy_id: str = "default"
    clip_context_policy: ClipContextPolicy = field(
        default_factory=lambda: ClipContextPolicy(
            policy_id="default_window",
            context_priority="candidate_window",
        )
    )
    is_heuristic_legacy: bool = False
    is_manual_only: bool = False
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if "." not in self.mode_id or not self.mode_id.strip():
            raise ValueError(f"mode_id must be namespaced (e.g. 'badminton.smash'), got {self.mode_id!r}.")
        if not self.sport_id.strip():
            raise ValueError("HighlightModeDescriptor.sport_id cannot be empty.")
        if self.default_subject_type not in self.allowed_subject_types:
            raise ValueError("default_subject_type must be in allowed_subject_types.")
        if self.default_participant_role not in self.allowed_participant_roles:
            raise ValueError("default_participant_role must be in allowed_participant_roles.")
        option_keys = [opt.key for opt in self.options]
        if len(option_keys) != len(set(option_keys)):
            raise ValueError(f"Duplicate option keys in mode {self.mode_id!r}.")

    def default_option_values(self) -> dict[str, Any]:
        return {opt.key: opt.default for opt in self.options}


@dataclass(frozen=True, slots=True)
class RegisteredSportProfile:
    """Extensible sport definition driving shared UI, capabilities, and policies."""

    sport_id: str
    display_name: str
    localization_key: str
    supported_subject_types: tuple[SubjectType, ...]
    modes: tuple[HighlightModeDescriptor, ...]
    context_unit_types: tuple[str, ...]
    framing_policy_id: str = "general"
    legacy_sport: Sport | None = None
    is_test_only: bool = False

    def __post_init__(self) -> None:
        if not self.sport_id.strip() or not self.display_name.strip():
            raise ValueError("RegisteredSportProfile requires non-empty sport_id and display_name.")
        if not self.modes:
            raise ValueError(f"Sport {self.sport_id!r} must declare at least one highlight mode.")
        seen_modes: set[str] = set()
        for mode in self.modes:
            if mode.sport_id != self.sport_id:
                raise ValueError(f"Mode {mode.mode_id!r} sport_id mismatch ({mode.sport_id!r} != {self.sport_id!r}).")
            if mode.mode_id in seen_modes:
                raise ValueError(f"Duplicate mode_id {mode.mode_id!r} in sport {self.sport_id!r}.")
            seen_modes.add(mode.mode_id)
            for subj in mode.allowed_subject_types:
                if subj not in self.supported_subject_types:
                    raise ValueError(
                        f"Mode {mode.mode_id!r} allows subject {subj.value!r} not supported by sport {self.sport_id!r}."
                    )

    @property
    def default_mode_id(self) -> str:
        return self.modes[0].mode_id


@dataclass(frozen=True, slots=True)
class ModeCapabilityAssessment:
    """Truthful evaluation of a HighlightMode's actual runtime & evaluation readiness."""

    mode_id: str
    status: ModeAvailabilityStatus
    automatic_analysis_enabled: bool
    manual_workflow_enabled: bool
    required_capabilities: tuple[DetectorCapability, ...]
    optional_capabilities: tuple[DetectorCapability, ...]
    missing_required_reasons: tuple[str, ...]
    optional_limitations: tuple[str, ...]
    summary_text: str


# ---------------------------------------------------------------------------
# Persisted Shared Semantic & Participant Domain Records (Spec §4.2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Participant:
    participant_id: str
    project_id: str
    sport_id: str
    participant_type: ParticipantType
    display_name: str
    source_id: str | None = None
    member_participant_ids: tuple[str, ...] = ()
    identity_provenance: IdentityProvenance = IdentityProvenance.USER_ASSIGNED
    notes: str = ""
    created_at: str = ""
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.participant_id.strip() or not self.project_id.strip() or not self.sport_id.strip():
            raise ValueError("Participant requires non-empty participant_id, project_id, and sport_id.")
        if self.identity_provenance is not IdentityProvenance.UNKNOWN and not self.display_name.strip():
            raise ValueError("Identified Participant requires a non-empty display_name.")

    @property
    def label(self) -> str:
        return self.display_name.strip() or "Unknown participant"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "participant_id": self.participant_id,
            "project_id": self.project_id,
            "source_id": self.source_id,
            "sport_id": self.sport_id,
            "participant_type": self.participant_type.value,
            "display_name": self.display_name,
            "member_participant_ids": list(self.member_participant_ids),
            "identity_provenance": self.identity_provenance.value,
            "notes": self.notes,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Participant:
        return cls(
            schema_version=int(data.get("schema_version", SEMANTIC_SCHEMA_VERSION)),
            participant_id=str(data["participant_id"]),
            project_id=str(data["project_id"]),
            source_id=str(data["source_id"]) if data.get("source_id") else None,
            sport_id=str(data["sport_id"]),
            participant_type=ParticipantType(str(data["participant_type"])),
            display_name=str(data.get("display_name", "")),
            member_participant_ids=tuple(str(x) for x in data.get("member_participant_ids", ())),
            identity_provenance=IdentityProvenance(str(data.get("identity_provenance", "user_assigned"))),
            notes=str(data.get("notes", "")),
            created_at=str(data.get("created_at", "")),
        )


@dataclass(frozen=True, slots=True)
class ParticipantAssociation:
    """Time-bounded link from a source/track to a Participant (or None if unknown).

    Screen side/camera changes do NOT alter participant identity: `participant_id`
    remains stable while `court_side` is descriptive metadata only.
    """

    association_id: str
    source_id: str
    track_id: str
    participant_id: str | None
    start_time: MediaTime
    end_time: MediaTime
    confidence: float | None = None
    provenance: IdentityProvenance = IdentityProvenance.USER_ASSIGNED
    evidence_summary: str = ""
    court_side: str = ""
    detector_version: str = "manual-v1"
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.association_id.strip() or not self.source_id.strip() or not self.track_id.strip():
            raise ValueError("ParticipantAssociation requires association_id, source_id, and track_id.")
        if self.end_time <= self.start_time:
            raise ValueError("ParticipantAssociation requires start_time < end_time.")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError("ParticipantAssociation.confidence must be between 0 and 1.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "association_id": self.association_id,
            "source_id": self.source_id,
            "track_id": self.track_id,
            "participant_id": self.participant_id,
            "start_time": self.start_time.to_dict(),
            "end_time": self.end_time.to_dict(),
            "confidence": self.confidence,
            "provenance": self.provenance.value,
            "evidence_summary": self.evidence_summary,
            "court_side": self.court_side,
            "detector_version": self.detector_version,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ParticipantAssociation:
        return cls(
            schema_version=int(data.get("schema_version", SEMANTIC_SCHEMA_VERSION)),
            association_id=str(data["association_id"]),
            source_id=str(data["source_id"]),
            track_id=str(data["track_id"]),
            participant_id=str(data["participant_id"]) if data.get("participant_id") else None,
            start_time=MediaTime.from_dict(data["start_time"]),
            end_time=MediaTime.from_dict(data["end_time"]),
            confidence=float(data["confidence"]) if data.get("confidence") is not None else None,
            provenance=IdentityProvenance(str(data.get("provenance", "unknown"))),
            evidence_summary=str(data.get("evidence_summary", "")),
            court_side=str(data.get("court_side", "")),
            detector_version=str(data.get("detector_version", "manual-v1")),
        )


@dataclass(frozen=True, slots=True)
class EventEvidence:
    signal_id: str
    detector_version: str
    provenance: EvidenceProvenance
    explanation: str
    start_time: MediaTime | None = None
    end_time: MediaTime | None = None
    region_norm: tuple[float, float, float, float] | None = None
    measurement: float | None = None
    measurement_unit: str = ""

    def __post_init__(self) -> None:
        if not self.signal_id.strip() or not self.detector_version.strip():
            raise ValueError("EventEvidence requires signal_id and detector_version.")
        if not self.explanation.strip():
            raise ValueError("EventEvidence requires an explanation.")
        if self.start_time is not None and self.end_time is not None and self.end_time < self.start_time:
            raise ValueError("EventEvidence end_time cannot precede start_time.")
        if self.region_norm is not None:
            if len(self.region_norm) != 4:
                raise ValueError("EventEvidence.region_norm must have 4 normalized floats (x, y, w, h).")
            x, y, w, h = self.region_norm
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
                raise ValueError("EventEvidence.region_norm values must be normalized in [0, 1].")

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "detector_version": self.detector_version,
            "provenance": self.provenance.value,
            "explanation": self.explanation,
            "start_time": self.start_time.to_dict() if self.start_time else None,
            "end_time": self.end_time.to_dict() if self.end_time else None,
            "region_norm": list(self.region_norm) if self.region_norm else None,
            "measurement": self.measurement,
            "measurement_unit": self.measurement_unit,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EventEvidence:
        raw_region = data.get("region_norm")
        region = (
            (float(raw_region[0]), float(raw_region[1]), float(raw_region[2]), float(raw_region[3]))
            if isinstance(raw_region, (list, tuple)) and len(raw_region) == 4
            else None
        )
        return cls(
            signal_id=str(data["signal_id"]),
            detector_version=str(data["detector_version"]),
            provenance=EvidenceProvenance(str(data["provenance"])),
            explanation=str(data["explanation"]),
            start_time=MediaTime.from_dict(data["start_time"]) if data.get("start_time") else None,
            end_time=MediaTime.from_dict(data["end_time"]) if data.get("end_time") else None,
            region_norm=region,
            measurement=float(data["measurement"]) if data.get("measurement") is not None else None,
            measurement_unit=str(data.get("measurement_unit", "")),
        )


@dataclass(frozen=True, slots=True)
class TemporalEventSegment:
    """Sport-extensible context unit (e.g. badminton rally, football possession, tennis point)."""

    segment_id: str
    source_id: str
    sport_id: str
    context_type: str
    start_time: MediaTime
    end_time: MediaTime
    completeness: SegmentCompleteness = SegmentCompleteness.COMPLETE
    participant_ids: tuple[str, ...] = ()
    evidence: tuple[EventEvidence, ...] = ()
    detector_version: str = "manual-v1"
    provenance: EvidenceProvenance = EvidenceProvenance.MANUAL
    duplicate_group_id: str | None = None
    notes: str = ""
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.segment_id.strip() or not self.source_id.strip() or not self.sport_id.strip():
            raise ValueError("TemporalEventSegment requires segment_id, source_id, and sport_id.")
        if not self.context_type.strip():
            raise ValueError("TemporalEventSegment requires context_type.")
        if self.end_time <= self.start_time:
            raise ValueError("TemporalEventSegment requires start_time < end_time.")

    @property
    def start_ms(self) -> int:
        return self.start_time.to_ms()

    @property
    def end_ms(self) -> int:
        return self.end_time.to_ms()

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "segment_id": self.segment_id,
            "source_id": self.source_id,
            "sport_id": self.sport_id,
            "context_type": self.context_type,
            "start_time": self.start_time.to_dict(),
            "end_time": self.end_time.to_dict(),
            "completeness": self.completeness.value,
            "participant_ids": list(self.participant_ids),
            "evidence": [ev.to_dict() for ev in self.evidence],
            "detector_version": self.detector_version,
            "provenance": self.provenance.value,
            "duplicate_group_id": self.duplicate_group_id,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TemporalEventSegment:
        return cls(
            schema_version=int(data.get("schema_version", SEMANTIC_SCHEMA_VERSION)),
            segment_id=str(data["segment_id"]),
            source_id=str(data["source_id"]),
            sport_id=str(data["sport_id"]),
            context_type=str(data["context_type"]),
            start_time=MediaTime.from_dict(data["start_time"]),
            end_time=MediaTime.from_dict(data["end_time"]),
            completeness=SegmentCompleteness(str(data.get("completeness", "complete"))),
            participant_ids=tuple(str(x) for x in data.get("participant_ids", ())),
            evidence=tuple(EventEvidence.from_dict(item) for item in data.get("evidence", ())),
            detector_version=str(data.get("detector_version", "manual-v1")),
            provenance=EvidenceProvenance(str(data.get("provenance", "manual"))),
            duplicate_group_id=str(data["duplicate_group_id"]) if data.get("duplicate_group_id") else None,
            notes=str(data.get("notes", "")),
        )


@dataclass(frozen=True, slots=True)
class ParticipantRoleRef:
    """Binds a participant ID (or None when unknown) to a sport/mode-specific role."""

    participant_id: str | None
    role: str
    association_confidence: float | None = None
    identity_provenance: IdentityProvenance = IdentityProvenance.UNKNOWN

    def __post_init__(self) -> None:
        if not self.role.strip():
            raise ValueError("ParticipantRoleRef requires a non-empty role.")
        if self.association_confidence is not None and not 0.0 <= self.association_confidence <= 1.0:
            raise ValueError("ParticipantRoleRef.association_confidence must be between 0 and 1.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "participant_id": self.participant_id,
            "role": self.role,
            "association_confidence": self.association_confidence,
            "identity_provenance": self.identity_provenance.value,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ParticipantRoleRef:
        return cls(
            participant_id=str(data["participant_id"]) if data.get("participant_id") else None,
            role=str(data["role"]),
            association_confidence=(
                float(data["association_confidence"]) if data.get("association_confidence") is not None else None
            ),
            identity_provenance=IdentityProvenance(str(data.get("identity_provenance", "unknown"))),
        )


@dataclass(frozen=True, slots=True)
class SemanticEvent:
    """Reusable sport-specific semantic action/moment with separate confidences and provenance."""

    event_id: str
    source_id: str
    sport_id: str
    event_type: str
    start_time: MediaTime
    end_time: MediaTime
    action_anchor_time: MediaTime | None = None
    participant_roles: tuple[ParticipantRoleRef, ...] = ()
    context_segment_ids: tuple[str, ...] = ()
    evidence: tuple[EventEvidence, ...] = ()
    detection_confidence: float | None = None
    detector_version: str = "manual-v1"
    provenance: EvidenceProvenance = EvidenceProvenance.MANUAL
    review_status: EventReviewStatus = EventReviewStatus.PROPOSED
    duplicate_group_id: str | None = None
    is_replay: bool = False
    completeness: SegmentCompleteness = SegmentCompleteness.COMPLETE
    outcome_label: str = ""
    notes: str = ""
    created_at: str = ""
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.event_id.strip() or not self.source_id.strip() or not self.sport_id.strip():
            raise ValueError("SemanticEvent requires event_id, source_id, and sport_id.")
        if "." not in self.event_type or not self.event_type.strip():
            raise ValueError(f"SemanticEvent.event_type must be namespaced, got {self.event_type!r}.")
        if self.end_time <= self.start_time:
            raise ValueError("SemanticEvent requires start_time < end_time.")
        if self.action_anchor_time is not None:
            if not (self.start_time <= self.action_anchor_time <= self.end_time):
                raise ValueError("SemanticEvent.action_anchor_time must fall within [start_time, end_time].")
        if self.detection_confidence is not None and not 0.0 <= self.detection_confidence <= 1.0:
            raise ValueError("SemanticEvent.detection_confidence must be between 0 and 1.")

    @property
    def start_ms(self) -> int:
        return self.start_time.to_ms()

    @property
    def end_ms(self) -> int:
        return self.end_time.to_ms()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "source_id": self.source_id,
            "sport_id": self.sport_id,
            "event_type": self.event_type,
            "start_time": self.start_time.to_dict(),
            "end_time": self.end_time.to_dict(),
            "action_anchor_time": self.action_anchor_time.to_dict() if self.action_anchor_time else None,
            "participant_roles": [ref.to_dict() for ref in self.participant_roles],
            "context_segment_ids": list(self.context_segment_ids),
            "evidence": [ev.to_dict() for ev in self.evidence],
            "detection_confidence": self.detection_confidence,
            "detector_version": self.detector_version,
            "provenance": self.provenance.value,
            "review_status": self.review_status.value,
            "duplicate_group_id": self.duplicate_group_id,
            "is_replay": self.is_replay,
            "completeness": self.completeness.value,
            "outcome_label": self.outcome_label,
            "notes": self.notes,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SemanticEvent:
        return cls(
            schema_version=int(data.get("schema_version", SEMANTIC_SCHEMA_VERSION)),
            event_id=str(data["event_id"]),
            source_id=str(data["source_id"]),
            sport_id=str(data["sport_id"]),
            event_type=str(data["event_type"]),
            start_time=MediaTime.from_dict(data["start_time"]),
            end_time=MediaTime.from_dict(data["end_time"]),
            action_anchor_time=(
                MediaTime.from_dict(data["action_anchor_time"]) if data.get("action_anchor_time") else None
            ),
            participant_roles=tuple(ParticipantRoleRef.from_dict(r) for r in data.get("participant_roles", ())),
            context_segment_ids=tuple(str(x) for x in data.get("context_segment_ids", ())),
            evidence=tuple(EventEvidence.from_dict(e) for e in data.get("evidence", ())),
            detection_confidence=(
                float(data["detection_confidence"]) if data.get("detection_confidence") is not None else None
            ),
            detector_version=str(data.get("detector_version", "manual-v1")),
            provenance=EvidenceProvenance(str(data.get("provenance", "manual"))),
            review_status=EventReviewStatus(str(data.get("review_status", "proposed"))),
            duplicate_group_id=str(data["duplicate_group_id"]) if data.get("duplicate_group_id") else None,
            is_replay=bool(data.get("is_replay", False)),
            completeness=SegmentCompleteness(str(data.get("completeness", "complete"))),
            outcome_label=str(data.get("outcome_label", "")),
            notes=str(data.get("notes", "")),
            created_at=str(data.get("created_at", "")),
        )


@dataclass(frozen=True, slots=True)
class HighlightRequest:
    """Explicit generation request separating sport/mode/subject from style & output."""

    request_id: str
    project_id: str
    source_id: str
    sport_id: str
    mode_id: str
    subject_type: SubjectType = SubjectType.ALL
    participant_id: str | None = None
    participant_role: str | None = None
    mode_options: dict[str, Any] = field(default_factory=dict)
    sensitivity: str = "balanced"
    ordering: ClipOrdering = ClipOrdering.RANKED
    desired_count: int | None = None
    target_duration_ms: int | None = None
    analysis_run_ids: tuple[str, ...] = ()
    assembly_settings: dict[str, Any] = field(default_factory=dict)
    style_profile_id: str | None = None
    output_profile_id: str | None = None
    created_at: str = ""
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.request_id.strip() or not self.project_id.strip() or not self.source_id.strip():
            raise ValueError("HighlightRequest requires request_id, project_id, and source_id.")
        if not self.sport_id.strip() or not self.mode_id.strip():
            raise ValueError("HighlightRequest requires sport_id and mode_id.")
        if self.desired_count is not None and self.desired_count <= 0:
            raise ValueError("HighlightRequest.desired_count must be positive when set.")
        if self.target_duration_ms is not None and self.target_duration_ms <= 0:
            raise ValueError("HighlightRequest.target_duration_ms must be positive when set.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "project_id": self.project_id,
            "source_id": self.source_id,
            "sport_id": self.sport_id,
            "mode_id": self.mode_id,
            "subject_type": self.subject_type.value,
            "participant_id": self.participant_id,
            "participant_role": self.participant_role,
            "mode_options": dict(self.mode_options),
            "sensitivity": self.sensitivity,
            "ordering": self.ordering.value,
            "desired_count": self.desired_count,
            "target_duration_ms": self.target_duration_ms,
            "analysis_run_ids": list(self.analysis_run_ids),
            "assembly_settings": dict(self.assembly_settings),
            "style_profile_id": self.style_profile_id,
            "output_profile_id": self.output_profile_id,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HighlightRequest:
        return cls(
            schema_version=int(data.get("schema_version", SEMANTIC_SCHEMA_VERSION)),
            request_id=str(data["request_id"]),
            project_id=str(data["project_id"]),
            source_id=str(data["source_id"]),
            sport_id=str(data["sport_id"]),
            mode_id=str(data["mode_id"]),
            subject_type=SubjectType(str(data.get("subject_type", "all"))),
            participant_id=str(data["participant_id"]) if data.get("participant_id") else None,
            participant_role=str(data["participant_role"]) if data.get("participant_role") else None,
            mode_options=dict(data.get("mode_options", {})),
            sensitivity=str(data.get("sensitivity", "balanced")),
            ordering=ClipOrdering(str(data.get("ordering", "ranked"))),
            desired_count=int(data["desired_count"]) if data.get("desired_count") is not None else None,
            target_duration_ms=int(data["target_duration_ms"]) if data.get("target_duration_ms") is not None else None,
            analysis_run_ids=tuple(str(x) for x in data.get("analysis_run_ids", ())),
            assembly_settings=dict(data.get("assembly_settings", {})),
            style_profile_id=str(data["style_profile_id"]) if data.get("style_profile_id") else None,
            output_profile_id=str(data["output_profile_id"]) if data.get("output_profile_id") else None,
            created_at=str(data.get("created_at", "")),
        )


@dataclass(frozen=True, slots=True)
class CandidateSemanticLink:
    """Sidecar semantic provenance bound to an existing HighlightCandidate ID."""

    candidate_id: str
    sport_id: str
    mode_id: str
    request_id: str | None = None
    linked_event_ids: tuple[str, ...] = ()
    linked_context_ids: tuple[str, ...] = ()
    participant_ids: tuple[str, ...] = ()
    detection_confidence: float | None = None
    association_confidence: float | None = None
    provenance: str = "heuristic"
    duplicate_group_id: str | None = None
    completeness: SegmentCompleteness = SegmentCompleteness.COMPLETE
    selection_explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "sport_id": self.sport_id,
            "mode_id": self.mode_id,
            "request_id": self.request_id,
            "linked_event_ids": list(self.linked_event_ids),
            "linked_context_ids": list(self.linked_context_ids),
            "participant_ids": list(self.participant_ids),
            "detection_confidence": self.detection_confidence,
            "association_confidence": self.association_confidence,
            "provenance": self.provenance,
            "duplicate_group_id": self.duplicate_group_id,
            "completeness": self.completeness.value,
            "selection_explanation": self.selection_explanation,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CandidateSemanticLink:
        return cls(
            candidate_id=str(data["candidate_id"]),
            sport_id=str(data["sport_id"]),
            mode_id=str(data["mode_id"]),
            request_id=str(data["request_id"]) if data.get("request_id") else None,
            linked_event_ids=tuple(str(x) for x in data.get("linked_event_ids", ())),
            linked_context_ids=tuple(str(x) for x in data.get("linked_context_ids", ())),
            participant_ids=tuple(str(x) for x in data.get("participant_ids", ())),
            detection_confidence=(
                float(data["detection_confidence"]) if data.get("detection_confidence") is not None else None
            ),
            association_confidence=(
                float(data["association_confidence"]) if data.get("association_confidence") is not None else None
            ),
            provenance=str(data.get("provenance", "heuristic")),
            duplicate_group_id=str(data["duplicate_group_id"]) if data.get("duplicate_group_id") else None,
            completeness=SegmentCompleteness(str(data.get("completeness", "complete"))),
            selection_explanation=str(data.get("selection_explanation", "")),
        )


@dataclass(frozen=True, slots=True)
class SemanticCacheEntry:
    """Reusable detector artifact key and targeted invalidation record (Spec §5.1)."""

    cache_key: str
    source_id: str
    source_fingerprint: str
    sport_id: str
    capability_id: str
    detector_version: str
    preprocessing_signature: str
    dependency_versions: dict[str, str] = field(default_factory=dict)
    produced_event_ids: tuple[str, ...] = ()
    produced_context_ids: tuple[str, ...] = ()
    produced_association_ids: tuple[str, ...] = ()
    stale: bool = False
    stale_reason: str = ""
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "cache_key": self.cache_key,
            "source_id": self.source_id,
            "source_fingerprint": self.source_fingerprint,
            "sport_id": self.sport_id,
            "capability_id": self.capability_id,
            "detector_version": self.detector_version,
            "preprocessing_signature": self.preprocessing_signature,
            "dependency_versions": dict(self.dependency_versions),
            "produced_event_ids": list(self.produced_event_ids),
            "produced_context_ids": list(self.produced_context_ids),
            "produced_association_ids": list(self.produced_association_ids),
            "stale": self.stale,
            "stale_reason": self.stale_reason,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SemanticCacheEntry:
        return cls(
            cache_key=str(data["cache_key"]),
            source_id=str(data["source_id"]),
            source_fingerprint=str(data["source_fingerprint"]),
            sport_id=str(data["sport_id"]),
            capability_id=str(data["capability_id"]),
            detector_version=str(data["detector_version"]),
            preprocessing_signature=str(data.get("preprocessing_signature", "")),
            dependency_versions={str(k): str(v) for k, v in dict(data.get("dependency_versions", {})).items()},
            produced_event_ids=tuple(str(x) for x in data.get("produced_event_ids", ())),
            produced_context_ids=tuple(str(x) for x in data.get("produced_context_ids", ())),
            produced_association_ids=tuple(str(x) for x in data.get("produced_association_ids", ())),
            stale=bool(data.get("stale", False)),
            stale_reason=str(data.get("stale_reason", "")),
            created_at=str(data.get("created_at", "")),
        )


@dataclass(frozen=True, slots=True)
class GenerationUiState:
    """Persisted generation settings stored separately from editing style settings (Spec §6.2)."""

    sport_id: str
    mode_id: str
    subject_type: str = SubjectType.ALL.value
    participant_id: str | None = None
    participant_role: str | None = None
    mode_options: dict[str, Any] = field(default_factory=dict)
    sensitivity: str = "balanced"
    sample_interval_ms: int = 1_000
    source_id: str | None = None
    schema_version: int = SEMANTIC_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_id": self.source_id,
            "sport_id": self.sport_id,
            "mode_id": self.mode_id,
            "subject_type": self.subject_type,
            "participant_id": self.participant_id,
            "participant_role": self.participant_role,
            "mode_options": dict(self.mode_options),
            "sensitivity": self.sensitivity,
            "sample_interval_ms": self.sample_interval_ms,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> GenerationUiState:
        return cls(
            schema_version=int(data.get("schema_version", SEMANTIC_SCHEMA_VERSION)),
            source_id=str(data["source_id"]) if data.get("source_id") else None,
            sport_id=str(data["sport_id"]),
            mode_id=str(data["mode_id"]),
            subject_type=str(data.get("subject_type", SubjectType.ALL.value)),
            participant_id=str(data["participant_id"]) if data.get("participant_id") else None,
            participant_role=str(data["participant_role"]) if data.get("participant_role") else None,
            mode_options=dict(data.get("mode_options", {})),
            sensitivity=str(data.get("sensitivity", "balanced")),
            sample_interval_ms=int(data.get("sample_interval_ms", 1_000)),
        )
