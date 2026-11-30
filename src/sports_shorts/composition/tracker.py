"""Cluster-based motion tracker with smoothing, look-ahead, multi-subject, and fallback handling."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from sports_shorts.composition.models import (
    CompositionConfig,
    FallbackBehavior,
    TrackingPoint,
    TrackingResult,
)
from sports_shorts.composition.policies import SportFramingPolicy, policy_for
from sports_shorts.highlights.models import Sport

FRAME_WIDTH = 160
FRAME_HEIGHT = 90
BLOCK_WIDTH = 16
BLOCK_HEIGHT = 15
DIFF_THRESHOLD = 24
BLOCK_ACTIVITY_THRESHOLD = 0.025


@dataclass(frozen=True, slots=True)
class _MotionCluster:
    mass: float
    center_x: float
    center_y: float
    min_x: float
    max_x: float
    min_y: float
    max_y: float


@dataclass(frozen=True, slots=True)
class _FrameDetection:
    timestamp_ms: int
    center_x: float
    center_y: float
    confidence: float
    spread_x: float
    subject_count: int
    has_detection: bool
    is_wide_split: bool


class MotionCentroidTracker:
    """Track concentrated frame-to-frame motion clusters without claiming object recognition.

    Features:
    - Pixel-weighted cluster centroids (supports frame-edge subjects without center bias).
    - Connected-component clustering for multiple subjects and wide-spread detection.
    - Sport-policy-aware fallback when action spans opposite sides of the frame.
    - Missing-detection hold so brief pauses do not pull the camera back to frame center.
    - Timestamp-based look-ahead, deadzone jitter suppression, and hard velocity limits.
    """

    name = "motion-centroid-v2"

    def track(
        self,
        frames: Sequence[tuple[int, bytes]],
        width: int,
        height: int,
        config: CompositionConfig,
        sport: Sport = Sport.GENERAL,
    ) -> TrackingResult:
        if width <= 0 or height <= 0:
            raise ValueError("Tracker frame dimensions must be positive.")
        if not frames:
            return TrackingResult(
                (),
                0.0,
                True,
                "No frames were available for tracking.",
                self.name,
                fallback_mode=config.low_confidence_fallback,
            )
        expected_size = width * height
        if any(len(frame) != expected_size for _, frame in frames):
            raise ValueError("Every tracker frame must match the declared frame dimensions.")
        timestamps = [timestamp for timestamp, _ in frames]
        if timestamps != sorted(timestamps) or timestamps[0] < 0:
            raise ValueError("Tracker frames must have ordered non-negative timestamps.")
        if len(frames) == 1:
            return TrackingResult(
                (TrackingPoint(timestamps[0], 0.5, 0.5, 0.0),),
                0.0,
                True,
                "At least two frames are needed to track motion.",
                self.name,
                fallback_mode=config.low_confidence_fallback,
            )

        effective_sport = config.sport_policy or sport
        policy = policy_for(effective_sport)
        raw: list[_FrameDetection] = []
        previous: bytes | None = None
        for timestamp_ms, pixels in frames:
            if previous is None:
                raw.append(_FrameDetection(timestamp_ms, 0.5, 0.5, 0.0, 0.0, 0, False, False))
            else:
                raw.append(_detect_frame_motion(timestamp_ms, previous, pixels, width, height, policy))
            previous = pixels

        diffed = raw[1:]
        first_valid = next((item for item in diffed if item.has_detection and item.confidence > 0.0), None)
        if first_valid is None:
            zero_points = tuple(TrackingPoint(ts, 0.5, 0.5, 0.0) for ts in timestamps)
            if config.low_confidence_fallback is FallbackBehavior.COURT_FIT:
                fb_label = "zoomed full-court fit"
            elif config.low_confidence_fallback is FallbackBehavior.FIT_BACKGROUND:
                fb_label = "full-frame fit"
            else:
                fb_label = "center crop"
            return TrackingResult(
                zero_points,
                0.0,
                True,
                f"No concentrated motion was detected inside the {policy.display_name} play zone; {fb_label} is safer.",
                self.name,
                fallback_mode=config.low_confidence_fallback,
            )

        # Backfill frame 0 from the first confident detection (for court sports, start at court center
        # if the initial detection is weak so serve setup never jumps off-center on noise).
        if policy.shuttle_tracking and first_valid.confidence < config.confidence_threshold:
            start_cx, start_cy = 0.5, policy.vertical_bias
        else:
            start_cx, start_cy = first_valid.center_x, first_valid.center_y
        raw[0] = _FrameDetection(
            timestamps[0],
            start_cx,
            start_cy,
            first_valid.confidence,
            first_valid.spread_x,
            first_valid.subject_count,
            True,
            first_valid.is_wide_split,
        )

        # Resolve effective speed & deadzone without ever exceeding config.max_movement_per_second.
        if config.sport_policy is None:
            effective_speed = min(config.max_movement_per_second, policy.max_movement_per_second)
        else:
            effective_speed = config.max_movement_per_second
        deadzone = config.deadzone if config.deadzone is not None else policy.deadzone

        smoothed: list[TrackingPoint] = []
        min_cx = max(0.0, 0.5 - policy.max_pan_deviation)
        max_cx = min(1.0, 0.5 + policy.max_pan_deviation)
        prior_x = min(max(min_cx, start_cx), max_cx)
        prior_y = start_cy
        prior_time = timestamps[0]

        for index, current in enumerate(raw):
            target = _lookahead_target(raw, index, config.look_ahead_ms)
            elapsed_seconds = max(0.0, (current.timestamp_ms - prior_time) / 1_000.0)
            if index == 0:
                smoothed.append(
                    TrackingPoint(
                        current.timestamp_ms,
                        prior_x,
                        prior_y,
                        current.confidence,
                        current.spread_x,
                        current.subject_count,
                    )
                )
                prior_time = current.timestamp_ms
                continue

            if target is None or not target.has_detection:
                # Hold last confident position during temporary dropouts (for court sports, ease gently
                # toward court center during pauses so serve/idle moments don't stick on one edge).
                if policy.shuttle_tracking:
                    max_distance = effective_speed * max(0.001, elapsed_seconds)
                    prior_x = min(max(min_cx, _approach(prior_x, 0.5, max_distance, 0.20)), max_cx)
                smoothed.append(
                    TrackingPoint(
                        current.timestamp_ms,
                        prior_x,
                        prior_y,
                        current.confidence,
                        current.spread_x,
                        current.subject_count,
                    )
                )
                prior_time = current.timestamp_ms
                continue

            desired_x = min(max(min_cx, target.center_x), max_cx)
            desired_y = target.center_y
            if abs(desired_x - prior_x) <= deadzone:
                desired_x = prior_x
            if abs(desired_y - prior_y) <= deadzone:
                desired_y = prior_y

            max_distance = effective_speed * max(0.001, elapsed_seconds)
            alpha = min(1.0, policy.smoothing_alpha * (0.55 + 0.45 * target.confidence) + 0.25)
            prior_x = min(max(min_cx, _approach(prior_x, desired_x, max_distance, alpha)), max_cx)
            prior_y = _approach(prior_y, desired_y, max_distance, alpha)
            smoothed.append(
                TrackingPoint(
                    current.timestamp_ms,
                    prior_x,
                    prior_y,
                    current.confidence,
                    current.spread_x,
                    current.subject_count,
                )
            )
            prior_time = current.timestamp_ms

        mean_confidence = sum(item.confidence for item in diffed) / len(diffed)
        wide_frames = sum(1 for item in diffed if item.is_wide_split)
        wide_split_triggered = wide_frames >= max(1, math.ceil(len(diffed) * 0.4))
        fallback = (mean_confidence < config.confidence_threshold) or wide_split_triggered
        reason = ""
        if fallback:
            if config.low_confidence_fallback is FallbackBehavior.COURT_FIT:
                fallback_label = "zoomed full-court fit"
            elif config.low_confidence_fallback is FallbackBehavior.FIT_BACKGROUND:
                fallback_label = "full-frame fit"
            else:
                fallback_label = "center crop"
            if wide_split_triggered:
                reason = (
                    f"Action spanned both sides of the frame for {policy.display_name}; "
                    f"{fallback_label} preserves match context."
                )
            else:
                reason = (
                    f"Motion was too weak or diffuse ({mean_confidence:.0%} < {config.confidence_threshold:.0%}); "
                    f"{fallback_label} is safer."
                )
        return TrackingResult(
            tuple(smoothed),
            round(mean_confidence, 4),
            fallback,
            reason,
            self.name,
            fallback_mode=config.low_confidence_fallback,
        )


def _lookahead_target(
    raw: list[_FrameDetection],
    index: int,
    look_ahead_ms: int,
) -> _FrameDetection | None:
    """Find the target detection at timestamp + look_ahead_ms, skipping temporary dropouts."""
    current = raw[index]
    target_time = current.timestamp_ms + look_ahead_ms
    candidate_index = index
    for probe in range(index, len(raw)):
        candidate_index = probe
        if raw[probe].timestamp_ms >= target_time:
            break
    if raw[candidate_index].has_detection:
        return raw[candidate_index]
    # Search back toward current frame, then slightly ahead within look-ahead window.
    for probe in range(candidate_index - 1, index - 1, -1):
        if raw[probe].has_detection:
            return raw[probe]
    return current if current.has_detection else None


def _detect_bright_shuttle_x(
    previous: bytes,
    current: bytes,
    width: int,
    height: int,
    policy: SportFramingPolicy,
) -> float | None:
    """Detect a small, isolated, bright fast-moving shuttlecock/ball strictly inside the court ROI.

    Never scans top LED sponsor boards (y < policy.roi_top) or off-court sidelines (x outside ROI).
    """
    x0 = int(math.floor(policy.roi_left * width))
    x1 = int(math.ceil(policy.roi_right * width))
    y0 = int(math.floor(policy.roi_top * height))
    y1 = int(math.ceil(min(policy.roi_bottom, 0.74) * height))

    bright_pixels: dict[tuple[int, int], int] = {}
    for y in range(y0, y1):
        row_offset = y * width
        for x in range(x0, x1):
            idx = row_offset + x
            val = current[idx]
            if val >= 185:
                delta = val - previous[idx]
                if delta >= 35:
                    bright_pixels[(x, y)] = delta
                    if len(bright_pixels) > 120:
                        # Diffuse flash, ad-board transition, or camera cut — not a single shuttle.
                        return None

    if not bright_pixels:
        return None

    visited: set[tuple[int, int]] = set()
    candidates: list[tuple[float, float, float]] = []  # (score, norm_x, norm_y)
    for coord in bright_pixels:
        if coord in visited:
            continue
        stack = [coord]
        visited.add(coord)
        count = 0
        sum_x = 0.0
        sum_y = 0.0
        sum_delta = 0.0
        min_x = width
        max_x = 0
        min_y = height
        max_y = 0
        while stack:
            px, py = stack.pop()
            delta = bright_pixels[(px, py)]
            count += 1
            sum_x += px + 0.5
            sum_y += py + 0.5
            sum_delta += delta
            if px < min_x:
                min_x = px
            if px > max_x:
                max_x = px
            if py < min_y:
                min_y = py
            if py > max_y:
                max_y = py
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nb = (px + dx, py + dy)
                    if nb in bright_pixels and nb not in visited:
                        visited.add(nb)
                        stack.append(nb)
        bw = max_x - min_x + 1
        bh = max_y - min_y + 1
        # Keep only compact isolated blobs matching a flying shuttlecock/ball at 160x90.
        if 1 <= count <= 14 and bw <= 6 and bh <= 6:
            cx = (sum_x / count) / width
            cy = (sum_y / count) / height
            air_bonus = 1.25 if cy < 0.56 else 1.0
            score = (sum_delta / count) * air_bonus
            candidates.append((score, cx, cy))

    if not candidates or len(candidates) > 3:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _detect_frame_motion(
    timestamp_ms: int,
    previous: bytes,
    current: bytes,
    width: int,
    height: int,
    policy: SportFramingPolicy,
) -> _FrameDetection:
    if policy.shuttle_tracking:
        block_w = max(1, min(8, width // 8 if width >= 16 else width))
        block_h = max(1, min(6, height // 8 if height >= 16 else height))
    else:
        block_w = max(1, min(BLOCK_WIDTH, width // 4 if width >= 8 else width))
        block_h = max(1, min(BLOCK_HEIGHT, height // 4 if height >= 8 else height))
    columns = math.ceil(width / block_w)
    rows = math.ceil(height / block_h)

    roi_x0 = int(math.floor(policy.roi_left * width))
    roi_x1 = int(math.ceil(policy.roi_right * width))
    roi_y0 = int(math.floor(policy.roi_top * height))
    roi_y1 = int(math.ceil(policy.roi_bottom * height))

    shuttle_x = (
        _detect_bright_shuttle_x(previous, current, width, height, policy)
        if policy.shuttle_tracking
        else None
    )

    active_cells: dict[tuple[int, int], tuple[float, float, float, float, float, float, float]] = {}
    for row in range(rows):
        top = row * block_h
        bh = min(block_h, height - top)
        if top + bh <= roi_y0 or top >= roi_y1:
            continue
        for col in range(columns):
            left = col * block_w
            bw = min(block_w, width - left)
            if left + bw <= roi_x0 or left >= roi_x1:
                continue
            changed = 0
            energy = 0.0
            sum_x = 0.0
            sum_y = 0.0
            min_px = width
            max_px = 0
            min_py = height
            max_py = 0
            pixels = bw * bh
            for y in range(max(top, roi_y0), min(top + bh, roi_y1)):
                row_offset = y * width
                for x in range(max(left, roi_x0), min(left + bw, roi_x1)):
                    idx = row_offset + x
                    diff = abs(current[idx] - previous[idx])
                    if diff >= DIFF_THRESHOLD:
                        changed += 1
                        weight = ((diff / 255.0) ** 1.4) if policy.shuttle_tracking else 1.0
                        energy += weight
                        sum_x += (x + 0.5) * weight
                        sum_y += (y + 0.5) * weight
                        if x < min_px:
                            min_px = x
                        if x + 1 > max_px:
                            max_px = x + 1
                        if y < min_py:
                            min_py = y
                        if y + 1 > max_py:
                            max_py = y + 1
            activity = changed / max(1, pixels)
            if activity >= BLOCK_ACTIVITY_THRESHOLD and changed > 0 and energy > 0.0:
                cell_mass = (energy / max(1, pixels)) * 2.2 if policy.shuttle_tracking else activity
                active_cells[(col, row)] = (
                    cell_mass,
                    (sum_x / energy) / width,
                    (sum_y / energy) / height,
                    min_px / width,
                    max_px / width,
                    min_py / height,
                    max_py / height,
                )

    min_cx = max(0.0, 0.5 - policy.max_pan_deviation)
    max_cx = min(1.0, 0.5 + policy.max_pan_deviation)

    if not active_cells:
        return _FrameDetection(timestamp_ms, 0.5, 0.5, 0.0, 0.0, 0, False, False)

    merge_gap = 0.06 if policy.shuttle_tracking else 0.12
    clusters = _group_clusters(active_cells, merge_gap=merge_gap)
    total_mass = sum(cluster.mass for cluster in clusters)
    if total_mass <= 0.0:
        return _FrameDetection(timestamp_ms, 0.5, 0.5, 0.0, 0.0, 0, False, False)

    spread_x = max(0.0, min(1.0, max(c.max_x for c in clusters) - min(c.min_x for c in clusters)))
    primary = clusters[0]
    primary_share = primary.mass / total_mass
    # Detect wide court spread when action is split across extreme opposite sides of the frame
    is_wide_split = spread_x > policy.wide_spread_threshold and (
        len(clusters) >= 2 or not policy.prefer_primary_subject
    )

    if len(clusters) == 1 and not is_wide_split:
        center_x, center_y = primary.center_x, primary.center_y
        wide_penalty = 1.0
    elif not is_wide_split:
        if policy.shuttle_tracking:
            if spread_x <= 0.26:
                # Both players fit cleanly inside the 31.6%-wide 9:16 crop -> frame both centered!
                center_x = (min(c.min_x for c in clusters) + max(c.max_x for c in clusters)) / 2.0
                center_y = sum(c.mass * c.center_y for c in clusters) / total_mass
            else:
                # Wide cross-court lunge/dive -> prioritize the actively moving player!
                weights = [c.mass ** 1.8 for c in clusters]
                total_w = sum(weights)
                center_x = sum(w * c.center_x for w, c in zip(weights, clusters)) / total_w
                center_y = sum(w * c.center_y for w, c in zip(weights, clusters)) / total_w
        else:
            center_x = sum(c.mass * c.center_x for c in clusters) / total_mass
            center_y = sum(c.mass * c.center_y for c in clusters) / total_mass
        wide_penalty = 1.0
    elif policy.prefer_primary_subject and primary_share >= 0.58:
        center_x, center_y = primary.center_x, primary.center_y
        wide_penalty = 0.85
        is_wide_split = False
    else:
        center_x = sum(c.mass * c.center_x for c in clusters) / total_mass
        center_y = sum(c.mass * c.center_y for c in clusters) / total_mass
        wide_penalty = 0.20

    # Gently blend detected in-court bright shuttlecock direction into horizontal pan target
    if shuttle_x is not None and not is_wide_split:
        center_x = 0.72 * center_x + 0.28 * shuttle_x

    # Subtle vertical policy bias (e.g. basketball slightly favors basket/upper frame).
    center_y = max(0.0, min(1.0, center_y * 0.9 + policy.vertical_bias * 0.1))
    center_x = min(max(min_cx, center_x), max_cx)

    cell_masses = sorted((cell[0] for cell in active_cells.values()), reverse=True)
    top_count = max(1, math.ceil(columns * rows * 0.2))
    top_mass = sum(cell_masses[:top_count])
    concentration = top_mass / total_mass
    strength = min(1.0, total_mass / (0.30 if policy.shuttle_tracking else 0.45))
    focus = max(0.0, min(1.0, (concentration - 0.15) / 0.65))
    diffuse_penalty = 0.35 if len(active_cells) >= columns * rows * 0.65 else 1.0
    confidence = max(0.0, min(1.0, strength * focus * diffuse_penalty * wide_penalty))
    if shuttle_x is not None and not is_wide_split:
        confidence = max(confidence, 0.45)

    return _FrameDetection(
        timestamp_ms=timestamp_ms,
        center_x=center_x,
        center_y=center_y,
        confidence=confidence,
        spread_x=spread_x,
        subject_count=len(clusters),
        has_detection=True,
        is_wide_split=is_wide_split,
    )


def _group_clusters(
    active_cells: dict[tuple[int, int], tuple[float, float, float, float, float, float, float]],
    merge_gap: float = 0.12,
) -> list[_MotionCluster]:
    visited: set[tuple[int, int]] = set()
    clusters: list[_MotionCluster] = []
    for coord in active_cells:
        if coord in visited:
            continue
        stack = [coord]
        visited.add(coord)
        mass = 0.0
        wx = 0.0
        wy = 0.0
        min_x = 1.0
        max_x = 0.0
        min_y = 1.0
        max_y = 0.0
        while stack:
            col, row = stack.pop()
            act, cx, cy, x0, x1, y0, y1 = active_cells[(col, row)]
            mass += act
            wx += act * cx
            wy += act * cy
            min_x = min(min_x, x0)
            max_x = max(max_x, x1)
            min_y = min(min_y, y0)
            max_y = max(max_y, y1)
            for dc in (-1, 0, 1):
                for dr in (-1, 0, 1):
                    if dc == 0 and dr == 0:
                        continue
                    neighbor = (col + dc, row + dr)
                    if neighbor in active_cells and neighbor not in visited:
                        visited.add(neighbor)
                        stack.append(neighbor)
        if mass > 0.0:
            clusters.append(
                _MotionCluster(
                    mass=mass,
                    center_x=wx / mass,
                    center_y=wy / mass,
                    min_x=min_x,
                    max_x=max_x,
                    min_y=min_y,
                    max_y=max_y,
                )
            )
    clusters.sort(key=lambda item: item.min_x)
    merged: list[_MotionCluster] = []
    for cluster in clusters:
        if merged and cluster.min_x <= merged[-1].max_x + merge_gap:
            prev = merged[-1]
            total = prev.mass + cluster.mass
            merged[-1] = _MotionCluster(
                mass=total,
                center_x=(prev.mass * prev.center_x + cluster.mass * cluster.center_x) / total,
                center_y=(prev.mass * prev.center_y + cluster.mass * cluster.center_y) / total,
                min_x=min(prev.min_x, cluster.min_x),
                max_x=max(prev.max_x, cluster.max_x),
                min_y=min(prev.min_y, cluster.min_y),
                max_y=max(prev.max_y, cluster.max_y),
            )
        else:
            merged.append(cluster)
    merged.sort(key=lambda item: item.mass, reverse=True)
    return merged


def _approach(current: float, target: float, maximum_distance: float, alpha: float) -> float:
    delta = target - current
    step = delta * alpha
    step = max(-maximum_distance, min(maximum_distance, step))
    return max(0.0, min(1.0, current + step))
