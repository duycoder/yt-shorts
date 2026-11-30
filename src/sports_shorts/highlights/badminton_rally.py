"""Automatic Badminton Rally Segmentation and separate evidence-based Best Rallies ranking.

Implements Milestone 2 of `specs/MULTI_SPORT_SEMANTIC_HIGHLIGHTS_SPEC.md`:
- Sport-specific module cleanly separated from shared UI, Editing Engine, Style Engine, and renderer.
- Streaming O(1)-RAM local FFmpeg visual + audio feature extraction designed for long full matches
  (e.g., 60–90 minute 1080p/4K matches) while preserving exact FFmpeg PTS timestamps (VFR-safe).
- Unsupervised canonical main-court camera discovery (no hardcoded court color): separates static
  wide-court play shots from player close-ups, crowd pans, umpire shots, Hawk-Eye reviews, and TV wipes.
- Hysteresis rally boundary segmentation combining dual-half court movement (near + far players),
  localized court motion concentration, and acoustic shuttle-hit transient cadence (when audio exists).
- Explicit `complete` / `partial` / `ambiguous` completeness labeling and broadcast replay grouping
  (`duplicate_group_id` / `is_replay`).
- Separate evidence-based Best Rallies ranking using only measured signals (duration balance,
  estimated shuttle-hit cadence, dual-court pace & intensity, mid-rally tempo surges, and climax/crowd
  response) — never merely picking the longest rallies and never fabricating unverified identities.
"""

from __future__ import annotations

import array
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median
from typing import Any, Callable, Protocol, Sequence

try:
    import audioop  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - Python 3.13+ fallback
    audioop = None

from sports_shorts.core.contracts import MediaClock, MediaTime
from sports_shorts.core.errors import AnalysisCancelled, AnalysisError, MediaToolUnavailable
from sports_shorts.highlights.models import (
    AnalysisRun,
    CandidateStatus,
    HighlightCandidate,
    Sensitivity,
    SignalEvidence,
    Sport,
)
from sports_shorts.highlights.repository import AnalysisRepository
from sports_shorts.highlights.semantic_models import (
    CandidateSemanticLink,
    ClipOrdering,
    EventEvidence,
    EventReviewStatus,
    EvidenceProvenance,
    HighlightRequest,
    SegmentCompleteness,
    SemanticCacheEntry,
    SemanticEvent,
    SubjectType,
    TemporalEventSegment,
)
from sports_shorts.highlights.semantic_repository import SemanticHighlightRepository
from sports_shorts.media.models import MediaSource, SourceType
from sports_shorts.projects.repository import ProjectRepository

logger = logging.getLogger(__name__)

RallyProgress = Callable[[int, str], None]

DETECTOR_VERSION = "badminton-rally-seg-v1"
RANKER_VERSION = "badminton-rally-rank-v1"

RALLY_FRAME_W = 48
RALLY_FRAME_H = 27
RALLY_FRAME_BYTES = RALLY_FRAME_W * RALLY_FRAME_H * 3
RALLY_SAMPLE_FPS = 4
RALLY_BIN_MS = 250
AUDIO_RATE = 8_000
AUDIO_SUBWINDOW_MS = 50
PTS_TIME_RE = re.compile(rb"pts_time:([+-]?(?:\d+(?:\.\d*)?|\.\d+))")


@dataclass(frozen=True, slots=True)
class RallyFrameSample:
    """Single timestamped visual observation extracted from streaming low-res RGB frames."""

    timestamp_ms: int
    grid_rgb: tuple[float, ...]  # 4x3 RGB means (36 floats in [0, 1])
    court_motion: float          # Mean diff inside central court zone [0, 1]
    near_court_motion: float     # Lower court half diff [0, 1]
    far_court_motion: float      # Upper court half diff [0, 1]
    border_motion: float         # Perimeter/background diff [0, 1]
    shot_delta: float            # L1 color-grid change vs previous frame [0, 1]
    active_court_cells: int      # Localized court blocks showing player movement (0..12)


@dataclass(frozen=True, slots=True)
class RallyAudioBin:
    """Single 250ms acoustic summary (broadband RMS + high-frequency shuttle-hit transients)."""

    timestamp_ms: int
    broadband_rms: float      # [0, 1] ambient/crowd level
    bandpass_rms: float       # [0, 1] 1.2–3.9 kHz energy
    transient_hits: int       # Sharp shuttle-hit impulse count in this 250ms bin
    peak_transient: float     # Strongest impulse amplitude in this bin [0, 1]


@dataclass(frozen=True, slots=True)
class BadmintonMatchSignals:
    """Extracted match-level visual & optional audio time series."""

    frames: tuple[RallyFrameSample, ...]
    audio_bins: tuple[RallyAudioBin, ...]
    audio_present: bool
    source_duration_ms: int
    extractor_version: str = DETECTOR_VERSION


@dataclass(frozen=True, slots=True)
class DetectedRally:
    """Structured detected rally record BEFORE editorial ranking."""

    rally_id: str
    source_id: str
    start_ms: int
    end_ms: int
    completeness: SegmentCompleteness
    detection_confidence: float
    is_replay: bool
    duplicate_group_id: str | None
    mean_court_motion: float
    peak_court_motion: float
    dual_half_balance: float
    estimated_hits: int
    hits_per_second: float
    tempo_surge_ratio: float
    post_rally_crowd_surge: float
    court_camera_match: float
    evidence_notes: tuple[str, ...]
    detector_version: str = DETECTOR_VERSION

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


@dataclass(frozen=True, slots=True)
class RankedRally:
    """A detected rally paired with its separate editorial ranking score and explanation."""

    rally: DetectedRally
    editorial_rank_score: float  # 0..100 ranking aid (NOT calibrated probability)
    rank_position: int           # 1-based rank
    ranking_components: dict[str, float]
    ranking_reason: str


@dataclass(frozen=True, slots=True)
class RallySegmentationConfig:
    min_rally_duration_ms: int = 3_000
    max_in_rally_lull_ms: int = 1_750
    pre_roll_ms: int = 750
    post_roll_ms: int = 1_000
    include_partial_rallies: bool = False
    deduplicate_replays: bool = True
    sensitivity: Sensitivity = Sensitivity.BALANCED
    ordering: ClipOrdering = ClipOrdering.CHRONOLOGICAL


@dataclass(frozen=True, slots=True)
class BadmintonRallyAnalysisResult:
    run: AnalysisRun
    request: HighlightRequest
    detected_rallies: tuple[DetectedRally, ...]
    ranked_rallies: tuple[RankedRally, ...]
    excluded_replays: tuple[DetectedRally, ...]
    candidates: tuple[HighlightCandidate, ...]
    context_segments: tuple[TemporalEventSegment, ...]
    semantic_events: tuple[SemanticEvent, ...]
    candidate_links: tuple[CandidateSemanticLink, ...]
    is_fixed_camera: bool
    main_court_coverage_ratio: float
    warnings: tuple[str, ...]


class BadmintonSignalExtractor(Protocol):
    version: str

    def extract(
        self,
        file_path: str | Path,
        duration_ms: int,
        audio_stream_count: int,
        progress: RallyProgress | None = None,
        cancel_event: threading.Event | None = None,
    ) -> BadmintonMatchSignals: ...


# Precomputed pixel region indices for 48x27 frame (fast O(N) processing with zero per-pixel branching)
def _build_region_tables() -> tuple[
    tuple[tuple[int, ...], ...],
    tuple[int, ...],
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
]:
    w, h = RALLY_FRAME_W, RALLY_FRAME_H
    bw, bh = w // 4, h // 3  # 12x9
    grid_cells: list[list[int]] = [[] for _ in range(12)]
    near_idx: list[int] = []
    far_idx: list[int] = []
    border_idx: list[int] = []
    # 4x3 sub-blocks inside the central court region for localized player activity count
    x0, x1 = int(w * 0.14), int(w * 0.86)
    y0, y_mid, y1 = int(h * 0.18), int(h * 0.54), int(h * 0.94)
    court_blocks: list[list[int]] = [[] for _ in range(12)]
    cw = max(1, (x1 - x0) // 4)
    ch = max(1, (y1 - y0) // 3)

    for y in range(h):
        gy = min(2, y // bh)
        ro = y * w
        for x in range(w):
            idx = ro + x
            gx = min(3, x // bw)
            grid_cells[gy * 4 + gx].append(idx)
            if x0 <= x < x1 and y0 <= y < y1:
                if y < y_mid:
                    far_idx.append(idx)
                else:
                    near_idx.append(idx)
                cbx = min(3, (x - x0) // cw)
                cby = min(2, (y - y0) // ch)
                court_blocks[cby * 4 + cbx].append(idx)
            else:
                border_idx.append(idx)

    return (
        tuple(tuple(c) for c in grid_cells),
        tuple(near_idx),
        tuple(far_idx),
        tuple(border_idx),
        tuple(tuple(b) for b in court_blocks),
    )


_GRID_CELLS, _NEAR_INDICES, _FAR_INDICES, _BORDER_INDICES, _COURT_BLOCKS = _build_region_tables()
_COURT_TOTAL_PIXELS = len(_NEAR_INDICES) + len(_FAR_INDICES)


class FfmpegBadmintonSignalExtractor:
    """Streaming O(1)-RAM FFmpeg video + dual-band audio extractor for badminton matches."""

    version = DETECTOR_VERSION

    def __init__(self, ffmpeg_path: str | None = None, timeout_seconds: float = 1_800.0) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.timeout_seconds = timeout_seconds

    def extract(
        self,
        file_path: str | Path,
        duration_ms: int,
        audio_stream_count: int,
        progress: RallyProgress | None = None,
        cancel_event: threading.Event | None = None,
    ) -> BadmintonMatchSignals:
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise AnalysisError("The imported source file is no longer available at its saved location.")
        executable = self.ffmpeg_path or shutil.which("ffmpeg")
        if not executable:
            raise MediaToolUnavailable(
                "FFmpeg was not found. Install FFmpeg and add its bin folder to PATH before analyzing rallies."
            )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")

        if progress:
            progress(5, "Scanning court camera angles & player movement…")
        frames = self._extract_video_frames(executable, path, duration_ms, progress, cancel_event)

        audio_present = audio_stream_count > 0
        audio_bins: tuple[RallyAudioBin, ...] = ()
        if audio_present:
            if progress:
                progress(65, "Measuring shuttle-hit cadence & crowd energy…")
            audio_bins = self._extract_audio_bins(executable, path, duration_ms, progress, cancel_event)

        if progress:
            progress(84, "Segmenting badminton rallies and boundaries…")
        return BadmintonMatchSignals(
            frames=frames,
            audio_bins=audio_bins,
            audio_present=audio_present,
            source_duration_ms=duration_ms,
            extractor_version=self.version,
        )

    def _extract_video_frames(
        self,
        executable: str,
        path: Path,
        duration_ms: int,
        progress: RallyProgress | None,
        cancel_event: threading.Event | None,
    ) -> tuple[RallyFrameSample, ...]:
        vf = (
            f"fps={RALLY_SAMPLE_FPS}:start_time=0,"
            f"scale={RALLY_FRAME_W}:{RALLY_FRAME_H}:flags=fast_bilinear,"
            "format=rgb24,showinfo"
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
        # Skip non-reference frames on long matches (>=10 min) for fast 1080p/4K decoding
        if duration_ms >= 600_000:
            args.extend(["-skip_frame", "noref"])
        args.extend(
            [
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-an",
                "-vf",
                vf,
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "pipe:1",
            ]
        )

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
            raise MediaToolUnavailable(f"Could not start FFmpeg for rally analysis: {exc}") from exc

        timestamps: list[int] = []
        stderr_tail: list[bytes] = []

        def drain_stderr() -> None:
            if process.stderr is None:
                return
            for line in process.stderr:
                if len(stderr_tail) > 64:
                    stderr_tail.pop(0)
                stderr_tail.append(line)
                for match in PTS_TIME_RE.finditer(line):
                    try:
                        ts = int(Decimal(match.group(1).decode("ascii")) * Decimal(1_000))
                        timestamps.append(max(0, min(duration_ms, ts)))
                    except (InvalidOperation, UnicodeDecodeError, ValueError):
                        continue

        stderr_thread = threading.Thread(target=drain_stderr, name="ffmpeg-rally-v-stderr", daemon=True)
        stderr_thread.start()

        deadline = time.monotonic() + self.timeout_seconds
        expected_frames = max(1, (duration_ms * RALLY_SAMPLE_FPS) // 1_000)
        raw_metrics: list[tuple[tuple[float, ...], float, float, float, float, float, int]] = []
        prev_gray: list[int] | None = None
        prev_grid: tuple[float, ...] | None = None
        last_pct = 5

        try:
            assert process.stdout is not None
            buf = bytearray()
            read_size = RALLY_FRAME_BYTES * 8
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _stop_process(process)
                    raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")
                if time.monotonic() >= deadline:
                    _stop_process(process)
                    raise AnalysisError("Badminton rally visual scan timed out.")
                chunk = process.stdout.read(read_size)
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= RALLY_FRAME_BYTES:
                    frame_bytes = bytes(buf[:RALLY_FRAME_BYTES])
                    del buf[:RALLY_FRAME_BYTES]
                    grid, gray = _summarize_rgb_frame(frame_bytes)
                    if prev_gray is None or prev_grid is None:
                        raw_metrics.append((grid, 0.0, 0.0, 0.0, 0.0, 0.0, 0))
                    else:
                        near_m, far_m, court_m, border_m, active_cells = _compare_gray_regions(gray, prev_gray)
                        shot_d = sum(abs(a - b) for a, b in zip(grid, prev_grid)) / 36.0
                        raw_metrics.append((grid, court_m, near_m, far_m, border_m, shot_d, active_cells))
                    prev_gray = gray
                    prev_grid = grid

                    if progress:
                        pct = min(62, 5 + int((len(raw_metrics) / expected_frames) * 57))
                        if pct >= last_pct + 2:
                            last_pct = pct
                            progress(pct, f"Scanning court camera & movement ({len(raw_metrics)}/{expected_frames} frames)…")

            return_code = process.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _stop_process(process)
            raise AnalysisError("Badminton rally visual scan timed out.")
        finally:
            if process.poll() is None:
                _stop_process(process)
            stderr_thread.join(timeout=2.0)

        if return_code != 0:
            detail = b"".join(stderr_tail[-8:]).decode("utf-8", errors="replace").strip()
            raise AnalysisError(f"FFmpeg could not scan video frames for rally segmentation: {detail or 'unknown error'}")
        if not raw_metrics:
            raise AnalysisError("FFmpeg extracted no video frames from this match.")

        # Align exact PTS timestamps with frames (gracefully synthesize uniform step only if showinfo dropped trailing pts)
        samples: list[RallyFrameSample] = []
        for idx, (grid, court_m, near_m, far_m, border_m, shot_d, active_cells) in enumerate(raw_metrics):
            if idx < len(timestamps):
                ts_ms = timestamps[idx]
            else:
                ts_ms = min(duration_ms, idx * RALLY_BIN_MS)
            if samples and ts_ms < samples[-1].timestamp_ms:
                ts_ms = samples[-1].timestamp_ms
            samples.append(
                RallyFrameSample(
                    timestamp_ms=ts_ms,
                    grid_rgb=grid,
                    court_motion=court_m,
                    near_court_motion=near_m,
                    far_court_motion=far_m,
                    border_motion=border_m,
                    shot_delta=shot_d,
                    active_court_cells=active_cells,
                )
            )
        return tuple(samples)

    def _extract_audio_bins(
        self,
        executable: str,
        path: Path,
        duration_ms: int,
        progress: RallyProgress | None,
        cancel_event: threading.Event | None,
    ) -> tuple[RallyAudioBin, ...]:
        """Single-pass stereo-split audio decode: Ch0=broadband, Ch1=1.2-3.9kHz shuttle hits."""
        filter_complex = (
            "[0:a:0]aformat=channel_layouts=mono,aresample=8000,asplit=2[a0][a1];"
            "[a1]highpass=f=1200,lowpass=f=3900[hp];"
            "[a0][hp]join=inputs=2:channel_layout=stereo[out]"
        )
        args = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "0",
            "-i",
            str(path),
            "-vn",
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-ac",
            "2",
            "-ar",
            str(AUDIO_RATE),
            "-f",
            "s16le",
            "pipe:1",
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
        except OSError:
            return ()

        sub_samples = (AUDIO_RATE * AUDIO_SUBWINDOW_MS) // 1_000  # 400 samples per 50ms
        sub_bytes = sub_samples * 4  # 2 channels * 2 bytes (s16le)
        sub_broad: list[float] = []
        sub_band: list[float] = []
        deadline = time.monotonic() + self.timeout_seconds
        expected_subs = max(1, duration_ms // AUDIO_SUBWINDOW_MS)
        last_pct = 65

        try:
            assert process.stdout is not None
            buf = bytearray()
            read_size = sub_bytes * 40  # 2 seconds per read
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _stop_process(process)
                    raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")
                if time.monotonic() >= deadline:
                    _stop_process(process)
                    raise AnalysisError("Badminton rally audio scan timed out.")
                chunk = process.stdout.read(read_size)
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= sub_bytes:
                    block = bytes(buf[:sub_bytes])
                    del buf[:sub_bytes]
                    br, bp = _stereo_s16le_rms(block)
                    sub_broad.append(br)
                    sub_band.append(bp)
                    if progress:
                        pct = min(82, 65 + int((len(sub_broad) / expected_subs) * 17))
                        if pct >= last_pct + 3:
                            last_pct = pct
                            progress(pct, "Measuring shuttle-hit cadence & crowd energy…")
            return_code = process.wait(timeout=max(1.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _stop_process(process)
            return ()
        finally:
            if process.poll() is None:
                _stop_process(process)

        if return_code != 0 or not sub_broad:
            return ()

        return _aggregate_audio_bins(sub_broad, sub_band, duration_ms)


def _summarize_rgb_frame(frame_bytes: bytes) -> tuple[tuple[float, ...], list[int]]:
    n_pix = RALLY_FRAME_W * RALLY_FRAME_H
    r_ch = frame_bytes[0::3]
    g_ch = frame_bytes[1::3]
    b_ch = frame_bytes[2::3]
    # Fast integer luma approximation
    gray = [(r_ch[i] * 77 + g_ch[i] * 150 + b_ch[i] * 29) >> 8 for i in range(n_pix)]
    grid: list[float] = []
    for cell in _GRID_CELLS:
        inv = 1.0 / (len(cell) * 255.0)
        grid.append(sum(r_ch[i] for i in cell) * inv)
        grid.append(sum(g_ch[i] for i in cell) * inv)
        grid.append(sum(b_ch[i] for i in cell) * inv)
    return tuple(grid), gray


def _compare_gray_regions(cur: list[int], prev: list[int]) -> tuple[float, float, float, float, int]:
    near_diff = sum(abs(cur[i] - prev[i]) for i in _NEAR_INDICES) / (len(_NEAR_INDICES) * 255.0)
    far_diff = sum(abs(cur[i] - prev[i]) for i in _FAR_INDICES) / (len(_FAR_INDICES) * 255.0)
    court_diff = (
        near_diff * len(_NEAR_INDICES) + far_diff * len(_FAR_INDICES)
    ) / _COURT_TOTAL_PIXELS
    border_diff = sum(abs(cur[i] - prev[i]) for i in _BORDER_INDICES) / (len(_BORDER_INDICES) * 255.0)
    # Count localized court blocks with noticeable movement (> 5.5 gray levels avg diff)
    active_cells = 0
    for block in _COURT_BLOCKS:
        b_mean = sum(abs(cur[i] - prev[i]) for i in block) / (len(block) * 255.0)
        if b_mean >= 0.018:
            active_cells += 1
    return near_diff, far_diff, court_diff, border_diff, active_cells


def _stereo_s16le_rms(stereo_bytes: bytes) -> tuple[float, float]:
    if audioop is not None:
        left = audioop.tomono(stereo_bytes, 2, 1.0, 0.0)
        right = audioop.tomono(stereo_bytes, 2, 0.0, 1.0)
        return audioop.rms(left, 2) / 32768.0, audioop.rms(right, 2) / 32768.0
    samples = array.array("h")
    samples.frombytes(stereo_bytes)
    n = len(samples) // 2
    if n == 0:
        return 0.0, 0.0
    s0 = sum(samples[i] * samples[i] for i in range(0, len(samples), 2))
    s1 = sum(samples[i] * samples[i] for i in range(1, len(samples), 2))
    return math.sqrt(s0 / n) / 32768.0, math.sqrt(s1 / n) / 32768.0


def _aggregate_audio_bins(
    sub_broad: Sequence[float],
    sub_band: Sequence[float],
    duration_ms: int,
) -> tuple[RallyAudioBin, ...]:
    """Detect sharp shuttle-hit impulses (50ms peaks over local 2s bandpass baseline) into 250ms bins."""
    n_sub = len(sub_band)
    subs_per_bin = RALLY_BIN_MS // AUDIO_SUBWINDOW_MS  # 5 sub-windows per 250ms bin
    # Global noise floor for bandpass impulses
    sorted_bp = sorted(sub_band)
    p25 = sorted_bp[len(sorted_bp) // 4] if sorted_bp else 0.005
    p85 = sorted_bp[int(len(sorted_bp) * 0.85)] if sorted_bp else 0.03
    abs_hit_floor = max(0.006, p25 * 1.8, p85 * 0.22)

    # Identify sharp local maxima in 50ms bandpass energy (racket "pop" is brief, 1-2 subwindows wide)
    hit_flags = [False] * n_sub
    half_win = 20  # +/- 1.0s local baseline
    for i in range(n_sub):
        val = sub_band[i]
        if val < abs_hit_floor:
            continue
        prev_v = sub_band[i - 1] if i > 0 else 0.0
        next_v = sub_band[i + 1] if i + 1 < n_sub else 0.0
        if val < prev_v or val < next_v:
            continue
        lo = max(0, i - half_win)
        hi = min(n_sub, i + half_win + 1)
        local_med = median(sub_band[lo:hi])
        # Impulsive spike must rise sharply above both local median and immediate neighbor valley
        valley = min(prev_v, next_v)
        if val >= max(abs_hit_floor, local_med * 1.95) and val >= valley * 1.45:
            # Enforce minimum 150ms spacing (3 sub-windows) so one loud hit isn't double-counted
            if not any(hit_flags[max(0, i - 2) : i]):
                hit_flags[i] = True

    bins: list[RallyAudioBin] = []
    for b_idx in range(0, n_sub, subs_per_bin):
        end_idx = min(n_sub, b_idx + subs_per_bin)
        ts_ms = min(duration_ms, b_idx * AUDIO_SUBWINDOW_MS)
        br_slice = sub_broad[b_idx:end_idx]
        bp_slice = sub_band[b_idx:end_idx]
        hits = sum(1 for k in range(b_idx, end_idx) if hit_flags[k])
        peak_tr = max((sub_band[k] for k in range(b_idx, end_idx) if hit_flags[k]), default=0.0)
        bins.append(
            RallyAudioBin(
                timestamp_ms=ts_ms,
                broadband_rms=sum(br_slice) / max(1, len(br_slice)),
                bandpass_rms=sum(bp_slice) / max(1, len(bp_slice)),
                transient_hits=hits,
                peak_transient=peak_tr,
            )
        )
    return tuple(bins)


# ---------------------------------------------------------------------------
# Stage 1 & 2: Unsupervised Canonical Court Discovery + Rally Segmentation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _CameraShot:
    start_idx: int
    end_idx: int  # inclusive
    median_grid: tuple[float, ...]
    median_border_motion: float
    median_court_motion: float
    duration_ms: int


def _discover_main_court_template(
    frames: Sequence[RallyFrameSample],
) -> tuple[tuple[float, ...], bool, list[float], list[_CameraShot]]:
    """Find the dominant static wide-court broadcast camera angle without hardcoding court colors."""
    n = len(frames)
    if n == 0:
        return (0.0,) * 36, True, [], []

    # 1) Partition into continuous camera shots on hard visual cuts
    shots: list[_CameraShot] = []
    shot_start = 0
    for i in range(1, n):
        if frames[i].shot_delta >= 0.068:
            shots.append(_summarize_shot(frames, shot_start, i - 1))
            shot_start = i
    shots.append(_summarize_shot(frames, shot_start, n - 1))

    # 2) Identify static-background candidate shots (low border motion, >= 2.5s)
    static_shots = [
        sh
        for sh in shots
        if sh.duration_ms >= 2_500 and sh.median_border_motion <= 0.014
    ]
    if not static_shots:
        # Fallback: relax border motion threshold slightly for handheld tripod drift
        static_shots = [sh for sh in shots if sh.duration_ms >= 2_000 and sh.median_border_motion <= 0.024]
    if not static_shots:
        static_shots = list(shots)

    # Check if entire video is a single fixed-camera recording (>80% duration in static shots within one cluster)
    clusters: list[list[_CameraShot]] = []
    for sh in sorted(static_shots, key=lambda s: -s.duration_ms):
        placed = False
        for cluster in clusters:
            anchor = cluster[0]
            if _grid_l1(sh.median_grid, anchor.median_grid) <= 0.095:
                cluster.append(sh)
                placed = True
                break
        if not placed:
            clusters.append([sh])

    def cluster_weight(cl: list[_CameraShot]) -> float:
        total_dur = sum(s.duration_ms for s in cl) / 1_000.0
        # Prefer clusters with genuine player motion inside court relative to quiet border
        court_ratios = [
            min(8.0, (s.median_court_motion + 0.0005) / (s.median_border_motion + 0.0015))
            for s in cl
        ]
        avg_ratio = sum(court_ratios) / max(1, len(court_ratios))
        return total_dur * (0.5 + 0.5 * min(4.0, avg_ratio))

    best_cluster = max(clusters, key=cluster_weight)
    # Build duration-weighted canonical RGB template
    total_w = sum(max(1, s.duration_ms) for s in best_cluster)
    template = tuple(
        sum(s.median_grid[d] * max(1, s.duration_ms) for s in best_cluster) / total_w
        for d in range(36)
    )

    similarities = [max(0.0, 1.0 - _grid_l1(f.grid_rgb, template) / 0.22) for f in frames]
    total_dur = max(1, frames[-1].timestamp_ms - frames[0].timestamp_ms)
    best_dur = sum(s.duration_ms for s in best_cluster)
    is_fixed_camera = (best_dur / total_dur) >= 0.82 and len(shots) <= max(4, int(total_dur / 60_000) + 3)
    return template, is_fixed_camera, similarities, shots


def _summarize_shot(frames: Sequence[RallyFrameSample], start_idx: int, end_idx: int) -> _CameraShot:
    sl = frames[start_idx : end_idx + 1]
    med_grid = tuple(median(f.grid_rgb[d] for f in sl) for d in range(36))
    med_border = median(f.border_motion for f in sl)
    med_court = median(f.court_motion for f in sl)
    dur_ms = max(RALLY_BIN_MS, sl[-1].timestamp_ms - sl[0].timestamp_ms + RALLY_BIN_MS)
    return _CameraShot(
        start_idx=start_idx,
        end_idx=end_idx,
        median_grid=med_grid,
        median_border_motion=med_border,
        median_court_motion=med_court,
        duration_ms=dur_ms,
    )


def _grid_l1(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def segment_badminton_rallies(
    signals: BadmintonMatchSignals,
    source_id: str,
    config: RallySegmentationConfig | None = None,
) -> tuple[tuple[DetectedRally, ...], tuple[DetectedRally, ...], bool, float, tuple[str, ...]]:
    """Detect individual badminton rally segments (separate from Best Rallies ranking).

    Returns `(qualifying_rallies, excluded_replays, is_fixed_camera, main_court_coverage, warnings)`.
    """
    cfg = config or RallySegmentationConfig()
    frames = signals.frames
    if len(frames) < 4:
        return (), (), True, 0.0, ("Video is too short to detect badminton rallies.",)

    warnings: list[str] = []
    if not signals.audio_present or not signals.audio_bins:
        warnings.append(
            "No usable audio stream found; rally segmentation used visual court-motion signals only (boundaries may be less precise)."
        )

    _template, is_fixed_camera, similarities, shots = _discover_main_court_template(frames)

    # Align 250ms audio bins to frame indices
    n = len(frames)
    bin_hits = [0] * n
    bin_peak_tr = [0.0] * n
    bin_broad = [0.0] * n
    has_audio = bool(signals.audio_present and signals.audio_bins)
    if has_audio:
        a_idx = 0
        n_a = len(signals.audio_bins)
        for i, fr in enumerate(frames):
            while a_idx + 1 < n_a and signals.audio_bins[a_idx + 1].timestamp_ms <= fr.timestamp_ms:
                a_idx += 1
            ab = signals.audio_bins[a_idx]
            if abs(ab.timestamp_ms - fr.timestamp_ms) <= 500:
                bin_hits[i] = ab.transient_hits
                bin_peak_tr[i] = ab.peak_transient
                bin_broad[i] = ab.broadband_rms

    # Compute main-court frame mask (static background + matches canonical main-court template)
    sim_thresh = 0.56 if not is_fixed_camera else 0.45
    border_limit = 0.016 if not is_fixed_camera else 0.022
    in_main_court = [
        (similarities[i] >= sim_thresh and frames[i].border_motion <= border_limit and frames[i].shot_delta < 0.068)
        for i in range(n)
    ]
    # Bridge single-frame (250ms) compression/scoreboard-flash glitches inside an otherwise stable main-court shot
    for i in range(1, n - 1):
        if not in_main_court[i] and in_main_court[i - 1] and in_main_court[i + 1] and similarities[i] >= sim_thresh - 0.12:
            in_main_court[i] = True

    coverage = sum(1 for x in in_main_court if x) / max(1, n)
    if coverage < 0.05:
        warnings.append("Could not reliably identify a recurring wide-court badminton camera angle in this video.")

    # Adaptive court motion scale from in-main-court frames so detector adapts to 360p, 1080p, and 4K
    court_mots = sorted(frames[i].court_motion for i in range(n) if in_main_court[i])
    if not court_mots:
        return (), (), is_fixed_camera, coverage, tuple(warnings)
    p20_mot = court_mots[int(len(court_mots) * 0.20)]
    p65_mot = court_mots[int(len(court_mots) * 0.65)]
    p90_mot = court_mots[int(len(court_mots) * 0.90)]
    # Baseline active-rally floor adapts cleanly across resolutions & camera distances
    sens_mult = {
        Sensitivity.CONSERVATIVE: 1.18,
        Sensitivity.BALANCED: 1.00,
        Sensitivity.EXPLORATORY: 0.82,
    }[cfg.sensitivity]
    active_mot_floor = max(0.0038, min(0.012, (p20_mot + p65_mot) * 0.52)) * sens_mult
    quiet_mot_floor = max(0.0022, active_mot_floor * 0.62)

    # Per-frame rally-play likelihood score combining dual-half motion, court/border ratio, and shuttle hits
    play_score = [0.0] * n
    for i in range(n):
        if not in_main_court[i]:
            continue
        fr = frames[i]
        dual_min = min(fr.near_court_motion, fr.far_court_motion)
        dual_sum = fr.near_court_motion + fr.far_court_motion
        # Both halves moving strongly indicates an active exchange (not 1 player walking or mopping)
        mot_norm = _clamp01((fr.court_motion - quiet_mot_floor * 0.6) / max(0.004, (p90_mot - p20_mot + 0.006)))
        dual_norm = _clamp01(dual_min / max(0.0025, active_mot_floor * 0.55))
        cell_norm = _clamp01(fr.active_court_cells / 5.0)
        # Local 1.25s rolling hit density (5 bins centered at i)
        lo_h, hi_h = max(0, i - 2), min(n, i + 3)
        local_hits = sum(bin_hits[lo_h:hi_h])
        hit_norm = _clamp01(local_hits / 2.0) if has_audio else 0.0

        # Suppress static-court moppers/walkers where only border/noise moves or zero hits in a loud chatter pause
        ratio_ok = fr.court_motion >= fr.border_motion * 1.45
        if not ratio_ok:
            mot_norm *= 0.45

        if has_audio:
            play_score[i] = 0.40 * mot_norm + 0.25 * dual_norm + 0.15 * cell_norm + 0.20 * hit_norm
        else:
            play_score[i] = 0.50 * mot_norm + 0.32 * dual_norm + 0.18 * cell_norm

    # Smooth play_score with a 3-bin (750ms) moving average to stabilize rally boundaries
    smooth_play = [0.0] * n
    for i in range(n):
        if not in_main_court[i]:
            continue
        vals = [play_score[k] for k in range(max(0, i - 1), min(n, i + 2)) if in_main_court[k]]
        smooth_play[i] = sum(vals) / max(1, len(vals))

    # Extract contiguous main-court spans, then run hysteresis rally segmentation inside each span
    mc_spans: list[tuple[int, int]] = []
    span_start: int | None = None
    for i in range(n):
        if in_main_court[i]:
            if span_start is None:
                span_start = i
        elif span_start is not None:
            mc_spans.append((span_start, i - 1))
            span_start = None
    if span_start is not None:
        mc_spans.append((span_start, n - 1))

    enter_thresh = 0.36 * sens_mult
    stay_thresh = 0.22 * sens_mult
    lull_bins = max(2, cfg.max_in_rally_lull_ms // RALLY_BIN_MS)

    raw_rallies: list[DetectedRally] = []
    for s_idx, e_idx in mc_spans:
        span_dur_ms = frames[e_idx].timestamp_ms - frames[s_idx].timestamp_ms + RALLY_BIN_MS
        if span_dur_ms < max(2_000, cfg.min_rally_duration_ms - 500):
            continue

        # Run hysteresis inside this contiguous main-court camera span
        active = False
        r_start = s_idx
        last_active = s_idx
        consec_enter = 0

        def finalize_rally(idx_a: int, idx_b: int) -> None:
            nonlocal raw_rallies
            if idx_b <= idx_a:
                return
            # Trim dead serve-wait edges while preserving natural context within the main-court shot
            core_start_ms = frames[idx_a].timestamp_ms
            core_end_ms = min(signals.source_duration_ms, frames[idx_b].timestamp_ms + RALLY_BIN_MS)
            shot_start_ms = frames[s_idx].timestamp_ms
            shot_end_ms = min(signals.source_duration_ms, frames[e_idx].timestamp_ms + RALLY_BIN_MS)

            start_ms = max(shot_start_ms, core_start_ms - cfg.pre_roll_ms)
            end_ms = min(shot_end_ms, core_end_ms + cfg.post_roll_ms)
            dur_ms = end_ms - start_ms
            if dur_ms < cfg.min_rally_duration_ms:
                return

            seg_frames = frames[idx_a : idx_b + 1]
            mean_cm = sum(f.court_motion for f in seg_frames) / len(seg_frames)
            peak_cm = max(f.court_motion for f in seg_frames)
            mean_near = sum(f.near_court_motion for f in seg_frames) / len(seg_frames)
            mean_far = sum(f.far_court_motion for f in seg_frames) / len(seg_frames)
            dual_bal = (min(mean_near, mean_far) / max(0.0005, max(mean_near, mean_far)))
            est_hits = sum(bin_hits[idx_a : idx_b + 1])
            dur_s = max(0.5, dur_ms / 1_000.0)
            hits_per_s = est_hits / dur_s
            cam_match = sum(similarities[idx_a : idx_b + 1]) / len(seg_frames)

            # Reject false positives (e.g., moppers walking slowly with 0 hits and low dual-half motion)
            if mean_cm < active_mot_floor * 0.72 and est_hits < 2:
                return
            if has_audio and est_hits == 0 and mean_cm < p65_mot * 0.95 and dual_bal < 0.35:
                return
            if max(f.active_court_cells for f in seg_frames) < 1 and est_hits < 2:
                return

            # Measure mid-rally tempo surge (peak 3-sec window vs rally mean motion)
            win_bins = min(len(seg_frames), 12)
            peak_win_m = mean_cm
            if len(seg_frames) >= win_bins and win_bins > 0:
                for k in range(0, len(seg_frames) - win_bins + 1):
                    wm = sum(seg_frames[k + j].court_motion for j in range(win_bins)) / win_bins
                    if wm > peak_win_m:
                        peak_win_m = wm
            tempo_surge = peak_win_m / max(0.0005, mean_cm)

            # Measure post-rally crowd applause surge (2s after core_end vs mid-rally ambient)
            crowd_surge = 0.0
            if has_audio:
                mid_broad = median(bin_broad[idx_a : idx_b + 1])
                after_hi = min(n, idx_b + 10)  # up to 2.5s after rally end
                after_slice = bin_broad[idx_b : after_hi]
                if after_slice and mid_broad > 0.0005:
                    crowd_surge = max(0.0, (max(after_slice) / mid_broad) - 1.0)

            # Honest completeness & uncertainty determination
            cut_in_mid_action = (
                idx_a <= s_idx + 1
                and s_idx > 0
                and frames[s_idx].court_motion >= active_mot_floor * 1.15
                and (idx_a == 0 or smooth_play[idx_a] >= enter_thresh * 1.2)
            )
            cut_out_mid_action = (
                idx_b >= e_idx - 1
                and e_idx < n - 1
                and frames[e_idx].court_motion >= active_mot_floor * 1.25
                and crowd_surge < 0.35
                and (e_idx + 1 < n and frames[e_idx + 1].shot_delta >= 0.068)
            )
            if cut_in_mid_action or cut_out_mid_action:
                completeness = SegmentCompleteness.PARTIAL
            elif (not has_audio and dual_bal < 0.25) or cam_match < 0.68:
                completeness = SegmentCompleteness.AMBIGUOUS
            else:
                completeness = SegmentCompleteness.COMPLETE

            # Heuristic detection confidence (transparently composed from observed signals)
            conf = _clamp01(
                0.35 * cam_match
                + 0.25 * _clamp01(mean_cm / max(0.004, p90_mot))
                + 0.20 * dual_bal
                + 0.20 * (_clamp01(est_hits / 4.0) if has_audio else _clamp01(dur_s / 8.0))
            )
            if completeness is SegmentCompleteness.PARTIAL:
                conf = min(conf, 0.72)
            elif completeness is SegmentCompleteness.AMBIGUOUS:
                conf = min(conf, 0.60)

            notes: list[str] = [
                f"Main-court static camera match {cam_match:.0%}",
                f"Dual-court player activity (near/far balance {dual_bal:.0%}, avg diff {mean_cm:.4f})",
            ]
            if has_audio:
                notes.append(f"~{est_hits} acoustic shuttle-hit transients ({hits_per_s:.2f}/s)")
                if crowd_surge >= 0.45:
                    notes.append(f"Post-rally crowd energy surge (+{crowd_surge * 100:.0f}%)")
            if cut_in_mid_action:
                notes.append("Uncertain start: camera cut directly into active play (partial rally).")
            if cut_out_mid_action:
                notes.append("Uncertain end: camera cut away while court motion remained active (partial rally).")

            raw_rallies.append(
                DetectedRally(
                    rally_id=f"rally_{uuid.uuid4().hex[:10]}",
                    source_id=source_id,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    completeness=completeness,
                    detection_confidence=round(conf, 3),
                    is_replay=False,
                    duplicate_group_id=None,
                    mean_court_motion=round(mean_cm, 5),
                    peak_court_motion=round(peak_cm, 5),
                    dual_half_balance=round(dual_bal, 3),
                    estimated_hits=est_hits,
                    hits_per_second=round(hits_per_s, 3),
                    tempo_surge_ratio=round(tempo_surge, 3),
                    post_rally_crowd_surge=round(crowd_surge, 3),
                    court_camera_match=round(cam_match, 3),
                    evidence_notes=tuple(notes),
                    detector_version=DETECTOR_VERSION,
                )
            )

        for i in range(s_idx, e_idx + 1):
            sc = smooth_play[i]
            # Early crowd cheer + sudden motion collapse signals clean point ending inside fixed-camera matches
            crowd_end_trigger = (
                active
                and has_audio
                and i >= r_start + 10
                and frames[i].court_motion < quiet_mot_floor
                and bin_hits[i] == 0
                and i >= 2
                and bin_broad[i] > max(0.03, median(bin_broad[r_start:i]) * 1.65)
            )
            if not active:
                if sc >= enter_thresh or (has_audio and bin_hits[i] >= 2 and frames[i].court_motion >= quiet_mot_floor):
                    consec_enter += 1
                    if consec_enter >= 2:
                        active = True
                        r_start = max(s_idx, i - 2)
                        last_active = i
                else:
                    consec_enter = 0
            else:
                if crowd_end_trigger:
                    finalize_rally(r_start, last_active)
                    active = False
                    consec_enter = 0
                    continue
                if sc >= stay_thresh or (has_audio and bin_hits[i] >= 1 and frames[i].court_motion >= quiet_mot_floor * 0.8):
                    last_active = i
                elif (i - last_active) > lull_bins:
                    finalize_rally(r_start, last_active)
                    active = False
                    consec_enter = 0

        if active:
            finalize_rally(r_start, last_active)

    # Deduplicate overlapping/adjacent segments (preventing any overlap from pre/post-roll clamping)
    non_overlapping: list[DetectedRally] = []
    for rally in sorted(raw_rallies, key=lambda r: (r.start_ms, r.end_ms)):
        if non_overlapping and rally.start_ms < non_overlapping[-1].end_ms:
            prev = non_overlapping[-1]
            # If they overlap heavily or are within 500ms, trim boundary cleanly at midpoint
            mid = (prev.end_ms + rally.start_ms) // 2
            if mid > prev.start_ms + 1_000 and rally.end_ms > mid + 1_000:
                non_overlapping[-1] = replace(prev, end_ms=mid)
                rally = replace(rally, start_ms=mid)
            else:
                # Keep the higher-confidence rally
                if rally.detection_confidence > prev.detection_confidence:
                    non_overlapping[-1] = rally
                continue
        non_overlapping.append(rally)

    # Flag probable broadcast replays (near-identical duration & motion profile occurring within 45s after a live rally)
    marked_rallies, excluded_replays = _detect_probable_replays(non_overlapping, deduplicate=cfg.deduplicate_replays)

    # Apply partial-rally preference (honestly excluding partial excerpts unless opted in)
    qualifying: list[DetectedRally] = []
    for r in marked_rallies:
        if r.completeness is SegmentCompleteness.PARTIAL and not cfg.include_partial_rallies:
            continue
        qualifying.append(r)

    return tuple(qualifying), tuple(excluded_replays), is_fixed_camera, round(coverage, 3), tuple(warnings)


def _detect_probable_replays(
    rallies: Sequence[DetectedRally],
    *,
    deduplicate: bool,
) -> tuple[list[DetectedRally], list[DetectedRally]]:
    kept: list[DetectedRally] = []
    excluded: list[DetectedRally] = []
    for rally in rallies:
        matched_prev_idx: int | None = None
        for idx in range(len(kept) - 1, -1, -1):
            prev = kept[idx]
            gap_ms = rally.start_ms - prev.end_ms
            if gap_ms > 45_000:
                break
            if gap_ms < 2_000:
                continue
            dur_ratio = min(rally.duration_ms, prev.duration_ms) / max(1, max(rally.duration_ms, prev.duration_ms))
            mot_ratio = min(rally.mean_court_motion, prev.mean_court_motion) / max(
                0.0001, max(rally.mean_court_motion, prev.mean_court_motion)
            )
            # Slow-motion replay of the same point often has 0 hits + lower court motion immediately after a rally
            slowmo_echo = (
                rally.estimated_hits == 0
                and prev.estimated_hits >= 3
                and rally.mean_court_motion < prev.mean_court_motion * 0.72
                and gap_ms <= 20_000
                and rally.duration_ms <= prev.duration_ms * 1.4
            )
            near_clone = dur_ratio >= 0.88 and mot_ratio >= 0.88 and abs(rally.estimated_hits - prev.estimated_hits) <= 1
            if slowmo_echo or near_clone:
                matched_prev_idx = idx
                break

        if matched_prev_idx is not None:
            prev = kept[matched_prev_idx]
            group_id = prev.duplicate_group_id or f"grp_{prev.rally_id[-6:]}"
            kept[matched_prev_idx] = replace(prev, duplicate_group_id=group_id)
            tagged_replay = replace(
                rally,
                is_replay=True,
                duplicate_group_id=group_id,
                evidence_notes=(*rally.evidence_notes, f"Flagged as probable broadcast replay of {prev.rally_id[:10]}."),
            )
            if deduplicate:
                excluded.append(tagged_replay)
            else:
                kept.append(tagged_replay)
        else:
            kept.append(rally)
    return kept, excluded


# ---------------------------------------------------------------------------
# Stage 3: Separate Best Rallies Ranking (Not simply longest rallies!)
# ---------------------------------------------------------------------------


def rank_badminton_rallies(rallies: Sequence[DetectedRally]) -> tuple[RankedRally, ...]:
    """Rank detected rallies using ONLY actually measured multi-signal evidence.

    Explicitly separates segmentation from editorial ranking and prevents merely
    selecting the longest slow rally over intense, fast-paced, climactic rallies.
    """
    if not rallies:
        return ()

    max_mot = max(max(r.mean_court_motion for r in rallies), 0.006)
    max_peak = max(max(r.peak_court_motion for r in rallies), 0.010)
    max_hps = max(max(r.hits_per_second for r in rallies), 0.5)
    max_hits = max(max(r.estimated_hits for r in rallies), 4)
    has_any_hits = any(r.estimated_hits > 0 for r in rallies)
    has_any_crowd = any(r.post_rally_crowd_surge > 0.15 for r in rallies)

    scored: list[tuple[float, DetectedRally, dict[str, float], str]] = []
    for r in rallies:
        dur_s = r.duration_ms / 1_000.0
        # 1) Balanced duration curve: sweet spot rises strongly from 4s -> 18s, saturates around 26s
        # so a 45s slow clear rally does NOT automatically beat a fiery 16s exchange!
        if dur_s <= 4.0:
            duration_s = 0.25 * (dur_s / 4.0)
        elif dur_s <= 20.0:
            duration_s = 0.25 + 0.70 * ((dur_s - 4.0) / 16.0)
        else:
            duration_s = min(1.0, 0.95 + 0.05 * ((dur_s - 20.0) / 20.0))

        # 2) Shot / exchange intensity (measured acoustic hit count + shots/sec)
        if has_any_hits:
            hit_count_norm = _clamp01(r.estimated_hits / max(8.0, max_hits * 0.85))
            hit_rate_norm = _clamp01(r.hits_per_second / max(1.2, max_hps * 0.85))
            exchange_s = 0.55 * hit_count_norm + 0.45 * hit_rate_norm
        else:
            exchange_s = 0.0

        # 3) Court pace & intensity (dual-half movement velocity + peak intensity)
        pace_s = (
            0.45 * _clamp01(r.mean_court_motion / max_mot)
            + 0.35 * _clamp01(r.peak_court_motion / max_peak)
            + 0.20 * r.dual_half_balance
        )

        # 4) Tempo / momentum surges (intensity bursts within sustained play)
        momentum_s = _clamp01((r.tempo_surge_ratio - 1.05) / 0.85)

        # 5) Point-ending climax / crowd response
        climax_s = _clamp01(r.post_rally_crowd_surge / 1.8) if has_any_crowd else 0.0

        # Dynamic weight normalization using ONLY available measured signals
        weights = {
            "pace_intensity": 0.30,
            "duration_balance": 0.22,
            "tempo_surges": 0.16,
        }
        if has_any_hits:
            weights["shot_cadence"] = 0.22
        if has_any_crowd:
            weights["crowd_climax"] = 0.10
        w_sum = sum(weights.values())
        components = {
            "pace_intensity": round(pace_s, 3),
            "duration_balance": round(duration_s, 3),
            "tempo_surges": round(momentum_s, 3),
        }
        if has_any_hits:
            components["shot_cadence"] = round(exchange_s, 3)
        if has_any_crowd:
            components["crowd_climax"] = round(climax_s, 3)

        raw_score = sum(components[k] * (weights[k] / w_sum) for k in weights) * 100.0
        # Slight penalty for uncertain/partial boundaries so complete rallies rank ahead when equal
        if r.completeness is SegmentCompleteness.PARTIAL:
            raw_score *= 0.86
        elif r.completeness is SegmentCompleteness.AMBIGUOUS:
            raw_score *= 0.90

        score = round(max(0.0, min(100.0, raw_score)), 1)
        reason_parts = [f"{dur_s:.1f}s rally"]
        if has_any_hits and r.estimated_hits > 0:
            reason_parts.append(f"~{r.estimated_hits} shuttle hits ({r.hits_per_second:.1f}/s)")
        if pace_s >= 0.72:
            reason_parts.append("high dual-court pace")
        elif pace_s >= 0.45:
            reason_parts.append("active court movement")
        if momentum_s >= 0.55:
            reason_parts.append("strong tempo surge")
        if has_any_crowd and r.post_rally_crowd_surge >= 0.45:
            reason_parts.append(f"crowd cheer (+{r.post_rally_crowd_surge * 100:.0f}%)")
        if r.completeness is SegmentCompleteness.PARTIAL:
            reason_parts.append("partial boundary")
        elif r.completeness is SegmentCompleteness.AMBIGUOUS:
            reason_parts.append("uncertain boundary")

        scored.append((score, r, components, " · ".join(reason_parts)))

    scored.sort(key=lambda item: (-item[0], -item[1].estimated_hits, item[1].start_ms))
    return tuple(
        RankedRally(
            rally=r,
            editorial_rank_score=score,
            rank_position=pos + 1,
            ranking_components=comps,
            ranking_reason=reason,
        )
        for pos, (score, r, comps, reason) in enumerate(scored)
    )


# ---------------------------------------------------------------------------
# Application Service integrating Rally Segmentation + Ranking + Persistence
# ---------------------------------------------------------------------------


class BadmintonRallyAnalysisService:
    """End-to-end local Badminton Best Rallies analysis, persistence, and candidate generation."""

    def __init__(self, extractor: BadmintonSignalExtractor | None = None) -> None:
        self.extractor = extractor or FfmpegBadmintonSignalExtractor()

    def analyze(
        self,
        project_repository: ProjectRepository,
        source: MediaSource,
        *,
        config: RallySegmentationConfig | None = None,
        request: HighlightRequest | None = None,
        progress: RallyProgress | None = None,
        cancel_event: threading.Event | None = None,
    ) -> BadmintonRallyAnalysisResult:
        if source.source_type is not SourceType.LOCAL_FILE or not source.local_path:
            raise AnalysisError("Badminton rally analysis requires an imported local video source.")
        if source.metadata is None:
            raise AnalysisError("Source metadata is missing. Re-import this video before analyzing rallies.")
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")

        cfg = config or _config_from_request(request)
        signals = self.extractor.extract(
            source.local_path,
            source.metadata.duration_ms,
            source.metadata.audio_stream_count,
            progress=progress,
            cancel_event=cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")

        rallies, excluded_replays, is_fixed_cam, coverage, warnings = segment_badminton_rallies(
            signals,
            source.source_id,
            cfg,
        )
        if progress:
            progress(90, f"Ranking {len(rallies)} detected badminton rallies…")
        ranked = rank_badminton_rallies(rallies)

        if cancel_event and cancel_event.is_set():
            raise AnalysisCancelled("Badminton rally analysis was cancelled. No results were saved.")

        # Order candidates per user preference (Chronological by default for smooth match storytelling, or Ranked)
        ordered_ranked = (
            sorted(ranked, key=lambda item: (item.rally.start_ms, item.rank_position))
            if cfg.ordering is ClipOrdering.CHRONOLOGICAL
            else list(ranked)
        )

        now = datetime.now(timezone.utc).isoformat()
        run_id = uuid.uuid4().hex
        req = request or HighlightRequest(
            request_id=f"req_{uuid.uuid4().hex[:10]}",
            project_id=project_repository.project.project_id,
            source_id=source.source_id,
            sport_id="badminton",
            mode_id="badminton.rally",
            subject_type=SubjectType.ALL,
            ordering=cfg.ordering,
            sensitivity=cfg.sensitivity.value,
            mode_options={
                "min_rally_duration_s": max(1, cfg.min_rally_duration_ms // 1_000),
                "include_partial_rallies": cfg.include_partial_rallies,
                "deduplicate_replays": cfg.deduplicate_replays,
                "clip_ordering": cfg.ordering.value,
            },
            created_at=now,
        )

        detector_versions = {
            "rally_segmenter": DETECTOR_VERSION,
            "rally_ranker": RANKER_VERSION,
            "signal_extractor": self.extractor.version,
        }
        tb_num = source.metadata.time_base_num or 1
        tb_den = source.metadata.time_base_den or 1_000
        stream_id = source.metadata.video_stream_id

        context_segments: list[TemporalEventSegment] = []
        semantic_events: list[SemanticEvent] = []
        candidates: list[HighlightCandidate] = []
        candidate_links: list[CandidateSemanticLink] = []

        for item in ordered_ranked:
            r = item.rally
            start_mt = MediaTime.from_ms(
                r.start_ms, clock=MediaClock.SOURCE_VIDEO, time_base_num=tb_num, time_base_den=tb_den, stream_id=stream_id
            )
            end_mt = MediaTime.from_ms(
                r.end_ms, clock=MediaClock.SOURCE_VIDEO, time_base_num=tb_num, time_base_den=tb_den, stream_id=stream_id
            )
            ev_items = tuple(
                EventEvidence(
                    signal_id=f"badminton.rally.{idx}",
                    detector_version=DETECTOR_VERSION,
                    provenance=EvidenceProvenance.OBSERVED,
                    explanation=note,
                    start_time=start_mt,
                    end_time=end_mt,
                )
                for idx, note in enumerate(r.evidence_notes)
            )
            ctx_seg = TemporalEventSegment(
                segment_id=r.rally_id,
                source_id=source.source_id,
                sport_id="badminton",
                context_type="badminton.context.rally",
                start_time=start_mt,
                end_time=end_mt,
                completeness=r.completeness,
                evidence=ev_items,
                detector_version=DETECTOR_VERSION,
                provenance=EvidenceProvenance.OBSERVED,
                duplicate_group_id=r.duplicate_group_id,
                notes=item.ranking_reason,
            )
            sem_event = SemanticEvent(
                event_id=f"ev_{r.rally_id}",
                source_id=source.source_id,
                sport_id="badminton",
                event_type="badminton.event.rally",
                start_time=start_mt,
                end_time=end_mt,
                context_segment_ids=(ctx_seg.segment_id,),
                evidence=ev_items,
                detection_confidence=r.detection_confidence,
                detector_version=DETECTOR_VERSION,
                provenance=EvidenceProvenance.OBSERVED,
                review_status=EventReviewStatus.PROPOSED,
                duplicate_group_id=r.duplicate_group_id,
                is_replay=r.is_replay,
                completeness=r.completeness,
                notes=item.ranking_reason,
                created_at=now,
            )

            sig_evidence = [
                SignalEvidence(
                    "rally_camera_match",
                    _clamp01(r.court_camera_match),
                    f"Main-court static camera match ({r.court_camera_match:.0%}); non-play camera cuts excluded.",
                ),
                SignalEvidence(
                    "court_pace_intensity",
                    _clamp01(item.ranking_components.get("pace_intensity", 0.0)),
                    f"Dual-court player activity (near/far balance {r.dual_half_balance:.0%}, tempo surge {r.tempo_surge_ratio:.2f}x).",
                ),
                SignalEvidence(
                    "shuttle_hit_cadence",
                    _clamp01(item.ranking_components.get("shot_cadence", 0.0)) if signals.audio_present else None,
                    (
                        f"~{r.estimated_hits} acoustic shuttle-hit impulses ({r.hits_per_second:.2f}/s)."
                        if signals.audio_present
                        else "Unavailable (video has no usable audio stream)."
                    ),
                ),
                SignalEvidence(
                    "crowd_climax",
                    _clamp01(item.ranking_components.get("crowd_climax", 0.0)) if signals.audio_present else None,
                    (
                        f"Post-rally crowd energy surge (+{r.post_rally_crowd_surge * 100:.0f}%)."
                        if signals.audio_present
                        else "Unavailable (no audio stream)."
                    ),
                ),
            ]
            conf_label = f"Rally #{item.rank_position} · {r.completeness.value} (det {r.detection_confidence:.0%})"
            explanation = f"Rank #{item.rank_position}/{len(ranked)} · {item.ranking_reason}."
            cand_id = uuid.uuid4().hex
            cand = HighlightCandidate(
                candidate_id=cand_id,
                run_id=run_id,
                source_id=source.source_id,
                start_ms=r.start_ms,
                end_ms=r.end_ms,
                sport=Sport.BADMINTON,
                overall_score=item.editorial_rank_score,
                confidence_label=conf_label,
                evidence=tuple(sig_evidence),
                detector_versions=detector_versions,
                status=CandidateStatus.PROPOSED,
                user_notes=explanation,
                created_at=now,
                sport_id="badminton",
                mode_id="badminton.rally",
                request_id=req.request_id,
                linked_event_ids=(sem_event.event_id,),
                linked_context_ids=(ctx_seg.segment_id,),
                detection_confidence=r.detection_confidence,
                provenance="automatic",
                duplicate_group_id=r.duplicate_group_id,
                selection_explanation=explanation,
            )
            cand.validate_duration(source.metadata.duration_ms)
            context_segments.append(ctx_seg)
            semantic_events.append(sem_event)
            candidates.append(cand)
            candidate_links.append(
                CandidateSemanticLink(
                    candidate_id=cand_id,
                    sport_id="badminton",
                    mode_id="badminton.rally",
                    request_id=req.request_id,
                    linked_event_ids=(sem_event.event_id,),
                    linked_context_ids=(ctx_seg.segment_id,),
                    detection_confidence=r.detection_confidence,
                    provenance="automatic",
                    duplicate_group_id=r.duplicate_group_id,
                    completeness=r.completeness,
                    selection_explanation=explanation,
                )
            )

        run = AnalysisRun(
            run_id=run_id,
            source_id=source.source_id,
            sport=Sport.BADMINTON,
            sensitivity=cfg.sensitivity,
            source_duration_ms=source.metadata.duration_ms,
            configuration={
                "kind": "badminton-rally-segmentation",
                "sport_id": "badminton",
                "mode_id": "badminton.rally",
                "request_id": req.request_id,
                "min_rally_duration_ms": cfg.min_rally_duration_ms,
                "include_partial_rallies": cfg.include_partial_rallies,
                "deduplicate_replays": cfg.deduplicate_replays,
                "ordering": cfg.ordering.value,
                "is_fixed_camera": is_fixed_cam,
                "main_court_coverage_ratio": coverage,
                "detected_rally_count": len(rallies),
                "excluded_replay_count": len(excluded_replays),
                "score_interpretation": "editorial ranking aid from measured rally signals, not calibrated probability",
            },
            detector_versions=detector_versions,
            created_at=now,
        )

        if progress:
            progress(96, "Saving detected rallies without altering prior reviews…")

        AnalysisRepository(project_repository).save_run_and_candidates(run, candidates)
        sem_repo = SemanticHighlightRepository(project_repository)
        store = sem_repo.load()
        # Append/upsert detected context segments, events, links, request, and cache entry in ONE atomic write
        ctx_by_id = {c.segment_id: c for c in store.context_segments}
        for seg in context_segments:
            ctx_by_id[seg.segment_id] = seg
        ev_by_id = {e.event_id: e for e in store.semantic_events}
        for ev in semantic_events:
            ev_by_id[ev.event_id] = ev
        link_by_id = {lk.candidate_id: lk for lk in store.candidate_links}
        for lk in candidate_links:
            link_by_id[lk.candidate_id] = lk
        req_by_id = {rq.request_id: rq for rq in store.requests}
        saved_req = replace(req, analysis_run_ids=(*req.analysis_run_ids, run_id))
        req_by_id[saved_req.request_id] = saved_req

        cache_entry = SemanticCacheEntry(
            cache_key=f"badminton.rally.segmentation:{source.source_id}:{DETECTOR_VERSION}",
            source_id=source.source_id,
            source_fingerprint=source.sha256 or "",
            sport_id="badminton",
            capability_id="badminton.rally.segmentation",
            detector_version=DETECTOR_VERSION,
            preprocessing_signature=f"{RALLY_FRAME_W}x{RALLY_FRAME_H}@{RALLY_SAMPLE_FPS}fps+audio{AUDIO_RATE}",
            produced_event_ids=tuple(e.event_id for e in semantic_events),
            produced_context_ids=tuple(c.segment_id for c in context_segments),
            created_at=now,
        )
        cache_by_key = {ce.cache_key: ce for ce in store.cache_entries}
        cache_by_key[cache_entry.cache_key] = cache_entry

        sem_repo.save(
            replace(
                store,
                context_segments=tuple(ctx_by_id.values()),
                semantic_events=tuple(ev_by_id.values()),
                candidate_links=tuple(link_by_id.values()),
                requests=tuple(req_by_id.values()),
                cache_entries=tuple(cache_by_key.values()),
            )
        )

        if progress:
            progress(100, f"Detected {len(candidates)} badminton rallies ({len(excluded_replays)} replay(s) excluded).")

        return BadmintonRallyAnalysisResult(
            run=run,
            request=saved_req,
            detected_rallies=rallies,
            ranked_rallies=ranked,
            excluded_replays=excluded_replays,
            candidates=tuple(candidates),
            context_segments=tuple(context_segments),
            semantic_events=tuple(semantic_events),
            candidate_links=tuple(candidate_links),
            is_fixed_camera=is_fixed_cam,
            main_court_coverage_ratio=coverage,
            warnings=warnings,
        )


def _config_from_request(request: HighlightRequest | None) -> RallySegmentationConfig:
    if request is None:
        return RallySegmentationConfig()
    opts = request.mode_options or {}
    try:
        sens = Sensitivity(request.sensitivity)
    except ValueError:
        sens = Sensitivity.BALANCED
    order_str = str(opts.get("clip_ordering", request.ordering.value))
    try:
        ordering = ClipOrdering(order_str)
    except ValueError:
        ordering = ClipOrdering.CHRONOLOGICAL
    min_dur_s = int(opts.get("min_rally_duration_s", 3))
    return RallySegmentationConfig(
        min_rally_duration_ms=max(1_000, min_dur_s * 1_000),
        include_partial_rallies=bool(opts.get("include_partial_rallies", False)),
        deduplicate_replays=bool(opts.get("deduplicate_replays", True)),
        sensitivity=sens,
        ordering=ordering,
    )


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    try:
        process.terminate()
        process.wait(timeout=2.0)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
