"""Audio-snapped Tight Action Trim to remove pre-serve dead air and post-point replay tails."""

from __future__ import annotations

import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Sequence

from sports_shorts.core.contracts import MediaClock, MediaTime, build_piecewise_timeline_map
from sports_shorts.media.models import MediaSource
from sports_shorts.rally_hud.audio_analyzer import analyze_video_hits
from sports_shorts.rally_hud.config import RallyHudConfig
from sports_shorts.rally_hud.models import AudioAnalysisDebugInfo, HitDebugEntry, RallyHitMetadata

if TYPE_CHECKING:
    from sports_shorts.clips.models import ClipSegment, ShortComposition

_MIN_MEANINGFUL_TRIM_MS = 150


@dataclass(frozen=True, slots=True)
class TightTrimResult:
    """Computed action-snapped boundaries for one clip or segment."""

    original_start_ms: int
    original_end_ms: int
    trimmed_start_ms: int
    trimmed_end_ms: int
    applied: bool
    trimmed_start_delta_ms: int
    trimmed_end_delta_ms: int
    adjusted_hit_timestamps: tuple[float, ...]
    adjusted_entries: tuple[HitDebugEntry, ...]
    reason: str

    @property
    def original_duration_ms(self) -> int:
        return max(0, self.original_end_ms - self.original_start_ms)

    @property
    def trimmed_duration_ms(self) -> int:
        return max(0, self.trimmed_end_ms - self.trimmed_start_ms)


@dataclass(frozen=True, slots=True)
class PreanalyzedCompositionHits:
    """Cached source-timeline hits & debug telemetry so audio analysis never runs twice."""

    source_hit_seconds: tuple[float, ...]
    hit_strengths: tuple[float, ...]
    warnings: tuple[str, ...] = ()
    trim_summary: str = ""


def compute_tight_trim_bounds(
    segment_start_ms: int,
    segment_end_ms: int,
    hit_timestamps_local_s: Sequence[float],
    *,
    entries: Sequence[HitDebugEntry] = (),
    lead_in_ms: int = 500,
    floor_tail_ms: int = 750,
    min_duration_ms: int = 2_000,
) -> TightTrimResult:
    """Snap `[segment_start_ms, segment_end_ms]` tightly around `[first_hit - lead_in, last_hit + floor_tail]`.

    Removes pre-serve waiting and post-point celebration/replay drop-off while preserving
    enough lead-in and shuttle-drop context for crisp Shorts loops.
    """
    orig_start = max(0, int(segment_start_ms))
    orig_end = max(orig_start + 1, int(segment_end_ms))
    orig_dur = orig_end - orig_start
    cleaned_hits = tuple(sorted(round(float(t), 3) for t in hit_timestamps_local_s if 0.0 <= float(t) <= orig_dur / 1_000.0 + 0.05))
    orig_entries = tuple(entries)

    if len(cleaned_hits) < 2:
        return TightTrimResult(
            original_start_ms=orig_start,
            original_end_ms=orig_end,
            trimmed_start_ms=orig_start,
            trimmed_end_ms=orig_end,
            applied=False,
            trimmed_start_delta_ms=0,
            trimmed_end_delta_ms=0,
            adjusted_hit_timestamps=cleaned_hits,
            adjusted_entries=orig_entries,
            reason="Fewer than 2 audio hits detected; kept original segment boundaries.",
        )

    if orig_dur <= min_duration_ms:
        return TightTrimResult(
            original_start_ms=orig_start,
            original_end_ms=orig_end,
            trimmed_start_ms=orig_start,
            trimmed_end_ms=orig_end,
            applied=False,
            trimmed_start_delta_ms=0,
            trimmed_end_delta_ms=0,
            adjusted_hit_timestamps=cleaned_hits,
            adjusted_entries=orig_entries,
            reason="Segment is already at or below minimum tight-trim duration.",
        )

    first_hit_ms = int(round(cleaned_hits[0] * 1_000.0))
    last_hit_ms = int(round(cleaned_hits[-1] * 1_000.0))

    local_start = max(0, first_hit_ms - max(0, int(lead_in_ms)))
    local_end = min(orig_dur, last_hit_ms + max(0, int(floor_tail_ms)))

    # Enforce minimum duration cleanly within [0, orig_dur]
    if local_end - local_start < min_duration_ms:
        deficit = min_duration_ms - (local_end - local_start)
        add_left = min(local_start, deficit // 2)
        local_start -= add_left
        rem = deficit - add_left
        add_right = min(orig_dur - local_end, rem)
        local_end += add_right
        rem -= add_right
        if rem > 0:
            local_start = max(0, local_start - rem)

    start_cut = local_start
    end_cut = orig_dur - local_end
    if start_cut < _MIN_MEANINGFUL_TRIM_MS and end_cut < _MIN_MEANINGFUL_TRIM_MS:
        return TightTrimResult(
            original_start_ms=orig_start,
            original_end_ms=orig_end,
            trimmed_start_ms=orig_start,
            trimmed_end_ms=orig_end,
            applied=False,
            trimmed_start_delta_ms=0,
            trimmed_end_delta_ms=0,
            adjusted_hit_timestamps=cleaned_hits,
            adjusted_entries=orig_entries,
            reason="Segment boundaries are already tight around the rally action.",
        )

    # Only trim sides that save a meaningful amount of dead air
    if start_cut < _MIN_MEANINGFUL_TRIM_MS:
        local_start = 0
        start_cut = 0
    if end_cut < _MIN_MEANINGFUL_TRIM_MS:
        local_end = orig_dur
        end_cut = 0

    new_start = orig_start + local_start
    new_end = orig_start + local_end
    new_dur_s = (new_end - new_start) / 1_000.0
    shift_s = local_start / 1_000.0

    adjusted_hits = tuple(
        round(t - shift_s, 3)
        for t in cleaned_hits
        if -0.005 <= (t - shift_s) <= new_dur_s + 0.05
    )
    adjusted_hits = tuple(max(0.0, min(round(new_dur_s, 3), t)) for t in adjusted_hits)

    adjusted_entries: list[HitDebugEntry] = []
    if orig_entries:
        prev_t: float | None = None
        for entry in orig_entries:
            shifted_t = round(entry.timestamp_s - shift_s, 3)
            if shifted_t < -0.005 or shifted_t > new_dur_s + 0.05:
                continue
            shifted_t = max(0.0, min(round(new_dur_s, 3), shifted_t))
            gap = round(shifted_t - prev_t, 3) if prev_t is not None else None
            adjusted_entries.append(
                HitDebugEntry(
                    hit_number=len(adjusted_entries) + 1,
                    timestamp_s=shifted_t,
                    gap_from_prev_s=gap,
                    onset_strength=entry.onset_strength,
                )
            )
            prev_t = shifted_t

    return TightTrimResult(
        original_start_ms=orig_start,
        original_end_ms=orig_end,
        trimmed_start_ms=new_start,
        trimmed_end_ms=new_end,
        applied=True,
        trimmed_start_delta_ms=start_cut,
        trimmed_end_delta_ms=end_cut,
        adjusted_hit_timestamps=adjusted_hits,
        adjusted_entries=tuple(adjusted_entries),
        reason=(
            f"Tightened rally bounds: trimmed {start_cut / 1_000.0:.2f}s start dead air "
            f"and {end_cut / 1_000.0:.2f}s end tail ({orig_dur / 1_000.0:.2f}s -> {new_dur_s:.2f}s)."
        ),
    )


def tighten_compositions_with_audio(
    source: MediaSource,
    compositions: Sequence[ShortComposition],
    config: RallyHudConfig,
    *,
    ffmpeg_path: str | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[tuple[ShortComposition, ...], dict[str, PreanalyzedCompositionHits], tuple[str, ...]]:
    """Run audio onset detection once per composition segment and tighten bounds when `tight_trim_enabled` is True.

    Returns `(updated_compositions, preanalyzed_hits_by_comp_id, warnings)`.
    """
    if not config.tight_trim_enabled or not source.local_path:
        return tuple(compositions), {}, ()

    if source.metadata is not None and source.metadata.audio_stream_count <= 0:
        return (
            tuple(compositions),
            {},
            ("Tight Cut skipped: source video has no audio stream; kept original clip boundaries.",),
        )

    source_path = Path(source.local_path).expanduser().resolve()
    tb_num = source.metadata.time_base_num if source.metadata else 1
    tb_den = source.metadata.time_base_den if source.metadata else 1_000
    stream_id = source.metadata.video_stream_id if source.metadata else "video_stream_0"

    updated_comps: list[ShortComposition] = []
    cached_hits: dict[str, PreanalyzedCompositionHits] = {}
    all_warnings: list[str] = []

    for comp in compositions:
        new_segments: list[ClipSegment] = []
        comp_source_hits: list[float] = []
        comp_strengths: list[float] = []
        comp_warnings: list[str] = []
        trim_notes: list[str] = []

        for seg in comp.segments:
            seg_meta, seg_dbg = analyze_video_hits(
                source_path,
                video_id=f"{comp.composition_id[:8]}_{seg.segment_id}",
                config=config,
                ffmpeg_path=ffmpeg_path,
                start_ms=seg.source_start_ms,
                duration_ms=seg.duration_ms,
                duration_override=seg.duration_ms / 1_000.0,
                cancel_event=cancel_event,
            )
            comp_warnings.extend(seg_dbg.warnings)
            trim_res = compute_tight_trim_bounds(
                seg.source_start_ms,
                seg.source_end_ms,
                seg_meta.hit_timestamps,
                entries=seg_dbg.entries,
                lead_in_ms=config.trim_lead_in_ms,
                floor_tail_ms=config.trim_floor_tail_ms,
                min_duration_ms=config.trim_min_duration_ms,
            )

            if trim_res.applied:
                trim_notes.append(trim_res.reason)
                new_seg = replace(
                    seg,
                    source_start_ms=trim_res.trimmed_start_ms,
                    source_end_ms=trim_res.trimmed_end_ms,
                    source_start=MediaTime.from_ms(
                        trim_res.trimmed_start_ms,
                        clock=MediaClock.SOURCE_VIDEO,
                        time_base_num=tb_num,
                        time_base_den=tb_den,
                        stream_id=stream_id,
                    ),
                    source_end=MediaTime.from_ms(
                        trim_res.trimmed_end_ms,
                        clock=MediaClock.SOURCE_VIDEO,
                        time_base_num=tb_num,
                        time_base_den=tb_den,
                        stream_id=stream_id,
                    ),
                    trim_reason=(
                        f"{seg.trim_reason}; {trim_res.reason}".strip("; ")
                        if seg.trim_reason
                        else trim_res.reason
                    ),
                )
                seg_origin_s = trim_res.trimmed_start_ms / 1_000.0
                if trim_res.adjusted_entries:
                    for entry in trim_res.adjusted_entries:
                        comp_source_hits.append(round(seg_origin_s + entry.timestamp_s, 3))
                        comp_strengths.append(entry.onset_strength)
                else:
                    for t in trim_res.adjusted_hit_timestamps:
                        comp_source_hits.append(round(seg_origin_s + t, 3))
                        comp_strengths.append(0.5)
                new_segments.append(new_seg)
            else:
                if len(seg_meta.hit_timestamps) < 2:
                    comp_warnings.append(f"{comp.title}: {trim_res.reason}")
                seg_origin_s = seg.source_start_ms / 1_000.0
                if seg_dbg.entries:
                    for entry in seg_dbg.entries:
                        comp_source_hits.append(round(seg_origin_s + entry.timestamp_s, 3))
                        comp_strengths.append(entry.onset_strength)
                else:
                    for t in seg_meta.hit_timestamps:
                        comp_source_hits.append(round(seg_origin_s + t, 3))
                        comp_strengths.append(0.5)
                new_segments.append(seg)

        seg_tuple = tuple(new_segments)
        pw_map = build_piecewise_timeline_map(
            seg_tuple,
            source_time_base_num=tb_num,
            source_time_base_den=tb_den,
            stream_id=stream_id,
        )
        updated_comps.append(replace(comp, segments=seg_tuple, piecewise_map=pw_map))
        cached_hits[comp.composition_id] = PreanalyzedCompositionHits(
            source_hit_seconds=tuple(comp_source_hits),
            hit_strengths=tuple(comp_strengths),
            warnings=tuple(dict.fromkeys(comp_warnings)),
            trim_summary=" ".join(trim_notes),
        )
        all_warnings.extend(comp_warnings)

    return tuple(updated_comps), cached_hits, tuple(dict.fromkeys(all_warnings))
