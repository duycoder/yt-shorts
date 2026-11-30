"""FFmpeg tool discovery and safe, cancellable ffprobe metadata extraction."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Callable

from sports_shorts.core.contracts import FrameRateType
from sports_shorts.core.errors import (
    ImportCancelled,
    MediaImportError,
    MediaProbeTimeout,
    MediaToolUnavailable,
    UnsupportedMediaError,
)
from sports_shorts.media.models import MediaMetadata, assess_media_capabilities

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, str], None]


@dataclass(frozen=True, slots=True)
class ToolVersion:
    name: str
    path: str | None
    version: str | None
    error: str | None = None

    @property
    def available(self) -> bool:
        return self.path is not None and self.version is not None


@dataclass(frozen=True, slots=True)
class ToolchainStatus:
    ffmpeg: ToolVersion
    ffprobe: ToolVersion

    @property
    def ready(self) -> bool:
        return self.ffmpeg.available and self.ffprobe.available


def discover_toolchain(
    ffmpeg_path: str | None = None,
    ffprobe_path: str | None = None,
    timeout_seconds: float = 5.0,
) -> ToolchainStatus:
    """Locate FFmpeg and ffprobe and capture their reported version strings."""

    def inspect(name: str, configured: str | None) -> ToolVersion:
        candidate = configured or shutil.which(name)
        if not candidate:
            return ToolVersion(name, None, None, f"{name} was not found on PATH.")
        try:
            result = subprocess.run(
                [candidate, "-version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return ToolVersion(name, candidate, None, f"Could not check {name}: {exc}")
        if result.returncode != 0:
            return ToolVersion(name, candidate, None, f"{name} returned exit code {result.returncode}.")
        first_line = (result.stdout or result.stderr).splitlines()
        version = first_line[0].strip() if first_line else "Version reported, details unavailable"
        return ToolVersion(name, candidate, version)

    return ToolchainStatus(inspect("ffmpeg", ffmpeg_path), inspect("ffprobe", ffprobe_path))


class MediaProbe:
    def __init__(self, ffprobe_path: str | None = None, timeout_seconds: float = 30.0) -> None:
        self.ffprobe_path = ffprobe_path
        self.timeout_seconds = timeout_seconds

    def inspect(
        self,
        file_path: str | Path,
        cancel_event: threading.Event | None = None,
        progress: ProgressCallback | None = None,
    ) -> MediaMetadata:
        path = Path(file_path).expanduser()
        if not path.exists() or not path.is_file():
            raise MediaImportError("The selected video file no longer exists or is not a file.")
        executable = self.ffprobe_path or shutil.which("ffprobe")
        if not executable:
            raise MediaToolUnavailable(
                "ffprobe was not found. Install FFmpeg and add its bin folder to PATH, then restart the app."
            )
        if progress:
            progress(15, "Reading video and audio streams…")
        output = self._run_ffprobe(executable, path, cancel_event)
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise MediaImportError("ffprobe returned invalid metadata for this file.") from exc
        return self.parse_metadata(payload, file_size_bytes=path.stat().st_size)

    def _run_ffprobe(
        self,
        executable: str,
        path: Path,
        cancel_event: threading.Event | None,
    ) -> str:
        args = [
            executable,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            "-i",
            str(path.resolve()),
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise MediaToolUnavailable(f"Could not start ffprobe: {exc}") from exc

        deadline = time.monotonic() + self.timeout_seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                self._stop_process(process)
                raise ImportCancelled("Video import was cancelled.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._stop_process(process)
                raise MediaProbeTimeout(
                    f"ffprobe exceeded the {self.timeout_seconds:g}-second time limit."
                )
            try:
                stdout, stderr = process.communicate(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue

        stdout_text = stdout.decode("utf-8", errors="replace")
        stderr_text = stderr.decode("utf-8", errors="replace").strip()
        if process.returncode != 0:
            detail = stderr_text or "No details were provided."
            logger.info("Media probe rejected an input", extra={"event": "probe_failed"})
            raise UnsupportedMediaError(
                f"ffprobe could not read this video. Check that it is a valid, supported video file. {detail}"
            )
        return stdout_text

    @staticmethod
    def _stop_process(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=1.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()

    @staticmethod
    def parse_metadata(payload: dict[str, object], file_size_bytes: int) -> MediaMetadata:
        streams = payload.get("streams")
        if not isinstance(streams, list):
            raise UnsupportedMediaError("This file does not contain readable video streams.")
        video_streams = [item for item in streams if isinstance(item, dict) and item.get("codec_type") == "video"]
        audio_streams = [item for item in streams if isinstance(item, dict) and item.get("codec_type") == "audio"]
        if not video_streams:
            raise UnsupportedMediaError("This file has no video stream. Choose a supported video file.")

        video = video_streams[0]
        format_info = payload.get("format")
        if not isinstance(format_info, dict):
            format_info = {}
        duration = _positive_int_ms(video.get("duration")) or _positive_int_ms(format_info.get("duration"))
        if duration is None:
            raise UnsupportedMediaError("The video duration could not be determined from this file.")
        width = _positive_int(video.get("width"))
        height = _positive_int(video.get("height"))
        if width is None or height is None:
            raise UnsupportedMediaError("The video resolution could not be read from this file.")

        avg_num, avg_den = _parse_rate(video.get("avg_frame_rate"))
        r_num, r_den = _parse_rate(video.get("r_frame_rate"))
        if avg_num > 0:
            frame_num, frame_den = avg_num, avg_den
        else:
            frame_num, frame_den = r_num, r_den
        frame_rate_type = _classify_frame_rate_type(avg_num, avg_den, r_num, r_den)

        tb_num, tb_den = _parse_time_base(video.get("time_base"))
        start_time_ms = _nonneg_int_ms(video.get("start_time"))
        if start_time_ms is None:
            start_time_ms = _nonneg_int_ms(format_info.get("start_time")) or 0
        rotation_degrees = _parse_rotation(video)
        pixel_format = _nonempty_string(video.get("pix_fmt"))
        color_transfer = _nonempty_string(video.get("color_transfer"))
        color_primaries = _nonempty_string(video.get("color_primaries"))
        color_space = _nonempty_string(video.get("color_space"))
        bit_depth = _parse_bit_depth(video.get("bits_per_raw_sample"), pixel_format)
        is_hdr = _is_hdr(color_transfer, color_primaries)
        stream_index = video.get("index")
        video_stream_id = f"video_stream_{int(stream_index)}" if isinstance(stream_index, int) else "video_stream_0"

        first_audio = audio_streams[0] if audio_streams else None
        audio_codec = _nonempty_string(first_audio.get("codec_name")) if first_audio else None
        audio_sample_rate = _positive_int(first_audio.get("sample_rate")) if first_audio else None
        audio_channels = _positive_int(first_audio.get("channels")) if first_audio else None
        audio_channel_layout = _nonempty_string(first_audio.get("channel_layout")) if first_audio else None
        bit_rate = _positive_int(format_info.get("bit_rate")) or _positive_int(video.get("bit_rate"))
        preliminary = MediaMetadata(
            duration_ms=duration,
            width=width,
            height=height,
            frame_rate_numerator=frame_num,
            frame_rate_denominator=frame_den,
            video_codec=_nonempty_string(video.get("codec_name")) or "unknown",
            audio_codec=audio_codec,
            audio_stream_count=len(audio_streams),
            pixel_format=pixel_format,
            bit_rate=bit_rate,
            file_size_bytes=file_size_bytes,
            container_format=_nonempty_string(format_info.get("format_name")) or "unknown",
            time_base_num=tb_num,
            time_base_den=tb_den,
            start_time_ms=start_time_ms,
            frame_rate_type=frame_rate_type,
            rotation_degrees=rotation_degrees,
            color_transfer=color_transfer,
            color_primaries=color_primaries,
            color_space=color_space,
            bit_depth=bit_depth,
            is_hdr=is_hdr,
            audio_sample_rate=audio_sample_rate,
            audio_channels=audio_channels,
            audio_channel_layout=audio_channel_layout,
            video_stream_id=video_stream_id,
        )
        from dataclasses import replace as _replace

        return _replace(preliminary, capability=assess_media_capabilities(preliminary))


def _nonempty_string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _positive_int(value: object) -> int | None:
    try:
        parsed = int(value)  # ffprobe serializes integer fields as JSON numbers or strings.
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed > 0 else None


def _positive_int_ms(value: object) -> int | None:
    if value is None:
        return None
    try:
        milliseconds = int(Decimal(str(value)) * Decimal(1000))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    return milliseconds if milliseconds > 0 else None


def _nonneg_int_ms(value: object) -> int | None:
    if value is None:
        return None
    try:
        milliseconds = int(Decimal(str(value)) * Decimal(1000))
    except (InvalidOperation, ValueError, OverflowError):
        return None
    return milliseconds if milliseconds >= 0 else None


def _parse_rate(value: object) -> tuple[int, int]:
    if not isinstance(value, str) or not value.strip():
        return 0, 1
    try:
        rate = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return 0, 1
    if rate <= 0:
        return 0, 1
    return rate.numerator, rate.denominator


def _parse_time_base(value: object) -> tuple[int, int]:
    num, den = _parse_rate(value)
    if num <= 0 or den <= 0:
        return 1, 1_000
    return num, den


def _classify_frame_rate_type(avg_num: int, avg_den: int, r_num: int, r_den: int) -> FrameRateType:
    if avg_num <= 0 or r_num <= 0:
        return FrameRateType.UNKNOWN
    avg_fps = Fraction(avg_num, avg_den)
    r_fps = Fraction(r_num, r_den)
    if r_fps >= 600 and avg_fps < 300:
        return FrameRateType.VFR
    rel_diff = abs(float(avg_fps - r_fps)) / max(0.001, float(avg_fps))
    return FrameRateType.VFR if rel_diff > 0.02 else FrameRateType.CFR


def _parse_rotation(video_stream: dict[str, object]) -> int:
    tags = video_stream.get("tags")
    if isinstance(tags, dict) and tags.get("rotate") is not None:
        try:
            return int(round(float(str(tags["rotate"])))) % 360
        except (TypeError, ValueError):
            pass
    side_data = video_stream.get("side_data_list")
    if isinstance(side_data, list):
        for entry in side_data:
            if isinstance(entry, dict) and entry.get("rotation") is not None:
                try:
                    # ffprobe Display Matrix reports counter-clockwise rotation (e.g. -90 for 90° CW phone video).
                    return (-int(round(float(str(entry["rotation"]))))) % 360
                except (TypeError, ValueError):
                    pass
    return 0


def _parse_bit_depth(raw_bits: object, pixel_format: str | None) -> int | None:
    parsed = _positive_int(raw_bits)
    if parsed is not None:
        return parsed
    pix = (pixel_format or "").lower()
    if any(tok in pix for tok in ("12le", "12be", "p12")):
        return 12
    if any(tok in pix for tok in ("10le", "10be", "p10", "p010")):
        return 10
    if pix:
        return 8
    return None


def _is_hdr(color_transfer: str | None, color_primaries: str | None) -> bool:
    tr_low = (color_transfer or "").lower()
    pr_low = (color_primaries or "").lower()
    return tr_low in {"smpte2084", "arib-std-b67"} or pr_low == "bt2020"
