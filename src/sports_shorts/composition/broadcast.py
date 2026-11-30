"""Heuristic detector for static high-contrast broadcast overlays (e.g., scoreboards)."""

from __future__ import annotations

from typing import Sequence

from sports_shorts.composition.models import DetectedRegion, NormalizedRect


class StaticOverlayRegionDetector:
    """Identify persistent corner/banner overlays without claiming OCR or text recognition.

    Compares candidate broadcast zones against temporal stability and spatial edge contrast.
    A region is flagged only when it stays visually stable across the sampled frames, has
    strong internal contrast (box/text edges), and the rest of the frame exhibits movement.
    """

    name = "static-overlay-heuristic-v1"

    _CANDIDATE_ZONES: tuple[tuple[str, NormalizedRect], ...] = (
        ("top-left scoreboard", NormalizedRect(0.01, 0.02, 0.30, 0.16)),
        ("top-right scoreboard", NormalizedRect(0.70, 0.02, 0.99, 0.16)),
        ("bottom-left scoreboard", NormalizedRect(0.01, 0.84, 0.30, 0.98)),
        ("bottom-right scoreboard", NormalizedRect(0.70, 0.84, 0.99, 0.98)),
        ("top-center broadcast banner", NormalizedRect(0.25, 0.02, 0.75, 0.14)),
        ("bottom-center broadcast banner", NormalizedRect(0.25, 0.86, 0.75, 0.98)),
    )

    def detect(
        self,
        frames: Sequence[tuple[int, bytes]],
        width: int,
        height: int,
    ) -> tuple[DetectedRegion, ...]:
        if width <= 0 or height <= 0 or len(frames) < 3:
            return ()
        expected = width * height
        if any(len(pixels) != expected for _, pixels in frames):
            raise ValueError("Every frame passed to the broadcast detector must match width * height.")

        raw_frames = [pixels for _, pixels in frames]
        # Measure global motion in the central action area so a completely static clip
        # does not falsely label every corner as a scoreboard.
        center_motion = _region_temporal_diff(raw_frames, width, height, NormalizedRect(0.15, 0.20, 0.85, 0.80))
        if center_motion < 4.0:
            return ()

        detections: list[DetectedRegion] = []
        for label, zone in self._CANDIDATE_ZONES:
            temporal_diff = _region_temporal_diff(raw_frames, width, height, zone)
            edge_contrast = _region_edge_contrast(raw_frames[len(raw_frames) // 2], width, height, zone)
            stability = max(0.0, min(1.0, 1.0 - temporal_diff / 12.0))
            contrast_score = max(0.0, min(1.0, (edge_contrast - 10.0) / 30.0))
            relative_stability = max(0.0, min(1.0, 1.0 - temporal_diff / max(1.0, center_motion)))
            if temporal_diff <= 6.5 and edge_contrast >= 14.0 and relative_stability >= 0.55:
                refined = _tighten_overlay_bounds(raw_frames, width, height, zone)
                confidence = round(max(0.0, min(1.0, 0.45 * stability + 0.35 * contrast_score + 0.20 * relative_stability)), 3)
                if confidence >= 0.35:
                    detections.append(
                        DetectedRegion(
                            rect=refined,
                            confidence=confidence,
                            label=label,
                            reason=(
                                "Static high-contrast overlay detected by heuristic "
                                "(not OCR); verify protected boundary in preview."
                            ),
                        )
                    )
        detections.sort(key=lambda item: (-item.confidence, item.label))
        return tuple(detections)


def _rect_bounds(width: int, height: int, rect: NormalizedRect) -> tuple[int, int, int, int]:
    x0 = max(0, min(width - 1, int(rect.left * width)))
    y0 = max(0, min(height - 1, int(rect.top * height)))
    x1 = max(x0 + 1, min(width, int(round(rect.right * width))))
    y1 = max(y0 + 1, min(height, int(round(rect.bottom * height))))
    return x0, y0, x1, y1


def _region_temporal_diff(frames: Sequence[bytes], width: int, height: int, rect: NormalizedRect) -> float:
    x0, y0, x1, y1 = _rect_bounds(width, height, rect)
    total_diff = 0
    sample_count = 0
    for previous, current in zip(frames, frames[1:]):
        for y in range(y0, y1):
            row_start = y * width + x0
            row_end = y * width + x1
            for a, b in zip(previous[row_start:row_end], current[row_start:row_end]):
                total_diff += abs(b - a)
            sample_count += x1 - x0
    return total_diff / max(1, sample_count)


def _region_edge_contrast(frame: bytes, width: int, height: int, rect: NormalizedRect) -> float:
    x0, y0, x1, y1 = _rect_bounds(width, height, rect)
    edge_sum = 0
    count = 0
    for y in range(y0, max(y0 + 1, y1 - 1)):
        row = y * width
        next_row = (y + 1) * width
        for x in range(x0, max(x0 + 1, x1 - 1)):
            pixel = frame[row + x]
            edge_sum += abs(frame[row + x + 1] - pixel) + abs(frame[next_row + x] - pixel)
            count += 2
    return edge_sum / max(1, count)


def _tighten_overlay_bounds(
    frames: Sequence[bytes],
    width: int,
    height: int,
    zone: NormalizedRect,
) -> NormalizedRect:
    """Tighten a candidate zone around pixels that are both stable and high-contrast."""
    x0, y0, x1, y1 = _rect_bounds(width, height, zone)
    mid_frame = frames[len(frames) // 2]
    min_x, min_y = x1, y1
    max_x, max_y = x0, y0
    found = False
    for y in range(y0, max(y0 + 1, y1 - 1)):
        row = y * width
        next_row = (y + 1) * width
        for x in range(x0, max(x0 + 1, x1 - 1)):
            idx = row + x
            values = [frame[idx] for frame in frames]
            if max(values) - min(values) > 18:
                continue
            grad = abs(mid_frame[idx + 1] - mid_frame[idx]) + abs(mid_frame[next_row + x] - mid_frame[idx])
            if grad >= 28:
                found = True
                if x < min_x:
                    min_x = x
                if x + 1 > max_x:
                    max_x = x + 1
                if y < min_y:
                    min_y = y
                if y + 1 > max_y:
                    max_y = y + 1
    if not found:
        return zone
    pad_x = max(1, round(width * 0.015))
    pad_y = max(1, round(height * 0.015))
    left = max(zone.left, (min_x - pad_x) / width)
    top = max(zone.top, (min_y - pad_y) / height)
    right = min(zone.right, (max_x + pad_x) / width)
    bottom = min(zone.bottom, (max_y + pad_y) / height)
    if right - left < 0.04 or bottom - top < 0.03:
        return zone
    return NormalizedRect(round(left, 4), round(top, 4), round(right, 4), round(bottom, 4))
