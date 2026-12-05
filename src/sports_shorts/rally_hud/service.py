"""Orchestration service for Rally Hit Counter & Progress Bar (both standalone CLI and in-app render hook)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Sequence

from sports_shorts.clips.encoders import CPU_FALLBACK_ENCODER, select_video_encoder
from sports_shorts.core.errors import ClipGenerationError, RenderCancelled, RenderToolUnavailable

if TYPE_CHECKING:
    from sports_shorts.clips.models import ShortComposition
from sports_shorts.core.runtime_config import EncoderPreference
from sports_shorts.media.models import MediaSource
from sports_shorts.media.probe import MediaProbe
from sports_shorts.rally_hud.ass_generator import write_hit_counter_ass
from sports_shorts.rally_hud.audio_analyzer import (
    analyze_video_hits,
    extract_mono_wav,
    remap_source_hits_to_output_timeline,
    sweep_delta_on_wav,
)
from sports_shorts.rally_hud.config import ProgressBarMode, RallyHudConfig
from sports_shorts.rally_hud.hook_generator import YouTubeMetadataPack, generate_youtube_metadata_pack
from sports_shorts.rally_hud.models import AudioAnalysisDebugInfo, RallyHitMetadata
from sports_shorts.rally_hud.progress_bar import build_rally_hud_filter_stages
from sports_shorts.rally_hud.smash_sfx import render_smash_sfx_track_wav, select_smash_timestamps
from sports_shorts.rally_hud.trim_optimizer import PreanalyzedCompositionHits, compute_tight_trim_bounds

HudProgress = Callable[[int, str], None]


@dataclass(frozen=True, slots=True)
class PreparedRallyHud:
    """Staged metadata JSON + ASS subtitle path + optional Smash SFX WAV ready for FFmpeg."""

    config: RallyHudConfig
    metadata: RallyHitMetadata | None
    ass_path: Path | None
    json_path: Path | None
    hit_strengths: tuple[float, ...] = ()
    smash_sfx_wav_path: Path | None = None
    smash_timestamps: tuple[float, ...] = ()
    youtube_metadata: YouTubeMetadataPack | None = None
    warnings: tuple[str, ...] = ()

    @property
    def hit_timestamps(self) -> tuple[float, ...]:
        return self.metadata.hit_timestamps if self.metadata is not None else ()


@dataclass(frozen=True, slots=True)
class StandaloneHudResult:
    input_path: Path
    output_path: Path | None
    metadata: RallyHitMetadata | None
    json_path: Path | None
    ass_path: Path | None
    debug_info: AudioAnalysisDebugInfo | None
    youtube_metadata: YouTubeMetadataPack | None = None
    warnings: tuple[str, ...] = ()


def prepare_rally_hud_for_composition(
    *,
    source: MediaSource,
    source_path: Path,
    composition: ShortComposition,
    config: RallyHudConfig,
    staging_dir: Path,
    output_stem: str,
    output_directory: Path,
    render_duration_ms: int,
    ffmpeg_path: str | None = None,
    protected_rects: Sequence[tuple[int, int, int, int]] = (),
    timed_protected_rects: Sequence[tuple[int, int, int, int, float, float]] = (),
    preanalyzed_hits: PreanalyzedCompositionHits | None = None,
    clip_index: int = 0,
    text_overlay_lines: Sequence[str] = (),
    participants: Sequence[str] = (),
    sport: str = "badminton",
    cancel_event: threading.Event | None = None,
) -> PreparedRallyHud:
    """Analyze composition audio, save intermediate JSON/YouTube metadata, and stage `.ass` for `FfmpegRenderer`."""
    if not config.has_any_feature:
        return PreparedRallyHud(config=config, metadata=None, ass_path=None, json_path=None)

    duration_s = max(0.05, render_duration_ms / 1_000.0)
    out_w = int(composition.output_profile.get("width", 1080))
    out_h = int(composition.output_profile.get("height", 1920))
    warnings: list[str] = []
    metadata: RallyHitMetadata | None = None
    json_path: Path | None = None
    hit_strengths: list[float] = []

    if config.needs_audio_analysis:
        if config.precomputed_hits_json:
            pre_path = Path(config.precomputed_hits_json).expanduser().resolve()
            if not pre_path.is_file():
                raise ClipGenerationError(f"Precomputed Rally HUD hits JSON was not found: {pre_path}")
            metadata = RallyHitMetadata.load_json(pre_path)
            json_path = pre_path
        elif source.metadata is not None and source.metadata.audio_stream_count <= 0:
            metadata = RallyHitMetadata(video_id=output_stem, duration=duration_s, total_hits=0, hit_timestamps=())
            warnings.append("Rally Hit Counter: source video has no audio stream (0 hits detected).")
        else:
            # Reuse pre-analyzed source hits when Tight Cut already scanned this composition
            all_source_hits: list[float] = []
            raw_strengths: list[float] = []
            if preanalyzed_hits is not None:
                all_source_hits.extend(preanalyzed_hits.source_hit_seconds)
                raw_strengths.extend(preanalyzed_hits.hit_strengths)
                warnings.extend(preanalyzed_hits.warnings)
            else:
                for seg in composition.segments:
                    seg_meta, seg_dbg = analyze_video_hits(
                        source_path,
                        video_id=f"{output_stem}_{seg.segment_id}",
                        config=config,
                        ffmpeg_path=ffmpeg_path,
                        start_ms=seg.source_start_ms,
                        duration_ms=seg.duration_ms,
                        duration_override=seg.duration_ms / 1_000.0,
                        cancel_event=cancel_event,
                    )
                    warnings.extend(seg_dbg.warnings)
                    seg_offset_s = seg.source_start_ms / 1_000.0
                    if seg_dbg.entries:
                        for entry in seg_dbg.entries:
                            all_source_hits.append(seg_offset_s + entry.timestamp_s)
                            raw_strengths.append(entry.onset_strength)
                    else:
                        for t in seg_meta.hit_timestamps:
                            all_source_hits.append(seg_offset_s + t)
                            raw_strengths.append(0.5)

            if composition.piecewise_map:
                mapped_hits = remap_source_hits_to_output_timeline(
                    all_source_hits,
                    composition.piecewise_map,
                    duration_s,
                    min_wait_sec=config.min_wait_sec * 0.5,
                )
            else:
                # Linearly concatenate segment-local timestamps
                linear_hits: list[float] = []
                cursor_s = 0.0
                for seg in composition.segments:
                    seg_start_s = seg.source_start_ms / 1_000.0
                    seg_end_s = seg.source_end_ms / 1_000.0
                    for src_t in all_source_hits:
                        if seg_start_s - 0.005 <= src_t <= seg_end_s + 0.005:
                            linear_hits.append(round(cursor_s + max(0.0, src_t - seg_start_s), 3))
                    cursor_s += seg.duration_ms / 1_000.0
                mapped_hits = tuple(sorted(t for t in linear_hits if 0.0 <= t <= duration_s))

            if len(raw_strengths) == len(mapped_hits):
                hit_strengths = raw_strengths
            elif raw_strengths and mapped_hits:
                hit_strengths = raw_strengths[: len(mapped_hits)]

            metadata = RallyHitMetadata(
                video_id=output_stem,
                duration=round(duration_s, 3),
                total_hits=len(mapped_hits),
                hit_timestamps=mapped_hits,
            )

        if metadata is not None and config.save_intermediate_json and json_path is None:
            json_path = metadata.save_json(output_directory / f"{output_stem}.hits.json")
        if metadata is not None and metadata.total_hits == 0:
            if config.enable_hit_counter:
                warnings.append("Rally Hit Counter: 0 shuttle hits detected with current delta; counter overlay omitted.")
            if config.enable_progress_bar and config.progress_bar_mode is ProgressBarMode.STEPPED:
                warnings.append("Stepped progress bar fell back to smooth mode because 0 hits were detected.")

    ass_path: Path | None = None
    if config.enable_hit_counter and metadata is not None and metadata.total_hits > 0:
        ass_path = write_hit_counter_ass(
            metadata,
            config,
            staging_dir / f"{output_stem}.hits.ass",
            output_width=out_w,
            output_height=out_h,
            protected_rects=protected_rects,
            timed_protected_rects=timed_protected_rects,
        )

    smash_sfx_path: Path | None = None
    smash_ts: tuple[float, ...] = ()
    if config.enable_smash_sfx and metadata is not None and metadata.total_hits > 0:
        smash_ts = select_smash_timestamps(
            metadata.hit_timestamps,
            hit_strengths,
            threshold=config.smash_sfx_threshold,
            max_sfx=config.smash_sfx_max_count,
        )
        if smash_ts:
            smash_sfx_path = render_smash_sfx_track_wav(
                duration_s,
                smash_ts,
                staging_dir / f"{output_stem}.smash_sfx.wav",
                gain=config.smash_sfx_gain,
            )

    yt_pack: YouTubeMetadataPack | None = None
    if config.export_youtube_metadata:
        meta_for_yt = metadata or RallyHitMetadata(
            video_id=output_stem,
            duration=round(duration_s, 3),
            total_hits=0,
            hit_timestamps=(),
        )
        yt_pack = generate_youtube_metadata_pack(
            f"{output_stem}.mp4",
            meta_for_yt,
            hit_strengths=hit_strengths,
            source_display_name=source.display_name or source_path.name,
            text_overlay_lines=text_overlay_lines,
            participants=participants,
            clip_index=clip_index,
            sport=sport,
            best_moment=config.best_moment_note,
        )
        yt_pack.save_sidecars(output_directory / f"{output_stem}.mp4")

    return PreparedRallyHud(
        config=config,
        metadata=metadata,
        ass_path=ass_path,
        json_path=json_path,
        hit_strengths=tuple(hit_strengths),
        smash_sfx_wav_path=smash_sfx_path,
        smash_timestamps=smash_ts,
        youtube_metadata=yt_pack,
        warnings=tuple(dict.fromkeys(warnings)),
    )


def process_standalone_rally_video(
    input_video: Path,
    *,
    output_video: Path | None = None,
    config: RallyHudConfig = RallyHudConfig(enable_hit_counter=True, enable_progress_bar=True),
    analyze_only: bool = False,
    hits_json_path: Path | None = None,
    output_json_path: Path | None = None,
    debug_dir: Path | None = None,
    write_click_track: bool = False,
    sweep_deltas: Sequence[float] = (),
    encoder_preference: EncoderPreference = EncoderPreference.AUTO,
    ffmpeg_path: str | None = None,
    ffprobe_path: str | None = None,
    cancel_event: threading.Event | None = None,
    progress: HudProgress | None = None,
) -> StandaloneHudResult:
    """Analyze a pre-cut or downloaded local rally video and optionally render Hit Counter + Progress Bar."""
    src_path = input_video.expanduser().resolve()
    if not src_path.is_file():
        raise ClipGenerationError(f"Input rally video not found: {src_path}")

    exe = ffmpeg_path or shutil.which("ffmpeg")
    if not exe:
        raise RenderToolUnavailable("FFmpeg was not found on PATH.")

    probe = MediaProbe(ffprobe_path=ffprobe_path)
    meta_probe = probe.inspect(src_path, cancel_event=cancel_event)
    duration_s = max(0.05, meta_probe.duration_ms / 1_000.0)
    out_w = meta_probe.width + (meta_probe.width % 2)
    out_h = meta_probe.height + (meta_probe.height % 2)
    fps = float(meta_probe.frame_rate or 30.0)
    has_audio = meta_probe.audio_stream_count > 0
    video_id = src_path.stem or "rally"

    warnings: list[str] = []
    debug_info: AudioAnalysisDebugInfo | None = None
    metadata: RallyHitMetadata | None = None
    saved_json: Path | None = None

    # Optional multi-delta sweep for fast tuning without repeating HPSS/bandpass
    if sweep_deltas:
        with tempfile.TemporaryDirectory(prefix=".rally_sweep_") as tmp:
            wav = extract_mono_wav(
                src_path,
                Path(tmp) / f"{video_id}.wav",
                ffmpeg_path=exe,
                sample_rate=config.sample_rate,
                cancel_event=cancel_event,
            )
            if wav is None:
                warnings.append("Input video has no audio stream; delta sweep skipped.")
            else:
                sweep_results = sweep_delta_on_wav(
                    wav,
                    video_id=video_id,
                    deltas=sweep_deltas,
                    config=config,
                    duration_override=duration_s,
                )
                lines = [f"=== Delta Sweep for {video_id} (min_wait={config.min_wait_sec}s, hpss_margin={config.hpss_margin}) ==="]
                for d_val, s_meta, _s_dbg in sweep_results:
                    preview = ", ".join(f"{t:.2f}s" for t in s_meta.hit_timestamps[:10])
                    suffix = " ..." if s_meta.total_hits > 10 else ""
                    lines.append(f"  delta={d_val:.3f} -> total_hits={s_meta.total_hits:3d} | [{preview}{suffix}]")
                report_text = "\n".join(lines) + "\n"
                if debug_dir is not None:
                    debug_dir.mkdir(parents=True, exist_ok=True)
                    (debug_dir / f"{video_id}.delta_sweep.txt").write_text(report_text, encoding="utf-8")
                if progress:
                    progress(35, report_text.strip())

    # Step 1 & 2: Load precomputed JSON or run audio onset analysis
    if hits_json_path is not None:
        resolved_json = hits_json_path.expanduser().resolve()
        metadata = RallyHitMetadata.load_json(resolved_json)
        saved_json = resolved_json
    elif config.needs_audio_analysis or analyze_only:
        if progress:
            progress(20, f"Extracting mono {config.sample_rate}Hz WAV & detecting hits…")
        metadata, debug_info = analyze_video_hits(
            src_path,
            video_id=video_id,
            config=config,
            ffmpeg_path=exe,
            duration_override=duration_s,
            debug_dir=debug_dir,
            write_click_track=write_click_track,
            cancel_event=cancel_event,
        )
        warnings.extend(debug_info.warnings)
        target_json = (
            output_json_path.expanduser().resolve()
            if output_json_path is not None
            else (
                (debug_dir / f"{video_id}.hits.json").resolve()
                if debug_dir is not None
                else src_path.with_suffix(".hits.json")
            )
        )
        if config.save_intermediate_json or analyze_only or output_json_path is not None:
            saved_json = metadata.save_json(target_json)

    # Optional audio-snapped Tight Action Trim for standalone rally clips
    trim_start_s: float | None = None
    trim_end_s: float | None = None
    effective_duration_s = duration_s
    effective_strengths: tuple[float, ...] = (
        tuple(e.onset_strength for e in debug_info.entries) if debug_info is not None else ()
    )
    if config.tight_trim_enabled and metadata is not None:
        trim_res = compute_tight_trim_bounds(
            0,
            meta_probe.duration_ms,
            metadata.hit_timestamps,
            entries=debug_info.entries if debug_info is not None else (),
            lead_in_ms=config.trim_lead_in_ms,
            floor_tail_ms=config.trim_floor_tail_ms,
            min_duration_ms=config.trim_min_duration_ms,
        )
        if trim_res.applied:
            trim_start_s = trim_res.trimmed_start_ms / 1_000.0
            trim_end_s = trim_res.trimmed_end_ms / 1_000.0
            effective_duration_s = max(0.05, trim_res.trimmed_duration_ms / 1_000.0)
            metadata = RallyHitMetadata(
                video_id=metadata.video_id,
                duration=round(effective_duration_s, 3),
                total_hits=len(trim_res.adjusted_hit_timestamps),
                hit_timestamps=trim_res.adjusted_hit_timestamps,
            )
            if trim_res.adjusted_entries:
                effective_strengths = tuple(e.onset_strength for e in trim_res.adjusted_entries)
            if saved_json is not None and hits_json_path is None:
                metadata.save_json(saved_json)
            if progress:
                progress(45, trim_res.reason)
        elif metadata.total_hits < 2:
            warnings.append(trim_res.reason)

    yt_pack: YouTubeMetadataPack | None = None
    if config.export_youtube_metadata:
        meta_for_yt = metadata or RallyHitMetadata(
            video_id=video_id,
            duration=round(effective_duration_s, 3),
            total_hits=0,
            hit_timestamps=(),
        )
        yt_target = (
            output_video.expanduser().resolve()
            if output_video is not None
            else (
                (debug_dir / f"{video_id}.mp4").resolve()
                if (analyze_only and debug_dir is not None)
                else src_path.with_name(f"{src_path.stem}_hud.mp4")
            )
        )
        yt_pack = generate_youtube_metadata_pack(
            yt_target.name,
            meta_for_yt,
            hit_strengths=effective_strengths,
            source_display_name=src_path.name,
            best_moment=config.best_moment_note,
        )
        yt_pack.save_sidecars(yt_target)

    if analyze_only:
        if progress:
            progress(100, f"Analysis complete: {metadata.total_hits if metadata else 0} hits saved to {saved_json}")
        return StandaloneHudResult(
            input_path=src_path,
            output_path=None,
            metadata=metadata,
            json_path=saved_json,
            ass_path=None,
            debug_info=debug_info,
            youtube_metadata=yt_pack,
            warnings=tuple(dict.fromkeys(warnings)),
        )

    if not config.has_any_feature:
        raise ClipGenerationError(
            "Enable --enable-hit-counter, --enable-progress-bar, --tight-trim, or --loop-audio before rendering."
        )

    dest_path = (
        output_video.expanduser().resolve()
        if output_video is not None
        else src_path.with_name(f"{src_path.stem}_hud.mp4")
    )
    if dest_path == src_path:
        raise ClipGenerationError("Output path cannot overwrite the input rally video.")
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".rally_hud_render_", dir=dest_path.parent) as tmp_dir:
        staging = Path(tmp_dir)
        ass_path: Path | None = None
        if config.enable_hit_counter and metadata is not None and metadata.total_hits > 0:
            ass_target = (debug_dir / f"{video_id}.hits.ass").resolve() if debug_dir is not None else (staging / f"{video_id}.hits.ass")
            ass_path = write_hit_counter_ass(
                metadata,
                config,
                ass_target,
                output_width=out_w,
                output_height=out_h,
            )

        hud_filters: list[str] = []
        v_in_label = "[0:v]"
        if trim_start_s is not None and trim_end_s is not None:
            hud_filters.append(f"[0:v]trim=start={trim_start_s:.3f}:end={trim_end_s:.3f},setpts=PTS-STARTPTS[vtrim]")
            v_in_label = "[vtrim]"

        if config.is_enabled:
            stage_filters, final_v_label = build_rally_hud_filter_stages(
                v_in_label,
                output_width=out_w,
                output_height=out_h,
                duration_s=effective_duration_s,
                config=config,
                ass_path=ass_path,
                hit_timestamps=metadata.hit_timestamps if metadata is not None else (),
                fps=fps,
            )
            hud_filters.extend(stage_filters)
        else:
            final_v_label = v_in_label
        hud_filters.append(f"{final_v_label}format=yuv420p,setsar=1[vfinal]")

        smash_sfx_wav: Path | None = None
        if has_audio and config.enable_smash_sfx and metadata is not None and metadata.total_hits > 0:
            smash_ts = select_smash_timestamps(
                metadata.hit_timestamps,
                effective_strengths,
                threshold=config.smash_sfx_threshold,
                max_sfx=config.smash_sfx_max_count,
            )
            if smash_ts:
                smash_sfx_wav = render_smash_sfx_track_wav(
                    effective_duration_s,
                    smash_ts,
                    staging / f"{video_id}.smash_sfx.wav",
                    gain=config.smash_sfx_gain,
                )

        reencode_audio = bool(
            has_audio and (trim_start_s is not None or config.loop_audio_polish or smash_sfx_wav is not None)
        )
        if reencode_audio:
            a_chain: list[str] = []
            if trim_start_s is not None and trim_end_s is not None:
                a_chain.append(f"atrim=start={trim_start_s:.3f}:end={trim_end_s:.3f}")
                a_chain.append("asetpts=PTS-STARTPTS")
            if smash_sfx_wav is not None:
                a_chain.append("aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo")
                hud_filters.append(f"[0:a:0]{','.join(a_chain)}[abase]")
                mix_tail = ""
                if config.loop_audio_polish and effective_duration_s >= 0.40:
                    loop_d = min(0.070, effective_duration_s / 6.0)
                    mix_tail = (
                        f",afade=t=in:st=0:d={loop_d:.3f},"
                        f"afade=t=out:st={max(0.0, effective_duration_s - loop_d):.3f}:d={loop_d:.3f}"
                    )
                hud_filters.append(
                    f"[abase][1:a:0]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                    f"alimiter=limit=0.95:attack=5:release=50{mix_tail}[afinal]"
                )
            else:
                if config.loop_audio_polish and effective_duration_s >= 0.40:
                    loop_d = min(0.070, effective_duration_s / 6.0)
                    a_chain.append(f"afade=t=in:st=0:d={loop_d:.3f}")
                    a_chain.append(f"afade=t=out:st={max(0.0, effective_duration_s - loop_d):.3f}:d={loop_d:.3f}")
                hud_filters.append(f"[0:a:0]{','.join(a_chain)}[afinal]")

        fc_text = ";".join(hud_filters)

        active_enc = (
            select_video_encoder(encoder_preference, ffmpeg_path=exe)
            if encoder_preference is not EncoderPreference.CPU_ONLY
            else CPU_FALLBACK_ENCODER
        )
        staged_mp4 = staging / dest_path.name

        def run_encode(enc) -> int:
            fc_args: list[str]
            if len(fc_text) > 7_000:
                graph_file = (staging / f"{video_id}.ffgraph.txt").resolve()
                graph_file.write_text(fc_text, encoding="utf-8")
                fc_args = ["-/filter_complex", str(graph_file)]
            else:
                fc_args = ["-filter_complex", fc_text]
            sfx_args = ["-i", str(smash_sfx_wav.resolve())] if smash_sfx_wav is not None else []
            cmd = [
                exe,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-y",
                "-threads",
                "0",
                "-i",
                str(src_path),
                *sfx_args,
                *fc_args,
                "-map",
                "[vfinal]",
                *enc.ffmpeg_args,
            ]
            if has_audio:
                if reencode_audio:
                    cmd.extend(["-map", "[afinal]", "-c:a", "aac", "-b:a", "160k"])
                else:
                    cmd.extend(["-map", "0:a:0", "-c:a", "copy"])
            else:
                cmd.append("-an")
            cmd.extend(["-movflags", "+faststart", str(staged_mp4)])
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                creationflags=creationflags,
                check=False,
            )
            if proc.returncode != 0:
                detail = " ".join((proc.stderr or "").split()[-24:])
                raise ClipGenerationError(f"FFmpeg Rally HUD render failed ({enc.codec}). {detail}".strip())
            return proc.returncode

        if progress:
            progress(60, f"Rendering Rally HUD with {active_enc.codec}…")
        try:
            run_encode(active_enc)
        except ClipGenerationError:
            if not active_enc.is_hardware:
                raise
            if staged_mp4.exists():
                staged_mp4.unlink(missing_ok=True)
            if progress:
                progress(65, "Hardware encoder failed; falling back to CPU libx264…")
            run_encode(CPU_FALLBACK_ENCODER)

        if cancel_event is not None and cancel_event.is_set():
            raise RenderCancelled("Rally HUD render was cancelled.")
        os.replace(staged_mp4, dest_path)

    if progress:
        progress(100, f"Rendered Rally HUD video to {dest_path}")
    return StandaloneHudResult(
        input_path=src_path,
        output_path=dest_path,
        metadata=metadata,
        json_path=saved_json,
        ass_path=ass_path if (ass_path is not None and ass_path.is_file()) else None,
        debug_info=debug_info,
        youtube_metadata=yt_pack,
        warnings=tuple(dict.fromkeys(warnings)),
    )
