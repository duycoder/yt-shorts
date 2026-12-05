"""Cancellable FFmpeg rendering with staged, no-overwrite publication."""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Mapping

if TYPE_CHECKING:
    from sports_shorts.rally_hud.service import PreparedRallyHud

from sports_shorts.clips.encoders import (
    CPU_FALLBACK_ENCODER,
    VideoEncoderSelection,
    select_video_encoder,
)
from sports_shorts.clips.models import (
    ClipSegment,
    MotionInterpolationMode,
    RenderConfig,
    RenderedArtifact,
    ShortComposition,
)
from sports_shorts.clips.optical_flow import (
    interpolate_video_optical_flow,
    proxy_dimensions_for_optical_flow,
)
from sports_shorts.core.errors import (
    ClipGenerationError,
    EditingError,
    RenderCancelled,
    RenderTimeout,
    RenderToolUnavailable,
)
from sports_shorts.core.runtime_config import EncoderPreference
from sports_shorts.editing.ffmpeg_graph import (
    compile_ffmpeg_edit_graph,
    compile_post_optical_flow_edit_graph,
    compile_pre_optical_flow_edit_graph,
)
from sports_shorts.editing.overlays import save_overlay_png
from sports_shorts.editing.planner import PreparedCompositionEdits, prepare_composition_edits
from sports_shorts.media.models import MediaSource

RenderProgress = Callable[[int, str], None]
CommandRunner = Callable[[list[str], int, float, threading.Event | None, RenderProgress | None], None]


def cleanup_stale_staging_dirs(output_directory: Path, *, max_age_hours: float = 24.0) -> int:
    """Safely remove abandoned .sports_shorts_* staging directories left by abrupt crashes."""
    removed = 0
    if not output_directory.is_dir():
        return 0
    cutoff = time.time() - max(0.0, max_age_hours) * 3600.0
    try:
        for entry in output_directory.iterdir():
            if not entry.is_dir() or not entry.name.startswith(".sports_shorts_"):
                continue
            try:
                if entry.stat().st_mtime <= cutoff:
                    shutil.rmtree(entry, ignore_errors=True)
                    if not entry.exists():
                        removed += 1
            except OSError:
                continue
    except OSError:
        return removed
    return removed


_WINDOWS_CMD_EXTERNALIZE_THRESHOLD = 8_000
_FFMPEG_FILTER_FLAG_CACHE: dict[str, str] = {}
_FFMPEG_MAJOR_RE = re.compile(r"ffmpeg\s+version\s+n?(\d+)\.", re.IGNORECASE)


def _filter_complex_file_flag(ffmpeg_path: str) -> str:
    """Return '-/filter_complex' for FFmpeg 7+ (incl. 9.0.2) or '-filter_complex_script' for FFmpeg <=6."""
    cached = _FFMPEG_FILTER_FLAG_CACHE.get(ffmpeg_path)
    if cached is not None:
        return cached
    flag = "-/filter_complex"
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        first = (proc.stdout or proc.stderr).splitlines()[0] if (proc.stdout or proc.stderr) else ""
        match = _FFMPEG_MAJOR_RE.search(first)
        if match is not None and int(match.group(1)) < 7:
            flag = "-filter_complex_script"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    _FFMPEG_FILTER_FLAG_CACHE[ffmpeg_path] = flag
    return flag


def _externalize_long_filter_graph(
    command: list[str],
    staging_dir: Path,
    stem: str,
    ffmpeg_path: str,
) -> list[str]:
    """Write long -filter_complex strings to a staged UTF-8 file to avoid Windows 32,767-char WinError 206."""
    approx_cmd_len = sum(len(arg) + 3 for arg in command)
    if approx_cmd_len <= _WINDOWS_CMD_EXTERNALIZE_THRESHOLD:
        return command
    try:
        fc_idx = command.index("-filter_complex")
    except ValueError:
        return command
    if fc_idx + 1 >= len(command):
        return command
    graph_text = command[fc_idx + 1]
    script_path = (staging_dir / f"{stem}.ffgraph.txt").resolve()
    script_path.write_text(graph_text, encoding="utf-8")
    updated = list(command)
    updated[fc_idx] = _filter_complex_file_flag(ffmpeg_path)
    updated[fc_idx + 1] = str(script_path)
    return updated


class FfmpegRenderer:
    def __init__(
        self,
        ffmpeg_path: str | None = None,
        command_runner: CommandRunner | None = None,
        encoder_preference: EncoderPreference = EncoderPreference.CPU_ONLY,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path or shutil.which("ffmpeg")
        self.command_runner = command_runner or self._run_ffmpeg
        self.encoder_preference = encoder_preference
        self.last_used_encoder: VideoEncoderSelection = CPU_FALLBACK_ENCODER
        self.last_hud_warnings: tuple[str, ...] = ()

    def render(
        self,
        source: MediaSource,
        compositions: tuple[ShortComposition, ...],
        config: RenderConfig,
        progress: RenderProgress | None = None,
        cancel_event: threading.Event | None = None,
        prepared_edits_by_comp_id: Mapping[str, PreparedCompositionEdits] | None = None,
        preanalyzed_hits_by_comp_id: Mapping[str, object] | None = None,
        sport: str = "badminton",
        participants: Sequence[str] = (),
    ) -> tuple[RenderedArtifact, ...]:
        if not self.ffmpeg_path:
            raise RenderToolUnavailable(
                "FFmpeg was not found. Install FFmpeg and add its bin folder to PATH, then restart the app."
            )
        if not source.local_path or not Path(source.local_path).is_file():
            raise ClipGenerationError("The source video is missing or is not a local file.")
        if not compositions:
            raise ClipGenerationError("There are no Short compositions to render.")

        source_path = Path(source.local_path).expanduser().resolve()
        output_directory = Path(config.output_directory).expanduser().resolve()
        try:
            output_directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ClipGenerationError(f"The output folder could not be created: {exc}") from exc

        if config.output_filenames is not None:
            if len(config.output_filenames) != len(compositions):
                raise ClipGenerationError("Custom output filename count must match the number of Shorts.")
            resolved_paths: list[Path] = []
            for raw_name in config.output_filenames:
                candidate_path = (output_directory / raw_name).resolve()
                if candidate_path.parent != output_directory:
                    raise ClipGenerationError(f"Output filename escapes the destination folder: {raw_name}")
                resolved_paths.append(candidate_path)
            if len(set(resolved_paths)) != len(resolved_paths):
                raise ClipGenerationError("Custom export filenames must be unique.")
            final_paths = tuple(resolved_paths)
        else:
            final_paths = tuple(output_directory / f"short_{index + 1:03d}.mp4" for index in range(len(compositions)))
        collisions = [path.name for path in final_paths if path.exists()]
        if collisions:
            raise ClipGenerationError(
                "These output files already exist and were left unchanged: " + ", ".join(collisions)
            )
        if any(path.resolve() == source_path for path in final_paths):
            raise ClipGenerationError("An output path points to the source video. Choose another output folder.")

        cleanup_stale_staging_dirs(output_directory)
        active_encoder = (
            select_video_encoder(self.encoder_preference, ffmpeg_path=self.ffmpeg_path)
            if self.encoder_preference is not EncoderPreference.CPU_ONLY
            else CPU_FALLBACK_ENCODER
        )
        self.last_used_encoder = active_encoder
        self.last_hud_warnings = ()
        self.last_youtube_packs = ()
        hud_warnings: list[str] = []
        youtube_packs: list[object] = []

        published: list[RenderedArtifact] = []
        try:
            with tempfile.TemporaryDirectory(prefix=".sports_shorts_", dir=output_directory) as temporary:
                staging = Path(temporary)
                for index, (composition, final_path) in enumerate(zip(compositions, final_paths, strict=True)):
                    _check_cancelled(cancel_event)
                    staged_path = staging / final_path.name
                    prepared_edits: PreparedCompositionEdits | None = None
                    overlay_paths: list[Path] = []
                    render_duration_ms = composition.duration_ms
                    if config.edit_plan.has_active_effects:
                        prepared_edits = (
                            prepared_edits_by_comp_id.get(composition.composition_id)
                            if prepared_edits_by_comp_id is not None
                            else None
                        )
                        if prepared_edits is None:
                            prepared_edits = prepare_composition_edits(
                                source,
                                composition,
                                config.edit_plan,
                                output_frame_rate=config.output_frame_rate,
                            )
                        render_duration_ms = prepared_edits.final_duration_ms
                        for ov_idx, ov in enumerate(prepared_edits.placed_overlays):
                            _check_cancelled(cancel_event)
                            ov_path = staging / f"ov_{index:03d}_{ov_idx:03d}.png"
                            try:
                                save_overlay_png(ov, ov_path)
                            except OSError as exc:
                                raise EditingError(f"Could not stage text/caption overlay: {exc}") from exc
                            overlay_paths.append(ov_path)

                    def item_progress(percent: int, message: str, *, item_index: int = index) -> None:
                        if progress:
                            overall = int(((item_index + min(100, max(0, percent)) / 100) / len(compositions)) * 95)
                            progress(overall, message)

                    source_fps = source.metadata.frame_rate or 30.0
                    has_slowmo = bool(
                        prepared_edits is not None
                        and any(sl.kind == "speed" and sl.speed_factor < 0.99 for sl in prepared_edits.timing_slices)
                    )
                    is_real_runner = getattr(self.command_runner, "__func__", None) is FfmpegRenderer._run_ffmpeg
                    use_optical_flow = (
                        is_real_runner
                        and config.motion_interpolation is MotionInterpolationMode.OPTICAL_FLOW
                        and config.output_frame_rate is not None
                        and (config.output_frame_rate > source_fps + 1.0 or has_slowmo)
                    )

                    prepared_rally_hud: PreparedRallyHud | None = None
                    if config.rally_hud.has_any_feature:
                        from sports_shorts.editing.overlays import broadcast_rects_in_output
                        from sports_shorts.rally_hud.service import prepare_rally_hud_for_composition

                        protected_boxes = tuple(
                            (r.x, r.y, r.width, r.height)
                            for r in broadcast_rects_in_output(composition.output_profile)
                        )
                        timed_overlay_boxes = (
                            tuple(
                                (
                                    ov.x,
                                    ov.y,
                                    ov.width,
                                    ov.height,
                                    ov.start_ms / 1_000.0,
                                    ov.end_ms / 1_000.0,
                                )
                                for ov in prepared_edits.placed_overlays
                            )
                            if prepared_edits is not None
                            else ()
                        )
                        overlay_text_lines = (
                            tuple(" ".join(ov.lines) for ov in prepared_edits.placed_overlays if ov.lines)
                            if prepared_edits is not None
                            else ()
                        )
                        pre_hits = (
                            preanalyzed_hits_by_comp_id.get(composition.composition_id)
                            if preanalyzed_hits_by_comp_id is not None
                            else None
                        )
                        if progress:
                            progress(
                                int((index / len(compositions)) * 95),
                                "Analyzing rally audio hits & preparing HUD…",
                            )
                        prepared_rally_hud = prepare_rally_hud_for_composition(
                            source=source,
                            source_path=source_path,
                            composition=composition,
                            config=config.rally_hud,
                            staging_dir=staging,
                            output_stem=final_path.stem,
                            output_directory=output_directory,
                            render_duration_ms=render_duration_ms,
                            ffmpeg_path=self.ffmpeg_path,
                            protected_rects=protected_boxes,
                            timed_protected_rects=timed_overlay_boxes,
                            preanalyzed_hits=pre_hits,
                            clip_index=index,
                            text_overlay_lines=overlay_text_lines,
                            participants=participants,
                            sport=sport,
                            cancel_event=cancel_event,
                        )
                        hud_warnings.extend(prepared_rally_hud.warnings)
                        if prepared_rally_hud.youtube_metadata is not None:
                            youtube_packs.append(prepared_rally_hud.youtube_metadata)

                    if use_optical_flow and config.output_frame_rate is not None:
                        active_encoder = self._render_with_optical_flow(
                            source_path=source_path,
                            composition=composition,
                            has_audio=source.metadata.audio_stream_count > 0,
                            target_fps=config.output_frame_rate,
                            render_duration_ms=render_duration_ms,
                            timeout_seconds=config.timeout_seconds,
                            staging=staging,
                            item_index=index,
                            staged_path=staged_path,
                            prepared_edits=prepared_edits,
                            overlay_paths=tuple(overlay_paths),
                            active_encoder=active_encoder,
                            cancel_event=cancel_event,
                            item_progress=item_progress,
                            prepared_rally_hud=prepared_rally_hud,
                        )
                        self.last_used_encoder = active_encoder
                    else:
                        command = self.build_command(
                            self.ffmpeg_path,
                            source_path,
                            composition,
                            source.metadata.audio_stream_count > 0,
                            config.output_frame_rate,
                            staged_path,
                            prepared_edits=prepared_edits,
                            overlay_png_paths=tuple(overlay_paths),
                            encoder=active_encoder,
                            source_fps=source.metadata.frame_rate,
                            prepared_rally_hud=prepared_rally_hud,
                        )
                        command = _externalize_long_filter_graph(
                            command,
                            staging,
                            f"filter_{index:03d}",
                            self.ffmpeg_path,
                        )

                        try:
                            self.command_runner(
                                command,
                                render_duration_ms,
                                config.timeout_seconds,
                                cancel_event,
                                item_progress,
                            )
                        except ClipGenerationError:
                            if not active_encoder.is_hardware:
                                raise
                            # Automatic reliable CPU fallback if hardware encode fails at runtime.
                            active_encoder = CPU_FALLBACK_ENCODER
                            self.last_used_encoder = CPU_FALLBACK_ENCODER
                            if staged_path.exists():
                                staged_path.unlink(missing_ok=True)
                            fallback_command = self.build_command(
                                self.ffmpeg_path,
                                source_path,
                                composition,
                                source.metadata.audio_stream_count > 0,
                                config.output_frame_rate,
                                staged_path,
                                prepared_edits=prepared_edits,
                                overlay_png_paths=tuple(overlay_paths),
                                encoder=CPU_FALLBACK_ENCODER,
                                source_fps=source.metadata.frame_rate,
                                prepared_rally_hud=prepared_rally_hud,
                            )
                            fallback_command = _externalize_long_filter_graph(
                                fallback_command,
                                staging,
                                f"filter_{index:03d}_cpu",
                                self.ffmpeg_path,
                            )
                            if progress:
                                progress(0, "Hardware encoder failed; falling back safely to CPU (libx264)…")
                            self.command_runner(
                                fallback_command,
                                render_duration_ms,
                                config.timeout_seconds,
                                cancel_event,
                                item_progress,
                            )
                    if not staged_path.is_file() or staged_path.stat().st_size <= 0:
                        raise ClipGenerationError("FFmpeg completed without creating a playable MP4 output.")

                _check_cancelled(cancel_event)
                for index, (composition, staged_path, final_path) in enumerate(
                    zip(compositions, (staging / path.name for path in final_paths), final_paths, strict=True)
                ):
                    _check_cancelled(cancel_event)
                    identity = _file_identity(staged_path)
                    try:
                        # A hard link publishes the complete file atomically and fails if the name exists.
                        os.link(staged_path, final_path)
                    except FileExistsError as exc:
                        raise ClipGenerationError(
                            f"{final_path.name} appeared during rendering and was not overwritten."
                        ) from exc
                    except OSError as exc:
                        raise ClipGenerationError(
                            "The output folder does not support safe no-overwrite publishing. Choose a local NTFS folder."
                        ) from exc
                    published.append(RenderedArtifact(composition, final_path, identity))
                    if progress:
                        progress(95 + int(5 * (index + 1) / len(compositions)), "Publishing completed MP4 files…")

            self.last_hud_warnings = tuple(dict.fromkeys(hud_warnings))
            self.last_youtube_packs = tuple(youtube_packs)
            return tuple(published)
        except Exception:
            self.remove_artifacts(tuple(published))
            raise

    def _render_with_optical_flow(
        self,
        *,
        source_path: Path,
        composition: ShortComposition,
        has_audio: bool,
        target_fps: int,
        render_duration_ms: int,
        timeout_seconds: float,
        staging: Path,
        item_index: int,
        staged_path: Path,
        prepared_edits: PreparedCompositionEdits | None,
        overlay_paths: tuple[Path, ...],
        active_encoder: VideoEncoderSelection,
        cancel_event: threading.Event | None,
        item_progress: RenderProgress,
        prepared_rally_hud: PreparedRallyHud | None = None,
    ) -> VideoEncoderSelection:
        """3-stage multi-core Optical Flow render: native-crop proxy -> parallel MCI -> crisp upscale & overlays."""
        has_effects = prepared_edits is not None and prepared_edits.effective_plan.has_active_effects
        active_segments = prepared_edits.composition.segments if has_effects and prepared_edits else composition.segments
        source_input_args, segment_bindings, _source_input_count = _plan_source_inputs(source_path, active_segments)

        out_w = int(composition.output_profile.get("width", 1080))
        out_h = int(composition.output_profile.get("height", 1920))
        transforms = composition.output_profile.get("segment_transforms", [])
        first_transform = transforms[0] if isinstance(transforms, list) and transforms and isinstance(transforms[0], dict) else None
        proxy_w, proxy_h = proxy_dimensions_for_optical_flow(first_transform, out_w, out_h)

        # Stage 1: Fast native-crop pre-render (all-intra keyframe proxy for exact chunk slicing)
        of_base = (staging / f"of_base_{item_index:03d}.mp4").resolve()
        if has_effects and prepared_edits is not None:
            pre = compile_pre_optical_flow_edit_graph(
                prepared=prepared_edits,
                source_has_audio=has_audio,
                output_frame_rate=target_fps,
                segment_video_builder=_video_transform_filters,
                segment_bindings=segment_bindings,
                proxy_dimensions=(proxy_w, proxy_h),
            )
            pre_fc = pre.filter_complex
            pre_v = pre.video_output_label
            pre_a = pre.audio_output_label
        else:
            filters: list[str] = []
            concat_ins: list[str] = []
            for idx, (seg, (in_idx, seek_ms)) in enumerate(zip(composition.segments, segment_bindings, strict=True)):
                tr_dict = (
                    dict(transforms[idx])
                    if isinstance(transforms, list) and idx < len(transforms) and isinstance(transforms[idx], dict)
                    else None
                )
                if tr_dict is not None:
                    tr_dict["output_width"] = proxy_w
                    tr_dict["output_height"] = proxy_h
                filters.extend(_video_transform_filters(seg, idx, tr_dict, input_index=in_idx, seek_offset_ms=seek_ms))
                concat_ins.append(f"[v{idx}]")
                if has_audio:
                    ls = max(0, seg.source_start_ms - seek_ms)
                    le = max(ls + 1, seg.source_end_ms - seek_ms)
                    filters.append(f"[{in_idx}:a:0]atrim=start={_seconds(ls)}:end={_seconds(le)},asetpts=PTS-STARTPTS[a{idx}]")
                    concat_ins.append(f"[a{idx}]")
            if has_audio:
                filters.append(f"{''.join(concat_ins)}concat=n={len(composition.segments)}:v=1:a=1[vcat][acat]")
                pre_v, pre_a = "[vcat]", "[acat]"
            else:
                filters.append(f"{''.join(concat_ins)}concat=n={len(composition.segments)}:v=1:a=0[vcat]")
                pre_v, pre_a = "[vcat]", None
            pre_fc = ";".join(filters)

        pre_cmd = [
            self.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-threads",
            "0",
            *source_input_args,
            "-filter_complex",
            pre_fc,
            "-map",
            pre_v,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "1",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
        ]
        if pre_a is not None:
            pre_cmd.extend(["-map", pre_a, "-c:a", "aac", "-b:a", "192k"])
        else:
            pre_cmd.append("-an")
        pre_cmd.extend(["-progress", "pipe:1", "-stats_period", "0.25", str(of_base)])
        pre_cmd = _externalize_long_filter_graph(pre_cmd, staging, f"of_pre_{item_index:03d}", self.ffmpeg_path)
        self.command_runner(
            pre_cmd,
            render_duration_ms,
            timeout_seconds,
            cancel_event,
            lambda p, _m: item_progress(int(p * 0.10), "Preparing Optical Flow base clip…"),
        )

        # Stage 2: Multi-core parallel Optical Flow (MCI OBMC) chunk interpolation
        concat_list = interpolate_video_optical_flow(
            self.ffmpeg_path,
            of_base,
            target_fps,
            render_duration_ms,
            staging / f"of_chunks_{item_index:03d}",
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            progress=lambda p, m: item_progress(10 + int(p * 0.70), m),
        )

        # Stage 3: Final Lanczos upscale + Zoom + Color + crisp Text Overlays at native target_fps + Audio
        def build_final_cmd(enc: VideoEncoderSelection) -> list[str]:
            base_inputs = ["-f", "concat", "-safe", "0", "-i", str(concat_list)]
            if has_audio:
                base_inputs.extend(["-i", str(of_base)])
            if has_effects and prepared_edits is not None:
                post = compile_post_optical_flow_edit_graph(
                    prepared=prepared_edits,
                    source_has_audio=has_audio,
                    output_frame_rate=target_fps,
                    overlay_png_paths=overlay_paths,
                    prepared_rally_hud=prepared_rally_hud,
                )
                cmd = [
                    self.ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-threads",
                    "0",
                    *base_inputs,
                    *post.extra_input_args,
                    "-filter_complex",
                    post.filter_complex,
                    "-map",
                    post.video_output_label,
                    *enc.ffmpeg_args,
                ]
                if post.audio_output_label is not None:
                    cmd.extend(["-map", post.audio_output_label, "-c:a", "aac", "-b:a", "160k"])
                else:
                    cmd.append("-an")
            else:
                if prepared_rally_hud is not None and prepared_rally_hud.config.is_enabled:
                    from sports_shorts.rally_hud.progress_bar import build_rally_hud_filter_stages

                    post_filters = [f"[0:v]scale={out_w}:{out_h}:flags=lanczos,fps=fps={target_fps}[vpre_hud]"]
                    hud_stages, hud_lbl = build_rally_hud_filter_stages(
                        "[vpre_hud]",
                        output_width=out_w,
                        output_height=out_h,
                        duration_s=max(0.05, render_duration_ms / 1_000.0),
                        config=prepared_rally_hud.config,
                        ass_path=prepared_rally_hud.ass_path,
                        hit_timestamps=prepared_rally_hud.hit_timestamps,
                        fps=float(target_fps),
                    )
                    post_filters.extend(hud_stages)
                    post_filters.append(f"{hud_lbl}format=yuv420p,setsar=1[vfinal]")
                    post_fc = ";".join(post_filters)
                else:
                    post_fc = f"[0:v]scale={out_w}:{out_h}:flags=lanczos,fps=fps={target_fps},format=yuv420p,setsar=1[vfinal]"
                cmd = [
                    self.ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-threads",
                    "0",
                    *base_inputs,
                    "-filter_complex",
                    post_fc,
                    "-map",
                    "[vfinal]",
                    *enc.ffmpeg_args,
                ]
                if has_audio:
                    cmd.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "160k"])
                else:
                    cmd.append("-an")
            cmd.extend(
                [
                    "-map_metadata",
                    "-1",
                    "-movflags",
                    "+faststart",
                    "-progress",
                    "pipe:1",
                    "-stats_period",
                    "0.25",
                    str(staged_path.resolve()),
                ]
            )
            return cmd

        final_cmd = _externalize_long_filter_graph(
            build_final_cmd(active_encoder), staging, f"of_post_{item_index:03d}", self.ffmpeg_path
        )
        try:
            self.command_runner(
                final_cmd,
                render_duration_ms,
                timeout_seconds,
                cancel_event,
                lambda p, m: item_progress(80 + int(p * 0.20), m),
            )
            return active_encoder
        except ClipGenerationError:
            if not active_encoder.is_hardware:
                raise
            if staged_path.exists():
                staged_path.unlink(missing_ok=True)
            cpu_cmd = _externalize_long_filter_graph(
                build_final_cmd(CPU_FALLBACK_ENCODER), staging, f"of_post_{item_index:03d}_cpu", self.ffmpeg_path
            )
            item_progress(80, "Hardware encoder failed; falling back safely to CPU (libx264)…")
            self.command_runner(
                cpu_cmd,
                render_duration_ms,
                timeout_seconds,
                cancel_event,
                lambda p, m: item_progress(80 + int(p * 0.20), m),
            )
            return CPU_FALLBACK_ENCODER

    @staticmethod
    def build_command(
        ffmpeg_path: str,
        source_path: Path,
        composition: ShortComposition,
        has_audio: bool,
        output_frame_rate: int | None,
        output_path: Path,
        prepared_edits: PreparedCompositionEdits | None = None,
        overlay_png_paths: tuple[Path, ...] = (),
        encoder: VideoEncoderSelection = CPU_FALLBACK_ENCODER,
        source_fps: float | None = None,
        prepared_rally_hud: PreparedRallyHud | None = None,
    ) -> list[str]:
        active_segments = (
            prepared_edits.composition.segments
            if (prepared_edits is not None and prepared_edits.effective_plan.has_active_effects)
            else composition.segments
        )
        source_input_args, segment_bindings, source_input_count = _plan_source_inputs(source_path, active_segments)

        if prepared_edits is not None and prepared_edits.effective_plan.has_active_effects:
            compiled = compile_ffmpeg_edit_graph(
                prepared=prepared_edits,
                source_has_audio=has_audio,
                output_frame_rate=output_frame_rate,
                overlay_png_paths=overlay_png_paths,
                segment_video_builder=_video_transform_filters,
                segment_bindings=segment_bindings,
                source_input_count=source_input_count,
                source_fps=source_fps,
                prepared_rally_hud=prepared_rally_hud,
            )
            args = [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-threads",
                "0",
                *source_input_args,
                *compiled.extra_input_args,
                "-filter_complex",
                compiled.filter_complex,
                "-map",
                compiled.video_output_label,
                *encoder.ffmpeg_args,
            ]
            if compiled.audio_output_label is not None:
                args.extend(["-map", compiled.audio_output_label, "-c:a", "aac", "-b:a", "160k"])
            else:
                args.append("-an")
            args.extend(
                [
                    "-map_metadata",
                    "-1",
                    "-movflags",
                    "+faststart",
                    "-progress",
                    "pipe:1",
                    "-stats_period",
                    "0.25",
                    str(output_path.resolve()),
                ]
            )
            return args

        filters: list[str] = []
        concat_inputs: list[str] = []
        segment_transforms = composition.output_profile.get("segment_transforms", [])
        for index, (segment, (in_idx, seek_ms)) in enumerate(zip(composition.segments, segment_bindings, strict=True)):
            local_start_ms = segment.source_start_ms - seek_ms
            local_end_ms = segment.source_end_ms - seek_ms
            start = _seconds(local_start_ms)
            end = _seconds(local_end_ms)
            transform = (
                segment_transforms[index]
                if isinstance(segment_transforms, list) and index < len(segment_transforms)
                else None
            )
            filters.extend(
                _video_transform_filters(
                    segment,
                    index,
                    transform,
                    input_index=in_idx,
                    seek_offset_ms=seek_ms,
                )
            )
            concat_inputs.append(f"[v{index}]")
            if has_audio:
                filters.append(
                    f"[{in_idx}:a:0]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[a{index}]"
                )
                concat_inputs.append(f"[a{index}]")

        audio_flag = "a=1" if has_audio else "a=0"
        if has_audio:
            filters.append(
                f"{''.join(concat_inputs)}concat=n={len(composition.segments)}:v=1:{audio_flag}[vcat][acat]"
            )
        else:
            filters.append(
                f"{''.join(concat_inputs)}concat=n={len(composition.segments)}:v=1:{audio_flag}[vcat]"
            )
        if output_frame_rate is not None:
            if source_fps is not None and source_fps > 0 and output_frame_rate > source_fps + 1.0:
                filters.append(
                    f"[vcat]framerate=fps={output_frame_rate}:interp_start=0:interp_end=255:scene=8.2[vout]"
                )
            else:
                filters.append(f"[vcat]fps=fps={output_frame_rate}[vout]")
            video_label = "[vout]"
        else:
            video_label = "[vcat]"

        if prepared_rally_hud is not None and prepared_rally_hud.config.is_enabled:
            from sports_shorts.rally_hud.progress_bar import build_rally_hud_filter_stages

            out_w = int(composition.output_profile.get("width", 1080))
            out_h = int(composition.output_profile.get("height", 1920))
            hud_fps = float(output_frame_rate or source_fps or 30.0)
            hud_stages, hud_lbl = build_rally_hud_filter_stages(
                video_label,
                output_width=out_w,
                output_height=out_h,
                duration_s=max(0.05, composition.duration_ms / 1_000.0),
                config=prepared_rally_hud.config,
                ass_path=prepared_rally_hud.ass_path,
                hit_timestamps=prepared_rally_hud.hit_timestamps,
                fps=hud_fps,
            )
            filters.extend(hud_stages)
            video_label = hud_lbl

        audio_label = "[acat]"
        sfx_input_args: list[str] = []
        if (
            has_audio
            and prepared_rally_hud is not None
            and prepared_rally_hud.smash_sfx_wav_path is not None
            and prepared_rally_hud.smash_sfx_wav_path.is_file()
        ):
            sfx_idx = source_input_count
            sfx_input_args = ["-i", str(prepared_rally_hud.smash_sfx_wav_path.resolve())]
            filters.append(
                f"[acat]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[acat_norm]"
            )
            filters.append(
                f"[acat_norm][{sfx_idx}:a:0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                "alimiter=limit=0.95:attack=5:release=50[acat_sfx]"
            )
            audio_label = "[acat_sfx]"
        if (
            has_audio
            and prepared_rally_hud is not None
            and prepared_rally_hud.config.loop_audio_polish
        ):
            dur_s = max(0.05, composition.duration_ms / 1_000.0)
            if dur_s >= 0.40:
                loop_d = min(0.070, dur_s / 6.0)
                filters.append(
                    f"{audio_label}afade=t=in:st=0:d={loop_d:.3f},"
                    f"afade=t=out:st={max(0.0, dur_s - loop_d):.3f}:d={loop_d:.3f}[acat_loop]"
                )
                audio_label = "[acat_loop]"

        args = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-threads",
            "0",
            *source_input_args,
            *sfx_input_args,
            "-filter_complex",
            ";".join(filters),
            "-map",
            video_label,
            *encoder.ffmpeg_args,
        ]
        if has_audio:
            args.extend(["-map", audio_label, "-c:a", "aac", "-b:a", "160k"])
        else:
            args.append("-an")
        args.extend(
            [
                "-map_metadata",
                "-1",
                "-movflags",
                "+faststart",
                "-progress",
                "pipe:1",
                "-stats_period",
                "0.25",
                str(output_path.resolve()),
            ]
        )
        return args

    @staticmethod
    def remove_artifacts(artifacts: tuple[RenderedArtifact, ...]) -> None:
        for artifact in artifacts:
            try:
                if artifact.file_path.exists() and _file_identity(artifact.file_path) == artifact.file_identity:
                    artifact.file_path.unlink()
            except OSError:
                continue

    def _run_ffmpeg(
        self,
        args: list[str],
        total_duration_ms: int,
        timeout_seconds: float,
        cancel_event: threading.Event | None,
        progress: RenderProgress | None,
    ) -> None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
                creationflags=creationflags,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            raise RenderToolUnavailable(f"FFmpeg could not start: {exc}") from exc

        lines: queue.Queue[str | None] = queue.Queue()

        def read_output() -> None:
            try:
                if process.stdout is not None:
                    for line in process.stdout:
                        lines.put(line.rstrip("\r\n"))
            finally:
                lines.put(None)

        threading.Thread(target=read_output, name="ffmpeg-progress-reader", daemon=True).start()
        deadline = time.monotonic() + timeout_seconds
        output_done = False
        recent_output: deque[str] = deque(maxlen=12)
        return_code: int | None = None
        try:
            while not (return_code is not None and output_done):
                if cancel_event is not None and cancel_event.is_set():
                    _stop_process(process)
                    raise RenderCancelled("Rendering was cancelled. No incomplete MP4 files were published.")
                if time.monotonic() >= deadline:
                    _stop_process(process)
                    raise RenderTimeout(f"FFmpeg exceeded the {timeout_seconds:g}-second render time limit.")
                try:
                    line = lines.get(timeout=0.1)
                    if line is None:
                        output_done = True
                    else:
                        recent_output.append(line)
                        if progress and line.startswith("out_time_ms="):
                            try:
                                elapsed_ms = int(line.partition("=")[2]) // 1_000
                            except ValueError:
                                continue
                            percent = min(94, int(100 * elapsed_ms / max(1, total_duration_ms)))
                            progress(percent, "Rendering H.264 video and AAC audio…")
                except queue.Empty:
                    pass
                return_code = process.poll()
            if return_code != 0:
                detail = " ".join(part.strip() for part in recent_output if part.strip())
                for argument in args:
                    if argument and (Path(argument).is_absolute() or "\\" in argument or "/" in argument):
                        detail = detail.replace(argument, "[local file]")
                detail = _shorten_error(detail)
                message = "FFmpeg could not render the selected moments. Check the input video and H.264 encoder."
                if detail:
                    message += f" {detail}"
                raise ClipGenerationError(message)
        finally:
            if process.poll() is None:
                _stop_process(process)


def _plan_source_inputs(
    source_path: Path,
    segments: tuple[ClipSegment, ...],
) -> tuple[list[str], tuple[tuple[int, int], ...], int]:
    """Build fast-sought FFmpeg -ss/-t/-i arguments so 60-min 4K clips never decode preceding minutes.

    Returns (input_args, per_segment_(input_index, seek_offset_ms), total_source_inputs).
    """
    resolved = str(source_path.resolve())
    if not segments:
        return ["-i", resolved], (), 1
    min_start = min(seg.source_start_ms for seg in segments)
    max_end = max(seg.source_end_ms for seg in segments)
    span_ms = max_end - min_start

    # Multi-segment spans wider than 30s (e.g. minute 3 and minute 54 of a 60-min match):
    # give each segment its own fast-sought input handle unless total -i args would approach
    # Windows' 32,767-character CreateProcess limit.
    estimated_input_chars = len(segments) * (len(resolved) + 32)
    if len(segments) > 1 and span_ms > 30_000 and estimated_input_chars <= 20_000:
        input_args: list[str] = []
        bindings: list[tuple[int, int]] = []
        for idx, seg in enumerate(segments):
            seek_ms = max(0, seg.source_start_ms - 2_000) if seg.source_start_ms > 2_000 else 0
            read_ms = (seg.source_end_ms - seek_ms) + 500
            if seek_ms > 0:
                input_args.extend(["-ss", _seconds(seek_ms), "-t", _seconds(read_ms)])
            else:
                input_args.extend(["-t", _seconds(read_ms)])
            input_args.extend(["-i", resolved])
            bindings.append((idx, seek_ms))
        return input_args, tuple(bindings), len(segments)

    # Compact late window (e.g. single highlight or clustered highlights after 5s):
    if min_start > 5_000:
        seek_ms = max(0, min_start - 2_000)
        read_ms = (max_end - seek_ms) + 500
        return (
            ["-ss", _seconds(seek_ms), "-t", _seconds(read_ms), "-i", resolved],
            tuple((0, seek_ms) for _ in segments),
            1,
        )

    # Short clips starting near t=0 keep the simple single un-sought input.
    return ["-i", resolved], tuple((0, 0) for _ in segments), 1


def _video_transform_filters(
    segment: ClipSegment,
    index: int,
    transform: object,
    input_index: int = 0,
    seek_offset_ms: int = 0,
) -> list[str]:
    local_start = max(0, segment.source_start_ms - seek_offset_ms)
    local_end = max(local_start + 1, segment.source_end_ms - seek_offset_ms)
    prefix = f"[{input_index}:v:0]trim=start={_seconds(local_start)}:end={_seconds(local_end)},setpts=PTS-STARTPTS"
    if not isinstance(transform, dict):
        return [f"{prefix},setsar=1,pad=ceil(iw/2)*2:ceil(ih/2)*2[v{index}]"]

    output_width = int(transform["output_width"])
    output_height = int(transform["output_height"])
    mode = str(transform.get("mode", "fit"))
    if mode == "court_fit":
        source_width = int(transform["source_width"])
        source_height = int(transform["source_height"])
        frac = float(transform.get("court_width_fraction", 0.62))
        cw = max(2, min(source_width & ~1, int(round(source_width * frac)) & ~1)) if source_width > source_height else (source_width & ~1)
        ch = source_height & ~1
        cx = max(0, (source_width - cw) // 2)
        if transform.get("background_style") == "solid":
            return [
                f"{prefix},crop={cw}:{ch}:{cx}:0,"
                f"scale={output_width}:{output_height}:force_original_aspect_ratio=decrease:flags=lanczos,"
                f"pad={output_width}:{output_height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v{index}]"
            ]
        proxy_w = max(64, (output_width // 4) & ~1)
        proxy_h = max(64, (output_height // 4) & ~1)
        blur_radius = max(2, min(8, min(proxy_w, proxy_h) // 12))
        return [
            f"{prefix},split=2[bg{index}][fg{index}]",
            f"[bg{index}]scale={proxy_w}:{proxy_h}:force_original_aspect_ratio=increase:flags=fast_bilinear,"
            f"crop={proxy_w}:{proxy_h},boxblur={blur_radius}:2,scale={output_width}:{output_height}:flags=bilinear[blur{index}]",
            f"[fg{index}]crop={cw}:{ch}:{cx}:0,scale={output_width}:{output_height}:force_original_aspect_ratio=decrease:flags=lanczos[fit{index}]",
            f"[blur{index}][fit{index}]overlay=(W-w)/2:(H-h)/2,setsar=1[v{index}]",
        ]
    if mode != "crop":
        if transform.get("background_style") == "solid":
            return [
                f"{prefix},scale={output_width}:{output_height}:force_original_aspect_ratio=decrease:flags=lanczos,"
                f"pad={output_width}:{output_height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v{index}]"
            ]
        # Downscale to a quarter-res proxy before boxblur (~10x faster on 4K sources, smoother bokeh).
        proxy_w = max(64, (output_width // 4) & ~1)
        proxy_h = max(64, (output_height // 4) & ~1)
        blur_radius = max(2, min(8, min(proxy_w, proxy_h) // 12))
        return [
            f"{prefix},split=2[bg{index}][fg{index}]",
            f"[bg{index}]scale={proxy_w}:{proxy_h}:force_original_aspect_ratio=increase:flags=fast_bilinear,"
            f"crop={proxy_w}:{proxy_h},boxblur={blur_radius}:2,scale={output_width}:{output_height}:flags=bilinear[blur{index}]",
            f"[fg{index}]scale={output_width}:{output_height}:force_original_aspect_ratio=decrease:flags=lanczos[fit{index}]",
            f"[blur{index}][fit{index}]overlay=(W-w)/2:(H-h)/2,setsar=1[v{index}]",
        ]

    crop_width = int(transform["crop_width"])
    crop_height = int(transform["crop_height"])
    source_width = int(transform["source_width"])
    source_height = int(transform["source_height"])
    keyframes = transform.get("keyframes")
    if not isinstance(keyframes, list) or not keyframes:
        keyframes = [{"timestamp_ms": 0, "center_x": 0.5, "center_y": 0.5}]
    x_expression = _position_expression(keyframes, "center_x", source_width, crop_width)
    y_expression = _position_expression(keyframes, "center_y", source_height, crop_height)
    return [
        f"{prefix},crop={crop_width}:{crop_height}:x='{x_expression}':y='{y_expression}',"
        f"scale={output_width}:{output_height}:flags=lanczos,setsar=1[v{index}]"
    ]


def _position_expression(keyframes: list[object], coordinate: str, source_size: int, crop_size: int) -> str:
    points: list[tuple[int, float]] = []
    for raw in keyframes:
        if not isinstance(raw, dict):
            continue
        timestamp_ms = int(raw.get("timestamp_ms", 0))
        center = float(raw.get(coordinate, 0.5))
        points.append((max(0, timestamp_ms), center))
    points.sort(key=lambda entry: entry[0])
    if not points:
        points = [(0, 0.5)]

    def crop_position(center: float) -> float:
        return max(0.0, min(float(source_size - crop_size), center * source_size - crop_size / 2))

    # Deduplicate timestamps while preserving the latest value at each timestamp.
    deduped: dict[int, float] = {}
    for timestamp_ms, center in points:
        deduped[timestamp_ms] = crop_position(center)
    ordered = [(ts, deduped[ts]) for ts in sorted(deduped)]
    positions = [pos for _, pos in ordered]

    if len(ordered) == 1 or max(positions) - min(positions) <= 1e-4:
        return f"{positions[0]:.4f}"

    intervals: list[tuple[float, str]] = []
    if ordered[0][0] > 0:
        intervals.append((ordered[0][0] / 1_000.0, f"{ordered[0][1]:.4f}"))
    for (left_time, left_pos), (right_time, right_pos) in zip(ordered, ordered[1:]):
        t0 = left_time / 1_000.0
        t1 = right_time / 1_000.0
        if abs(right_pos - left_pos) <= 1e-4:
            expr = f"{left_pos:.4f}"
        else:
            span = max(0.001, t1 - t0)
            expr = f"{left_pos:.4f}+({right_pos - left_pos:.4f})*(t-{t0:.3f})/{span:.3f}"
        intervals.append((t1, expr))

    return _balanced_piecewise_expr(intervals, f"{ordered[-1][1]:.4f}")


def _balanced_piecewise_expr(intervals: list[tuple[float, str]], tail: str) -> str:
    """Build an O(log N)-depth binary tree of FFmpeg if(lt(t,...),...) expressions."""
    if not intervals:
        return tail
    if len(intervals) == 1:
        t_end, expr = intervals[0]
        return f"if(lt(t,{t_end:.3f}),{expr},{tail})"
    mid = len(intervals) // 2
    split_t = intervals[mid - 1][0]
    left_branch = _balanced_piecewise_expr(intervals[: mid - 1], intervals[mid - 1][1])
    right_branch = _balanced_piecewise_expr(intervals[mid:], tail)
    return f"if(lt(t,{split_t:.3f}),{left_branch},{right_branch})"

def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1_000:.3f}"


def _file_identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Rendering was cancelled. No incomplete MP4 files were published.")


def _stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _shorten_error(message: str) -> str:
    words = message.split()
    return " ".join(words[-24:])
