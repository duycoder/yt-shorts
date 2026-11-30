"""Build validated, FFmpeg-independent edit decision lists."""

from __future__ import annotations

import uuid
from dataclasses import replace

from sports_shorts.clips.models import (
    ClipSegment,
    OutputMode,
    OverlapHandling,
    RenderConfig,
    ShortComposition,
)
from sports_shorts.core.contracts import (
    MediaClock,
    MediaTime,
    OutputProfile,
    build_piecewise_timeline_map,
)
from sports_shorts.core.errors import ClipGenerationError
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate
from sports_shorts.media.models import MediaSource, SourceType


def plan_compositions(
    source: MediaSource,
    candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
    config: RenderConfig,
) -> tuple[ShortComposition, ...]:
    """Plan exports from manually ordered, reviewed candidates."""

    if source.source_type is not SourceType.LOCAL_FILE or not source.local_path:
        raise ClipGenerationError("Clip generation requires an imported local video source.")
    if source.metadata is None:
        raise ClipGenerationError("Source metadata is missing. Re-import this source before generating clips.")
    if not candidates:
        raise ClipGenerationError("No accepted candidates are selected. Accept a highlight in review first.")

    seen: set[str] = set()
    raw_segments: list[ClipSegment] = []
    for index, candidate in enumerate(candidates):
        if candidate.candidate_id in seen:
            raise ClipGenerationError("A highlight was selected more than once.")
        seen.add(candidate.candidate_id)
        if candidate.source_id != source.source_id:
            raise ClipGenerationError("Every selected highlight must belong to the current source video.")
        if candidate.status not in {CandidateStatus.ACCEPTED, CandidateStatus.EDITED}:
            raise ClipGenerationError("Only accepted or edited highlights can be rendered.")
        try:
            candidate.validate_duration(source.metadata.duration_ms)
        except ValueError as exc:
            raise ClipGenerationError(str(exc)) from exc
        raw_segments.append(_candidate_segment(candidate, index, source.metadata.duration_ms, config))

    segments = _resolve_overlaps(raw_segments, config)
    if not segments:
        raise ClipGenerationError("Overlap handling removed every selected segment. Review the candidate boundaries.")

    profile = {
        "container": "mp4",
        "video_codec": "h264",
        "audio_codec": "aac" if source.metadata.audio_stream_count else None,
        "width": source.metadata.width + (source.metadata.width % 2),
        "height": source.metadata.height + (source.metadata.height % 2),
        "frame_rate": config.output_frame_rate or source.metadata.frame_rate,
        "frame_rate_policy": "configured" if config.output_frame_rate else "preserve_source",
    }
    groups = _group_segments(segments, config)
    if len(groups) > config.max_outputs:
        raise ClipGenerationError(
            f"This plan needs {len(groups)} Shorts, above the maximum of {config.max_outputs}. "
            "Increase the output limit, raise the target duration, or select fewer highlights."
        )

    tb_num = source.metadata.time_base_num
    tb_den = source.metadata.time_base_den
    stream_id = source.metadata.video_stream_id
    output_profile_spec = OutputProfile.from_render_context(
        source_metadata=source.metadata,
        output_frame_rate=config.output_frame_rate,
        width=profile["width"],
        height=profile["height"],
    )

    compositions: list[ShortComposition] = []
    for group_index, group in enumerate(groups):
        ordered = tuple(
            replace(
                segment,
                output_order=index,
                source_start=MediaTime.from_ms(
                    segment.source_start_ms,
                    clock=MediaClock.SOURCE_VIDEO,
                    time_base_num=tb_num,
                    time_base_den=tb_den,
                    stream_id=stream_id,
                ),
                source_end=MediaTime.from_ms(
                    segment.source_end_ms,
                    clock=MediaClock.SOURCE_VIDEO,
                    time_base_num=tb_num,
                    time_base_den=tb_den,
                    stream_id=stream_id,
                ),
            )
            for index, segment in enumerate(group)
        )
        comp_id = uuid.uuid4().hex
        pw_map = build_piecewise_timeline_map(
            ordered,
            source_time_base_num=tb_num,
            source_time_base_den=tb_den,
            stream_id=stream_id,
        )
        compositions.append(
            ShortComposition(
                composition_id=comp_id,
                title=f"Short {group_index + 1:03d}",
                segments=ordered,
                target_duration_ms=config.target_duration_ms,
                output_profile=profile,
                output_order=group_index,
                revision_id=f"rev_{comp_id[:12]}",
                output_profile_spec=output_profile_spec,
                piecewise_map=pw_map,
            )
        )
    return tuple(compositions)


def _candidate_segment(
    candidate: HighlightCandidate,
    output_order: int,
    source_duration_ms: int,
    config: RenderConfig,
) -> ClipSegment:
    start_ms = max(0, candidate.start_ms - config.pre_roll_ms)
    end_ms = min(source_duration_ms, candidate.end_ms + config.post_roll_ms)
    reasons: list[str] = []

    if end_ms - start_ms < config.min_segment_duration_ms:
        missing_ms = config.min_segment_duration_ms - (end_ms - start_ms)
        start_ms = max(0, start_ms - missing_ms // 2)
        end_ms = min(source_duration_ms, end_ms + (missing_ms - missing_ms // 2))
        if end_ms - start_ms < config.min_segment_duration_ms:
            start_ms = max(0, source_duration_ms - config.min_segment_duration_ms)
            end_ms = min(source_duration_ms, start_ms + config.min_segment_duration_ms)
        if end_ms - start_ms < config.min_segment_duration_ms:
            raise ClipGenerationError(
                f"The source is shorter than the minimum segment duration ({config.min_segment_duration_ms / 1000:g} s)."
            )
        reasons.append("expanded to the configured minimum segment duration")

    if end_ms - start_ms > config.max_segment_duration_ms:
        center_ms = (start_ms + end_ms) // 2
        start_ms = max(0, center_ms - config.max_segment_duration_ms // 2)
        end_ms = start_ms + config.max_segment_duration_ms
        if end_ms > source_duration_ms:
            end_ms = source_duration_ms
            start_ms = end_ms - config.max_segment_duration_ms
        reasons.append("centered trim to the explicitly configured maximum segment duration")

    return ClipSegment(
        source_id=candidate.source_id,
        source_start_ms=start_ms,
        source_end_ms=end_ms,
        output_order=output_order,
        linked_candidate_id=candidate.candidate_id,
        trim_reason="; ".join(reasons),
    )


def _resolve_overlaps(segments: list[ClipSegment], config: RenderConfig) -> list[ClipSegment]:
    chronological = sorted(segments, key=lambda item: (item.source_start_ms, item.source_end_ms, item.output_order))
    overlaps = any(
        current.source_start_ms < max(previous.source_end_ms for previous in chronological[:index])
        for index, current in enumerate(chronological)
        if index > 0
    )
    if not overlaps:
        return sorted(segments, key=lambda item: item.output_order)

    if config.overlap_handling is OverlapHandling.REQUIRE_REVIEW:
        raise ClipGenerationError(
            "Selected candidate windows overlap. Choose Merge overlaps or Trim overlap, or edit/deselect a candidate."
        )
    if config.overlap_handling is OverlapHandling.MERGE:
        merged: list[ClipSegment] = []
        for segment in chronological:
            if merged and segment.source_start_ms < merged[-1].source_end_ms:
                previous = merged[-1]
                candidate_ids = list(previous.linked_candidate_ids)
                candidate_ids.extend(
                    candidate_id for candidate_id in segment.linked_candidate_ids if candidate_id not in candidate_ids
                )
                end_ms = max(previous.source_end_ms, segment.source_end_ms)
                if end_ms - previous.source_start_ms > config.max_segment_duration_ms:
                    raise ClipGenerationError(
                        "Merging overlapping moments exceeds the configured maximum segment duration. "
                        "Raise the maximum or choose Trim overlap."
                    )
                merged[-1] = ClipSegment(
                    source_id=previous.source_id,
                    source_start_ms=previous.source_start_ms,
                    source_end_ms=end_ms,
                    output_order=min(previous.output_order, segment.output_order),
                    linked_candidate_id=candidate_ids[0] if len(candidate_ids) == 1 else None,
                    linked_candidate_ids=tuple(candidate_ids),
                    trim_reason=_join_reason(previous.trim_reason, segment.trim_reason, "merged overlapping moments"),
                )
            else:
                merged.append(segment)
        return sorted(merged, key=lambda item: item.output_order)

    trimmed: list[ClipSegment] = []
    latest_end_ms = -1
    for segment in chronological:
        start_ms = max(segment.source_start_ms, latest_end_ms)
        if start_ms >= segment.source_end_ms:
            raise ClipGenerationError(
                "Trimming the overlap would remove an entire selected moment. Choose Merge overlaps or review the boundaries."
            )
        if segment.source_end_ms - start_ms < config.min_segment_duration_ms:
            raise ClipGenerationError(
                "Trimming the overlap would make a segment shorter than the configured minimum. "
                "Raise the minimum or choose Merge overlaps."
            )
        reason = segment.trim_reason
        if start_ms != segment.source_start_ms:
            reason = _join_reason(reason, "leading overlap trimmed")
        trimmed_segment = replace(segment, source_start_ms=start_ms, trim_reason=reason)
        trimmed.append(trimmed_segment)
        latest_end_ms = max(latest_end_ms, trimmed_segment.source_end_ms)
    return sorted(trimmed, key=lambda item: item.output_order)


def _group_segments(segments: list[ClipSegment], config: RenderConfig) -> list[list[ClipSegment]]:
    if config.mode is OutputMode.COMBINED:
        return [segments]
    if config.mode is OutputMode.PER_CANDIDATE:
        return [[segment] for segment in segments]

    groups: list[list[ClipSegment]] = []
    current: list[ClipSegment] = []
    current_duration_ms = 0
    for segment in segments:
        if current and current_duration_ms + segment.duration_ms > config.target_duration_ms:
            groups.append(current)
            current = []
            current_duration_ms = 0
        current.append(segment)
        current_duration_ms += segment.duration_ms
        # An action longer than the target remains intact as a one-segment Short.
        if segment.duration_ms > config.target_duration_ms:
            groups.append(current)
            current = []
            current_duration_ms = 0
    if current:
        groups.append(current)
    return groups


def _join_reason(*reasons: str) -> str:
    return "; ".join(dict.fromkeys(reason for reason in reasons if reason))
