"""Deterministic semantic request validation, participant filtering, replay deduplication, and candidate builder.

Implements `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md` (§2.1, §3, §4.3, §7):
- Validates sport, highlight mode, subject type, participant identity, and data-only mode options.
- Enforces strict named-player filtering (routes identity-unknown / low-confidence events to a separate
  uncertain-review list rather than silently passing them or resetting subject to All).
- Keeps opponent-only smashes out of a target player's Smash highlights and ordinary rallies without
  defensive evidence out of Defense highlights.
- Deduplicates broadcast replays by `duplicate_group_id`.
- Derives mode-aware clip boundaries (preserving rally continuity and incoming attack/recovery context).
- Reports shortages honestly instead of padding with unrelated events.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Sequence

from sports_shorts.core.errors import AnalysisError
from sports_shorts.highlights.models import (
    AnalysisConfig,
    AnalysisRun,
    CandidateStatus,
    HighlightCandidate,
    Sensitivity,
    SignalEvidence,
)
from sports_shorts.highlights.registry import SportRegistry
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.semantic_models import (
    CandidateSemanticLink,
    ClipOrdering,
    EventReviewStatus,
    EvidenceProvenance,
    HighlightModeDescriptor,
    HighlightRequest,
    IdentityProvenance,
    ModeCapabilityAssessment,
    Participant,
    ParticipantRoleRef,
    ParticipantType,
    SegmentCompleteness,
    SemanticEvent,
    SubjectType,
    TemporalEventSegment,
)
from sports_shorts.highlights.semantic_repository import SemanticHighlightRepository
from sports_shorts.media.models import MediaSource
from sports_shorts.projects.repository import ProjectRepository


@dataclass(frozen=True, slots=True)
class RequestValidationResult:
    is_valid: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    cleaned_options: dict[str, Any]
    capability_assessment: ModeCapabilityAssessment | None


@dataclass(frozen=True, slots=True)
class SelectionOutcome:
    request: HighlightRequest
    candidates: tuple[HighlightCandidate, ...]
    candidate_links: tuple[CandidateSemanticLink, ...]
    uncertain_review_events: tuple[SemanticEvent, ...]
    excluded_replays: tuple[SemanticEvent, ...]
    shortage_notice: str | None
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SemanticRunResult:
    run: AnalysisRun
    outcome: SelectionOutcome


def validate_highlight_request(
    registry: SportRegistry,
    request: HighlightRequest,
    participants: Sequence[Participant] = (),
    *,
    require_automatic_detector: bool = False,
) -> RequestValidationResult:
    """Validate sport, mode, capabilities, subject/participant resolution, and mode options."""
    errors: list[str] = []
    warnings: list[str] = []

    sport = registry.get_sport(request.sport_id)
    if sport is None:
        return RequestValidationResult(
            is_valid=False,
            errors=(f"Unsupported sport '{request.sport_id}' is not registered in this version.",),
            warnings=(),
            cleaned_options={},
            capability_assessment=None,
        )

    mode = registry.get_mode(request.mode_id)
    if mode is None or mode.sport_id != sport.sport_id:
        return RequestValidationResult(
            is_valid=False,
            errors=(f"Unsupported highlight mode '{request.mode_id}' for sport '{sport.display_name}'.",),
            warnings=(),
            cleaned_options={},
            capability_assessment=registry.assess_mode(request.mode_id),
        )

    assessment = registry.assess_mode(mode.mode_id)
    if require_automatic_detector and not assessment.automatic_analysis_enabled:
        errors.extend(
            assessment.missing_required_reasons
            or (f"Automatic analysis is unavailable for mode '{mode.display_name}'.",)
        )

    if request.subject_type not in mode.allowed_subject_types:
        allowed_labels = ", ".join(item.value for item in mode.allowed_subject_types)
        errors.append(
            f"Subject type '{request.subject_type.value}' is not supported by mode '{mode.display_name}' "
            f"(allowed: {allowed_labels})."
        )

    if request.participant_role and request.participant_role not in mode.allowed_participant_roles:
        errors.append(
            f"Participant role '{request.participant_role}' is not allowed for mode '{mode.display_name}'."
        )

    if request.subject_type is not SubjectType.ALL:
        if not request.participant_id:
            errors.append(
                f"Select or assign a specific {request.subject_type.value} before running '{mode.display_name}'. "
                "Specific subject filters are never silently reset to All."
            )
        else:
            part_by_id = {p.participant_id: p for p in participants}
            target = part_by_id.get(request.participant_id)
            if target is None:
                errors.append(
                    f"Selected participant '{request.participant_id}' could not be resolved in this project. "
                    "Assign or confirm the participant identity before generating."
                )
            elif target.sport_id != sport.sport_id:
                errors.append(
                    f"Participant '{target.label}' belongs to sport '{target.sport_id}', not '{sport.sport_id}'."
                )
            elif target.participant_type.value != request.subject_type.value:
                errors.append(
                    f"Participant '{target.label}' is a {target.participant_type.value}, "
                    f"not a {request.subject_type.value}."
                )
    elif request.participant_id:
        warnings.append("Subject filter is set to All; specific participant_id is ignored.")

    cleaned_options, option_errors = registry.validate_mode_options(mode.mode_id, request.mode_options)
    errors.extend(option_errors)
    warnings.extend(assessment.optional_limitations)

    return RequestValidationResult(
        is_valid=len(errors) == 0,
        errors=tuple(errors),
        warnings=tuple(warnings),
        cleaned_options=cleaned_options,
        capability_assessment=assessment,
    )


def select_and_build_candidates(
    registry: SportRegistry,
    request: HighlightRequest,
    events: Sequence[SemanticEvent],
    context_segments: Sequence[TemporalEventSegment],
    participants: Sequence[Participant],
    *,
    source_duration_ms: int,
    run_id: str,
    min_association_confidence: float = 0.60,
) -> SelectionOutcome:
    """Deterministically filter, deduplicate, rank, and build HighlightCandidates from SemanticEvents."""
    if source_duration_ms <= 0:
        raise AnalysisError("Source duration must be positive to construct semantic highlight candidates.")

    validation = validate_highlight_request(
        registry,
        request,
        participants,
        require_automatic_detector=False,
    )
    if not validation.is_valid:
        raise AnalysisError(" ".join(validation.errors))

    mode = registry.get_mode(request.mode_id)
    assert mode is not None
    legacy_sport = registry.resolve_legacy_sport(request.sport_id)
    options = validation.cleaned_options
    warnings: list[str] = list(validation.warnings)

    part_by_id = {p.participant_id: p for p in participants}
    target_participant = part_by_id.get(request.participant_id) if request.participant_id else None
    target_member_ids = _expand_participant_ids(target_participant)
    target_role = request.participant_role or mode.default_participant_role
    context_by_id = {seg.segment_id: seg for seg in context_segments if seg.source_id == request.source_id}

    # Step 1: Qualifying event type & mode-specific semantic filters
    type_matched: list[SemanticEvent] = []
    for ev in events:
        if ev.source_id != request.source_id or ev.sport_id != request.sport_id:
            continue
        if ev.review_status is EventReviewStatus.REJECTED:
            continue
        if ev.event_type not in mode.qualifying_event_types:
            continue
        if ev.end_ms > source_duration_ms:
            warnings.append(
                f"Skipped event {ev.event_id[:8]} because its end time ({ev.end_ms} ms) exceeds source duration."
            )
            continue
        # Defense mode requires real defensive evidence — never accept unsupported generic events
        if mode.mode_id == "badminton.defense" and not ev.evidence:
            warnings.append(
                f"Excluded event {ev.event_id[:8]} from Defense highlights because no defensive evidence is recorded."
            )
            continue
        # Rally mode duration & partial completeness rules
        if mode.mode_id == "badminton.rally":
            min_dur_ms = int(options.get("min_rally_duration_s", 1)) * 1_000
            include_partial = bool(options.get("include_partial_rallies", False))
            seg_completeness = _effective_completeness(ev, context_by_id)
            if seg_completeness is not SegmentCompleteness.COMPLETE and not include_partial:
                continue
            c_start, c_end = _derive_clip_bounds(mode, ev, context_by_id, options, source_duration_ms)
            if (c_end - c_start) < min_dur_ms:
                continue
        type_matched.append(ev)

    # Step 2: Broadcast replay deduplication via duplicate_group_id / is_replay
    deduplicate = bool(options.get("deduplicate_replays", True))
    deduped, excluded_replays = _deduplicate_replays(type_matched) if deduplicate else (type_matched, [])

    # Step 3: Strict participant / role attribution filtering
    qualifying: list[tuple[SemanticEvent, float | None, str]] = []
    uncertain_review: list[SemanticEvent] = []

    for ev in deduped:
        if request.subject_type is SubjectType.ALL:
            assoc_conf = _best_association_confidence(ev, target_role)
            qualifying.append((ev, assoc_conf, "All eligible participants"))
            continue

        match_state, assoc_conf, match_note = _evaluate_participant_match(
            ev,
            target_member_ids=target_member_ids,
            target_role=target_role,
            mode=mode,
            min_association_confidence=min_association_confidence,
        )
        if match_state == "matched":
            qualifying.append((ev, assoc_conf, match_note))
        elif match_state == "uncertain":
            uncertain_review.append(ev)
        # "excluded" (e.g., confirmed opponent-only smash) is dropped strictly

    # Step 4: Editorial ranking (kept explicitly separate from detection & association confidences)
    scored_entries: list[tuple[float, int, SemanticEvent, float | None, str, int, int, SegmentCompleteness]] = []
    for ev, assoc_conf, match_note in qualifying:
        start_ms, end_ms = _derive_clip_bounds(mode, ev, context_by_id, options, source_duration_ms)
        if end_ms <= start_ms:
            continue
        completeness = _effective_completeness(ev, context_by_id)
        if (
            mode.clip_context_policy.preserve_context_segment
            and request.target_duration_ms is not None
            and (end_ms - start_ms) > request.target_duration_ms
        ):
            warnings.append(
                f"Event {ev.event_id[:8]} ({(end_ms - start_ms) / 1000:.1f}s) exceeds target duration "
                f"({request.target_duration_ms / 1000:.1f}s); full rally bounds were preserved without chopping."
            )
        rank_score = _compute_editorial_rank_score(mode, ev, end_ms - start_ms, completeness)
        scored_entries.append((rank_score, start_ms, ev, assoc_conf, match_note, start_ms, end_ms, completeness))

    ordering_opt = str(options.get("clip_ordering", request.ordering.value))
    if ordering_opt == ClipOrdering.CHRONOLOGICAL.value:
        scored_entries.sort(key=lambda item: (item[1], -item[0], item[2].event_id))
    else:
        scored_entries.sort(key=lambda item: (-item[0], item[1], item[2].event_id))

    if request.desired_count is not None and len(scored_entries) > request.desired_count:
        scored_entries = scored_entries[: request.desired_count]

    # Step 5: Honest shortage disclosure (never pad with unrelated clips!)
    shortage_notice: str | None = None
    if request.desired_count is not None and len(scored_entries) < request.desired_count:
        shortage_notice = (
            f"Requested {request.desired_count} qualifying highlight(s) for '{mode.display_name}', "
            f"but only {len(scored_entries)} met the criteria. Unrelated footage was not added."
        )
    elif not scored_entries:
        if uncertain_review:
            shortage_notice = (
                f"0 confirmed events matched '{mode.display_name}' for the selected subject, "
                f"but {len(uncertain_review)} event(s) with uncertain/unknown identity are waiting in review."
            )
        else:
            shortage_notice = (
                f"No qualifying events matched '{mode.display_name}'. "
                "Adjust filters or tag events manually for review."
            )

    # Step 6: Build backward-compatible HighlightCandidates + CandidateSemanticLinks
    now = datetime.now(timezone.utc).isoformat()
    candidates: list[HighlightCandidate] = []
    links: list[CandidateSemanticLink] = []

    for rank_score, _s, ev, assoc_conf, match_note, start_ms, end_ms, completeness in scored_entries:
        cand_id = uuid.uuid4().hex
        part_ids = tuple(
            sorted({ref.participant_id for ref in ev.participant_roles if ref.participant_id})
        )
        provenance_str = _candidate_provenance_label(ev)
        comp_note = ""
        if completeness is SegmentCompleteness.PARTIAL:
            comp_note = " [Partial rally excerpt — not a complete rally]"
        elif completeness is SegmentCompleteness.AMBIGUOUS:
            comp_note = " [Ambiguous boundary — verify in preview]"

        explanation = (
            f"{mode.display_name} · {match_note} · {provenance_str} provenance"
            f"{comp_note}."
        )
        if ev.outcome_label:
            explanation += f" Outcome: {ev.outcome_label}."
        if mode.mode_id == "badminton.rally" and request.subject_type is not SubjectType.ALL:
            explanation += " Subject involvement only (rally winner is not inferred)."

        signal_evidence = _to_signal_evidence(ev, mode, completeness)
        conf_label = _confidence_display_label(ev, completeness)
        notes = ev.notes.strip()
        if comp_note:
            notes = f"{notes}\n{comp_note.strip()}".strip() if notes else comp_note.strip()

        candidate = HighlightCandidate(
            candidate_id=cand_id,
            run_id=run_id,
            source_id=request.source_id,
            start_ms=start_ms,
            end_ms=end_ms,
            sport=legacy_sport,
            overall_score=round(rank_score, 2),
            confidence_label=conf_label,
            evidence=signal_evidence,
            detector_versions={
                "semantic_selector": "v1.2",
                "mode_id": mode.mode_id,
                "event_detector": ev.detector_version,
            },
            status=CandidateStatus.ACCEPTED if ev.review_status is EventReviewStatus.CONFIRMED else CandidateStatus.PROPOSED,
            user_notes=notes,
            created_at=now,
            sport_id=request.sport_id,
            mode_id=mode.mode_id,
            request_id=request.request_id,
            linked_event_ids=(ev.event_id,),
            linked_context_ids=ev.context_segment_ids,
            participant_ids=part_ids,
            detection_confidence=ev.detection_confidence,
            association_confidence=assoc_conf,
            provenance=provenance_str,
            duplicate_group_id=ev.duplicate_group_id,
            selection_explanation=explanation,
        )
        candidate.validate_duration(source_duration_ms)
        candidates.append(candidate)
        links.append(
            CandidateSemanticLink(
                candidate_id=cand_id,
                sport_id=request.sport_id,
                mode_id=mode.mode_id,
                request_id=request.request_id,
                linked_event_ids=(ev.event_id,),
                linked_context_ids=ev.context_segment_ids,
                participant_ids=part_ids,
                detection_confidence=ev.detection_confidence,
                association_confidence=assoc_conf,
                provenance=provenance_str,
                duplicate_group_id=ev.duplicate_group_id,
                completeness=completeness,
                selection_explanation=explanation,
            )
        )

    return SelectionOutcome(
        request=request,
        candidates=tuple(candidates),
        candidate_links=tuple(links),
        uncertain_review_events=tuple(uncertain_review),
        excluded_replays=tuple(excluded_replays),
        shortage_notice=shortage_notice,
        warnings=tuple(warnings),
    )


def persist_semantic_selection_run(
    project_repository: ProjectRepository,
    registry: SportRegistry,
    source: MediaSource,
    request: HighlightRequest,
    *,
    min_association_confidence: float = 0.60,
) -> SemanticRunResult:
    """Generate and persist a non-destructive semantic candidate run from stored SemanticEvents.

    Prior accepted and edited candidates in earlier runs remain completely preserved (Spec §4.3).
    """
    if source.metadata is None:
        raise AnalysisError("Source metadata is missing. Re-import this local video first.")

    sem_repo = SemanticHighlightRepository(project_repository)
    events = sem_repo.list_events(source.source_id, sport_id=request.sport_id)
    contexts = sem_repo.list_context_segments(source.source_id, sport_id=request.sport_id)
    participants = sem_repo.list_participants(sport_id=request.sport_id, source_id=source.source_id)

    run_id = uuid.uuid4().hex
    outcome = select_and_build_candidates(
        registry,
        request,
        events,
        contexts,
        participants,
        source_duration_ms=source.metadata.duration_ms,
        run_id=run_id,
        min_association_confidence=min_association_confidence,
    )

    legacy_sport = registry.resolve_legacy_sport(request.sport_id)
    try:
        sens = Sensitivity(request.sensitivity)
    except ValueError:
        sens = Sensitivity.BALANCED
    run = AnalysisRun(
        run_id=run_id,
        source_id=source.source_id,
        sport=legacy_sport,
        sensitivity=sens,
        source_duration_ms=source.metadata.duration_ms,
        configuration={
            "kind": "semantic-selection",
            "sport_id": request.sport_id,
            "mode_id": request.mode_id,
            "request_id": request.request_id,
            "subject_type": request.subject_type.value,
            "participant_id": request.participant_id,
            "participant_role": request.participant_role,
            "mode_options": dict(request.mode_options),
            "score_interpretation": "editorial ranking aid, not calibrated probability",
        },
        detector_versions={"semantic_selector": "v1.2", "mode_id": request.mode_id},
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    AnalysisRepository(project_repository).save_run_and_candidates(run, list(outcome.candidates))
    sem_repo.save_request(replace(request, analysis_run_ids=(*request.analysis_run_ids, run_id)))
    sem_repo.save_candidate_links(outcome.candidate_links)
    return SemanticRunResult(run=run, outcome=outcome)


def _expand_participant_ids(participant: Participant | None) -> set[str]:
    if participant is None:
        return set()
    ids = {participant.participant_id}
    ids.update(participant.member_participant_ids)
    return ids


def _deduplicate_replays(events: Sequence[SemanticEvent]) -> tuple[list[SemanticEvent], list[SemanticEvent]]:
    grouped: dict[str, list[SemanticEvent]] = {}
    ungrouped: list[SemanticEvent] = []
    excluded: list[SemanticEvent] = []

    for ev in events:
        if ev.duplicate_group_id:
            grouped.setdefault(ev.duplicate_group_id, []).append(ev)
        elif ev.is_replay:
            excluded.append(ev)
        else:
            ungrouped.append(ev)

    kept: list[SemanticEvent] = list(ungrouped)
    for _group_id, members in grouped.items():
        # Prefer live (non-replay), then confirmed/corrected, then higher detection confidence, then earliest start
        ordered = sorted(
            members,
            key=lambda e: (
                1 if e.is_replay else 0,
                0 if e.review_status in {EventReviewStatus.CONFIRMED, EventReviewStatus.CORRECTED} else 1,
                -(e.detection_confidence if e.detection_confidence is not None else 0.5),
                e.start_ms,
                e.event_id,
            ),
        )
        primary = ordered[0]
        if primary.is_replay:
            # All items in this group are replays — exclude from live event count
            excluded.extend(ordered)
        else:
            kept.append(primary)
            excluded.extend(ordered[1:])

    return kept, excluded


def _evaluate_participant_match(
    event: SemanticEvent,
    *,
    target_member_ids: set[str],
    target_role: str,
    mode: HighlightModeDescriptor,
    min_association_confidence: float,
) -> tuple[str, float | None, str]:
    """Return ('matched' | 'uncertain' | 'excluded', association_confidence, explanation)."""
    if not event.participant_roles:
        return "uncertain", None, "Unknown participant identity"

    role_matches: list[ParticipantRoleRef] = []
    for ref in event.participant_roles:
        if target_role == "involved":
            role_matches.append(ref)
        elif ref.role == target_role:
            role_matches.append(ref)

    if not role_matches:
        # E.g. in Smash mode targeting 'actor', the event only lists another role — check if unknown
        if any(ref.participant_id is None for ref in event.participant_roles):
            return "uncertain", None, f"Uncertain {target_role} identity"
        return "excluded", None, f"Event has no matching '{target_role}' attribution"

    # First check direct confirmed/confident match to target participant
    for ref in role_matches:
        if ref.participant_id in target_member_ids:
            if ref.identity_provenance in {IdentityProvenance.USER_ASSIGNED, IdentityProvenance.USER_CONFIRMED}:
                return "matched", ref.association_confidence, f"Verified {ref.role} attribution"
            if ref.association_confidence is not None and ref.association_confidence >= min_association_confidence:
                return "matched", ref.association_confidence, f"Confident {ref.role} attribution ({ref.association_confidence:.0%})"
            return "uncertain", ref.association_confidence, f"Low-confidence {ref.role} attribution"

    # If any candidate ref in the target role has unknown identity, hold for uncertain review
    if any(ref.participant_id is None or ref.identity_provenance is IdentityProvenance.UNKNOWN for ref in role_matches):
        return "uncertain", None, f"Unknown {target_role} identity"

    # Explicitly attributed to a DIFFERENT identified player (e.g., opponent-only smash)
    return "excluded", None, f"Attributed to a different participant in role '{target_role}'"


def _best_association_confidence(event: SemanticEvent, target_role: str) -> float | None:
    vals = [
        ref.association_confidence
        for ref in event.participant_roles
        if ref.association_confidence is not None and (target_role == "involved" or ref.role == target_role)
    ]
    return max(vals) if vals else None


def _effective_completeness(
    event: SemanticEvent,
    context_by_id: dict[str, TemporalEventSegment],
) -> SegmentCompleteness:
    if event.completeness is not SegmentCompleteness.COMPLETE:
        return event.completeness
    for cid in event.context_segment_ids:
        seg = context_by_id.get(cid)
        if seg is not None and seg.completeness is not SegmentCompleteness.COMPLETE:
            return seg.completeness
    return SegmentCompleteness.COMPLETE


def _derive_clip_bounds(
    mode: HighlightModeDescriptor,
    event: SemanticEvent,
    context_by_id: dict[str, TemporalEventSegment],
    options: dict[str, Any],
    source_duration_ms: int,
) -> tuple[int, int]:
    policy = mode.clip_context_policy
    linked_contexts = [context_by_id[cid] for cid in event.context_segment_ids if cid in context_by_id]

    if mode.mode_id == "badminton.smash":
        pre_ms = int(options.get("setup_context_ms", policy.default_pre_roll_ms))
        post_ms = int(options.get("outcome_context_ms", policy.default_post_roll_ms))
        start_ms = max(0, event.start_ms - pre_ms)
        end_ms = min(source_duration_ms, event.end_ms + post_ms)
        return start_ms, end_ms

    if mode.mode_id == "badminton.defense":
        prefer_full = bool(options.get("prefer_full_rally_context", True))
        if prefer_full and linked_contexts:
            start_ms = max(0, min(seg.start_ms for seg in linked_contexts))
            end_ms = min(source_duration_ms, max(seg.end_ms for seg in linked_contexts))
            return start_ms, end_ms
        lead_ms = int(options.get("incoming_attack_lead_ms", policy.default_pre_roll_ms))
        start_ms = max(0, event.start_ms - lead_ms)
        end_ms = min(source_duration_ms, event.end_ms + policy.default_post_roll_ms)
        return start_ms, end_ms

    if policy.preserve_context_segment and linked_contexts:
        start_ms = max(0, min(seg.start_ms for seg in linked_contexts))
        end_ms = min(source_duration_ms, max(seg.end_ms for seg in linked_contexts))
        return start_ms, end_ms

    start_ms = max(0, event.start_ms - policy.default_pre_roll_ms)
    end_ms = min(source_duration_ms, event.end_ms + policy.default_post_roll_ms)
    return start_ms, end_ms


def _compute_editorial_rank_score(
    mode: HighlightModeDescriptor,
    event: SemanticEvent,
    clip_duration_ms: int,
    completeness: SegmentCompleteness,
) -> float:
    """Deterministic editorial ranking aid (0–100), explicitly NOT a probability."""
    base = 55.0
    if event.provenance is EvidenceProvenance.MANUAL:
        base += 15.0
    if event.review_status in {EventReviewStatus.CONFIRMED, EventReviewStatus.CORRECTED}:
        base += 10.0
    if event.detection_confidence is not None:
        base += event.detection_confidence * 15.0
    if mode.mode_id == "badminton.rally":
        # Longer sustained rallies rank higher up to +15 points
        base += min(15.0, (clip_duration_ms / 1_000.0) * 0.8)
    else:
        base += min(10.0, len(event.evidence) * 3.5)
    if completeness is not SegmentCompleteness.COMPLETE:
        base -= 8.0
    return max(0.0, min(100.0, base))


def _candidate_provenance_label(event: SemanticEvent) -> str:
    if event.provenance is EvidenceProvenance.MANUAL:
        return "manual"
    if event.provenance is EvidenceProvenance.OBSERVED:
        return "automatic"
    return "inferred"


def _confidence_display_label(event: SemanticEvent, completeness: SegmentCompleteness) -> str:
    prefix = (
        "Manual semantic tag"
        if event.provenance is EvidenceProvenance.MANUAL
        else (
            f"Detector {event.detection_confidence:.0%}"
            if event.detection_confidence is not None
            else "Semantic event"
        )
    )
    if completeness is SegmentCompleteness.PARTIAL:
        return f"{prefix} (partial)"
    if completeness is SegmentCompleteness.AMBIGUOUS:
        return f"{prefix} (ambiguous)"
    return prefix


def _to_signal_evidence(
    event: SemanticEvent,
    mode: HighlightModeDescriptor,
    completeness: SegmentCompleteness,
) -> tuple[SignalEvidence, ...]:
    items: list[SignalEvidence] = []
    for ev in event.evidence:
        val = ev.measurement if (ev.measurement is not None and 0.0 <= ev.measurement <= 1.0) else None
        items.append(
            SignalEvidence(
                name=ev.signal_id,
                value=val,
                explanation=f"[{ev.provenance.value}] {ev.explanation}",
            )
        )
    if not items:
        items.append(
            SignalEvidence(
                name=event.event_type,
                value=event.detection_confidence,
                explanation=f"Selected for {mode.display_name} ({event.provenance.value}, {completeness.value}).",
            )
        )
    return tuple(items)
