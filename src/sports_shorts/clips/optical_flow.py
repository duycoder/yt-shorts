"""Multi-core cancellable Optical Flow (MCI OBMC) frame interpolation via FFmpeg."""

from __future__ import annotations

import math
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from sports_shorts.core.errors import ClipGenerationError, RenderCancelled, RenderTimeout

OpticalFlowProgress = Callable[[int, str], None]


def recommended_optical_flow_workers(duration_seconds: float) -> int:
    """Choose a balanced worker count for parallel FFmpeg minterpolate chunks."""
    cpu = os.cpu_count() or 4
    max_workers = max(2, min(8, cpu // 2 if cpu >= 4 else cpu))
    # Avoid tiny <1.2s chunks where padding overlap outweighs parallel speedup.
    needed = max(1, math.ceil(max(0.5, duration_seconds) / 2.2))
    return min(max_workers, needed)


def proxy_dimensions_for_optical_flow(
    transform: dict[str, object] | None,
    output_width: int,
    output_height: int,
) -> tuple[int, int]:
    """Compute a fast, lossless-detail resolution at which to run Optical Flow before Lanczos upscale.

    For 9:16 crop on 1080p (crop_width=608, crop_height=1080), running minterpolate at native
    608x1080 is ~3.2x faster than 1080x1920 with zero loss of real source pixels.
    """
    if isinstance(transform, dict) and str(transform.get("mode", "")) == "crop":
        cw = int(transform.get("crop_width", output_width) or output_width)
        ch = int(transform.get("crop_height", output_height) or output_height)
    else:
        cw = output_width
        ch = output_height

    max_dim = 1080
    if max(cw, ch) > max_dim:
        scale = max_dim / max(cw, ch)
        cw = int(round(cw * scale))
        ch = int(round(ch * scale))

    cw = max(128, (cw & ~1))
    ch = max(128, (ch & ~1))
    return cw, ch


def interpolate_video_optical_flow(
    ffmpeg_path: str,
    input_video: Path,
    target_fps: int,
    duration_ms: int,
    chunk_dir: Path,
    *,
    timeout_seconds: float = 3_600.0,
    max_workers: int | None = None,
    cancel_event: threading.Event | None = None,
    progress: OpticalFlowProgress | None = None,
) -> Path:
    """Interpolate input_video to target_fps using parallel multi-core FFmpeg Optical Flow (MCI OBMC).

    Returns the path to an FFmpeg concat demuxer list file pointing to all CFR interpolated chunks.
    """
    duration_s = max(0.2, duration_ms / 1_000.0)
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_count = (
        max(1, min(max_workers, max(1, math.ceil(duration_s / 1.5))))
        if max_workers is not None
        else recommended_optical_flow_workers(duration_s)
    )
    step = duration_s / chunk_count
    overlap_s = 0.16
    deadline = time.monotonic() + max(30.0, timeout_seconds)

    active_lock = threading.Lock()
    active_procs: set[subprocess.Popen[str]] = set()
    completed = 0
    done_lock = threading.Lock()

    if progress:
        progress(0, f"Optical Flow smoothing {target_fps} fps (0/{chunk_count} chunks)…")

    def run_chunk(chunk_index: int) -> tuple[int, Path]:
        nonlocal completed
        if cancel_event is not None and cancel_event.is_set():
            raise RenderCancelled("Rendering was cancelled. No incomplete MP4 files were published.")

        st = chunk_index * step
        en = duration_s if chunk_index == chunk_count - 1 else (chunk_index + 1) * step
        pad_s = max(0.0, st - overlap_s)
        pad_e = min(duration_s, en + overlap_s)
        lead = st - pad_s
        span = max(0.04, en - st)
        is_last = chunk_index == chunk_count - 1

        # Clone 0.12s at the end of the final chunk so minterpolate generates all frames right up
        # to the exact composition duration (preserving exact A/V sync to the millisecond).
        pad_tail = "tpad=stop_mode=clone:stop_duration=0.12," if is_last else ""
        vf = (
            f"trim=start={pad_s:.4f}:end={pad_e:.4f},setpts=PTS-STARTPTS,{pad_tail}"
            f"minterpolate=fps={target_fps}:mi_mode=mci:mc_mode=obmc:me_mode=bilat:"
            f"me=epzs:mb_size=16:search_param=8,"
            f"trim=start={lead:.4f}:end={lead + span:.4f},setpts=PTS-STARTPTS,fps={target_fps}"
        )
        out_path = (chunk_dir / f"chunk_{chunk_index:03d}.mp4").resolve()
        cmd = [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-i",
            str(input_video.resolve()),
            "-vf",
            vf,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "14",
            "-pix_fmt",
            "yuv420p",
            str(out_path),
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            creationflags=creationflags,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        with active_lock:
            active_procs.add(proc)
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _terminate_proc(proc)
                    raise RenderCancelled("Rendering was cancelled. No incomplete MP4 files were published.")
                if time.monotonic() >= deadline:
                    _terminate_proc(proc)
                    raise RenderTimeout(f"Optical Flow interpolation exceeded the {timeout_seconds:g}-second time limit.")
                try:
                    _out, err = proc.communicate(timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if proc.returncode != 0:
                detail = " ".join((err or "").split()[-24:])
                raise ClipGenerationError(f"Optical Flow frame interpolation failed. {detail}".strip())
        finally:
            with active_lock:
                active_procs.discard(proc)
            if proc.poll() is None:
                _terminate_proc(proc)

        with done_lock:
            completed += 1
            if progress:
                pct = min(99, int(100 * completed / chunk_count))
                progress(pct, f"Optical Flow smoothing {target_fps} fps ({completed}/{chunk_count} chunks)…")
        return chunk_index, out_path

    ordered_paths: list[Path | None] = [None] * chunk_count
    try:
        with ThreadPoolExecutor(max_workers=chunk_count) as pool:
            futures = [pool.submit(run_chunk, idx) for idx in range(chunk_count)]
            for future in as_completed(futures):
                idx, path = future.result()
                ordered_paths[idx] = path
    except Exception:
        with active_lock:
            for proc in list(active_procs):
                _terminate_proc(proc)
        raise

    concat_list = (chunk_dir / "chunks.txt").resolve()
    lines = [
        f"file '{path.as_posix().replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'"
        for path in ordered_paths
        if path is not None
    ]
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return concat_list


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
