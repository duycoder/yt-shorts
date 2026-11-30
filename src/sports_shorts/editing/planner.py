"""Validate Phase 5 EditPlans against compositions and compile structured render instructions."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping, Sequence

from sports_shorts.clips.models import ClipSegment, ShortComposition
from sports_shorts.core.errors import EditingError
from sports_shorts.editing.audio import validate_audio_operations
from sports_shorts.editing.models import (
    AudioFadeOperation,
    AudioGainOperation,
    CaptionTrackOperation,
    ColorAdjustmentOperation,
    CutOperation,
    EditOperation,
    EditPlan,
    FreezeFrameOperation,
    LowFpsSlowMoPolicy,
    MusicTrackOperation,
    OperationType,
    SlowMoFrequencyPreset,
    SpeedChangeOperation,
    SpeedCurve,
    TextOverlayOperation,
    TextTemplate,
    TransitionOperation,
    TransitionType,
    ZoomDirection,
    ZoomIntensityPreset,
    ZoomOperation,
)
from sports_shorts.editing.overlays import (
    PlacedOverlay,
    broadcast_rects_in_output,
    layout_overlays_for_composition,
)
from sports_shorts.highlights.models import HighlightCandidate
from sports_shorts.media.models import MediaSource

ZOOM_PRESET_FACTORS: dict[ZoomIntensityPreset, float] = {
    ZoomIntensityPreset.OFF: 1.0,
    ZoomIntensityPreset.SUBTLE: 1.08,
    ZoomIntensityPreset.MODERATE: 1.15,
    ZoomIntensityPreset.STRONG: 1.24,
}


@dataclass(frozen=True, slots=True)
class ResolvedTimingSlice:
    """Contiguous slice of the post-transition timeline keeping video and audio strictly locked."""

    start_ms: int
    end_ms: int
    kind: str  # "normal" | "speed" | "freeze"
    speed_factor: float = 1.0
    freeze_hold_ms: int = 0

    @property
    def input_duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    @property
    def output_duration_ms(self) -> int:
        if self.kind == "freeze":
            return self.freeze_hold_ms
        return max(1, round(self.input_duration_ms / self.speed_factor))


@dataclass(frozen=True, slots=True)
class PreparedCompositionEdits:
    """Validated, render-ready instructions derived from a ShortComposition + EditPlan."""

    composition: ShortComposition
    effective_plan: EditPlan
    boundary_crossfades_ms: tuple[int, ...]
    post_transition_duration_ms: int
    timing_slices: tuple[ResolvedTimingSlice, ...]
    final_duration_ms: int
    zoom_operations: tuple[ZoomOperation, ...]
    color_operations: tuple[ColorAdjustmentOperation, ...]
    placed_overlays: tuple[PlacedOverlay, ...]
    audio_gain: AudioGainOperation | None
    audio_fade: AudioFadeOperation | None
    music_track: MusicTrackOperation | None
    has_output_audio: bool
    effective_fps: float
    warnings: tuple[str, ...]


def build_selective_effects(
    composition: ShortComposition,
    candidates_by_id: Mapping[str, HighlightCandidate] | None,
    zoom_preset: ZoomIntensityPreset,
    slowmo_preset: SlowMoFrequencyPreset,
    source_fps: float = 30.0,
) -> tuple[EditOperation, ...]:
    """Generate restrained zoom/slow-motion operations on top moments only (never every moment)."""
    segments = composition.segments
    if not segments:
        return ()

    # Compute segment start/end offsets along composition timeline, respecting per-segment effect toggles.
    seg_flags = composition.output_profile.get("segment_effects_enabled")
    spans: list[tuple[int, int, int, float, str | None]] = []
    cursor = 0
    for idx, seg in enumerate(segments):
        allowed = True
        if isinstance(seg_flags, list) and idx < len(seg_flags):
            allowed = bool(seg_flags[idx])
        cand = candidates_by_id.get(seg.linked_candidate_id or "") if candidates_by_id else None
        score = cand.overall_score if cand is not None else float(len(segments) - idx)
        if allowed:
            spans.append((idx, cursor, cursor + seg.duration_ms, score, seg.linked_candidate_id))
        cursor += seg.duration_ms
    if not spans:
        return ()

    ranked = sorted(spans, key=lambda item: (-item[3], item[0]))
    generated: list[EditOperation] = []

    if zoom_preset is not ZoomIntensityPreset.OFF:
        # Restrained: at most 1 in 3 segments (max 1 when 2 segments, so never applied to every moment)
        max_zoom_count = 1 if len(segments) <= 3 else max(1, len(segments) // 3)
        factor = ZOOM_PRESET_FACTORS[zoom_preset]
        for idx, start_ms, end_ms, _score, cand_id in ranked[:max_zoom_count]:
            dur = end_ms - start_ms
            if dur < 600:
                continue
            z_start = start_ms + round(dur * 0.20)
            z_end = min(end_ms, z_start + min(2_200, round(dur * 0.60)))
            if z_end - z_start >= 300:
                generated.append(
                    ZoomOperation(
                        operation_id=f"preset_zoom_{idx}",
                        timeline_start_ms=z_start,
                        timeline_end_ms=z_end,
                        direction=ZoomDirection.IN,
                        max_zoom=factor,
                        source_reference=cand_id,
                        evidence_reference="selective_top_rank_zoom",
                    )
                )

    if slowmo_preset is not SlowMoFrequencyPreset.OFF and source_fps >= 25.0:
        max_slow_count = 1 if slowmo_preset is SlowMoFrequencyPreset.PEAK_ONLY or len(segments) <= 3 else max(1, len(segments) // 3)
        default_factor = 0.65 if source_fps >= 50.0 else 0.80
        for idx, start_ms, end_ms, _score, cand_id in ranked[:max_slow_count]:
            dur = end_ms - start_ms
            if dur < 1_000:
                continue
            # Place slow-mo near the climax (60% into segment) without overlapping any preset zoom window if needed
            s_start = start_ms + round(dur * 0.45)
            s_end = min(end_ms, s_start + min(1_600, round(dur * 0.35)))
            if s_end - s_start >= 400:
                generated.append(
                    SpeedChangeOperation(
                        operation_id=f"preset_slowmo_{idx}",
                        timeline_start_ms=s_start,
                        timeline_end_ms=s_end,
                        factor=default_factor,
                        curve=SpeedCurve.EASE_IN_OUT,
                        low_fps_policy=LowFpsSlowMoPolicy.CLAMP_SAFE,
                        source_reference=cand_id,
                        evidence_reference="selective_peak_slowmo",
                    )
                )
    return tuple(generated)


def prepare_composition_edits(
    source: MediaSource,
    composition: ShortComposition,
    edit_plan: EditPlan,
    output_frame_rate: int | None = None,
    candidates_by_id: Mapping[str, HighlightCandidate] | None = None,
) -> PreparedCompositionEdits:
    """Validate all operations against bounds & source capabilities and compile render instructions."""
    if source.metadata is None:
        raise EditingError("Source metadata is required to validate editing operations.")

    source_fps = source.metadata.frame_rate or 30.0
    effective_fps = float(output_frame_rate or source_fps)
    warnings: list[str] = []

    # Strip stale auto-generated preset ops before recomputing selective presets for THIS composition
    # so multi-Short batches of varying lengths never inherit a longer Short's preset timestamps.
    explicit_ops = [
        op
        for op in edit_plan.operations
        if not (
            (isinstance(op, ZoomOperation) and op.operation_id.startswith("preset_zoom_"))
            or (isinstance(op, SpeedChangeOperation) and op.operation_id.startswith("preset_slowmo_"))
        )
    ]
    preset_ops = build_selective_effects(
        composition,
        candidates_by_id,
        edit_plan.zoom_preset,
        edit_plan.slowmo_preset,
        source_fps=source_fps,
    )
    has_explicit_zoom = any(isinstance(op, ZoomOperation) and op.enabled for op in explicit_ops)
    has_explicit_speed = any(
        isinstance(op, (SpeedChangeOperation, FreezeFrameOperation)) and op.enabled for op in explicit_ops
    )
    for pop in preset_ops:
        if isinstance(pop, ZoomOperation) and not has_explicit_zoom:
            explicit_ops.append(pop)
        elif isinstance(pop, SpeedChangeOperation) and not has_explicit_speed:
            explicit_ops.append(pop)

    effective_plan = replace(edit_plan, operations=tuple(explicit_ops))

    # 1. Apply CutOperations (trim refinements on segments)
    segments = list(composition.segments)
    for cut_op in effective_plan.enabled_operations(OperationType.CUT):
        assert isinstance(cut_op, CutOperation)
        if cut_op.segment_index >= len(segments):
            raise EditingError(
                f"Cut operation {cut_op.operation_id!r} references segment {cut_op.segment_index}, "
                f"but this Short only has {len(segments)} segment(s)."
            )
        seg = segments[cut_op.segment_index]
        new_start = seg.source_start_ms + cut_op.trim_lead_ms
        new_end = seg.source_end_ms - cut_op.trim_tail_ms
        if new_end - new_start < 300:
            raise EditingError(
                f"Cut trim on segment {cut_op.segment_index + 1} leaves less than 300 ms of video."
            )
        segments[cut_op.segment_index] = replace(seg, source_start_ms=new_start, source_end_ms=new_end)

    refined_composition = replace(composition, segments=tuple(segments))

    # 2. Resolve boundary transitions (Hard cuts vs Crossfades)
    boundary_count = max(0, len(segments) - 1)
    crossfades = [0] * boundary_count
    for trans_op in effective_plan.enabled_operations(OperationType.TRANSITION):
        assert isinstance(trans_op, TransitionOperation)
        if boundary_count == 0:
            if trans_op.boundary_index is not None:
                raise EditingError("Cannot apply a segment transition to a single-segment Short.")
            warnings.append("Transition skipped because this Short contains a single segment.")
            continue
        if trans_op.boundary_index is not None and trans_op.boundary_index >= boundary_count:
            raise EditingError(
                f"Transition boundary_index {trans_op.boundary_index} exceeds the {boundary_count} cut boundary(ies)."
            )
        indices = [trans_op.boundary_index] if trans_op.boundary_index is not None else list(range(boundary_count))
        dur = trans_op.duration_ms if trans_op.transition_type is TransitionType.CROSSFADE else 0
        for b_idx in indices:
            left_dur = segments[b_idx].duration_ms
            right_dur = segments[b_idx + 1].duration_ms
            max_safe = min(left_dur, right_dur) // 2
            if dur > 0 and dur >= min(left_dur, right_dur) - 100:
                raise EditingError(
                    f"Crossfade ({dur} ms) is too long for adjacent segments ({left_dur} ms, {right_dur} ms)."
                )
            if dur > max_safe:
                raise EditingError(
                    f"Crossfade ({dur} ms) exceeds half of an adjacent segment ({max_safe} ms); shorten the transition."
                )
            crossfades[b_idx] = dur

    post_transition_duration_ms = sum(s.duration_ms for s in segments) - sum(crossfades)

    # 3. Validate pre-timing operations & resolve Timing slices (SpeedChange + FreezeFrame)
    timing_slices, timing_warnings = _resolve_timing_slices(
        effective_plan,
        post_transition_duration_ms,
        source_fps=source_fps,
    )
    warnings.extend(timing_warnings)
    final_duration_ms = sum(sl.output_duration_ms for sl in timing_slices)

    # 4. Validate Zoom & Color operations against output timeline duration
    zoom_ops: list[ZoomOperation] = []
    for zop in effective_plan.enabled_operations(OperationType.ZOOM):
        assert isinstance(zop, ZoomOperation)
        _check_window_bounds(zop.operation_id, "Zoom", zop.timeline_start_ms, zop.timeline_end_ms, final_duration_ms)
        zoom_ops.append(zop)

    color_ops: list[ColorAdjustmentOperation] = []
    for cop in effective_plan.enabled_operations(OperationType.COLOR_ADJUSTMENT):
        assert isinstance(cop, ColorAdjustmentOperation)
        end_ms = cop.timeline_end_ms if cop.timeline_end_ms is not None else final_duration_ms
        _check_window_bounds(cop.operation_id, "ColorAdjustment", cop.timeline_start_ms, end_ms, final_duration_ms)
        color_ops.append(replace(cop, timeline_end_ms=end_ms))

    # 5. Validate TextOverlays (including per-clip source_reference scoping & verified-identity check) & CaptionTracks
    comp_cand_ids: set[str] = set()
    cand_timeline_spans: dict[str, tuple[int, int]] = {}
    cursor_seg_ms = 0
    for seg_idx, seg in enumerate(segments):
        seg_start_tl = cursor_seg_ms
        seg_end_tl = seg_start_tl + seg.duration_ms
        for cid in seg.linked_candidate_ids:
            comp_cand_ids.add(cid)
            cand_timeline_spans.setdefault(cid, (seg_start_tl, seg_end_tl))
        xfade = crossfades[seg_idx] if seg_idx < len(crossfades) else 0
        cursor_seg_ms = max(0, seg_end_tl - xfade)

    text_ops: list[TextOverlayOperation] = []
    for top in effective_plan.enabled_operations(OperationType.TEXT_OVERLAY):
        assert isinstance(top, TextOverlayOperation)
        if top.template is TextTemplate.PLAYER_LABEL and not top.verified_by_user:
            raise EditingError(
                "Player or team labels require explicit user verification (verified_by_user=True) to prevent fabricated match facts."
            )
        # Per-clip text scoping: overlays tied to a specific candidate only render on compositions containing it.
        if top.source_reference is not None:
            if comp_cand_ids and top.source_reference not in comp_cand_ids:
                continue
            if not comp_cand_ids and top.source_reference != source.source_id:
                continue
            if len(segments) > 1 and top.source_reference in cand_timeline_spans:
                span_start, span_end = cand_timeline_spans[top.source_reference]
                shifted_start = span_start + top.timeline_start_ms
                shifted_end = min(span_end, span_start + top.timeline_end_ms, final_duration_ms)
                if shifted_end <= shifted_start:
                    continue
                top = replace(top, timeline_start_ms=shifted_start, timeline_end_ms=shifted_end)

        is_flexible_text = (
            top.operation_id in {"style_title", "ui_title"}
            or top.operation_id.startswith("text_layer_")
        )
        if is_flexible_text and top.timeline_start_ms >= final_duration_ms:
            warnings.append(
                f"Skipped text layer '{top.text[:24]}' because its start exceeds this Short's duration ({final_duration_ms / 1000:.1f}s)."
            )
            continue
        if is_flexible_text and top.timeline_start_ms < final_duration_ms < top.timeline_end_ms:
            top = replace(top, timeline_end_ms=final_duration_ms)
        _check_window_bounds(top.operation_id, "TextOverlay", top.timeline_start_ms, top.timeline_end_ms, final_duration_ms)
        text_ops.append(top)

    caption_ops: list[CaptionTrackOperation] = []
    for cap in effective_plan.enabled_operations(OperationType.CAPTION_TRACK):
        assert isinstance(cap, CaptionTrackOperation)
        cap_end = cap.timeline_end_ms if cap.timeline_end_ms is not None else final_duration_ms
        _check_window_bounds(cap.operation_id, "CaptionTrack", cap.timeline_start_ms, cap_end, final_duration_ms)
        for cue in cap.cues:
            if cue.start_ms >= final_duration_ms or cue.end_ms > final_duration_ms:
                raise EditingError(
                    f"Caption cue {cue.cue_id!r} ({cue.start_ms}–{cue.end_ms} ms) exceeds the Short duration ({final_duration_ms} ms)."
                )
        caption_ops.append(replace(cap, timeline_end_ms=cap_end))

    out_w = int(refined_composition.output_profile.get("width", source.metadata.width))
    out_h = int(refined_composition.output_profile.get("height", source.metadata.height))
    safe_pct = int(refined_composition.output_profile.get("safe_area_percent", 8))
    bcast_rects = broadcast_rects_in_output(refined_composition.output_profile)
    placed_overlays = layout_overlays_for_composition(
        output_width=out_w,
        output_height=out_h,
        safe_area_percent=safe_pct,
        text_ops=text_ops,
        caption_ops=caption_ops,
        broadcast_rects=bcast_rects,
        duration_ms=final_duration_ms,
    )
    if any(item.avoided_collision for item in placed_overlays):
        warnings.append("Repositioned one or more overlays inside safe bounds to avoid overlapping graphics.")

    # 6. Validate Audio operations (Gain, Fade, MusicTrack, clipping risks)
    has_source_audio = source.metadata.audio_stream_count > 0
    audio_warnings = validate_audio_operations(effective_plan.operations, has_source_audio)
    warnings.extend(audio_warnings)

    gains = [op for op in effective_plan.enabled_operations(OperationType.AUDIO_GAIN) if isinstance(op, AudioGainOperation)]
    fades = [op for op in effective_plan.enabled_operations(OperationType.AUDIO_FADE) if isinstance(op, AudioFadeOperation)]
    musics = [op for op in effective_plan.enabled_operations(OperationType.MUSIC_TRACK) if isinstance(op, MusicTrackOperation)]

    for aop in (*gains, *fades, *musics):
        if aop.timeline_end_ms is not None:
            _check_window_bounds(aop.operation_id, aop.op_type.value, aop.timeline_start_ms, aop.timeline_end_ms, final_duration_ms)

    audio_gain = gains[-1] if gains else None
    audio_fade = fades[-1] if fades else None
    music_track = musics[-1] if musics else None
    has_output_audio = has_source_audio or (music_track is not None)

    return PreparedCompositionEdits(
        composition=refined_composition,
        effective_plan=effective_plan,
        boundary_crossfades_ms=tuple(crossfades),
        post_transition_duration_ms=post_transition_duration_ms,
        timing_slices=timing_slices,
        final_duration_ms=final_duration_ms,
        zoom_operations=tuple(zoom_ops),
        color_operations=tuple(color_ops),
        placed_overlays=placed_overlays,
        audio_gain=audio_gain,
        audio_fade=audio_fade,
        music_track=music_track,
        has_output_audio=has_output_audio,
        effective_fps=effective_fps,
        warnings=tuple(dict.fromkeys(warnings)),
    )


def _check_window_bounds(op_id: str, label: str, start_ms: int, end_ms: int, duration_ms: int) -> None:
    if start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms:
        raise EditingError(
            f"{label} operation {op_id!r} ({start_ms}–{end_ms} ms) exceeds the Short timeline (0–{duration_ms} ms)."
        )


def _resolve_timing_slices(
    plan: EditPlan,
    base_duration_ms: int,
    source_fps: float,
) -> tuple[tuple[ResolvedTimingSlice, ...], list[str]]:
    warnings: list[str] = []
    timing_ops: list[SpeedChangeOperation | FreezeFrameOperation] = [
        op
        for op in plan.operations
        if op.enabled and isinstance(op, (SpeedChangeOperation, FreezeFrameOperation))
    ]
    if not timing_ops:
        return (ResolvedTimingSlice(0, base_duration_ms, "normal", 1.0, 0),), warnings

    # Sort and verify bounds + non-overlap
    def _sort_key(item: SpeedChangeOperation | FreezeFrameOperation) -> tuple[int, int]:
        if isinstance(item, FreezeFrameOperation):
            return (item.timeline_start_ms, item.timeline_start_ms)
        return (item.timeline_start_ms, item.timeline_end_ms)

    timing_ops.sort(key=_sort_key)
    cursor_check = 0
    for index, op in enumerate(timing_ops):
        if isinstance(op, FreezeFrameOperation):
            if op.timeline_start_ms > base_duration_ms:
                raise EditingError(
                    f"FreezeFrame {op.operation_id!r} start ({op.timeline_start_ms} ms) exceeds timeline duration ({base_duration_ms} ms)."
                )
            if index > 0 and op.timeline_start_ms < cursor_check:
                raise EditingError("Overlapping SpeedChange and FreezeFrame operations are not allowed.")
            cursor_check = max(cursor_check, op.timeline_start_ms)
        else:
            _check_window_bounds(
                op.operation_id, "SpeedChange", op.timeline_start_ms, op.timeline_end_ms, base_duration_ms
            )
            if op.timeline_start_ms < cursor_check:
                raise EditingError("SpeedChange windows cannot overlap each other or a FreezeFrame point.")
            cursor_check = op.timeline_end_ms

    slices: list[ResolvedTimingSlice] = []
    cursor = 0
    for op in timing_ops:
        if isinstance(op, FreezeFrameOperation):
            at_ms = min(max(40, op.timeline_start_ms), max(40, base_duration_ms - 40))
            if at_ms > cursor:
                slices.append(ResolvedTimingSlice(cursor, at_ms, "normal", 1.0, 0))
            slices.append(ResolvedTimingSlice(at_ms, at_ms, "freeze", 1.0, op.hold_duration_ms))
            cursor = at_ms
        else:
            if op.timeline_start_ms > cursor:
                slices.append(ResolvedTimingSlice(cursor, op.timeline_start_ms, "normal", 1.0, 0))
            eff_factor, note = _resolve_slowmo_factor(op, source_fps)
            if note:
                warnings.append(note)
            slices.extend(_expand_speed_curve(op.timeline_start_ms, op.timeline_end_ms, eff_factor, op.curve))
            cursor = op.timeline_end_ms

    if cursor < base_duration_ms:
        slices.append(ResolvedTimingSlice(cursor, base_duration_ms, "normal", 1.0, 0))
    return tuple(slices), warnings


def _resolve_slowmo_factor(op: SpeedChangeOperation, source_fps: float) -> tuple[float, str]:
    if op.factor >= 1.0:
        return op.factor, ""
    resulting_fps = source_fps * op.factor
    if resulting_fps >= 23.95:
        return op.factor, ""
    if op.low_fps_policy is LowFpsSlowMoPolicy.ALLOW_FRAME_HOLD:
        return (
            op.factor,
            f"Slow motion ({op.factor:.2f}x on {source_fps:.2f} fps source -> {resulting_fps:.1f} effective fps) "
            "uses frame duplication as requested.",
        )
    if op.low_fps_policy is LowFpsSlowMoPolicy.SKIP_WITH_WARNING or source_fps < 24.0:
        return (
            1.0,
            f"Slow motion ({op.factor:.2f}x) was skipped because source frame rate ({source_fps:.2f} fps) "
            "is below smooth slow-motion limits.",
        )
    # CLAMP_SAFE: preserve at least ~24 effective fps
    clamped = min(1.0, round(24.0 / source_fps, 3))
    return (
        clamped,
        f"Slow motion clamped from {op.factor:.2f}x to {clamped:.2f}x on {source_fps:.2f} fps source to avoid choppy playback.",
    )


def _expand_speed_curve(
    start_ms: int,
    end_ms: int,
    factor: float,
    curve: SpeedCurve,
) -> list[ResolvedTimingSlice]:
    dur = end_ms - start_ms
    if abs(factor - 1.0) <= 1e-3 or curve is SpeedCurve.CONSTANT or dur < 600:
        return [ResolvedTimingSlice(start_ms, end_ms, "speed" if abs(factor - 1.0) > 1e-3 else "normal", factor, 0)]
    mid_factor = round((1.0 + factor) / 2.0, 4)
    if curve is SpeedCurve.RAMP_IN:
        split = start_ms + dur // 3
        return [
            ResolvedTimingSlice(start_ms, split, "speed", mid_factor, 0),
            ResolvedTimingSlice(split, end_ms, "speed", factor, 0),
        ]
    if curve is SpeedCurve.RAMP_OUT:
        split = start_ms + (2 * dur) // 3
        return [
            ResolvedTimingSlice(start_ms, split, "speed", factor, 0),
            ResolvedTimingSlice(split, end_ms, "speed", mid_factor, 0),
        ]
    # EASE_IN_OUT: 25% ramp in -> 50% target speed -> 25% ramp out
    t1 = start_ms + dur // 4
    t2 = end_ms - dur // 4
    return [
        ResolvedTimingSlice(start_ms, t1, "speed", mid_factor, 0),
        ResolvedTimingSlice(t1, t2, "speed", factor, 0),
        ResolvedTimingSlice(t2, end_ms, "speed", mid_factor, 0),
    ]
