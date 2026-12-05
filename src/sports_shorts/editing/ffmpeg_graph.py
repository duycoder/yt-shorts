"""Translate PreparedCompositionEdits into deterministic, A/V-synced FFmpeg filter graphs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Sequence

from sports_shorts.clips.models import ClipSegment
from sports_shorts.editing.models import TextAnimation, ZoomDirection, ZoomOperation
from sports_shorts.editing.planner import PreparedCompositionEdits

if TYPE_CHECKING:
    from sports_shorts.rally_hud.service import PreparedRallyHud


@dataclass(frozen=True, slots=True)
class CompiledEditFilterGraph:
    extra_input_args: tuple[str, ...]
    filter_complex: str
    video_output_label: str
    audio_output_label: str | None


def compile_ffmpeg_edit_graph(
    prepared: PreparedCompositionEdits,
    source_has_audio: bool,
    output_frame_rate: int | None,
    overlay_png_paths: Sequence[Path],
    segment_video_builder: Callable[..., list[str]],
    segment_bindings: Sequence[tuple[int, int]] | None = None,
    source_input_count: int = 1,
    source_fps: float | None = None,
    prepared_rally_hud: PreparedRallyHud | None = None,
) -> CompiledEditFilterGraph:
    """Compile a complete FFmpeg filter_complex string and extra input flags for Phase 5."""
    if len(overlay_png_paths) != len(prepared.placed_overlays):
        raise ValueError("One staged PNG path is required per placed overlay.")

    comp = prepared.composition
    segments = comp.segments
    bindings = tuple(segment_bindings) if segment_bindings is not None else tuple((0, 0) for _ in segments)
    transforms = comp.output_profile.get("segment_transforms", [])
    out_w = int(comp.output_profile.get("width", 1080))
    out_h = int(comp.output_profile.get("height", 1920))
    has_crossfade = any(d > 0 for d in prepared.boundary_crossfades_ms)
    norm_fps = output_frame_rate or max(1, round(prepared.effective_fps))

    extra_inputs: list[str] = []
    for png_path in overlay_png_paths:
        extra_inputs.extend(["-framerate", str(norm_fps), "-loop", "1", "-i", str(png_path.resolve())])
    music_input_idx: int | None = None
    if prepared.music_track is not None:
        music_input_idx = source_input_count + len(overlay_png_paths)
        music_path = Path(prepared.music_track.asset_path).expanduser().resolve()
        extra_inputs.extend(["-stream_loop", "-1", "-i", str(music_path)])
    smash_sfx_idx: int | None = None
    if (
        source_has_audio
        and prepared_rally_hud is not None
        and prepared_rally_hud.smash_sfx_wav_path is not None
        and prepared_rally_hud.smash_sfx_wav_path.is_file()
    ):
        smash_sfx_idx = source_input_count + len(overlay_png_paths) + (1 if music_input_idx is not None else 0)
        extra_inputs.extend(["-i", str(prepared_rally_hud.smash_sfx_wav_path.resolve())])

    filters: list[str] = []

    # 1. Per-segment trim + Phase 4 composition
    for idx, (seg, (in_idx, seek_ms)) in enumerate(zip(segments, bindings, strict=True)):
        transform = (
            transforms[idx]
            if isinstance(transforms, list) and idx < len(transforms)
            else None
        )
        seg_filters = segment_video_builder(seg, idx, transform, input_index=in_idx, seek_offset_ms=seek_ms)
        if has_crossfade:
            # xfade requires matching constant frame rate and timebase on all segment links
            seg_filters[-1] = seg_filters[-1].replace(
                f"[v{idx}]",
                f",fps={norm_fps},settb=AVTB,format=yuv420p[v{idx}]",
            )
        filters.extend(seg_filters)
        if source_has_audio:
            local_start = max(0, seg.source_start_ms - seek_ms)
            local_end = max(local_start + 1, seg.source_end_ms - seek_ms)
            s_str = _sec(local_start)
            e_str = _sec(local_end)
            filters.append(
                f"[{in_idx}:a:0]atrim=start={s_str}:end={e_str},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]"
            )

    # 2. Segment assembly: hard cuts vs xfade/acrossfade
    if len(segments) == 1:
        v_asm = "[v0]"
        a_asm: str | None = "[a0]" if source_has_audio else None
    elif not has_crossfade:
        concat_ins: list[str] = []
        for idx in range(len(segments)):
            concat_ins.append(f"[v{idx}]")
            if source_has_audio:
                concat_ins.append(f"[a{idx}]")
        if source_has_audio:
            filters.append(f"{''.join(concat_ins)}concat=n={len(segments)}:v=1:a=1[vasm][aasm]")
            v_asm, a_asm = "[vasm]", "[aasm]"
        else:
            filters.append(f"{''.join(concat_ins)}concat=n={len(segments)}:v=1:a=0[vasm]")
            v_asm, a_asm = "[vasm]", None
    else:
        cur_v = "[v0]"
        cur_a = "[a0]" if source_has_audio else None
        acc_ms = segments[0].duration_ms
        for b_idx, d_ms in enumerate(prepared.boundary_crossfades_ms):
            next_v = f"[v{b_idx + 1}]"
            next_a = f"[a{b_idx + 1}]"
            next_dur = segments[b_idx + 1].duration_ms
            out_v = f"[vx{b_idx}]"
            if d_ms > 0:
                offset_s = max(0.0, (acc_ms - d_ms) / 1_000.0)
                dur_s = d_ms / 1_000.0
                filters.append(
                    f"{cur_v}{next_v}xfade=transition=fade:duration={dur_s:.3f}:offset={offset_s:.3f}{out_v}"
                )
                if source_has_audio and cur_a is not None:
                    out_a = f"[ax{b_idx}]"
                    filters.append(f"{cur_a}{next_a}acrossfade=d={dur_s:.3f}:c1=tri:c2=tri{out_a}")
                    cur_a = out_a
                acc_ms = acc_ms + next_dur - d_ms
            else:
                if source_has_audio and cur_a is not None:
                    out_a = f"[ax{b_idx}]"
                    filters.append(f"{cur_v}{cur_a}{next_v}{next_a}concat=n=2:v=1:a=1{out_v}{out_a}")
                    cur_a = out_a
                else:
                    filters.append(f"{cur_v}{next_v}concat=n=2:v=1:a=0{out_v}")
                acc_ms += next_dur
            cur_v = out_v
        v_asm, a_asm = cur_v, cur_a

    # 3. Timing slices (SpeedChange & FreezeFrame) keeping video and audio strictly synchronized
    slices = prepared.timing_slices
    is_identity_timing = len(slices) == 1 and slices[0].kind == "normal" and abs(slices[0].speed_factor - 1.0) <= 1e-3
    if is_identity_timing:
        v_timed = v_asm
        a_timed = a_asm
    else:
        k = len(slices)
        if k > 1:
            v_split_outs = "".join(f"[vts_in{i}]" for i in range(k))
            filters.append(f"{v_asm}split={k}{v_split_outs}")
        else:
            filters.append(f"{v_asm}null[vts_in0]")

        non_freeze_indices = [i for i, sl in enumerate(slices) if sl.kind != "freeze"]
        if source_has_audio and a_asm is not None and non_freeze_indices:
            if len(non_freeze_indices) > 1:
                a_split_outs = "".join(f"[ats_in{i}]" for i in non_freeze_indices)
                filters.append(f"{a_asm}asplit={len(non_freeze_indices)}{a_split_outs}")
            else:
                filters.append(f"{a_asm}anull[ats_in{non_freeze_indices[0]}]")

        t_concat: list[str] = []
        for i, sl in enumerate(slices):
            if sl.kind == "freeze":
                t0 = max(0.0, (sl.start_ms - 20) / 1_000.0)
                t1 = t0 + 0.050
                hold_s = sl.freeze_hold_ms / 1_000.0
                filters.append(
                    f"[vts_in{i}]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                    f"tpad=stop_mode=clone:stop_duration={hold_s:.3f},trim=duration={hold_s:.3f},setpts=PTS-STARTPTS[vts{i}]"
                )
                t_concat.append(f"[vts{i}]")
                if source_has_audio:
                    filters.append(
                        f"anullsrc=r=44100:cl=stereo,atrim=duration={hold_s:.3f},asetpts=PTS-STARTPTS[ats{i}]"
                    )
                    t_concat.append(f"[ats{i}]")
            else:
                s_s = _sec(sl.start_ms)
                e_s = _sec(sl.end_ms)
                if abs(sl.speed_factor - 1.0) <= 1e-3:
                    filters.append(f"[vts_in{i}]trim=start={s_s}:end={e_s},setpts=PTS-STARTPTS[vts{i}]")
                    if source_has_audio:
                        filters.append(f"[ats_in{i}]atrim=start={s_s}:end={e_s},asetpts=PTS-STARTPTS[ats{i}]")
                else:
                    filters.append(
                        f"[vts_in{i}]trim=start={s_s}:end={e_s},setpts=(PTS-STARTPTS)/{sl.speed_factor:.5f}[vts{i}]"
                    )
                    if source_has_audio:
                        atempo_chain = _atempo_chain(sl.speed_factor)
                        filters.append(
                            f"[ats_in{i}]atrim=start={s_s}:end={e_s},asetpts=PTS-STARTPTS,{atempo_chain}[ats{i}]"
                        )
                t_concat.append(f"[vts{i}]")
                if source_has_audio:
                    t_concat.append(f"[ats{i}]")

        if source_has_audio:
            filters.append(f"{''.join(t_concat)}concat=n={k}:v=1:a=1[vtimed][atimed]")
            v_timed, a_timed = "[vtimed]", "[atimed]"
        else:
            filters.append(f"{''.join(t_concat)}concat=n={k}:v=1:a=0[vtimed]")
            v_timed, a_timed = "[vtimed]", None

    # 4. Post-timing visual polish: Smooth FPS interpolation (before Zoom/Overlays) + Zoom + Color + PNG Overlays
    return _finalize_post_timing_graph(
        prepared=prepared,
        filters=filters,
        extra_inputs=extra_inputs,
        v_timed=v_timed,
        a_timed=a_timed,
        source_has_audio=source_has_audio,
        output_frame_rate=output_frame_rate,
        source_input_count=source_input_count,
        music_input_idx=music_input_idx,
        smash_sfx_idx=smash_sfx_idx,
        source_fps=source_fps,
        apply_fast_fps_interp=True,
        prepared_rally_hud=prepared_rally_hud,
    )


def compile_pre_optical_flow_edit_graph(
    prepared: PreparedCompositionEdits,
    source_has_audio: bool,
    output_frame_rate: int | None,
    segment_video_builder: Callable[..., list[str]],
    segment_bindings: Sequence[tuple[int, int]] | None = None,
    proxy_dimensions: tuple[int, int] | None = None,
) -> CompiledEditFilterGraph:
    """Compile Stages 1–3 only (crop at proxy dims + assembly + slow-mo/freeze) for Optical Flow input."""
    comp = prepared.composition
    segments = comp.segments
    bindings = tuple(segment_bindings) if segment_bindings is not None else tuple((0, 0) for _ in segments)
    transforms = comp.output_profile.get("segment_transforms", [])
    has_crossfade = any(d > 0 for d in prepared.boundary_crossfades_ms)
    norm_fps = output_frame_rate or max(1, round(prepared.effective_fps))

    filters: list[str] = []
    for idx, (seg, (in_idx, seek_ms)) in enumerate(zip(segments, bindings, strict=True)):
        transform = (
            dict(transforms[idx])
            if isinstance(transforms, list) and idx < len(transforms) and isinstance(transforms[idx], dict)
            else None
        )
        if transform is not None and proxy_dimensions is not None:
            transform["output_width"], transform["output_height"] = proxy_dimensions
        seg_filters = segment_video_builder(seg, idx, transform, input_index=in_idx, seek_offset_ms=seek_ms)
        if has_crossfade:
            seg_filters[-1] = seg_filters[-1].replace(
                f"[v{idx}]",
                f",fps={norm_fps},settb=AVTB,format=yuv420p[v{idx}]",
            )
        filters.extend(seg_filters)
        if source_has_audio:
            local_start = max(0, seg.source_start_ms - seek_ms)
            local_end = max(local_start + 1, seg.source_end_ms - seek_ms)
            s_str = _sec(local_start)
            e_str = _sec(local_end)
            filters.append(
                f"[{in_idx}:a:0]atrim=start={s_str}:end={e_str},asetpts=PTS-STARTPTS,"
                f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]"
            )

    if len(segments) == 1:
        v_asm = "[v0]"
        a_asm: str | None = "[a0]" if source_has_audio else None
    elif not has_crossfade:
        concat_ins: list[str] = []
        for idx in range(len(segments)):
            concat_ins.append(f"[v{idx}]")
            if source_has_audio:
                concat_ins.append(f"[a{idx}]")
        if source_has_audio:
            filters.append(f"{''.join(concat_ins)}concat=n={len(segments)}:v=1:a=1[vasm][aasm]")
            v_asm, a_asm = "[vasm]", "[aasm]"
        else:
            filters.append(f"{''.join(concat_ins)}concat=n={len(segments)}:v=1:a=0[vasm]")
            v_asm, a_asm = "[vasm]", None
    else:
        cur_v = "[v0]"
        cur_a = "[a0]" if source_has_audio else None
        acc_ms = segments[0].duration_ms
        for b_idx, d_ms in enumerate(prepared.boundary_crossfades_ms):
            next_v = f"[v{b_idx + 1}]"
            next_a = f"[a{b_idx + 1}]"
            next_dur = segments[b_idx + 1].duration_ms
            out_v = f"[vx{b_idx}]"
            if d_ms > 0:
                offset_s = max(0.0, (acc_ms - d_ms) / 1_000.0)
                dur_s = d_ms / 1_000.0
                filters.append(
                    f"{cur_v}{next_v}xfade=transition=fade:duration={dur_s:.3f}:offset={offset_s:.3f}{out_v}"
                )
                if source_has_audio and cur_a is not None:
                    out_a = f"[ax{b_idx}]"
                    filters.append(f"{cur_a}{next_a}acrossfade=d={dur_s:.3f}:c1=tri:c2=tri{out_a}")
                    cur_a = out_a
                acc_ms = acc_ms + next_dur - d_ms
            else:
                if source_has_audio and cur_a is not None:
                    out_a = f"[ax{b_idx}]"
                    filters.append(f"{cur_v}{cur_a}{next_v}{next_a}concat=n=2:v=1:a=1{out_v}{out_a}")
                    cur_a = out_a
                else:
                    filters.append(f"{cur_v}{next_v}concat=n=2:v=1:a=0{out_v}")
                acc_ms += next_dur
            cur_v = out_v
        v_asm, a_asm = cur_v, cur_a

    slices = prepared.timing_slices
    is_identity_timing = len(slices) == 1 and slices[0].kind == "normal" and abs(slices[0].speed_factor - 1.0) <= 1e-3
    if is_identity_timing:
        v_timed = v_asm
        a_timed = a_asm
    else:
        k = len(slices)
        if k > 1:
            v_split_outs = "".join(f"[vts_in{i}]" for i in range(k))
            filters.append(f"{v_asm}split={k}{v_split_outs}")
        else:
            filters.append(f"{v_asm}null[vts_in0]")

        non_freeze_indices = [i for i, sl in enumerate(slices) if sl.kind != "freeze"]
        if source_has_audio and a_asm is not None and non_freeze_indices:
            if len(non_freeze_indices) > 1:
                a_split_outs = "".join(f"[ats_in{i}]" for i in non_freeze_indices)
                filters.append(f"{a_asm}asplit={len(non_freeze_indices)}{a_split_outs}")
            else:
                filters.append(f"{a_asm}anull[ats_in{non_freeze_indices[0]}]")

        t_concat: list[str] = []
        for i, sl in enumerate(slices):
            if sl.kind == "freeze":
                t0 = max(0.0, (sl.start_ms - 20) / 1_000.0)
                t1 = t0 + 0.050
                hold_s = sl.freeze_hold_ms / 1_000.0
                filters.append(
                    f"[vts_in{i}]trim=start={t0:.3f}:end={t1:.3f},setpts=PTS-STARTPTS,"
                    f"tpad=stop_mode=clone:stop_duration={hold_s:.3f},trim=duration={hold_s:.3f},setpts=PTS-STARTPTS[vts{i}]"
                )
                t_concat.append(f"[vts{i}]")
                if source_has_audio:
                    filters.append(
                        f"anullsrc=r=44100:cl=stereo,atrim=duration={hold_s:.3f},asetpts=PTS-STARTPTS[ats{i}]"
                    )
                    t_concat.append(f"[ats{i}]")
            else:
                s_s = _sec(sl.start_ms)
                e_s = _sec(sl.end_ms)
                if abs(sl.speed_factor - 1.0) <= 1e-3:
                    filters.append(f"[vts_in{i}]trim=start={s_s}:end={e_s},setpts=PTS-STARTPTS[vts{i}]")
                    if source_has_audio:
                        filters.append(f"[ats_in{i}]atrim=start={s_s}:end={e_s},asetpts=PTS-STARTPTS[ats{i}]")
                else:
                    filters.append(
                        f"[vts_in{i}]trim=start={s_s}:end={e_s},setpts=(PTS-STARTPTS)/{sl.speed_factor:.5f}[vts{i}]"
                    )
                    if source_has_audio:
                        atempo_chain = _atempo_chain(sl.speed_factor)
                        filters.append(
                            f"[ats_in{i}]atrim=start={s_s}:end={e_s},asetpts=PTS-STARTPTS,{atempo_chain}[ats{i}]"
                        )
                t_concat.append(f"[vts{i}]")
                if source_has_audio:
                    t_concat.append(f"[ats{i}]")

        if source_has_audio:
            filters.append(f"{''.join(t_concat)}concat=n={k}:v=1:a=1[vtimed][atimed]")
            v_timed, a_timed = "[vtimed]", "[atimed]"
        else:
            filters.append(f"{''.join(t_concat)}concat=n={k}:v=1:a=0[vtimed]")
            v_timed, a_timed = "[vtimed]", None

    return CompiledEditFilterGraph(
        extra_input_args=(),
        filter_complex=";".join(filters),
        video_output_label=v_timed,
        audio_output_label=a_timed,
    )


def compile_post_optical_flow_edit_graph(
    prepared: PreparedCompositionEdits,
    source_has_audio: bool,
    output_frame_rate: int,
    overlay_png_paths: Sequence[Path],
    prepared_rally_hud: PreparedRallyHud | None = None,
) -> CompiledEditFilterGraph:
    """Compile Stages 4–5 (Lanczos upscale + Zoom + Color + crisp Text Overlays + Audio) after Optical Flow."""
    if len(overlay_png_paths) != len(prepared.placed_overlays):
        raise ValueError("One staged PNG path is required per placed overlay.")
    comp = prepared.composition
    out_w = int(comp.output_profile.get("width", 1080))
    out_h = int(comp.output_profile.get("height", 1920))
    source_input_count = 2 if source_has_audio else 1

    extra_inputs: list[str] = []
    for png_path in overlay_png_paths:
        extra_inputs.extend(["-framerate", str(output_frame_rate), "-loop", "1", "-i", str(png_path.resolve())])
    music_input_idx: int | None = None
    if prepared.music_track is not None:
        music_input_idx = source_input_count + len(overlay_png_paths)
        music_path = Path(prepared.music_track.asset_path).expanduser().resolve()
        extra_inputs.extend(["-stream_loop", "-1", "-i", str(music_path)])
    smash_sfx_idx: int | None = None
    if (
        source_has_audio
        and prepared_rally_hud is not None
        and prepared_rally_hud.smash_sfx_wav_path is not None
        and prepared_rally_hud.smash_sfx_wav_path.is_file()
    ):
        smash_sfx_idx = source_input_count + len(overlay_png_paths) + (1 if music_input_idx is not None else 0)
        extra_inputs.extend(["-i", str(prepared_rally_hud.smash_sfx_wav_path.resolve())])

    filters = [f"[0:v]scale={out_w}:{out_h}:flags=lanczos,setsar=1[vup]"]
    a_timed = "[1:a:0]" if source_has_audio else None
    return _finalize_post_timing_graph(
        prepared=prepared,
        filters=filters,
        extra_inputs=extra_inputs,
        v_timed="[vup]",
        a_timed=a_timed,
        source_has_audio=source_has_audio,
        output_frame_rate=output_frame_rate,
        source_input_count=source_input_count,
        music_input_idx=music_input_idx,
        smash_sfx_idx=smash_sfx_idx,
        source_fps=float(output_frame_rate),
        apply_fast_fps_interp=False,
        prepared_rally_hud=prepared_rally_hud,
    )


def _finalize_post_timing_graph(
    *,
    prepared: PreparedCompositionEdits,
    filters: list[str],
    extra_inputs: list[str],
    v_timed: str,
    a_timed: str | None,
    source_has_audio: bool,
    output_frame_rate: int | None,
    source_input_count: int,
    music_input_idx: int | None,
    source_fps: float | None,
    apply_fast_fps_interp: bool,
    smash_sfx_idx: int | None = None,
    prepared_rally_hud: PreparedRallyHud | None = None,
) -> CompiledEditFilterGraph:
    comp = prepared.composition
    out_w = int(comp.output_profile.get("width", 1080))
    out_h = int(comp.output_profile.get("height", 1920))
    slices = prepared.timing_slices

    cur_v = v_timed
    if apply_fast_fps_interp and output_frame_rate is not None:
        in_fps = float(source_fps) if source_fps is not None and source_fps > 0 else float(prepared.effective_fps)
        slow_speeds = [sl.speed_factor for sl in slices if sl.kind == "speed" and sl.speed_factor < 0.99]
        min_in_fps = in_fps * min(slow_speeds) if slow_speeds else in_fps
        if output_frame_rate > min_in_fps + 1.0:
            # Upsampling (e.g. 25/30 fps -> 60 fps) or slow-motion: use scene-aware smooth frame
            # interpolation BEFORE Zoom & Overlays so motion delivers 60/60 unique frames/sec
            # (eliminating 2-2-3 frame-repeat judder) while text overlays stay razor-sharp.
            filters.append(
                f"{cur_v}framerate=fps={output_frame_rate}:interp_start=0:interp_end=255:scene=8.2[vfps]"
            )
            cur_v = "[vfps]"
    for z_idx, zop in enumerate(prepared.zoom_operations):
        z_expr = _zoom_expr_escaped(zop)
        next_v = f"[vz{z_idx}]"
        filters.append(
            f"{cur_v}scale=w='trunc(iw*({z_expr})/2)*2':h='trunc(ih*({z_expr})/2)*2':eval=frame,"
            f"crop={out_w}:{out_h}:x='(iw-{out_w})*{zop.center_x:.4f}':y='(ih-{out_h})*{zop.center_y:.4f}'{next_v}"
        )
        cur_v = next_v

    for c_idx, cop in enumerate(prepared.color_operations):
        t0 = _sec(cop.timeline_start_ms)
        t1 = _sec(cop.timeline_end_ms or prepared.final_duration_ms)
        next_v = f"[vc{c_idx}]"
        filters.append(
            f"{cur_v}eq=contrast={cop.contrast:.4f}:brightness={cop.brightness:.4f}:"
            f"saturation={cop.saturation:.4f}:enable='between(t\\,{t0}\\,{t1})'{next_v}"
        )
        cur_v = next_v

    for ov_idx, ov in enumerate(prepared.placed_overlays):
        in_idx = source_input_count + ov_idx
        t0 = ov.start_ms / 1_000.0
        t1 = ov.end_ms / 1_000.0
        dur = max(0.06, t1 - t0)
        enter_anim = ov.animation
        exit_anim = ov.exit_animation if ov.exit_animation is not None else ov.animation
        enter_d = min(ov.enter_duration_ms / 1_000.0, dur * 0.45) if enter_anim is not TextAnimation.NONE else 0.0
        exit_d = min(ov.exit_duration_ms / 1_000.0, dur * 0.45) if exit_anim is not TextAnimation.NONE else 0.0

        plate_stages = [
            f"[{in_idx}:v]format=rgba",
            f"trim=duration={dur + 0.08:.3f}",
            "setpts=PTS-STARTPTS",
        ]

        # Alpha entrance/exit fades (for Fade, Slide, Scale/Pop)
        fade_anims = {
            TextAnimation.FADE,
            TextAnimation.SLIDE,
            TextAnimation.SLIDE_UP,
            TextAnimation.SCALE,
            TextAnimation.POP,
        }
        if enter_anim in fade_anims and enter_d >= 0.04:
            plate_stages.append(f"fade=t=in:st=0:d={enter_d:.3f}:alpha=1")
        if exit_anim in fade_anims and exit_d >= 0.04:
            plate_stages.append(f"fade=t=out:st={max(0.0, dur - exit_d):.3f}:d={exit_d:.3f}:alpha=1")

        # Typewriter progressive stepped reveal/erase on alpha channel (T runs 0..dur)
        enter_tw = enter_anim is TextAnimation.TYPEWRITER and enter_d >= 0.04
        exit_tw = exit_anim is TextAnimation.TYPEWRITER and exit_d >= 0.04
        if enter_tw or exit_tw:
            chars = max(1, ov.char_count)
            exit_part = (
                f"if(gt(T\\,{dur - exit_d:.3f})\\,max(0\\,floor(({dur:.3f}-T)/{exit_d:.3f}*{chars}+0.999)/{chars})\\,1)"
                if exit_tw
                else "1"
            )
            reveal_expr = (
                f"if(lt(T\\,{enter_d:.3f})\\,floor(T/{enter_d:.3f}*{chars}+1)/{chars}\\,{exit_part})"
                if enter_tw
                else exit_part
            )
            plate_stages.append(
                f"geq=r='r(X\\,Y)':g='g(X\\,Y)':b='b(X\\,Y)':"
                f"a='if(lte(X\\,({reveal_expr})*W)\\,alpha(X\\,Y)\\,0)'"
            )

        # Scale entrance/exit (centered dynamically during overlay)
        enter_sc = enter_anim in {TextAnimation.SCALE, TextAnimation.POP} and enter_d >= 0.04
        exit_sc = exit_anim in {TextAnimation.SCALE, TextAnimation.POP} and exit_d >= 0.04
        uses_scale = enter_sc or exit_sc
        if uses_scale:
            sc_exit = (
                f"if(gt(t\\,{dur - exit_d:.3f})\\,0.72+0.28*max(0\\,({dur:.3f}-t)/{exit_d:.3f})\\,1)"
                if exit_sc
                else "1"
            )
            sc_expr = (
                f"if(lt(t\\,{enter_d:.3f})\\,0.72+0.28*(t/{enter_d:.3f})\\,{sc_exit})"
                if enter_sc
                else sc_exit
            )
            plate_stages.append(
                f"scale=w='max(2\\,trunc(iw*({sc_expr})/2)*2)':"
                f"h='max(2\\,trunc(ih*({sc_expr})/2)*2)':eval=frame"
            )

        # Shift overlay plate PTS to exact timeline start t0
        if t0 > 0.0005:
            plate_stages.append(f"setpts=PTS+{t0:.3f}/TB")

        filters.append(f"{','.join(plate_stages)}[ovp{ov_idx}]")

        # Vertical Slide offset (evaluated in main timeline t in [t0, t1])
        slide_px = max(12.0, round(28.0 * ov.render_scale))
        dy_terms: list[str] = []
        if enter_anim in {TextAnimation.SLIDE, TextAnimation.SLIDE_UP} and enter_d >= 0.04:
            dy_terms.append(f"if(lt(t\\,{t0 + enter_d:.3f})\\,{slide_px:.1f}*(1-(t-{t0:.3f})/{enter_d:.3f})\\,0)")
        if exit_anim in {TextAnimation.SLIDE, TextAnimation.SLIDE_UP} and exit_d >= 0.04:
            dy_terms.append(f"if(gt(t\\,{t1 - exit_d:.3f})\\,{slide_px:.1f}*((t-{t1 - exit_d:.3f})/{exit_d:.3f})\\,0)")
        dy_suffix = ("+" + "+".join(dy_terms)) if dy_terms else ""

        next_v = f"[vov{ov_idx}]"
        if uses_scale:
            cx = ov.x + ov.width / 2.0
            cy = ov.y + ov.height / 2.0
            filters.append(
                f"{cur_v}[ovp{ov_idx}]overlay=x='{cx:.2f}-w/2':y='{cy:.2f}-h/2{dy_suffix}':"
                f"eval=frame:enable='between(t\\,{t0:.3f}\\,{t1:.3f})':eof_action=pass{next_v}"
            )
        else:
            y_expr = f"{ov.y}{dy_suffix}"
            filters.append(
                f"{cur_v}[ovp{ov_idx}]overlay=x={ov.x}:y='{y_expr}':"
                f"enable='between(t\\,{t0:.3f}\\,{t1:.3f})':eof_action=pass{next_v}"
            )
        cur_v = next_v

    if prepared_rally_hud is not None and prepared_rally_hud.config.is_enabled:
        from sports_shorts.rally_hud.progress_bar import build_rally_hud_filter_stages

        hud_fps = float(output_frame_rate or source_fps or prepared.effective_fps or 30.0)
        hud_filters, cur_v = build_rally_hud_filter_stages(
            cur_v,
            output_width=out_w,
            output_height=out_h,
            duration_s=max(0.05, prepared.final_duration_ms / 1_000.0),
            config=prepared_rally_hud.config,
            ass_path=prepared_rally_hud.ass_path,
            hit_timestamps=prepared_rally_hud.hit_timestamps,
            fps=hud_fps,
        )
        filters.extend(hud_filters)

    fps_tail = f"fps=fps={output_frame_rate}," if output_frame_rate is not None else ""
    filters.append(f"{cur_v}{fps_tail}format=yuv420p,setsar=1[vfinal]")

    # 5. Audio processing: commentary gain/loudnorm + music/ducking + fades
    final_s = max(0.05, prepared.final_duration_ms / 1_000.0)
    a_final_label: str | None = None
    gain_op = prepared.audio_gain
    fade_op = prepared.audio_fade
    music_op = prepared.music_track

    if source_has_audio and a_timed is not None:
        cur_a = a_timed
        commentary_audible = True
        if gain_op is not None:
            if not gain_op.keep_commentary:
                filters.append(f"{cur_a}volume=0.0[acomm_mute]")
                cur_a = "[acomm_mute]"
                commentary_audible = False
            else:
                g_chain: list[str] = []
                if abs(gain_op.gain_db) > 1e-3:
                    g_chain.append(f"volume={gain_op.gain_db:+.2f}dB")
                if gain_op.loudness_normalize:
                    g_chain.append(
                        f"loudnorm=I={gain_op.target_lufs:.1f}:TP={gain_op.true_peak_dbtp:.1f}:LRA=11,"
                        "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
                    )
                if g_chain:
                    filters.append(f"{cur_a}{','.join(g_chain)}[acomm_gain]")
                    cur_a = "[acomm_gain]"

        if music_op is not None and music_input_idx is not None:
            m_chain = _music_prep_chain(music_input_idx, music_op, final_s)
            filters.append(f"{m_chain}[amus0]")
            if music_op.duck_under_commentary and commentary_audible:
                ratio = max(2.0, min(12.0, 1.0 + music_op.duck_amount_db / 2.0))
                filters.append(f"{cur_a}asplit=2[acomm_main][acomm_sc]")
                filters.append(
                    f"[amus0][acomm_sc]sidechaincompress=threshold=0.025:ratio={ratio:.1f}:"
                    f"attack=20:release=280[amus_duck]"
                )
                filters.append(
                    "[acomm_main][amus_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95:attack=5:release=50[amixout]"
                )
            else:
                filters.append(
                    f"{cur_a}[amus0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                    "alimiter=limit=0.95:attack=5:release=50[amixout]"
                )
            cur_a = "[amixout]"

        if smash_sfx_idx is not None:
            filters.append(
                f"{cur_a}[{smash_sfx_idx}:a:0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                "alimiter=limit=0.95:attack=5:release=50[asmashout]"
            )
            cur_a = "[asmashout]"

        fade_parts = _audio_fade_parts(fade_op, final_s)
        if (
            not fade_parts
            and prepared_rally_hud is not None
            and prepared_rally_hud.config.loop_audio_polish
            and final_s >= 0.40
        ):
            loop_d = min(0.070, final_s / 6.0)
            fade_parts = [
                f"afade=t=in:st=0:d={loop_d:.3f}",
                f"afade=t=out:st={max(0.0, final_s - loop_d):.3f}:d={loop_d:.3f}",
            ]
        trim_lock = f"atrim=duration={final_s:.3f},asetpts=PTS-STARTPTS"
        if fade_parts:
            filters.append(f"{cur_a}{trim_lock},{','.join(fade_parts)}[afinal]")
            a_final_label = "[afinal]"
        else:
            filters.append(f"{cur_a}{trim_lock}[afinal]")
            a_final_label = "[afinal]"
    elif music_op is not None and music_input_idx is not None:
        m_chain = _music_prep_chain(music_input_idx, music_op, final_s)
        fade_parts = _audio_fade_parts(fade_op, final_s)
        tail = f",{','.join(fade_parts)}" if fade_parts else ""
        filters.append(
            f"{m_chain},atrim=duration={final_s:.3f},asetpts=PTS-STARTPTS,"
            f"alimiter=limit=0.95:attack=5:release=50{tail}[afinal]"
        )
        a_final_label = "[afinal]"

    return CompiledEditFilterGraph(
        extra_input_args=tuple(extra_inputs),
        filter_complex=";".join(filters),
        video_output_label="[vfinal]",
        audio_output_label=a_final_label,
    )


def _music_prep_chain(input_idx: int, music_op, final_s: float) -> str:
    off_s = music_op.asset_offset_ms / 1_000.0
    parts = [
        f"[{input_idx}:a]atrim=start={off_s:.3f}:duration={final_s:.3f}",
        "asetpts=PTS-STARTPTS",
        "aresample=44100",
        "aformat=sample_fmts=fltp:channel_layouts=stereo",
        f"volume={music_op.gain_db:+.2f}dB",
    ]
    if music_op.fade_in_ms > 0:
        fi = min(final_s / 2.0, music_op.fade_in_ms / 1_000.0)
        if fi >= 0.02:
            parts.append(f"afade=t=in:st=0:d={fi:.3f}")
    if music_op.fade_out_ms > 0:
        fo = min(final_s / 2.0, music_op.fade_out_ms / 1_000.0)
        if fo >= 0.02:
            parts.append(f"afade=t=out:st={max(0.0, final_s - fo):.3f}:d={fo:.3f}")
    return ",".join(parts)


def _audio_fade_parts(fade_op, final_s: float) -> list[str]:
    if fade_op is None:
        return []
    parts: list[str] = []
    if fade_op.fade_in_ms > 0:
        fi = min(final_s / 2.0, fade_op.fade_in_ms / 1_000.0)
        if fi >= 0.02:
            parts.append(f"afade=t=in:st=0:d={fi:.3f}")
    if fade_op.fade_out_ms > 0:
        fo = min(final_s / 2.0, fade_op.fade_out_ms / 1_000.0)
        if fo >= 0.02:
            parts.append(f"afade=t=out:st={max(0.0, final_s - fo):.3f}:d={fo:.3f}")
    return parts


def _atempo_chain(factor: float) -> str:
    """Build valid FFmpeg atempo stages where each stage stays within [0.5, 2.0]."""
    remaining = factor
    stages: list[str] = []
    while remaining < 0.5 - 1e-6:
        stages.append("atempo=0.5000")
        remaining /= 0.5
    while remaining > 2.0 + 1e-6:
        stages.append("atempo=2.0000")
        remaining /= 2.0
    stages.append(f"atempo={max(0.5, min(2.0, remaining)):.5f}")
    return ",".join(stages)


def _zoom_expr_escaped(zop: ZoomOperation) -> str:
    t0 = zop.timeline_start_ms / 1_000.0
    t1 = zop.timeline_end_ms / 1_000.0
    span = max(0.01, t1 - t0)
    extra = zop.max_zoom - 1.0
    between = f"between(t\\,{t0:.3f}\\,{t1:.3f})"
    if zop.direction is ZoomDirection.IN:
        return f"1+{extra:.4f}*{between}*(t-{t0:.3f})/{span:.3f}"
    if zop.direction is ZoomDirection.OUT:
        return f"1+{extra:.4f}*{between}*(1-(t-{t0:.3f})/{span:.3f})"
    return f"1+{extra:.4f}*{between}*(1-abs(2*(t-{t0:.3f})/{span:.3f}-1))"


def _sec(milliseconds: int) -> str:
    return f"{milliseconds / 1_000.0:.3f}"
