"""Unified timeline preview mapping and honest preview-limitation disclosures."""

from __future__ import annotations

from typing import Sequence

from sports_shorts.editing.models import (
    AudioGainOperation,
    EditPlan,
    FreezeFrameOperation,
    MusicTrackOperation,
    SpeedChangeOperation,
    TransitionOperation,
    TransitionType,
)
from sports_shorts.production.timeline import TimelineSegment


def timeline_position_to_segment(
    segments: Sequence[TimelineSegment],
    timeline_ms: int,
) -> tuple[int, TimelineSegment, int]:
    """Map a composition timeline timestamp (ms) to (segment_index, segment, source_timestamp_ms)."""
    if not segments:
        raise ValueError("At least one segment is required for preview mapping.")
    clamped = max(0, timeline_ms)
    cursor = 0
    for idx, seg in enumerate(segments):
        seg_end = cursor + seg.duration_ms
        if clamped < seg_end or idx == len(segments) - 1:
            local_offset = min(seg.duration_ms, max(0, clamped - cursor))
            return idx, seg, min(seg.source_end_ms, seg.source_start_ms + local_offset)
        cursor = seg_end
    last = segments[-1]
    return len(segments) - 1, last, last.source_end_ms


def segment_start_on_timeline(segments: Sequence[TimelineSegment], index: int) -> int:
    return sum(seg.duration_ms for seg in segments[: max(0, index)])


def preview_limitations_for(
    edit_plan: EditPlan,
    segments: Sequence[TimelineSegment],
) -> tuple[str, ...]:
    """Return honest warnings when real-time proxy preview cannot represent a specific FFmpeg effect."""
    notes: list[str] = []
    enabled = edit_plan.enabled_operations()
    if len(segments) >= 2 and any(
        isinstance(op, TransitionOperation) and op.transition_type is TransitionType.CROSSFADE for op in enabled
    ):
        notes.append("Crossfade blends between segments are rendered at export; live preview cuts directly at segment boundaries.")
    if any(isinstance(op, SpeedChangeOperation) for op in enabled) or edit_plan.slowmo_preset.value != "off":
        notes.append("Speed ramping / slow-motion audio tempo curves are approximated in preview and rendered accurately by FFmpeg.")
    if any(isinstance(op, FreezeFrameOperation) for op in enabled):
        notes.append("Freeze-frame holds extend final export duration; preview scrubs source playback continuously.")
    if any(isinstance(op, AudioGainOperation) and op.loudness_normalize for op in enabled):
        notes.append("EBU R128 loudness normalization is applied during FFmpeg render, not live preview audio.")
    if any(isinstance(op, MusicTrackOperation) for op in enabled):
        notes.append("Sidechain-ducked background music mixing is performed during FFmpeg render.")
    return tuple(notes)
