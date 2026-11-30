"""Build per-segment crop plans before FFmpeg rendering."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, replace
from fractions import Fraction
from pathlib import Path
from typing import Callable

from sports_shorts.clips.models import ClipSegment, ShortComposition
from sports_shorts.composition.broadcast import StaticOverlayRegionDetector
from sports_shorts.composition.geometry import (
    CropBox,
    crop_box,
    crop_dimensions,
    evaluate_transform_at,
    interpolate_center,
    output_dimensions,
    protected_region_fits,
)
from sports_shorts.composition.models import (
    BroadcastRegionDetector,
    CompositionConfig,
    DetectedRegion,
    FallbackBehavior,
    FramingMode,
    NormalizedRect,
    SubjectTracker,
    TrackingPoint,
    TrackingResult,
)
from sports_shorts.composition.policies import policy_for
from sports_shorts.composition.tracker import FRAME_HEIGHT, FRAME_WIDTH, MotionCentroidTracker
from sports_shorts.core.errors import ClipGenerationError, RenderCancelled
from sports_shorts.highlights.models import Sport
from sports_shorts.media.models import MediaSource

CompositionProgress = Callable[[int, str], None]


class FfmpegFrameSampler:
    """Decode sparse low-resolution grayscale frames for local motion tracking."""

    def __init__(self, ffmpeg_path: str | None = None, timeout_seconds: float = 180.0) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.timeout_seconds = timeout_seconds

    def sample(
        self,
        source_path: str | Path,
        segment: ClipSegment,
        sample_rate_hz: int,
        cancel_event: threading.Event | None = None,
    ) -> tuple[tuple[int, bytes], ...]:
        path = Path(source_path).expanduser().resolve()
        if not path.is_file():
            raise ClipGenerationError("The source video is missing; tracking could not be run.")
        executable = self.ffmpeg_path or shutil.which("ffmpeg")
        if not executable:
            raise ClipGenerationError("FFmpeg was not found; install it before using smart tracking.")
        rate = Fraction(sample_rate_hz, 1)
        # Fast input keyframe seek avoids decoding preceding minutes of 4K footage.
        seek_ms = max(0, segment.source_start_ms - 2_000) if segment.source_start_ms > 2_000 else 0
        local_start_ms = segment.source_start_ms - seek_ms
        local_end_ms = segment.source_end_ms - seek_ms
        read_duration_ms = local_end_ms + 500
        video_filter = (
            f"trim=start={_seconds(local_start_ms)}:end={_seconds(local_end_ms)},"
            f"setpts=PTS-STARTPTS,fps={rate.numerator}/{rate.denominator},"
            f"scale={FRAME_WIDTH}:{FRAME_HEIGHT}:flags=fast_bilinear,format=gray"
        )
        args = [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-threads",
            "0",
        ]
        if seek_ms > 0:
            args.extend(["-ss", _seconds(seek_ms), "-t", _seconds(read_duration_ms)])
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
        output = self._run(args, cancel_event)
        frame_size = FRAME_WIDTH * FRAME_HEIGHT
        if len(output) % frame_size:
            raise ClipGenerationError("FFmpeg returned incomplete tracking frames.")
        frame_count = len(output) // frame_size
        interval_ms = round(1_000 / sample_rate_hz)
        return tuple(
            (
                min(segment.source_end_ms, segment.source_start_ms + index * interval_ms),
                output[index * frame_size : (index + 1) * frame_size],
            )
            for index in range(frame_count)
        )

    def _run(self, args: list[str], cancel_event: threading.Event | None) -> bytes:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=flags,
            )
        except OSError as exc:
            raise ClipGenerationError("FFmpeg could not start the motion-tracking pass.") from exc
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _stop_process(process)
                raise RenderCancelled("Composition analysis was cancelled before rendering.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _stop_process(process)
                raise ClipGenerationError("The smart-tracking pass exceeded its time limit.")
            try:
                output, errors = process.communicate(timeout=min(0.2, remaining))
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode != 0:
            detail = errors.decode("utf-8", errors="replace").splitlines()
            reason = " ".join(detail[-3:])
            for argument in args:
                if argument and (Path(argument).is_absolute() or "\\" in argument or "/" in argument):
                    reason = reason.replace(argument, "[local file]")
            raise ClipGenerationError("FFmpeg could not sample frames for smart tracking. " + reason[-300:])
        return output


class CompositionService:
    def __init__(
        self,
        sampler: FfmpegFrameSampler | None = None,
        tracker: SubjectTracker | None = None,
        broadcast_detector: BroadcastRegionDetector | None = None,
    ) -> None:
        self.sampler = sampler or FfmpegFrameSampler()
        self.tracker: SubjectTracker = tracker or MotionCentroidTracker()
        self.broadcast_detector: BroadcastRegionDetector = broadcast_detector or StaticOverlayRegionDetector()

    def prepare(
        self,
        source: MediaSource,
        compositions: tuple[ShortComposition, ...],
        config: CompositionConfig,
        sport: Sport = Sport.GENERAL,
        progress: CompositionProgress | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[ShortComposition, ...]:
        if not source.metadata:
            raise ClipGenerationError("Source metadata is required to plan a crop.")
        effective_sport = config.sport_policy or sport
        policy = policy_for(effective_sport)
        source_width, source_height = source.metadata.width, source.metadata.height
        output_width, output_height = output_dimensions(
            source_width, source_height, config.aspect_ratio, config.output_width
        )
        crop_width, crop_height = crop_dimensions(
            source_width, source_height, output_width, output_height
        )
        prepared: list[ShortComposition] = []
        total_segments = sum(len(item.segments) for item in compositions)
        completed_segments = 0
        for composition in compositions:
            transforms: list[dict[str, object]] = []
            for segment in composition.segments:
                _check_cancelled(cancel_event)
                if progress:
                    progress(
                        int(3 + 15 * completed_segments / max(1, total_segments)),
                        f"Preparing vertical crop (segment {completed_segments + 1}/{max(1, total_segments)})…",
                    )
                transform = self._transform_segment(
                    source,
                    segment,
                    config,
                    effective_sport,
                    output_width,
                    output_height,
                    crop_width,
                    crop_height,
                    cancel_event,
                )
                transforms.append(transform)
                completed_segments += 1
                if progress:
                    msg = (
                        "Preparing vertical crop and checking tracking confidence…"
                        if completed_segments >= total_segments
                        else f"Preparing vertical crop (segment {completed_segments}/{max(1, total_segments)})…"
                    )
                    progress(
                        int(5 + 15 * completed_segments / max(1, total_segments)),
                        msg,
                    )
            profile = {
                **composition.output_profile,
                "width": output_width,
                "height": output_height,
                "aspect_ratio": config.aspect_ratio.value,
                "framing_mode": config.framing_mode.value,
                "background_style": config.background_style.value,
                "low_confidence_fallback": config.low_confidence_fallback.value,
                "safe_area_percent": config.safe_area_percent,
                "sport_policy": effective_sport.value,
                "sport_policy_guidance": policy.guidance,
                "segment_transforms": transforms,
            }
            prepared.append(replace(composition, output_profile=profile))
        return tuple(prepared)

    def preview_track(
        self,
        source: MediaSource,
        segment: ClipSegment,
        config: CompositionConfig,
        sport: Sport = Sport.GENERAL,
        cancel_event: threading.Event | None = None,
    ) -> TrackingResult:
        if config.framing_mode not in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE}:
            return TrackingResult(
                (),
                0.0,
                False,
                "Smart or broadcast-aware tracking is not selected.",
                self.tracker.name,
                fallback_mode=config.low_confidence_fallback,
            )
        effective_sport = config.sport_policy or sport
        policy = policy_for(effective_sport)
        effective_rate = max(config.tracking_sample_rate_hz, policy.sample_rate_hz)
        frames = self.sampler.sample(
            source.local_path or "",
            segment,
            effective_rate,
            cancel_event,
        )
        tracking = self.tracker.track(frames, FRAME_WIDTH, FRAME_HEIGHT, config, effective_sport)
        detected_regions: tuple[DetectedRegion, ...] = ()
        if config.framing_mode is FramingMode.BROADCAST_AWARE or config.auto_detect_scoreboard:
            detected_regions = self.broadcast_detector.detect(frames, FRAME_WIDTH, FRAME_HEIGHT)
        if detected_regions:
            return replace(tracking, detected_regions=detected_regions)
        return tracking

    def plan_segment_transform_from_tracking(
        self,
        source_width: int,
        source_height: int,
        segment: ClipSegment,
        config: CompositionConfig,
        sport: Sport = Sport.GENERAL,
        tracking: TrackingResult | None = None,
    ) -> dict[str, object]:
        """Build the exact segment transform dict from a precomputed TrackingResult.

        Shared by preview UI and renderer planning so both evaluate the exact same crop path.
        """
        effective_sport = config.sport_policy or sport
        output_width, output_height = output_dimensions(
            source_width, source_height, config.aspect_ratio, config.output_width
        )
        crop_width, crop_height = crop_dimensions(
            source_width, source_height, output_width, output_height
        )
        return self._assemble_transform(
            source_width=source_width,
            source_height=source_height,
            segment=segment,
            config=config,
            sport=effective_sport,
            output_width=output_width,
            output_height=output_height,
            crop_width=crop_width,
            crop_height=crop_height,
            tracking=tracking,
        )

    @staticmethod
    def evaluate_preview(
        transform: dict[str, object],
        segment: ClipSegment,
        source_timestamp_ms: int,
    ) -> tuple[str, CropBox | None]:
        """Evaluate the exact crop box for a source timestamp using the render transform."""
        relative_ms = max(0, min(segment.duration_ms, source_timestamp_ms - segment.source_start_ms))
        return evaluate_transform_at(transform, relative_ms)

    def _transform_segment(
        self,
        source: MediaSource,
        segment: ClipSegment,
        config: CompositionConfig,
        sport: Sport,
        output_width: int,
        output_height: int,
        crop_width: int,
        crop_height: int,
        cancel_event: threading.Event | None,
    ) -> dict[str, object]:
        tracking: TrackingResult | None = None
        if config.framing_mode in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE}:
            policy = policy_for(sport)
            effective_rate = max(config.tracking_sample_rate_hz, policy.sample_rate_hz)
            frames = self.sampler.sample(
                source.local_path or "",
                segment,
                effective_rate,
                cancel_event,
            )
            tracking = self.tracker.track(frames, FRAME_WIDTH, FRAME_HEIGHT, config, sport)
            if config.framing_mode is FramingMode.BROADCAST_AWARE or config.auto_detect_scoreboard:
                detected = self.broadcast_detector.detect(frames, FRAME_WIDTH, FRAME_HEIGHT)
                if detected:
                    tracking = replace(tracking, detected_regions=detected)
        return self._assemble_transform(
            source_width=source.metadata.width,
            source_height=source.metadata.height,
            segment=segment,
            config=config,
            sport=sport,
            output_width=output_width,
            output_height=output_height,
            crop_width=crop_width,
            crop_height=crop_height,
            tracking=tracking,
        )

    def _assemble_transform(
        self,
        *,
        source_width: int,
        source_height: int,
        segment: ClipSegment,
        config: CompositionConfig,
        sport: Sport,
        output_width: int,
        output_height: int,
        crop_width: int,
        crop_height: int,
        tracking: TrackingResult | None,
    ) -> dict[str, object]:
        policy = policy_for(sport)
        effective_protected: NormalizedRect | None = config.protected_region
        protected_source = "manual" if effective_protected is not None else ""
        if effective_protected is None and tracking is not None and tracking.detected_regions:
            effective_protected = tracking.detected_regions[0].rect
            protected_source = f"auto:{tracking.detected_regions[0].label}"

        transform: dict[str, object] = {
            "source_width": source_width,
            "source_height": source_height,
            "output_width": output_width,
            "output_height": output_height,
            "crop_width": crop_width,
            "crop_height": crop_height,
            "background_style": config.background_style.value,
            "mode": "fit",
            "keyframes": [],
            "tracking_confidence": tracking.mean_confidence if tracking is not None else None,
            "tracker": tracking.tracker_name if tracking is not None else "",
            "tracking_fallback": False,
            "fallback_reason": "",
            "protected_region": asdict(effective_protected) if effective_protected else None,
            "protected_region_source": protected_source,
            "detected_regions": [
                {
                    "rect": asdict(region.rect),
                    "confidence": region.confidence,
                    "label": region.label,
                    "reason": region.reason,
                }
                for region in (tracking.detected_regions if tracking else ())
            ],
            "sport_policy": sport.value,
            "sport_movement_limit": (
                min(config.max_movement_per_second, policy.max_movement_per_second)
                if config.sport_policy is None
                else config.max_movement_per_second
            ),
        }

        mode = config.framing_mode
        if mode is FramingMode.FIT_BACKGROUND:
            return transform
        if mode is FramingMode.COURT_FIT:
            transform["mode"] = "court_fit"
            transform["court_width_fraction"] = 0.62
            return transform

        if effective_protected is not None and not protected_region_fits(
            source_width,
            source_height,
            crop_width,
            crop_height,
            effective_protected,
        ):
            transform["tracking_fallback"] = True
            transform["fallback_reason"] = (
                "The protected scoreboard region is wider or taller than the crop; full frame retained."
            )
            return transform

        if mode in {FramingMode.SMART_TRACK, FramingMode.BROADCAST_AWARE}:
            if tracking is None or tracking.used_fallback:
                transform["tracking_fallback"] = True
                transform["fallback_reason"] = (
                    tracking.fallback_reason if tracking is not None else "Tracking was not run."
                )
                if config.low_confidence_fallback is FallbackBehavior.FIT_BACKGROUND:
                    return transform
                if config.low_confidence_fallback is FallbackBehavior.COURT_FIT:
                    transform["mode"] = "court_fit"
                    transform["court_width_fraction"] = 0.62
                    return transform
                points = (
                    TrackingPoint(0, 0.5, 0.5, tracking.mean_confidence if tracking else 0.0),
                    TrackingPoint(segment.duration_ms, 0.5, 0.5, tracking.mean_confidence if tracking else 0.0),
                )
            else:
                points = _relative_track_points(tracking.points, segment)
        elif mode is FramingMode.MANUAL:
            points = _relative_manual_points(config.manual_keyframes, segment)
        else:
            points = (
                TrackingPoint(0, 0.5, 0.5, 1.0),
                TrackingPoint(segment.duration_ms, 0.5, 0.5, 1.0),
            )

        safe_points: list[TrackingPoint] = []
        for point in points:
            box = crop_box(
                source_width,
                source_height,
                output_width,
                output_height,
                point.center_x,
                point.center_y,
                effective_protected,
            )
            safe_points.append(
                TrackingPoint(
                    point.timestamp_ms,
                    (box.x + box.width / 2) / source_width,
                    (box.y + box.height / 2) / source_height,
                    point.confidence,
                    point.spread_x,
                    point.subject_count,
                )
            )
        simplified = _simplify_keyframes(safe_points)
        transform["mode"] = "crop"
        transform["keyframes"] = [asdict(point) for point in simplified]
        return transform


def _relative_track_points(points: tuple[TrackingPoint, ...], segment: ClipSegment) -> tuple[TrackingPoint, ...]:
    if not points:
        return (TrackingPoint(0, 0.5, 0.5, 0.0), TrackingPoint(segment.duration_ms, 0.5, 0.5, 0.0))
    result = [
        TrackingPoint(
            max(0, min(segment.duration_ms, point.timestamp_ms - segment.source_start_ms)),
            point.center_x,
            point.center_y,
            point.confidence,
            point.spread_x,
            point.subject_count,
        )
        for point in points
    ]
    deduplicated: dict[int, TrackingPoint] = {}
    for point in result:
        deduplicated[point.timestamp_ms] = point
    ordered = [deduplicated[key] for key in sorted(deduplicated)]
    if ordered[0].timestamp_ms > 0:
        ordered.insert(0, replace(ordered[0], timestamp_ms=0))
    if ordered[-1].timestamp_ms < segment.duration_ms:
        ordered.append(replace(ordered[-1], timestamp_ms=segment.duration_ms))
    return tuple(ordered)


def _relative_manual_points(
    keyframes: tuple,
    segment: ClipSegment,
) -> tuple[TrackingPoint, ...]:
    if not keyframes:
        return (TrackingPoint(0, 0.5, 0.5, 1.0), TrackingPoint(segment.duration_ms, 0.5, 0.5, 1.0))
    relevant = [
        TrackingPoint(
            keyframe.timestamp_ms - segment.source_start_ms,
            keyframe.center_x,
            keyframe.center_y,
            1.0,
        )
        for keyframe in keyframes
        if segment.source_start_ms <= keyframe.timestamp_ms <= segment.source_end_ms
    ]
    start = interpolate_center(keyframes, segment.source_start_ms)
    end = interpolate_center(keyframes, segment.source_end_ms)
    points = [TrackingPoint(0, start[0], start[1], 1.0), *relevant]
    points.append(TrackingPoint(segment.duration_ms, end[0], end[1], 1.0))
    deduplicated = {point.timestamp_ms: point for point in points}
    return tuple(deduplicated[key] for key in sorted(deduplicated))


def _simplify_keyframes(points: list[TrackingPoint], epsilon: float = 1e-4) -> list[TrackingPoint]:
    """Remove redundant interior points that lie on the exact linear path between neighbors."""
    if len(points) <= 2:
        return points
    kept = [points[0]]
    for index in range(1, len(points) - 1):
        prev_pt = kept[-1]
        curr_pt = points[index]
        next_pt = points[index + 1]
        span = next_pt.timestamp_ms - prev_pt.timestamp_ms
        if span <= 0:
            continue
        weight = (curr_pt.timestamp_ms - prev_pt.timestamp_ms) / span
        expected_x = prev_pt.center_x + (next_pt.center_x - prev_pt.center_x) * weight
        expected_y = prev_pt.center_y + (next_pt.center_y - prev_pt.center_y) * weight
        if abs(curr_pt.center_x - expected_x) > epsilon or abs(curr_pt.center_y - expected_y) > epsilon:
            kept.append(curr_pt)
    kept.append(points[-1])
    return kept


def _seconds(milliseconds: int) -> str:
    return f"{milliseconds / 1_000:.3f}"


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Composition planning was cancelled.")


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
