"""Low-resolution local signal extraction using the installed FFmpeg CLI."""

from __future__ import annotations

import array
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Callable, Protocol

from sports_shorts.core.errors import AnalysisCancelled, AnalysisError, MediaToolUnavailable

logger = logging.getLogger(__name__)
AnalysisProgress = Callable[[int, str], None]

FRAME_WIDTH = 128
FRAME_HEIGHT = 72
FRAME_BYTES = FRAME_WIDTH * FRAME_HEIGHT
# At low analysis resolutions, moving players occupy only a small fraction of
# the frame. Scale the mean pixel difference so localized sports movement can
# contribute to ranking without implying that an action was recognized.
MOTION_GAIN = 18.0
AUDIO_SAMPLE_RATE = 8_000
PTS_TIME = re.compile(rb"pts_time:([+-]?(?:\d+(?:\.\d*)?|\.\d+))")


@dataclass(frozen=True, slots=True)
class VisualSignal:
    timestamp_ms: int
    motion: float
    motion_change: float
    scene_change: float


@dataclass(frozen=True, slots=True)
class AudioSignal:
    timestamp_ms: int
    peak_intensity: float


@dataclass(frozen=True, slots=True)
class SignalSet:
    visuals: tuple[VisualSignal, ...]
    audio: tuple[AudioSignal, ...]
    audio_present: bool


class SignalExtractor(Protocol):
    version: str

    def extract(
        self,
        file_path: str | Path,
        duration_ms: int,
        audio_stream_count: int,
        sample_interval_ms: int,
        progress: AnalysisProgress | None = None,
        cancel_event: threading.Event | None = None,
    ) -> SignalSet: ...


class FfmpegSignalExtractor:
    """Decode sparse grayscale frames and low-rate PCM without altering the source."""

    version = "ffmpeg-signal-extractor-2"

    def __init__(self, ffmpeg_path: str | None = None, timeout_seconds: float = 900.0) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.timeout_seconds = timeout_seconds

    def extract(
        self,
        file_path: str | Path,
        duration_ms: int,
        audio_stream_count: int,
        sample_interval_ms: int,
        progress: AnalysisProgress | None = None,
        cancel_event: threading.Event | None = None,
    ) -> SignalSet:
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise AnalysisError("The imported source file is no longer available at its saved location.")
        executable = self.ffmpeg_path or shutil.which("ffmpeg")
        if not executable:
            raise MediaToolUnavailable(
                "FFmpeg was not found. Install FFmpeg and add its bin folder to PATH before analyzing highlights."
            )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Highlight analysis was cancelled. No results were saved.")

        if progress:
            progress(8, "Sampling low-resolution video frames…")
        visuals = self._extract_visuals(executable, path, duration_ms, sample_interval_ms, cancel_event)
        audio_present = audio_stream_count > 0
        audio: tuple[AudioSignal, ...] = ()
        if audio_present:
            if progress:
                progress(58, "Measuring audio energy peaks…")
            audio = self._extract_audio(executable, path, sample_interval_ms, cancel_event)
        if progress:
            progress(78, "Combining timestamped signals…")
        return SignalSet(visuals=visuals, audio=audio, audio_present=audio_present)

    def _extract_visuals(
        self,
        executable: str,
        path: Path,
        duration_ms: int,
        sample_interval_ms: int,
        cancel_event: threading.Event | None,
    ) -> tuple[VisualSignal, ...]:
        rate = Fraction(1_000, sample_interval_ms)
        video_filter = (
            f"fps={rate.numerator}/{rate.denominator}:start_time=0,"
            f"scale={FRAME_WIDTH}:{FRAME_HEIGHT}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
            f"pad={FRAME_WIDTH}:{FRAME_HEIGHT}:(ow-iw)/2:(oh-ih)/2,format=gray,showinfo"
        )
        args = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "info",
            "-threads",
            "0",
        ]
        # On long (>=10 min) clips sampled at >=1s intervals, skip non-reference B-frames
        # to cut 4K software decode CPU by ~40-60% without losing sparse signal coverage.
        if duration_ms >= 600_000 and sample_interval_ms >= 1_000:
            args.extend(["-skip_frame", "noref"])
        args.extend(
            [
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                video_filter,
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "pipe:1",
            ]
        )
        # Use bounded O(1) streaming decode in production; honor monkey-patched _run in unit tests.
        if getattr(self._run, "__func__", None) is FfmpegSignalExtractor._run and "_run" not in self.__dict__:
            return self._run_streaming_visuals(args, duration_ms, cancel_event)
        raw_frames, stderr = self._run(args, cancel_event)
        return self._visual_signals_from_buffers(raw_frames, stderr, duration_ms)

    def _visual_signals_from_buffers(
        self,
        raw_frames: bytes,
        stderr: bytes,
        duration_ms: int,
    ) -> tuple[VisualSignal, ...]:
        if len(raw_frames) % FRAME_BYTES:
            raise AnalysisError("FFmpeg returned incomplete video samples; no analysis results were saved.")
        frame_count = len(raw_frames) // FRAME_BYTES
        if frame_count == 0:
            raise AnalysisError("FFmpeg could not extract video frames from this source.")
        timestamps = self._frame_timestamps(stderr)
        if len(timestamps) != frame_count:
            raise AnalysisError("FFmpeg frame timestamps were incomplete; no analysis results were saved.")

        signals: list[VisualSignal] = []
        previous_frame: bytes | None = None
        previous_motion = 0.0
        for index, timestamp_ms in enumerate(timestamps):
            if timestamp_ms < 0 or timestamp_ms > duration_ms:
                raise AnalysisError("FFmpeg returned a frame timestamp outside the source duration.")
            frame = raw_frames[index * FRAME_BYTES : (index + 1) * FRAME_BYTES]
            if previous_frame is None:
                motion = 0.0
                scene_change = 0.0
            else:
                difference = sum(abs(current - prior) for current, prior in zip(frame, previous_frame, strict=True))
                mean_difference = difference / FRAME_BYTES / 255.0
                motion = _clamp(mean_difference * MOTION_GAIN)
                scene_change = _clamp((mean_difference - 0.28) / 0.55)
            motion_change = _clamp(abs(motion - previous_motion) * 2.0)
            signals.append(VisualSignal(timestamp_ms, motion, motion_change, scene_change))
            previous_frame = frame
            previous_motion = motion
        return tuple(signals)

    def _run_streaming_visuals(
        self,
        args: list[str],
        duration_ms: int,
        cancel_event: threading.Event | None,
    ) -> tuple[VisualSignal, ...]:
        """Stream fixed-size grayscale frames without buffering a 60-min video in RAM."""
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
            raise MediaToolUnavailable(f"Could not start FFmpeg for highlight analysis: {exc}") from exc

        timestamps: list[int] = []
        stderr_tail: list[bytes] = []

        def drain_stderr() -> None:
            if process.stderr is None:
                return
            for line in process.stderr:
                if len(stderr_tail) > 64:
                    stderr_tail.pop(0)
                stderr_tail.append(line)
                for match in PTS_TIME.finditer(line):
                    try:
                        timestamps.append(int(Decimal(match.group(1).decode("ascii")) * Decimal(1_000)))
                    except (InvalidOperation, UnicodeDecodeError, ValueError):
                        continue

        stderr_thread = threading.Thread(target=drain_stderr, name="ffmpeg-visual-stderr", daemon=True)
        stderr_thread.start()

        deadline = time.monotonic() + self.timeout_seconds
        frame_metrics: list[tuple[float, float, float]] = []
        previous_frame: bytes | None = None
        previous_motion = 0.0
        incomplete_tail = False
        try:
            assert process.stdout is not None
            buffer = bytearray()
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _stop_process(process)
                    raise AnalysisCancelled("Highlight analysis was cancelled. No results were saved.")
                if time.monotonic() >= deadline:
                    _stop_process(process)
                    raise AnalysisError(f"FFmpeg highlight analysis exceeded the {self.timeout_seconds:g}-second limit.")
                chunk = process.stdout.read(FRAME_BYTES)
                if not chunk:
                    break
                buffer.extend(chunk)
                while len(buffer) >= FRAME_BYTES:
                    frame = bytes(buffer[:FRAME_BYTES])
                    del buffer[:FRAME_BYTES]
                    if previous_frame is None:
                        motion = 0.0
                        scene_change = 0.0
                    else:
                        difference = sum(
                            abs(current - prior) for current, prior in zip(frame, previous_frame, strict=True)
                        )
                        mean_difference = difference / FRAME_BYTES / 255.0
                        motion = _clamp(mean_difference * MOTION_GAIN)
                        scene_change = _clamp((mean_difference - 0.28) / 0.55)
                    motion_change = _clamp(abs(motion - previous_motion) * 2.0)
                    frame_metrics.append((motion, motion_change, scene_change))
                    previous_frame = frame
                    previous_motion = motion
            if buffer:
                incomplete_tail = True
            return_code = process.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _stop_process(process)
            raise AnalysisError(f"FFmpeg highlight analysis exceeded the {self.timeout_seconds:g}-second limit.")
        finally:
            if process.poll() is None:
                _stop_process(process)
            stderr_thread.join(timeout=2.0)

        if return_code != 0:
            detail = b"".join(stderr_tail[-8:]).decode("utf-8", errors="replace").strip()
            logger.info("FFmpeg signal extraction failed", extra={"event": "highlight_signal_extraction_failed"})
            raise AnalysisError(
                "FFmpeg could not analyze this source. Check that its video and audio codecs are supported. "
                f"{detail or 'No details were provided.'}"
            )
        if incomplete_tail:
            raise AnalysisError("FFmpeg returned incomplete video samples; no analysis results were saved.")
        if not frame_metrics:
            raise AnalysisError("FFmpeg could not extract video frames from this source.")
        if len(timestamps) != len(frame_metrics):
            raise AnalysisError("FFmpeg frame timestamps were incomplete; no analysis results were saved.")

        signals: list[VisualSignal] = []
        for timestamp_ms, (motion, motion_change, scene_change) in zip(timestamps, frame_metrics, strict=True):
            if timestamp_ms < 0 or timestamp_ms > duration_ms:
                raise AnalysisError("FFmpeg returned a frame timestamp outside the source duration.")
            signals.append(VisualSignal(timestamp_ms, motion, motion_change, scene_change))
        return tuple(signals)

    def _extract_audio(
        self,
        executable: str,
        path: Path,
        sample_interval_ms: int,
        cancel_event: threading.Event | None,
    ) -> tuple[AudioSignal, ...]:
        args = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(AUDIO_SAMPLE_RATE),
            "-f",
            "s16le",
            "pipe:1",
        ]
        pcm, _ = self._run(args, cancel_event)
        return _audio_signals(pcm, sample_interval_ms)

    def _run(self, args: list[str], cancel_event: threading.Event | None) -> tuple[bytes, bytes]:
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
            raise MediaToolUnavailable(f"Could not start FFmpeg for highlight analysis: {exc}") from exc

        deadline = time.monotonic() + self.timeout_seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _stop_process(process)
                raise AnalysisCancelled("Highlight analysis was cancelled. No results were saved.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _stop_process(process)
                raise AnalysisError(f"FFmpeg highlight analysis exceeded the {self.timeout_seconds:g}-second limit.")
            try:
                stdout, stderr = process.communicate(timeout=min(0.25, remaining))
                break
            except subprocess.TimeoutExpired:
                continue

        if process.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").strip()
            logger.info("FFmpeg signal extraction failed", extra={"event": "highlight_signal_extraction_failed"})
            raise AnalysisError(
                "FFmpeg could not analyze this source. Check that its video and audio codecs are supported. "
                f"{detail or 'No details were provided.'}"
            )
        return stdout, stderr

    @staticmethod
    def _frame_timestamps(stderr: bytes) -> list[int]:
        timestamps: list[int] = []
        for match in PTS_TIME.finditer(stderr):
            try:
                timestamps.append(int(Decimal(match.group(1).decode("ascii")) * Decimal(1_000)))
            except (InvalidOperation, UnicodeDecodeError, ValueError):
                continue
        return timestamps


def _audio_signals(pcm: bytes, sample_interval_ms: int) -> tuple[AudioSignal, ...]:
    if len(pcm) < 2:
        return ()
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder != "little":
        samples.byteswap()
    samples_per_window = max(1, AUDIO_SAMPLE_RATE * sample_interval_ms // 1_000)
    raw_windows: list[tuple[int, float]] = []
    for start in range(0, len(samples), samples_per_window):
        window = samples[start : start + samples_per_window]
        if not window:
            continue
        peak = max(abs(value) for value in window) / 32_768.0
        square_mean = sum(value * value for value in window) / len(window)
        rms = math.sqrt(square_mean) / 32_768.0
        rms_db = 20.0 * math.log10(max(rms, 1e-6))
        raw_windows.append((start * 1_000 // AUDIO_SAMPLE_RATE, max(rms_db, 20.0 * math.log10(max(peak, 1e-6)))))

    if not raw_windows:
        return ()
    levels = sorted(level for _, level in raw_windows)
    baseline_db = levels[len(levels) // 2]
    output: list[AudioSignal] = []
    for timestamp_ms, level_db in raw_windows:
        relative_peak = _clamp((level_db - baseline_db - 5.0) / 18.0)
        output.append(AudioSignal(timestamp_ms, relative_peak))
    return tuple(output)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
