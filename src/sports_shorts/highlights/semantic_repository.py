"""Atomic, backward-compatible sidecar persistence for V1.2 semantic highlights.

Stores participants, associations, temporal context segments, semantic events,
highlight requests, candidate semantic links, analysis cache entries, and
separate generation UI state in `<project>/semantic_highlights.json`.

Preserves SQLite `SCHEMA_VERSION == 3` completely untouched so older V1/V1.1
projects load without altering accepted intervals, styles, or output history,
and creates a `.bak` rollback copy before every overwrite or schema migration.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sports_shorts.core.errors import AnalysisError
from sports_shorts.highlights.models import HighlightCandidate
from sports_shorts.highlights.semantic_models import (
    SEMANTIC_SCHEMA_VERSION,
    CandidateSemanticLink,
    GenerationUiState,
    HighlightRequest,
    Participant,
    ParticipantAssociation,
    SemanticCacheEntry,
    SemanticEvent,
    TemporalEventSegment,
)
from sports_shorts.projects.repository import ProjectRepository


@dataclass(frozen=True, slots=True)
class SemanticProjectStore:
    schema_version: int = SEMANTIC_SCHEMA_VERSION
    participants: tuple[Participant, ...] = ()
    associations: tuple[ParticipantAssociation, ...] = ()
    context_segments: tuple[TemporalEventSegment, ...] = ()
    semantic_events: tuple[SemanticEvent, ...] = ()
    requests: tuple[HighlightRequest, ...] = ()
    candidate_links: tuple[CandidateSemanticLink, ...] = ()
    cache_entries: tuple[SemanticCacheEntry, ...] = ()
    generation_state: GenerationUiState | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "participants": [item.to_dict() for item in self.participants],
            "associations": [item.to_dict() for item in self.associations],
            "context_segments": [item.to_dict() for item in self.context_segments],
            "semantic_events": [item.to_dict() for item in self.semantic_events],
            "requests": [item.to_dict() for item in self.requests],
            "candidate_links": [item.to_dict() for item in self.candidate_links],
            "cache_entries": [item.to_dict() for item in self.cache_entries],
            "generation_state": self.generation_state.to_dict() if self.generation_state else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SemanticProjectStore:
        version = int(data.get("schema_version", 0))
        if version > SEMANTIC_SCHEMA_VERSION:
            raise AnalysisError(
                f"Project semantic highlights file uses unsupported schema version {version} "
                f"(max supported: {SEMANTIC_SCHEMA_VERSION})."
            )
        # v0 -> v1 migration hook (safe default coercion when earlier pre-versioned dict is read)
        migrated_version = SEMANTIC_SCHEMA_VERSION if version <= 0 else version
        raw_gen = data.get("generation_state")
        return cls(
            schema_version=migrated_version,
            participants=tuple(Participant.from_dict(item) for item in data.get("participants", ())),
            associations=tuple(ParticipantAssociation.from_dict(item) for item in data.get("associations", ())),
            context_segments=tuple(TemporalEventSegment.from_dict(item) for item in data.get("context_segments", ())),
            semantic_events=tuple(SemanticEvent.from_dict(item) for item in data.get("semantic_events", ())),
            requests=tuple(HighlightRequest.from_dict(item) for item in data.get("requests", ())),
            candidate_links=tuple(CandidateSemanticLink.from_dict(item) for item in data.get("candidate_links", ())),
            cache_entries=tuple(SemanticCacheEntry.from_dict(item) for item in data.get("cache_entries", ())),
            generation_state=GenerationUiState.from_dict(raw_gen) if isinstance(raw_gen, dict) else None,
        )


class SemanticHighlightRepository:
    """Atomic JSON sidecar repository with backup/rollback and targeted cache invalidation."""

    def __init__(self, project_repository: ProjectRepository) -> None:
        self.project_id = project_repository.project.project_id
        self.project_dir = project_repository.project.location
        self.store_path = self.project_dir / "semantic_highlights.json"
        self.backup_path = self.project_dir / "semantic_highlights.json.bak"

    def exists(self) -> bool:
        return self.store_path.is_file()

    def load(self) -> SemanticProjectStore:
        """Load semantic records; returns an empty store for older V1/V1.1 projects without sidecars."""
        if not self.store_path.is_file():
            return SemanticProjectStore()
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise AnalysisError("Semantic highlights storage file is malformed.")
            return SemanticProjectStore.from_dict(raw)
        except AnalysisError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise AnalysisError(f"Could not read project semantic highlights: {exc}") from exc

    def save(self, store: SemanticProjectStore) -> Path:
        """Atomically persist the semantic store, keeping a rollback `.bak` of the previous file."""
        payload = json.dumps(store.to_dict(), ensure_ascii=False, indent=2) + "\n"
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            if self.store_path.is_file():
                shutil.copy2(self.store_path, self.backup_path)
            fd, tmp_name = tempfile.mkstemp(prefix=".semantic_hl_", suffix=".tmp", dir=self.store_path.parent)
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                os.replace(tmp_path, self.store_path)
            finally:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
        except OSError as exc:
            raise AnalysisError(f"Could not save project semantic highlights: {exc}") from exc
        return self.store_path

    def rollback_from_backup(self) -> bool:
        """Restore the previous semantic_highlights.json snapshot from `.bak` if available."""
        if not self.backup_path.is_file():
            return False
        shutil.copy2(self.backup_path, self.store_path)
        return True

    # ------------------------------------------------------------------
    # Participants
    # ------------------------------------------------------------------
    def list_participants(
        self,
        *,
        sport_id: str | None = None,
        source_id: str | None = None,
    ) -> list[Participant]:
        store = self.load()
        result: list[Participant] = []
        for item in store.participants:
            if sport_id is not None and item.sport_id != sport_id:
                continue
            if source_id is not None and item.source_id is not None and item.source_id != source_id:
                continue
            result.append(item)
        return result

    def upsert_participant(self, participant: Participant) -> Participant:
        store = self.load()
        by_id = {item.participant_id: item for item in store.participants}
        changed_existing = participant.participant_id in by_id and by_id[participant.participant_id] != participant
        by_id[participant.participant_id] = participant
        updated = replace(store, participants=tuple(by_id.values()))
        if changed_existing:
            updated = _mark_participant_cache_stale(
                updated,
                participant.participant_id,
                reason=f"Participant '{participant.label}' identity was updated by the user.",
            )
        self.save(updated)
        return participant

    def delete_participant(self, participant_id: str) -> bool:
        store = self.load()
        kept = tuple(item for item in store.participants if item.participant_id != participant_id)
        if len(kept) == len(store.participants):
            return False
        updated = _mark_participant_cache_stale(
            replace(store, participants=kept),
            participant_id,
            reason=f"Participant '{participant_id}' was removed.",
        )
        self.save(updated)
        return True

    # ------------------------------------------------------------------
    # Participant associations (track -> participant)
    # ------------------------------------------------------------------
    def list_associations(self, source_id: str) -> list[ParticipantAssociation]:
        return [a for a in self.load().associations if a.source_id == source_id]

    def upsert_association(self, association: ParticipantAssociation) -> ParticipantAssociation:
        store = self.load()
        by_id = {item.association_id: item for item in store.associations}
        by_id[association.association_id] = association
        # User identity corrections invalidate ONLY attribution/selection caches, not unrelated frame/rally analysis
        updated_cache: list[SemanticCacheEntry] = []
        for entry in store.cache_entries:
            if (
                entry.source_id == association.source_id
                and (
                    association.association_id in entry.produced_association_ids
                    or "identity" in entry.capability_id
                    or "tracking" in entry.capability_id
                )
            ):
                updated_cache.append(
                    replace(
                        entry,
                        stale=True,
                        stale_reason="Participant association was corrected by the user.",
                    )
                )
            else:
                updated_cache.append(entry)
        self.save(
            replace(
                store,
                associations=tuple(by_id.values()),
                cache_entries=tuple(updated_cache),
            )
        )
        return association

    # ------------------------------------------------------------------
    # Temporal context segments & semantic events
    # ------------------------------------------------------------------
    def list_context_segments(self, source_id: str, *, sport_id: str | None = None) -> list[TemporalEventSegment]:
        return [
            seg
            for seg in self.load().context_segments
            if seg.source_id == source_id and (sport_id is None or seg.sport_id == sport_id)
        ]

    def upsert_context_segment(self, segment: TemporalEventSegment) -> TemporalEventSegment:
        store = self.load()
        by_id = {item.segment_id: item for item in store.context_segments}
        by_id[segment.segment_id] = segment
        self.save(replace(store, context_segments=tuple(by_id.values())))
        return segment

    def list_events(self, source_id: str, *, sport_id: str | None = None) -> list[SemanticEvent]:
        return [
            ev
            for ev in self.load().semantic_events
            if ev.source_id == source_id and (sport_id is None or ev.sport_id == sport_id)
        ]

    def upsert_event(self, event: SemanticEvent) -> SemanticEvent:
        store = self.load()
        by_id = {item.event_id: item for item in store.semantic_events}
        by_id[event.event_id] = event
        self.save(replace(store, semantic_events=tuple(by_id.values())))
        return event

    def delete_event(self, event_id: str) -> bool:
        store = self.load()
        kept = tuple(item for item in store.semantic_events if item.event_id != event_id)
        if len(kept) == len(store.semantic_events):
            return False
        self.save(replace(store, semantic_events=kept))
        return True

    # ------------------------------------------------------------------
    # HighlightRequests & CandidateSemanticLinks
    # ------------------------------------------------------------------
    def save_request(self, request: HighlightRequest) -> HighlightRequest:
        store = self.load()
        by_id = {item.request_id: item for item in store.requests}
        by_id[request.request_id] = request
        self.save(replace(store, requests=tuple(by_id.values())))
        return request

    def get_request(self, request_id: str) -> HighlightRequest | None:
        for req in self.load().requests:
            if req.request_id == request_id:
                return req
        return None

    def save_candidate_links(self, links: list[CandidateSemanticLink] | tuple[CandidateSemanticLink, ...]) -> None:
        if not links:
            return
        store = self.load()
        by_id = {item.candidate_id: item for item in store.candidate_links}
        for link in links:
            by_id[link.candidate_id] = link
        self.save(replace(store, candidate_links=tuple(by_id.values())))

    def hydrate_candidates(
        self,
        candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
    ) -> list[HighlightCandidate]:
        """Attach persisted V1.2 semantic provenance onto SQLite-loaded HighlightCandidates."""
        if not candidates or not self.exists():
            return list(candidates)
        links_by_id = {item.candidate_id: item for item in self.load().candidate_links}
        hydrated: list[HighlightCandidate] = []
        for cand in candidates:
            link = links_by_id.get(cand.candidate_id)
            if link is None:
                hydrated.append(cand)
            else:
                hydrated.append(
                    replace(
                        cand,
                        sport_id=link.sport_id,
                        mode_id=link.mode_id,
                        request_id=link.request_id,
                        linked_event_ids=link.linked_event_ids,
                        linked_context_ids=link.linked_context_ids,
                        participant_ids=link.participant_ids,
                        detection_confidence=link.detection_confidence,
                        association_confidence=link.association_confidence,
                        provenance=link.provenance,
                        duplicate_group_id=link.duplicate_group_id,
                        selection_explanation=link.selection_explanation,
                    )
                )
        return hydrated

    # ------------------------------------------------------------------
    # Analysis Cache Reuse & Targeted Invalidation (Spec §5.1)
    # ------------------------------------------------------------------
    def record_cache_entry(self, entry: SemanticCacheEntry) -> SemanticCacheEntry:
        store = self.load()
        by_key = {item.cache_key: item for item in store.cache_entries}
        by_key[entry.cache_key] = entry
        self.save(replace(store, cache_entries=tuple(by_key.values())))
        return entry

    def find_reusable_cache(
        self,
        *,
        source_id: str,
        source_fingerprint: str,
        sport_id: str,
        capability_id: str,
        detector_version: str,
        preprocessing_signature: str,
    ) -> SemanticCacheEntry | None:
        """Return a valid, non-stale cached detector artifact matching source & detector config.

        Style, output resolution, target duration, and subject filter changes do NOT alter
        these cache keys, so compatible analysis artifacts are reused automatically.
        """
        for entry in self.load().cache_entries:
            if (
                not entry.stale
                and entry.source_id == source_id
                and entry.source_fingerprint == source_fingerprint
                and entry.sport_id == sport_id
                and entry.capability_id == capability_id
                and entry.detector_version == detector_version
                and entry.preprocessing_signature == preprocessing_signature
            ):
                return entry
        return None

    def plan_missing_capabilities(
        self,
        *,
        source_id: str,
        source_fingerprint: str,
        sport_id: str,
        required_capability_versions: dict[str, tuple[str, str]],
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Given `{capability_id: (detector_version, preprocessing_sig)}`, return `(reused_ids, missing_ids)`."""
        reused: list[str] = []
        missing: list[str] = []
        for cap_id, (version, prep_sig) in required_capability_versions.items():
            found = self.find_reusable_cache(
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                sport_id=sport_id,
                capability_id=cap_id,
                detector_version=version,
                preprocessing_signature=prep_sig,
            )
            if found is not None:
                reused.append(cap_id)
            else:
                missing.append(cap_id)
        return tuple(reused), tuple(missing)

    def invalidate_source_fingerprint(self, source_id: str, new_fingerprint: str) -> int:
        """Mark cached detector entries stale when source media bytes change."""
        store = self.load()
        changed = 0
        updated: list[SemanticCacheEntry] = []
        for entry in store.cache_entries:
            if entry.source_id == source_id and entry.source_fingerprint != new_fingerprint and not entry.stale:
                changed += 1
                updated.append(
                    replace(
                        entry,
                        stale=True,
                        stale_reason="Source media fingerprint changed.",
                    )
                )
            else:
                updated.append(entry)
        if changed:
            self.save(replace(store, cache_entries=tuple(updated)))
        return changed

    # ------------------------------------------------------------------
    # Generation UI State (persisted separately from Style settings, Spec §6.2)
    # ------------------------------------------------------------------
    def load_generation_state(self) -> GenerationUiState | None:
        return self.load().generation_state

    def save_generation_state(self, state: GenerationUiState) -> None:
        store = self.load()
        self.save(replace(store, generation_state=state))


def _mark_participant_cache_stale(
    store: SemanticProjectStore,
    participant_id: str,
    *,
    reason: str,
) -> SemanticProjectStore:
    """Invalidate ONLY attribution/tracking caches affected by a participant change.

    Unrelated frame analysis or rally segmentation caches remain valid (Spec §5.1).
    """
    affected_assoc_ids = {
        a.association_id for a in store.associations if a.participant_id == participant_id
    }
    updated_cache: list[SemanticCacheEntry] = []
    for entry in store.cache_entries:
        touches_identity = (
            "identity" in entry.capability_id
            or "tracking" in entry.capability_id
            or bool(affected_assoc_ids.intersection(entry.produced_association_ids))
        )
        if touches_identity and not entry.stale:
            updated_cache.append(replace(entry, stale=True, stale_reason=reason))
        else:
            updated_cache.append(entry)
    return replace(store, cache_entries=tuple(updated_cache))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
