"""Audio asset validation, loudness/clipping risk checks, and FFmpeg peak inspection."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from sports_shorts.core.errors import EditingError, RenderCancelled
from sports_shorts.editing.models import (
    AudioGainOperation,
    EditOperation,
    MusicTrackOperation,
)

SUPPORTED_AUDIO_EXTENSIONS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".mp4"}
PEAK_DB_RE = re.compile(r"Peak level dB:\s*(-?\d+(?:\.\d+)?|-inf|inf)", re.IGNORECASE)
RMS_DB_RE = re.compile(r"RMS level dB:\s*(-?\d+(?:\.\d+)?|-inf|inf)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class AudioDiagnostics:
    has_audio: bool
    peak_db: float | None = None
    rms_db: float | None = None
    clipped: bool = False
    warnings: tuple[str, ...] = ()


def validate_audio_operations(
    operations: Sequence[EditOperation],
    has_source_audio: bool,
) -> tuple[str, ...]:
    """Validate audio operations, missing music assets, licenses, and potential clipping."""
    warnings: list[str] = []
    enabled_music = [op for op in operations if isinstance(op, MusicTrackOperation) and op.enabled]
    if len(enabled_music) > 1:
        raise EditingError("Only one background music/SFX track can be enabled per Short in Phase 5.")

    for music in enabled_music:
        raw_path = music.asset_path.strip()
        if not raw_path:
            raise EditingError("Select a local audio file for the enabled Music Track, or disable Music Track.")
        resolved = Path(raw_path).expanduser().resolve()
        if not resolved.is_file():
            raise EditingError("The selected music/SFX audio asset is missing. Choose an existing local audio file.")
        if resolved.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
            raise EditingError(
                f"Unsupported music/SFX file extension ({resolved.suffix or 'none'}). Use MP3, WAV, M4A, AAC, FLAC, or OGG."
            )
        if not music.license_attested:
            raise EditingError(
                "Confirm that you hold rights or a license for the selected music/SFX file before rendering."
            )

    enabled_gains = [op for op in operations if isinstance(op, AudioGainOperation) and op.enabled]
    if enabled_gains and not has_source_audio and not enabled_music:
        warnings.append("Source video has no audio stream; commentary gain/loudness settings will have no effect.")
    for gain in enabled_gains:
        if gain.keep_commentary and gain.gain_db >= 8.0 and not gain.loudness_normalize:
            warnings.append(
                f"Audio gain (+{gain.gain_db:.1f} dB) without loudness normalization may cause peak clipping."
            )
    for music in enabled_music:
        if music.gain_db >= 0.0 and not music.duck_under_commentary and has_source_audio:
            warnings.append(
                f"Music track at {music.gain_db:+.1f} dB without ducking may overpower commentary or clip peaks."
            )
    return tuple(warnings)


class AudioPeakInspector:
    """Measure output audio peak and RMS levels locally using FFmpeg astats."""

    def __init__(self, ffmpeg_path: str | None = None, timeout_seconds: float = 60.0) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.timeout_seconds = timeout_seconds

    def inspect(
        self,
        media_path: str | Path,
        pre_warnings: Sequence[str] = (),
        cancel_event: threading.Event | None = None,
    ) -> AudioDiagnostics:
        path = Path(media_path).expanduser().resolve()
        executable = self.ffmpeg_path or shutil.which("ffmpeg")
        if not executable or not path.is_file():
            return AudioDiagnostics(has_audio=False, warnings=tuple(pre_warnings))

        args = [
            executable,
            "-hide_banner",
            "-nostdin",
            "-i",
            str(path),
            "-vn",
            "-af",
            "astats=metadata=0:reset=0",
            "-f",
            "null",
            "-",
        ]
        output = self._run(args, cancel_event)
        return parse_astats_output(output, pre_warnings=pre_warnings)

    def _run(self, args: list[str], cancel_event: threading.Event | None) -> str:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
                creationflags=flags,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            return ""
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _terminate(process)
                raise RenderCancelled("Rendering was cancelled during audio peak verification.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate(process)
                return ""
            try:
                stdout, _ = process.communicate(timeout=min(0.2, remaining))
                return stdout or ""
            except subprocess.TimeoutExpired:
                continue


def parse_astats_output(log_text: str, pre_warnings: Sequence[str] = ()) -> AudioDiagnostics:
    peaks = [
        float(val)
        for val in PEAK_DB_RE.findall(log_text)
        if val.lower() not in {"-inf", "inf"}
    ]
    rms_vals = [
        float(val)
        for val in RMS_DB_RE.findall(log_text)
        if val.lower() not in {"-inf", "inf"}
    ]
    if not peaks and "Audio:" not in log_text:
        return AudioDiagnostics(has_audio=False, warnings=tuple(pre_warnings))
    peak_db = max(peaks) if peaks else None
    rms_db = max(rms_vals) if rms_vals else None
    clipped = peak_db is not None and peak_db >= -0.15
    warnings = list(pre_warnings)
    if clipped and peak_db is not None:
        warnings.append(
            f"Rendered audio reached {peak_db:.2f} dBFS (near/at 0 dBFS peak clipping). "
            "Lower gain or enable Loudness Normalization."
        )
    return AudioDiagnostics(
        has_audio=True,
        peak_db=round(peak_db, 2) if peak_db is not None else None,
        rms_db=round(rms_db, 2) if rms_db is not None else None,
        clipped=clipped,
        warnings=tuple(warnings),
    )


def _terminate(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
