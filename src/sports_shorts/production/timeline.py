"""Multi-segment timeline model, undo/redo history, and non-destructive revision storage."""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from sports_shorts.clips.models import ClipSegment, RenderConfig, ShortComposition
from sports_shorts.composition.models import (
    AspectRatio,
    BackgroundStyle,
    CompositionConfig,
    CropKeyframe,
    FallbackBehavior,
    FramingMode,
    NormalizedRect,
)
from sports_shorts.core.errors import ProductionError
from sports_shorts.editing.models import EditPlan
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import MediaSource
from sports_shorts.production.naming import DEFAULT_NAMING_TEMPLATE, validate_naming_template
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.styles.applicator import AppliedStyleResult, apply_style_to_configs
from sports_shorts.styles.models import StyleProfile

TIMELINE_SCHEMA_VERSION = 1
MIN_SEGMENT_MS = 300
SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")


@dataclass(frozen=True, slots=True)
class TimelineSegment:
    segment_id: str
    source_id: str
    source_start_ms: int
    source_end_ms: int
    linked_candidate_id: str | None = None
    linked_candidate_ids: tuple[str, ...] = ()
    effects_enabled: bool = True
    note: str = ""

    def __post_init__(self) -> None:
        if not self.segment_id.strip() or not self.source_id.strip():
            raise ValueError("TimelineSegment requires non-empty segment_id and source_id.")
        if self.source_start_ms < 0 or self.source_end_ms <= self.source_start_ms:
            raise ValueError("TimelineSegment boundaries must satisfy 0 <= start_ms < end_ms.")
        if not self.linked_candidate_ids and self.linked_candidate_id:
            object.__setattr__(self, "linked_candidate_ids", (self.linked_candidate_id,))

    @property
    def duration_ms(self) -> int:
        return self.source_end_ms - self.source_start_ms

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "source_id": self.source_id,
            "source_start_ms": self.source_start_ms,
            "source_end_ms": self.source_end_ms,
            "linked_candidate_id": self.linked_candidate_id,
            "linked_candidate_ids": list(self.linked_candidate_ids),
            "effects_enabled": self.effects_enabled,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TimelineSegment:
        return cls(
            segment_id=str(data["segment_id"]),
            source_id=str(data["source_id"]),
            source_start_ms=int(data["source_start_ms"]),
            source_end_ms=int(data["source_end_ms"]),
            linked_candidate_id=data.get("linked_candidate_id"),
            linked_candidate_ids=tuple(str(x) for x in data.get("linked_candidate_ids", ())),
            effects_enabled=bool(data.get("effects_enabled", True)),
            note=str(data.get("note", "")),
        )


@dataclass(frozen=True, slots=True)
class TimelineDocument:
    """Immutable snapshot of a multi-segment Short composition and its framing/style/effect configs."""

    document_id: str
    source_id: str
    title: str
    segments: tuple[TimelineSegment, ...]
    sport: Sport = Sport.GENERAL
    composition_config: CompositionConfig = field(default_factory=CompositionConfig)
    edit_plan: EditPlan = field(default_factory=EditPlan)
    style_metadata: dict[str, Any] | None = None
    naming_template: str = DEFAULT_NAMING_TEMPLATE
    schema_version: int = TIMELINE_SCHEMA_VERSION
    # Optional V1.2 semantic provenance (backward-compatible)
    highlight_mode_id: str | None = None
    subject_label: str | None = None
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not self.document_id.strip() or not self.source_id.strip():
            raise ValueError("TimelineDocument requires document_id and source_id.")
        if not self.segments:
            raise ValueError("TimelineDocument must contain at least one segment.")
        validate_naming_template(self.naming_template)

    @property
    def total_duration_ms(self) -> int:
        return sum(seg.duration_ms for seg in self.segments)

    @classmethod
    def from_candidates(
        cls,
        source: MediaSource,
        candidates: Sequence[HighlightCandidate],
        *,
        title: str = "Short 001",
        composition_config: CompositionConfig | None = None,
        edit_plan: EditPlan | None = None,
        style_metadata: dict[str, Any] | None = None,
        naming_template: str = DEFAULT_NAMING_TEMPLATE,
        highlight_mode_id: str | None = None,
        subject_label: str | None = None,
        request_id: str | None = None,
    ) -> TimelineDocument:
        eligible = [
            c for c in candidates
            if c.source_id == source.source_id and c.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}
        ]
        if not eligible:
            raise ProductionError("Accept or edit at least one highlight candidate before opening the timeline.")
        segs = tuple(
            TimelineSegment(
                segment_id=uuid.uuid4().hex[:10],
                source_id=c.source_id,
                source_start_ms=c.start_ms,
                source_end_ms=c.end_ms,
                linked_candidate_id=c.candidate_id,
                linked_candidate_ids=(c.candidate_id,),
            )
            for c in eligible
        )
        inferred_mode = highlight_mode_id or next((c.mode_id for c in eligible if c.mode_id), None)
        inferred_req = request_id or next((c.request_id for c in eligible if c.request_id), None)
        return cls(
            document_id=uuid.uuid4().hex[:12],
            source_id=source.source_id,
            title=title,
            segments=segs,
            sport=eligible[0].sport,
            composition_config=composition_config or CompositionConfig(),
            edit_plan=edit_plan or EditPlan(),
            style_metadata=dict(style_metadata) if style_metadata else None,
            naming_template=naming_template,
            highlight_mode_id=inferred_mode,
            subject_label=subject_label,
            request_id=inferred_req,
        )

    def to_short_composition(
        self,
        source: MediaSource,
        *,
        output_frame_rate: int | None = None,
        output_order: int = 0,
    ) -> ShortComposition:
        """Compile directly into Phase 3's ShortComposition EDL so there is only ONE render path."""
        if source.metadata is None:
            raise ProductionError("Source metadata is required to build an EDL from the timeline.")
        clip_segments = tuple(
            ClipSegment(
                source_id=seg.source_id,
                source_start_ms=seg.source_start_ms,
                source_end_ms=seg.source_end_ms,
                output_order=idx,
                linked_candidate_id=seg.linked_candidate_id,
                linked_candidate_ids=seg.linked_candidate_ids,
                trim_reason=seg.note,
            )
            for idx, seg in enumerate(self.segments)
        )
        profile = {
            "container": "mp4",
            "video_codec": "h264",
            "audio_codec": "aac" if source.metadata.audio_stream_count else None,
            "width": source.metadata.width + (source.metadata.width % 2),
            "height": source.metadata.height + (source.metadata.height % 2),
            "frame_rate": output_frame_rate or source.metadata.frame_rate,
            "frame_rate_policy": "configured" if output_frame_rate else "preserve_source",
            "segment_effects_enabled": [seg.effects_enabled for seg in self.segments],
        }
        return ShortComposition(
            composition_id=self.document_id,
            title=self.title,
            segments=clip_segments,
            target_duration_ms=max(1_000, self.total_duration_ms),
            output_profile=profile,
            output_order=output_order,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version,
            "document_id": self.document_id,
            "source_id": self.source_id,
            "title": self.title,
            "sport": self.sport.value,
            "segments": [seg.to_dict() for seg in self.segments],
            "composition_config": self.composition_config.to_dict(),
            "edit_plan": self.edit_plan.to_dict(),
            "style_metadata": dict(self.style_metadata) if self.style_metadata else None,
            "naming_template": self.naming_template,
        }
        if self.highlight_mode_id:
            payload["highlight_mode_id"] = self.highlight_mode_id
        if self.subject_label:
            payload["subject_label"] = self.subject_label
        if self.request_id:
            payload["request_id"] = self.request_id
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TimelineDocument:
        version = int(data.get("schema_version", TIMELINE_SCHEMA_VERSION))
        if version != TIMELINE_SCHEMA_VERSION:
            raise ValueError(f"Unsupported TimelineDocument schema_version: {version}")
        comp_raw = dict(data.get("composition_config", {}))
        comp_cfg = _composition_config_from_dict(comp_raw)
        edit_plan = EditPlan.from_dict(dict(data.get("edit_plan", {})))
        segs = tuple(TimelineSegment.from_dict(item) for item in data.get("segments", ()))
        return cls(
            document_id=str(data["document_id"]),
            source_id=str(data["source_id"]),
            title=str(data.get("title", "Short 001")),
            segments=segs,
            sport=Sport(str(data.get("sport", "general"))),
            composition_config=comp_cfg,
            edit_plan=edit_plan,
            style_metadata=dict(data["style_metadata"]) if isinstance(data.get("style_metadata"), dict) else None,
            naming_template=str(data.get("naming_template", DEFAULT_NAMING_TEMPLATE)),
            schema_version=version,
            highlight_mode_id=str(data["highlight_mode_id"]) if data.get("highlight_mode_id") else None,
            subject_label=str(data["subject_label"]) if data.get("subject_label") else None,
            request_id=str(data["request_id"]) if data.get("request_id") else None,
        )


class TimelineEditor:
    """Stateful controller for multi-segment timeline edits with bounded Undo / Redo stacks."""

    def __init__(self, initial: TimelineDocument, max_history: int = 100) -> None:
        self._current = initial
        self._max_history = max(5, max_history)
        self._undo_stack: list[tuple[str, TimelineDocument]] = []
        self._redo_stack: list[tuple[str, TimelineDocument]] = []

    @property
    def document(self) -> TimelineDocument:
        return self._current

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    @property
    def undo_label(self) -> str:
        return self._undo_stack[-1][0] if self._undo_stack else ""

    @property
    def redo_label(self) -> str:
        return self._redo_stack[-1][0] if self._redo_stack else ""

    def _commit(self, label: str, updated: TimelineDocument) -> TimelineDocument:
        if updated == self._current:
            return self._current
        self._undo_stack.append((label, self._current))
        if len(self._undo_stack) > self._max_history:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._current = updated
        return self._current

    def undo(self) -> TimelineDocument:
        if not self._undo_stack:
            raise ProductionError("Nothing to undo.")
        label, previous = self._undo_stack.pop()
        self._redo_stack.append((label, self._current))
        self._current = previous
        return self._current

    def redo(self) -> TimelineDocument:
        if not self._redo_stack:
            raise ProductionError("Nothing to redo.")
        label, next_doc = self._redo_stack.pop()
        self._undo_stack.append((label, self._current))
        self._current = next_doc
        return self._current

    def load_snapshot(self, snapshot: TimelineDocument, label: str = "Load revision") -> TimelineDocument:
        return self._commit(label, snapshot)

    def reorder(self, from_index: int, to_index: int) -> TimelineDocument:
        segs = list(self._current.segments)
        if not (0 <= from_index < len(segs) and 0 <= to_index < len(segs)):
            raise ProductionError("Segment reorder index is out of range.")
        if from_index == to_index:
            return self._current
        item = segs.pop(from_index)
        segs.insert(to_index, item)
        return self._commit("Reorder segment", replace(self._current, segments=tuple(segs)))

    def trim(self, index: int, new_start_ms: int, new_end_ms: int, source_duration_ms: int) -> TimelineDocument:
        segs = list(self._current.segments)
        if not 0 <= index < len(segs):
            raise ProductionError("Segment trim index is out of range.")
        if new_start_ms < 0 or new_end_ms > source_duration_ms:
            raise ProductionError(f"Trim boundaries must lie within source duration (0–{source_duration_ms} ms).")
        if new_end_ms - new_start_ms < MIN_SEGMENT_MS:
            raise ProductionError(f"A trimmed segment must be at least {MIN_SEGMENT_MS} ms long.")
        segs[index] = replace(
            segs[index],
            source_start_ms=new_start_ms,
            source_end_ms=new_end_ms,
            note="trimmed in timeline",
        )
        return self._commit("Trim segment", replace(self._current, segments=tuple(segs)))

    def split(self, index: int, split_source_ms: int) -> TimelineDocument:
        segs = list(self._current.segments)
        if not 0 <= index < len(segs):
            raise ProductionError("Segment split index is out of range.")
        seg = segs[index]
        if split_source_ms - seg.source_start_ms < MIN_SEGMENT_MS or seg.source_end_ms - split_source_ms < MIN_SEGMENT_MS:
            raise ProductionError(
                f"Split point must leave at least {MIN_SEGMENT_MS} ms on both sides of the segment."
            )
        left = replace(seg, source_end_ms=split_source_ms, note="split left")
        right = TimelineSegment(
            segment_id=uuid.uuid4().hex[:10],
            source_id=seg.source_id,
            source_start_ms=split_source_ms,
            source_end_ms=seg.source_end_ms,
            linked_candidate_id=seg.linked_candidate_id,
            linked_candidate_ids=seg.linked_candidate_ids,
            effects_enabled=seg.effects_enabled,
            note="split right",
        )
        segs[index : index + 1] = [left, right]
        return self._commit("Split segment", replace(self._current, segments=tuple(segs)))

    def merge(self, first_index: int, second_index: int) -> TimelineDocument:
        segs = list(self._current.segments)
        low, high = sorted((first_index, second_index))
        if high != low + 1 or not (0 <= low < len(segs) - 1):
            raise ProductionError("Select two adjacent segments to merge.")
        a, b = segs[low], segs[high]
        if a.source_id != b.source_id:
            raise ProductionError("Merged segments must belong to the same source video.")
        cand_ids = tuple(dict.fromkeys([*a.linked_candidate_ids, *b.linked_candidate_ids]))
        merged = TimelineSegment(
            segment_id=a.segment_id,
            source_id=a.source_id,
            source_start_ms=min(a.source_start_ms, b.source_start_ms),
            source_end_ms=max(a.source_end_ms, b.source_end_ms),
            linked_candidate_id=cand_ids[0] if len(cand_ids) == 1 else None,
            linked_candidate_ids=cand_ids,
            effects_enabled=a.effects_enabled or b.effects_enabled,
            note="merged in timeline",
        )
        segs[low : high + 1] = [merged]
        return self._commit("Merge segments", replace(self._current, segments=tuple(segs)))

    def remove(self, index: int) -> TimelineDocument:
        segs = list(self._current.segments)
        if not 0 <= index < len(segs):
            raise ProductionError("Segment removal index is out of range.")
        if len(segs) <= 1:
            raise ProductionError("A timeline must keep at least one segment.")
        segs.pop(index)
        return self._commit("Remove segment", replace(self._current, segments=tuple(segs)))

    def replace_with_candidate(self, index: int, candidate: HighlightCandidate) -> TimelineDocument:
        segs = list(self._current.segments)
        if not 0 <= index < len(segs):
            raise ProductionError("Segment replace index is out of range.")
        if candidate.source_id != self._current.source_id:
            raise ProductionError("Replacement candidate must belong to the current source video.")
        if candidate.status not in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}:
            raise ProductionError("Only accepted or edited candidates can replace a timeline segment.")
        segs[index] = TimelineSegment(
            segment_id=segs[index].segment_id,
            source_id=candidate.source_id,
            source_start_ms=candidate.start_ms,
            source_end_ms=candidate.end_ms,
            linked_candidate_id=candidate.candidate_id,
            linked_candidate_ids=(candidate.candidate_id,),
            effects_enabled=segs[index].effects_enabled,
            note="replaced from candidate",
        )
        return self._commit("Replace segment", replace(self._current, segments=tuple(segs)))

    def regenerate_from_candidates(self, candidates: Sequence[HighlightCandidate]) -> TimelineDocument:
        eligible = [
            c for c in candidates
            if c.source_id == self._current.source_id and c.status in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}
        ]
        if not eligible:
            raise ProductionError("No accepted or edited highlights are available to regenerate the timeline.")
        segs = tuple(
            TimelineSegment(
                segment_id=uuid.uuid4().hex[:10],
                source_id=c.source_id,
                source_start_ms=c.start_ms,
                source_end_ms=c.end_ms,
                linked_candidate_id=c.candidate_id,
                linked_candidate_ids=(c.candidate_id,),
            )
            for c in eligible
        )
        return self._commit("Regenerate segments", replace(self._current, segments=segs))

    def toggle_segment_effects(self, index: int, enabled: bool) -> TimelineDocument:
        segs = list(self._current.segments)
        if not 0 <= index < len(segs):
            raise ProductionError("Segment index out of range.")
        segs[index] = replace(segs[index], effects_enabled=enabled)
        return self._commit("Toggle segment effects", replace(self._current, segments=tuple(segs)))

    def set_composition(self, config: CompositionConfig) -> TimelineDocument:
        return self._commit("Update framing", replace(self._current, composition_config=config))

    def set_edit_plan(self, plan: EditPlan) -> TimelineDocument:
        return self._commit("Update effects & captions", replace(self._current, edit_plan=plan))

    def set_title(self, title: str) -> TimelineDocument:
        cleaned = title.strip()
        if not cleaned:
            raise ProductionError("Composition title cannot be empty.")
        return self._commit("Rename composition", replace(self._current, title=cleaned))

    def set_naming_template(self, template: str) -> TimelineDocument:
        cleaned = validate_naming_template(template)
        return self._commit("Update export naming", replace(self._current, naming_template=cleaned))

    def apply_style(
        self,
        profile: StyleProfile,
        source: MediaSource,
        candidates: Sequence[HighlightCandidate],
        output_directory: Path,
        intensity: float = 1.0,
    ) -> AppliedStyleResult:
        """Apply a StyleProfile directly to the timeline without rerunning highlight detection."""
        base_rc = RenderConfig(
            output_directory=output_directory,
            composition=self._current.composition_config,
            edit_plan=self._current.edit_plan,
        )
        applied = apply_style_to_configs(
            profile,
            base_rc,
            source,
            candidates,
            sport=self._current.sport,
            intensity_override=intensity,
            existing_edit_plan=self._current.edit_plan,
        )
        updated = replace(
            self._current,
            composition_config=applied.composition_config,
            edit_plan=applied.edit_plan,
            style_metadata=applied.style_snapshot,
        )
        self._commit(f"Apply style {profile.name}", updated)
        return applied


@dataclass(frozen=True, slots=True)
class RevisionRecord:
    revision_number: int
    label: str
    created_at: str
    file_path: Path
    segment_count: int
    total_duration_ms: int
    style_name: str


class RevisionRepository:
    """Save numbered immutable timeline revisions under <project>/revisions/<source_id>/."""

    def __init__(self, project_repository: ProjectRepository) -> None:
        self.revisions_root = project_repository.project.location / "revisions"

    def _source_dir(self, source_id: str) -> Path:
        cleaned = SAFE_ID_RE.sub("_", source_id.strip())
        if not cleaned:
            raise ProductionError("A valid source_id is required for revision storage.")
        return self.revisions_root / cleaned

    def save_revision(self, document: TimelineDocument, label: str = "") -> RevisionRecord:
        folder = self._source_dir(document.source_id)
        folder.mkdir(parents=True, exist_ok=True)
        existing = self.list_revisions(document.source_id)
        next_num = (existing[-1].revision_number + 1) if existing else 1
        created_at = datetime.now(timezone.utc).isoformat()
        style_name = (
            str(document.style_metadata.get("name", "Custom"))
            if isinstance(document.style_metadata, dict)
            else "Manual"
        )
        clean_label = label.strip() or f"Revision {next_num:04d}"
        payload = {
            "revision_number": next_num,
            "label": clean_label,
            "created_at": created_at,
            "document": document.to_dict(),
        }
        target = folder / f"rev_{next_num:04d}.json"
        if target.exists():
            raise ProductionError(f"Revision file {target.name} already exists and was not overwritten.")
        _atomic_write_json(target, payload)
        return RevisionRecord(
            revision_number=next_num,
            label=clean_label,
            created_at=created_at,
            file_path=target,
            segment_count=len(document.segments),
            total_duration_ms=document.total_duration_ms,
            style_name=style_name,
        )

    def list_revisions(self, source_id: str) -> list[RevisionRecord]:
        folder = self._source_dir(source_id)
        if not folder.is_dir():
            return []
        records: list[RevisionRecord] = []
        for path in sorted(folder.glob("rev_*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                doc = TimelineDocument.from_dict(dict(raw["document"]))
                style_name = (
                    str(doc.style_metadata.get("name", "Custom"))
                    if isinstance(doc.style_metadata, dict)
                    else "Manual"
                )
                records.append(
                    RevisionRecord(
                        revision_number=int(raw["revision_number"]),
                        label=str(raw.get("label", path.stem)),
                        created_at=str(raw.get("created_at", "")),
                        file_path=path,
                        segment_count=len(doc.segments),
                        total_duration_ms=doc.total_duration_ms,
                        style_name=style_name,
                    )
                )
            except (OSError, ValueError, KeyError, TypeError):
                continue
        records.sort(key=lambda r: r.revision_number)
        return records

    def load_revision(self, source_id: str, revision_number: int) -> TimelineDocument:
        target = self._source_dir(source_id) / f"rev_{revision_number:04d}.json"
        if not target.is_file():
            raise ProductionError(f"Revision #{revision_number} was not found.")
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            return TimelineDocument.from_dict(dict(raw["document"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ProductionError(f"Revision #{revision_number} could not be loaded: {exc}") from exc


def _composition_config_from_dict(data: dict[str, Any]) -> CompositionConfig:
    kfs = tuple(
        CropKeyframe(int(k["timestamp_ms"]), float(k["center_x"]), float(k["center_y"]))
        for k in data.get("manual_keyframes", ())
    )
    prot_raw = data.get("protected_region")
    prot = (
        NormalizedRect(
            float(prot_raw["left"]),
            float(prot_raw["top"]),
            float(prot_raw["right"]),
            float(prot_raw["bottom"]),
        )
        if isinstance(prot_raw, dict)
        else None
    )
    sp = data.get("sport_policy")
    return CompositionConfig(
        aspect_ratio=AspectRatio(str(data.get("aspect_ratio", "9:16"))),
        framing_mode=FramingMode(str(data.get("framing_mode", "fit_background"))),
        background_style=BackgroundStyle(str(data.get("background_style", "blur"))),
        safe_area_percent=int(data.get("safe_area_percent", 8)),
        show_safe_area=bool(data.get("show_safe_area", True)),
        manual_keyframes=kfs,
        protected_region=prot,
        auto_detect_scoreboard=bool(data.get("auto_detect_scoreboard", False)),
        low_confidence_fallback=FallbackBehavior(str(data.get("low_confidence_fallback", "fit_background"))),
        sport_policy=Sport(str(sp)) if sp else None,
        look_ahead_ms=int(data.get("look_ahead_ms", 500)),
        max_movement_per_second=float(data.get("max_movement_per_second", 0.45)),
        confidence_threshold=float(data.get("confidence_threshold", 0.18)),
        deadzone=float(data["deadzone"]) if data.get("deadzone") is not None else None,
        tracking_sample_rate_hz=int(data.get("tracking_sample_rate_hz", 2)),
        output_width=int(data.get("output_width", 1080)),
    )


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".rev_", suffix=".tmp", dir=target.parent)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temp_path, target)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
    except OSError as exc:
        raise ProductionError(f"Could not write timeline revision: {exc}") from exc
