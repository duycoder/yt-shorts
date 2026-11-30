"""Local, bounded-window descriptive reference video style analyzer (4K/60-min safe)."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from sports_shorts.composition.broadcast import StaticOverlayRegionDetector
from sports_shorts.composition.models import AspectRatio, BackgroundStyle, FramingMode
from sports_shorts.core.errors import RenderCancelled, StyleError
from sports_shorts.editing.audio import AudioPeakInspector
from sports_shorts.editing.models import (
    ColorPreset,
    SlowMoFrequencyPreset,
    TextAnimation,
    TextTemplate,
    TransitionType,
    ZoomDirection,
    ZoomIntensityPreset,
)
from sports_shorts.highlights.models import Sport
from sports_shorts.media.probe import MediaProbe
from sports_shorts.styles.models import (
    AudioStyleConfig,
    ColorTheme,
    CompositionPreferences,
    PacingConfig,
    SlowMoConfig,
    StyleCategory,
    StyleProfile,
    TransitionConfig,
    TypographyTheme,
    ZoomMotionConfig,
    slugify_style_id,
)

REF_WIDTH = 160
REF_HEIGHT = 90
REF_RGB_BYTES = REF_WIDTH * REF_HEIGHT * 3
MAX_WINDOW_SECONDS = 20.0
SAMPLE_FPS = 2


@dataclass(frozen=True, slots=True)
class ReferenceCharacteristics:
    width: int
    height: int
    aspect_ratio: AspectRatio
    duration_ms: int
    frame_rate: float | None
    estimated_shot_duration_ms: int
    cut_frequency_per_min: float
    transition_style: TransitionType
    zoom_tendency: float
    estimated_contrast: float
    estimated_saturation: float
    estimated_brightness: float
    has_top_overlay: bool
    has_bottom_overlay: bool
    audio_rms_db: float | None
    audio_peak_db: float | None
    sampled_seconds: float


@dataclass(frozen=True, slots=True)
class ReferenceAnalysisReport:
    characteristics: ReferenceCharacteristics
    proposed_style: StyleProfile
    confidence: float
    disclosures: tuple[str, ...]


class ReferenceStyleAnalyzer:
    """Extract descriptive editing parameters from an authorized reference clip.

    Never copies source footage, logos, music, or artwork, and never claims exact style cloning
    or font identity. Uses bounded fast-seek windows (<= 60s total) so 60-minute 4K references
    analyze rapidly with low RAM usage.
    """

    def __init__(
        self,
        ffmpeg_path: str | None = None,
        probe: MediaProbe | None = None,
        audio_inspector: AudioPeakInspector | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.probe = probe or MediaProbe()
        self.audio_inspector = audio_inspector or AudioPeakInspector(ffmpeg_path=ffmpeg_path)
        self.timeout_seconds = timeout_seconds

    def analyze(
        self,
        file_path: str | Path,
        *,
        authorized: bool,
        sport: Sport = Sport.GENERAL,
        style_name: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ReferenceAnalysisReport:
        if not authorized:
            raise StyleError(
                "Confirm that you are authorized to analyze this reference video before running reference analysis."
            )
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise StyleError("The selected reference video file could not be found.")

        meta = self.probe.inspect(path, cancel_event=cancel_event)
        windows = _plan_sample_windows_ms(meta.duration_ms)
        rgb_frames: list[tuple[int, bytes]] = []
        sampled_seconds = 0.0
        for start_ms, dur_ms in windows:
            _check_cancel(cancel_event)
            sampled_seconds += dur_ms / 1_000.0
            rgb_frames.extend(self._sample_rgb_window(path, start_ms, dur_ms, cancel_event))

        if len(rgb_frames) < 2:
            raise StyleError("Could not extract enough frames from the reference video to estimate editing traits.")

        audio_rms: float | None = None
        audio_peak: float | None = None
        if meta.audio_stream_count > 0:
            diag = self.audio_inspector.inspect(path, cancel_event=cancel_event)
            audio_rms = diag.rms_db
            audio_peak = diag.peak_db

        return build_reference_report_from_frames(
            rgb_frames=rgb_frames,
            frame_width=REF_WIDTH,
            frame_height=REF_HEIGHT,
            source_width=meta.width,
            source_height=meta.height,
            duration_ms=meta.duration_ms,
            frame_rate=meta.frame_rate,
            sampled_seconds=sampled_seconds,
            audio_rms_db=audio_rms,
            audio_peak_db=audio_peak,
            sport=sport,
            style_name=style_name or f"Reference ({path.stem[:28]})",
        )

    def _sample_rgb_window(
        self,
        path: Path,
        start_ms: int,
        duration_ms: int,
        cancel_event: threading.Event | None,
    ) -> list[tuple[int, bytes]]:
        executable = self.ffmpeg_path or shutil.which("ffmpeg")
        if not executable:
            raise StyleError("FFmpeg was not found; install FFmpeg before analyzing reference videos.")
        args = [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-threads",
            "0",
            "-ss",
            f"{start_ms / 1_000.0:.3f}",
            "-t",
            f"{duration_ms / 1_000.0:.3f}",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            f"fps={SAMPLE_FPS},scale={REF_WIDTH}:{REF_HEIGHT}:flags=fast_bilinear,format=rgb24",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
        raw = self._run_bytes(args, cancel_event)
        count = len(raw) // REF_RGB_BYTES
        interval_ms = round(1_000 / SAMPLE_FPS)
        return [
            (start_ms + i * interval_ms, raw[i * REF_RGB_BYTES : (i + 1) * REF_RGB_BYTES])
            for i in range(count)
        ]

    def _run_bytes(self, args: list[str], cancel_event: threading.Event | None) -> bytes:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=flags,
            )
        except OSError as exc:
            raise StyleError(f"Could not start FFmpeg for reference analysis: {exc}") from exc
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            _check_cancel(cancel_event)
            rem = deadline - time.monotonic()
            if rem <= 0:
                _kill(proc)
                raise StyleError("Reference video analysis timed out.")
            try:
                stdout, stderr = proc.communicate(timeout=min(0.2, rem))
                break
            except subprocess.TimeoutExpired:
                continue
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()[-240:]
            raise StyleError(f"FFmpeg could not sample the reference video: {err}")
        return stdout


def build_reference_report_from_frames(
    *,
    rgb_frames: Sequence[tuple[int, bytes]],
    frame_width: int,
    frame_height: int,
    source_width: int,
    source_height: int,
    duration_ms: int,
    frame_rate: float | None,
    sampled_seconds: float,
    audio_rms_db: float | None,
    audio_peak_db: float | None,
    sport: Sport = Sport.GENERAL,
    style_name: str = "Reference Style Proposal",
) -> ReferenceAnalysisReport:
    """Deterministic analysis from sampled RGB24 frames (fully testable without FFmpeg)."""
    if len(rgb_frames) < 2:
        raise StyleError("At least two sampled frames are required to compute reference characteristics.")

    aspect = _classify_aspect_ratio(source_width, source_height)
    gray_frames: list[tuple[int, bytes]] = []
    luma_stds: list[float] = []
    luma_means: list[float] = []
    sat_means: list[float] = []

    for ts, rgb in rgb_frames:
        gray, mean_l, std_l, mean_s = _rgb_stats(rgb, frame_width, frame_height)
        gray_frames.append((ts, gray))
        luma_means.append(mean_l)
        luma_stds.append(std_l)
        sat_means.append(mean_s)

    # Cut & transition analysis from adjacent frames within the same window (gap <= 1500ms)
    hard_cuts = 0
    gradual_dissolves = 0
    zoom_ratios: list[float] = []
    diffs: list[float] = []

    for (t0, rgb0), (t1, rgb1) in zip(rgb_frames, rgb_frames[1:]):
        if t1 - t0 > 1_500:
            continue
        diff, edge_vs_center = _rgb_diff_and_radial_ratio(rgb0, rgb1, frame_width, frame_height)
        diffs.append(diff)
        zoom_ratios.append(edge_vs_center)
        if diff >= 0.24:
            hard_cuts += 1

    # Detect multi-frame gradual dissolves (moderate consecutive diffs without sharp single jump)
    for d0, d1 in zip(diffs, diffs[1:]):
        if 0.10 <= d0 < 0.24 and 0.10 <= d1 < 0.24:
            gradual_dissolves += 1

    eff_seconds = max(1.0, sampled_seconds)
    cuts_per_min = round((hard_cuts / eff_seconds) * 60.0, 2)
    est_shot_ms = int(max(1_200, min(25_000, round((eff_seconds * 1_000.0) / max(1, hard_cuts + 1)))))
    trans_style = TransitionType.CROSSFADE if gradual_dissolves > hard_cuts and gradual_dissolves >= 2 else TransitionType.HARD_CUT

    avg_zoom_tendency = sum(zoom_ratios) / max(1, len(zoom_ratios))
    avg_std = sum(luma_stds) / len(luma_stds)
    avg_mean = sum(luma_means) / len(luma_means)
    avg_sat = sum(sat_means) / len(sat_means)

    # Map measured visual distributions to bounded, reversible color parameters
    est_contrast = round(max(0.92, min(1.18, 0.90 + (avg_std / 255.0) * 0.85)), 3)
    est_saturation = round(max(0.85, min(1.22, 0.88 + avg_sat * 0.60)), 3)
    est_brightness = round(max(-0.06, min(0.06, (avg_mean / 255.0 - 0.48) * 0.12)), 3)

    # Inspect static high-contrast top/bottom overlay bands (without claiming font identity!)
    detected_overlays = StaticOverlayRegionDetector().detect(gray_frames[:24], frame_width, frame_height)
    has_top_overlay = any(reg.rect.center_y < 0.35 for reg in detected_overlays)
    has_bottom_overlay = any(reg.rect.center_y > 0.65 for reg in detected_overlays)

    chars = ReferenceCharacteristics(
        width=source_width,
        height=source_height,
        aspect_ratio=aspect,
        duration_ms=duration_ms,
        frame_rate=frame_rate,
        estimated_shot_duration_ms=est_shot_ms,
        cut_frequency_per_min=cuts_per_min,
        transition_style=trans_style,
        zoom_tendency=round(avg_zoom_tendency, 3),
        estimated_contrast=est_contrast,
        estimated_saturation=est_saturation,
        estimated_brightness=est_brightness,
        has_top_overlay=has_top_overlay,
        has_bottom_overlay=has_bottom_overlay,
        audio_rms_db=audio_rms_db,
        audio_peak_db=audio_peak_db,
        sampled_seconds=round(eff_seconds, 2),
    )

    zoom_preset = (
        ZoomIntensityPreset.MODERATE
        if avg_zoom_tendency >= 1.35
        else (ZoomIntensityPreset.SUBTLE if avg_zoom_tendency >= 1.15 else ZoomIntensityPreset.OFF)
    )
    target_lufs = -14.0 if (audio_rms_db is not None and audio_rms_db > -15.5) else -16.0
    title_template = TextTemplate.TOP_HEADLINE if has_top_overlay else TextTemplate.LOWER_THIRD
    title_y = 0.13 if has_top_overlay else 0.80
    caption_y = 0.84 if has_bottom_overlay else 0.86

    proposed = StyleProfile(
        style_id=slugify_style_id(style_name),
        name=style_name.strip()[:80] or "Reference Proposed Style",
        description=(
            f"Editable style proposal extracted from descriptive traits of a {source_width}x{source_height} "
            f"reference clip (~{est_shot_ms / 1000:.1f}s shot rhythm, {trans_style.value.replace('_', ' ')})."
        ),
        version="1.0.0",
        category=StyleCategory.REFERENCE_PROPOSED,
        supported_sports=(sport,) if sport is not Sport.GENERAL else (Sport.GENERAL,),
        pacing=PacingConfig(
            target_duration_ms=max(10_000, min(60_000, duration_ms if duration_ms <= 60_000 else 30_000)),
            min_segment_duration_ms=max(1_000, min(3_000, est_shot_ms // 2)),
            max_segment_duration_ms=max(4_000, min(30_000, est_shot_ms * 2)),
            pre_roll_ms=250 if cuts_per_min >= 12 else 450,
            post_roll_ms=250 if cuts_per_min >= 12 else 500,
        ),
        transitions=TransitionConfig(
            enabled=trans_style is TransitionType.CROSSFADE,
            transition_type=trans_style,
            duration_ms=350 if trans_style is TransitionType.CROSSFADE else 0,
        ),
        zoom=ZoomMotionConfig(
            intensity_preset=zoom_preset,
            direction=ZoomDirection.IN,
            max_zoom=1.14 if zoom_preset is ZoomIntensityPreset.MODERATE else (1.08 if zoom_preset is ZoomIntensityPreset.SUBTLE else 1.0),
        ),
        slow_motion=SlowMoConfig(
            frequency_preset=SlowMoFrequencyPreset.PEAK_ONLY if (frame_rate or 30.0) >= 50.0 else SlowMoFrequencyPreset.OFF,
            factor=0.75,
        ),
        typography=TypographyTheme(
            title_template=title_template,
            title_animation=TextAnimation.SLIDE_UP if cuts_per_min >= 10 else TextAnimation.FADE,
            title_anchor_y=title_y,
            caption_anchor_y=caption_y,
            enable_title_by_default=has_top_overlay,
        ),
        color=ColorTheme(
            enabled=abs(est_contrast - 1.0) >= 0.03 or abs(est_saturation - 1.0) >= 0.04,
            preset=ColorPreset.CUSTOM,
            contrast=est_contrast,
            brightness=est_brightness,
            saturation=est_saturation,
        ),
        audio=AudioStyleConfig(
            keep_commentary=True,
            loudness_normalize=True,
            target_lufs=target_lufs,
        ),
        composition=CompositionPreferences(
            aspect_ratio=aspect if aspect in {AspectRatio.VERTICAL, AspectRatio.SQUARE} else AspectRatio.VERTICAL,
            framing_mode=FramingMode.BROADCAST_AWARE if has_top_overlay else FramingMode.SMART_TRACK,
            background_style=BackgroundStyle.BLUR,
            auto_detect_scoreboard=has_top_overlay,
        ),
        intensity=1.0,
        is_builtin=False,
        source_note="Proposed from authorized reference video; descriptive parameters only — review before saving.",
    )

    confidence = round(min(0.85, 0.35 + min(0.35, len(rgb_frames) / 120.0) + (0.15 if audio_rms_db is not None else 0.0)), 2)
    disclosures = (
        "Extracted descriptive editing characteristics only; no source footage, logos, music, or artwork were copied.",
        "Exact font family identity cannot be inferred from pixels; standard readable typography defaults are proposed.",
        "Review and customize every parameter before saving or applying; reference analysis does not guarantee exact style cloning.",
    )
    return ReferenceAnalysisReport(
        characteristics=chars,
        proposed_style=proposed,
        confidence=confidence,
        disclosures=disclosures,
    )


def _plan_sample_windows_ms(duration_ms: int) -> list[tuple[int, int]]:
    """Bound sampling to <= 60 seconds total even on a 60-minute (3,600s) 4K reference video."""
    if duration_ms <= 0:
        return [(0, 5_000)]
    win_ms = int(MAX_WINDOW_SECONDS * 1_000)
    if duration_ms <= win_ms * 3:
        return [(0, min(duration_ms, win_ms * 3))]
    mid_start = max(0, (duration_ms // 2) - (win_ms // 2))
    end_start = max(0, duration_ms - win_ms)
    return [(0, win_ms), (mid_start, win_ms), (end_start, win_ms)]


def _classify_aspect_ratio(width: int, height: int) -> AspectRatio:
    ratio = width / max(1, height)
    if ratio < 0.75:
        return AspectRatio.VERTICAL
    if ratio <= 1.25:
        return AspectRatio.SQUARE
    return AspectRatio.LANDSCAPE


def _rgb_stats(rgb: bytes, width: int, height: int) -> tuple[bytes, float, float, float]:
    pixel_count = width * height
    gray = bytearray(pixel_count)
    sum_l = 0.0
    sum_l2 = 0.0
    sum_sat = 0.0
    for i in range(pixel_count):
        base = i * 3
        r = rgb[base]
        g = rgb[base + 1]
        b = rgb[base + 2]
        luma = int(0.299 * r + 0.587 * g + 0.114 * b)
        gray[i] = luma
        sum_l += luma
        sum_l2 += luma * luma
        hi = max(r, g, b)
        lo = min(r, g, b)
        sum_sat += (hi - lo) / max(1.0, float(hi))
    mean_l = sum_l / max(1, pixel_count)
    var_l = max(0.0, (sum_l2 / max(1, pixel_count)) - mean_l * mean_l)
    return bytes(gray), mean_l, math.sqrt(var_l), sum_sat / max(1, pixel_count)


def _rgb_diff_and_radial_ratio(rgb0: bytes, rgb1: bytes, width: int, height: int) -> tuple[float, float]:
    total = 0
    center_diff = 0
    center_n = 0
    edge_diff = 0
    edge_n = 0
    cx0, cx1 = width // 4, (3 * width) // 4
    cy0, cy1 = height // 4, (3 * height) // 4
    for y in range(height):
        row = y * width
        in_cy = cy0 <= y < cy1
        for x in range(width):
            base = (row + x) * 3
            d = (
                abs(rgb1[base] - rgb0[base])
                + abs(rgb1[base + 1] - rgb0[base + 1])
                + abs(rgb1[base + 2] - rgb0[base + 2])
            )
            total += d
            if in_cy and cx0 <= x < cx1:
                center_diff += d
                center_n += 3
            else:
                edge_diff += d
                edge_n += 3
    mean_diff = total / max(1, width * height * 3 * 255.0)
    center_mean = center_diff / max(1, center_n)
    edge_mean = edge_diff / max(1, edge_n)
    radial_ratio = (edge_mean + 1.0) / (center_mean + 1.0)
    return mean_diff, radial_ratio


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Reference video analysis was cancelled.")


def _kill(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
