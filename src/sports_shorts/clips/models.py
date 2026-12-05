"""Validated export settings and edit-decision-list models."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from sports_shorts.composition.models import CompositionConfig
from sports_shorts.core.contracts import (
    CONTRACT_SCHEMA_VERSION,
    MediaClock,
    MediaTime,
    OutputProfile,
    PiecewiseTimeMapping,
)
from sports_shorts.editing.models import EditPlan
from sports_shorts.rally_hud.config import RallyHudConfig


class OutputMode(StrEnum):
    COMBINED = "combined"
    PER_CANDIDATE = "per_candidate"
    MULTIPLE_SHORTS = "multiple_shorts"


class OverlapHandling(StrEnum):
    REQUIRE_REVIEW = "require_review"
    MERGE = "merge"
    TRIM = "trim"


class MotionInterpolationMode(StrEnum):
    FAST = "fast"
    OPTICAL_FLOW = "optical_flow"


@dataclass(frozen=True, slots=True)
class RenderConfig:
    output_directory: Path
    mode: OutputMode = OutputMode.COMBINED
    target_duration_ms: int = 30_000
    min_segment_duration_ms: int = 1_000
    max_segment_duration_ms: int = 30_000
    max_outputs: int = 3
    pre_roll_ms: int = 0
    post_roll_ms: int = 0
    overlap_handling: OverlapHandling = OverlapHandling.REQUIRE_REVIEW
    output_frame_rate: int | None = None
    motion_interpolation: MotionInterpolationMode = MotionInterpolationMode.FAST
    timeout_seconds: float = 3_600.0
    composition: CompositionConfig = field(default_factory=CompositionConfig)
    edit_plan: EditPlan = field(default_factory=EditPlan)
    style_metadata: dict[str, Any] | None = None
    output_filenames: tuple[str, ...] | None = None
    rally_hud: RallyHudConfig = field(default_factory=RallyHudConfig)

    def __post_init__(self) -> None:
        if not str(self.output_directory).strip():
            raise ValueError("Choose an output folder.")
        if self.output_filenames is not None:
            for name in self.output_filenames:
                if not name or "/" in name or "\\" in name or ".." in name or ":" in name or not name.lower().endswith(".mp4"):
                    raise ValueError(f"Invalid custom export filename: {name!r}")
        if not 1_000 <= self.target_duration_ms <= 600_000:
            raise ValueError("Target duration must be between 1 and 600 seconds.")
        if self.min_segment_duration_ms < 1_000:
            raise ValueError("Minimum segment duration must be at least 1 second.")
        if not self.min_segment_duration_ms <= self.max_segment_duration_ms <= 600_000:
            raise ValueError("Maximum segment duration must be at least the minimum and no more than 600 seconds.")
        if not 1 <= self.max_outputs <= 100:
            raise ValueError("Maximum output count must be between 1 and 100.")
        if self.pre_roll_ms < 0 or self.post_roll_ms < 0:
            raise ValueError("Pre-roll and post-roll cannot be negative.")
        if self.pre_roll_ms > 60_000 or self.post_roll_ms > 60_000:
            raise ValueError("Pre-roll and post-roll cannot exceed 60 seconds.")
        if self.output_frame_rate not in {None, 24, 25, 30, 50, 60, 120}:
            raise ValueError("Choose a supported output frame rate or preserve the source rate.")
        if not 1.0 <= self.timeout_seconds <= 86_400.0:
            raise ValueError("Render timeout must be between 1 second and 24 hours.")


@dataclass(frozen=True, slots=True)
class ClipSegment:
    source_id: str
    source_start_ms: int
    source_end_ms: int
    output_order: int
    linked_candidate_id: str | None
    trim_reason: str = ""
    linked_candidate_ids: tuple[str, ...] = ()
    # V1.1 Core Contracts fields (CORE_CONTRACTS.md §3 & §5.1)
    segment_id: str = ""
    source_start: MediaTime | None = None
    source_end: MediaTime | None = None
    schema_version: int = CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.source_id.strip():
            raise ValueError("An EDL segment needs a source ID.")
        if self.source_start_ms < 0 or self.source_end_ms <= self.source_start_ms:
            raise ValueError("EDL boundaries must satisfy 0 <= start < end.")
        if self.output_order < 0:
            raise ValueError("EDL output order cannot be negative.")
        ids = self.linked_candidate_ids
        if not ids and self.linked_candidate_id:
            object.__setattr__(self, "linked_candidate_ids", (self.linked_candidate_id,))
        elif ids and self.linked_candidate_id not in ids:
            object.__setattr__(self, "linked_candidate_id", ids[0] if len(ids) == 1 else None)
        if not self.segment_id:
            base = self.linked_candidate_id or f"order{self.output_order}"
            object.__setattr__(self, "segment_id", f"seg_{base}_{self.source_start_ms}_{self.source_end_ms}")
        if isinstance(self.source_start, dict):
            object.__setattr__(self, "source_start", MediaTime.from_dict(self.source_start))
        elif self.source_start is None:
            object.__setattr__(
                self,
                "source_start",
                MediaTime.from_ms(self.source_start_ms, clock=MediaClock.SOURCE_VIDEO),
            )
        if isinstance(self.source_end, dict):
            object.__setattr__(self, "source_end", MediaTime.from_dict(self.source_end))
        elif self.source_end is None:
            object.__setattr__(
                self,
                "source_end",
                MediaTime.from_ms(self.source_end_ms, clock=MediaClock.SOURCE_VIDEO),
            )
        if self.source_end <= self.source_start:
            raise ValueError("Canonical MediaTime bounds must satisfy source_start < source_end.")

    @property
    def duration_ms(self) -> int:
        return self.source_end_ms - self.source_start_ms


@dataclass(frozen=True, slots=True)
class ShortComposition:
    composition_id: str
    title: str
    segments: tuple[ClipSegment, ...]
    target_duration_ms: int
    output_profile: dict[str, Any]
    output_order: int
    # V1.1 Core Contracts fields (CORE_CONTRACTS.md §4–§6)
    revision_id: str = ""
    output_profile_spec: OutputProfile | None = None
    piecewise_map: tuple[PiecewiseTimeMapping, ...] = ()
    schema_version: int = CONTRACT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.composition_id.strip() or not self.title.strip():
            raise ValueError("A composition needs an ID and title.")
        if not self.segments:
            raise ValueError("A composition needs at least one segment.")
        if self.target_duration_ms <= 0 or self.output_order < 0:
            raise ValueError("Composition target and output order must be positive.")
        if any(item.output_order != index for index, item in enumerate(self.segments)):
            raise ValueError("Composition segments must use contiguous output order values.")
        if not self.revision_id:
            object.__setattr__(self, "revision_id", f"rev_{self.composition_id[:12]}")

    @property
    def duration_ms(self) -> int:
        return sum(segment.duration_ms for segment in self.segments)


@dataclass(frozen=True, slots=True)
class RenderedArtifact:
    composition: ShortComposition
    file_path: Path
    file_identity: tuple[int, int]


@dataclass(frozen=True, slots=True)
class RenderOutput:
    output_id: str
    job_id: str
    output_order: int
    file_path: Path
    duration_ms: int
    width: int
    height: int
    frame_rate: float | None
    video_codec: str
    audio_codec: str | None
    file_size_bytes: int
    segment_mapping: tuple[ClipSegment, ...]
    created_at: str


@dataclass(frozen=True, slots=True)
class RenderJob:
    job_id: str
    project_id: str
    source_id: str
    status: str
    output_directory: Path
    configuration: dict[str, Any]
    created_at: str
    completed_at: str | None = None
    error_message: str | None = None
