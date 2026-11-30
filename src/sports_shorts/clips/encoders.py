"""Detect supported hardware H.264 encoders safely with automatic libx264 CPU fallback."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from dataclasses import dataclass

from sports_shorts.core.runtime_config import EncoderPreference


@dataclass(frozen=True, slots=True)
class VideoEncoderSelection:
    codec: str
    is_hardware: bool
    ffmpeg_args: tuple[str, ...]
    description: str


CPU_FALLBACK_ENCODER = VideoEncoderSelection(
    codec="libx264",
    is_hardware=False,
    ffmpeg_args=("-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p"),
    description="CPU software encoder (libx264, veryfast, CRF 21)",
)

_HARDWARE_CANDIDATES: tuple[VideoEncoderSelection, ...] = (
    VideoEncoderSelection(
        codec="h264_nvenc",
        is_hardware=True,
        ffmpeg_args=("-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p"),
        description="NVIDIA NVENC hardware H.264 encoder",
    ),
    VideoEncoderSelection(
        codec="h264_qsv",
        is_hardware=True,
        ffmpeg_args=("-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "23", "-pix_fmt", "nv12"),
        description="Intel Quick Sync hardware H.264 encoder",
    ),
    VideoEncoderSelection(
        codec="h264_amf",
        is_hardware=True,
        ffmpeg_args=("-c:v", "h264_amf", "-quality", "balanced", "-qp_i", "22", "-qp_p", "24", "-pix_fmt", "yuv420p"),
        description="AMD AMF hardware H.264 encoder",
    ),
)

_CACHE_LOCK = threading.Lock()
_PROBED_CACHE: dict[str, tuple[VideoEncoderSelection, ...]] = {}


def clear_encoder_probe_cache() -> None:
    with _CACHE_LOCK:
        _PROBED_CACHE.clear()


def detect_supported_encoders(
    ffmpeg_path: str | None = None,
    *,
    verify_runtime: bool = True,
    timeout_seconds: float = 4.0,
) -> tuple[VideoEncoderSelection, ...]:
    """Return encoders verified to work on this host, always ending with libx264 CPU fallback."""
    exe = ffmpeg_path or shutil.which("ffmpeg")
    if not exe:
        return (CPU_FALLBACK_ENCODER,)

    cache_key = f"{exe}|{verify_runtime}"
    with _CACHE_LOCK:
        cached = _PROBED_CACHE.get(cache_key)
        if cached is not None:
            return cached

    listed = _list_ffmpeg_encoders(exe, timeout_seconds)
    available: list[VideoEncoderSelection] = []
    for candidate in _HARDWARE_CANDIDATES:
        if candidate.codec not in listed:
            continue
        if not verify_runtime or _smoke_test_encoder(exe, candidate, timeout_seconds):
            available.append(candidate)
    available.append(CPU_FALLBACK_ENCODER)
    result = tuple(available)
    with _CACHE_LOCK:
        _PROBED_CACHE[cache_key] = result
    return result


def select_video_encoder(
    preference: EncoderPreference = EncoderPreference.CPU_ONLY,
    *,
    ffmpeg_path: str | None = None,
    verify_runtime: bool = True,
) -> VideoEncoderSelection:
    """Choose the requested hardware encoder when verified working, otherwise fall back to CPU libx264."""
    if preference is EncoderPreference.CPU_ONLY:
        return CPU_FALLBACK_ENCODER
    supported = detect_supported_encoders(ffmpeg_path, verify_runtime=verify_runtime)
    if preference is EncoderPreference.AUTO:
        return supported[0]
    for option in supported:
        if option.codec == preference.value:
            return option
    return CPU_FALLBACK_ENCODER


def _list_ffmpeg_encoders(ffmpeg_path: str, timeout_seconds: float) -> set[str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if proc.returncode != 0:
        return set()
    codecs: set[str] = set()
    for line in proc.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0].startswith("V"):
            codecs.add(parts[1])
    return codecs


def _smoke_test_encoder(
    ffmpeg_path: str,
    candidate: VideoEncoderSelection,
    timeout_seconds: float,
) -> bool:
    """Verify the hardware driver/GPU actually accepts a tiny 2-frame encode before trusting it."""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=256x256:r=30:d=0.1",
        *candidate.ffmpeg_args,
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
            creationflags=creationflags,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
