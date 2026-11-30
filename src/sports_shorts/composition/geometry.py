"""Normalized aspect, crop, safe-area, and shared preview/render geometry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from sports_shorts.composition.models import AspectRatio, CropKeyframe, NormalizedRect, TrackingPoint


@dataclass(frozen=True, slots=True)
class CropBox:
    x: int
    y: int
    width: int
    height: int

    def contains_rect(self, source_width: int, source_height: int, region: NormalizedRect, tolerance_px: int = 1) -> bool:
        """Check whether a normalized source rectangle fits inside this pixel crop box."""
        left_px = region.left * source_width
        top_px = region.top * source_height
        right_px = region.right * source_width
        bottom_px = region.bottom * source_height
        return (
            self.x <= left_px + tolerance_px
            and self.y <= top_px + tolerance_px
            and self.x + self.width >= right_px - tolerance_px
            and self.y + self.height >= bottom_px - tolerance_px
        )


def output_dimensions(
    source_width: int,
    source_height: int,
    aspect_ratio: AspectRatio,
    output_width: int = 1080,
) -> tuple[int, int]:
    if source_width <= 0 or source_height <= 0:
        raise ValueError("Source dimensions must be positive.")
    if output_width < 2:
        raise ValueError("Output width must be at least 2 pixels.")
    even_width = _even_ceil(output_width)
    if aspect_ratio is AspectRatio.VERTICAL:
        return even_width, _even_ceil(round(even_width * 16 / 9))
    if aspect_ratio is AspectRatio.LANDSCAPE:
        return even_width, _even_ceil(round(even_width * 9 / 16))
    if aspect_ratio is AspectRatio.SQUARE:
        return even_width, even_width
    scale = even_width / source_width
    return even_width, max(2, _even_ceil(round(source_height * scale)))


def crop_dimensions(source_width: int, source_height: int, output_width: int, output_height: int) -> tuple[int, int]:
    if min(source_width, source_height, output_width, output_height) <= 0:
        raise ValueError("Source and output dimensions must be positive.")
    max_width = _even_floor(source_width)
    max_height = _even_floor(source_height)
    output_ratio = output_width / output_height
    if source_width / source_height >= output_ratio:
        crop_height = max_height
        crop_width = min(max_width, _even_floor(int(round(crop_height * output_ratio))))
    else:
        crop_width = max_width
        crop_height = min(max_height, _even_floor(int(round(crop_width / output_ratio))))
    return min(source_width, max(2 if source_width >= 2 else 1, crop_width)), min(
        source_height, max(2 if source_height >= 2 else 1, crop_height)
    )


def crop_box(
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
    center_x: float = 0.5,
    center_y: float = 0.5,
    protected_region: NormalizedRect | None = None,
) -> CropBox:
    if not 0.0 <= center_x <= 1.0 or not 0.0 <= center_y <= 1.0:
        raise ValueError("Crop center must be normalized from 0 to 1.")
    width, height = crop_dimensions(source_width, source_height, output_width, output_height)
    if protected_region is not None:
        center_x = _protect_axis(center_x, width / source_width, protected_region.left, protected_region.right)
        center_y = _protect_axis(center_y, height / source_height, protected_region.top, protected_region.bottom)
    x = round(center_x * source_width - width / 2)
    y = round(center_y * source_height - height / 2)
    x = min(max(0, x), source_width - width)
    y = min(max(0, y), source_height - height)
    return CropBox(x, y, width, height)


def protected_region_fits(
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    region: NormalizedRect,
) -> bool:
    return (
        region.width <= crop_width / source_width + 1e-9
        and region.height <= crop_height / source_height + 1e-9
    )


def safe_area_box(box: CropBox, safe_area_percent: int) -> CropBox:
    """Compute the inner title/caption safe rectangle inside a crop box."""
    if not 0 <= safe_area_percent <= 20:
        raise ValueError("Safe-area inset must be between 0 and 20 percent.")
    inset_x = round(box.width * safe_area_percent / 100)
    inset_y = round(box.height * safe_area_percent / 100)
    return CropBox(
        x=box.x + inset_x,
        y=box.y + inset_y,
        width=max(1, box.width - 2 * inset_x),
        height=max(1, box.height - 2 * inset_y),
    )


def interpolate_center(
    points: Sequence[CropKeyframe | TrackingPoint | Mapping[str, object]],
    timestamp_ms: int,
) -> tuple[float, float]:
    """Piecewise-linear interpolation matching the FFmpeg render expression."""
    parsed: list[tuple[int, float, float]] = []
    for item in points:
        if isinstance(item, (CropKeyframe, TrackingPoint)):
            parsed.append((int(item.timestamp_ms), float(item.center_x), float(item.center_y)))
        elif isinstance(item, Mapping):
            parsed.append(
                (
                    int(item.get("timestamp_ms", 0)),
                    float(item.get("center_x", 0.5)),
                    float(item.get("center_y", 0.5)),
                )
            )
    if not parsed:
        return 0.5, 0.5
    parsed.sort(key=lambda entry: entry[0])
    if timestamp_ms <= parsed[0][0]:
        return parsed[0][1], parsed[0][2]
    if timestamp_ms >= parsed[-1][0]:
        return parsed[-1][1], parsed[-1][2]
    for left, right in zip(parsed, parsed[1:]):
        if left[0] <= timestamp_ms <= right[0]:
            span = right[0] - left[0]
            if span <= 0:
                return right[1], right[2]
            weight = (timestamp_ms - left[0]) / span
            return (
                max(0.0, min(1.0, left[1] + (right[1] - left[1]) * weight)),
                max(0.0, min(1.0, left[2] + (right[2] - left[2]) * weight)),
            )
    return parsed[-1][1], parsed[-1][2]


COURT_FIT_WIDTH_FRACTION = 0.62


def court_fit_crop_box(source_width: int, source_height: int, width_fraction: float = COURT_FIT_WIDTH_FRACTION) -> CropBox:
    """Centered wide-court crop (~62% width on 16:9) that trims off-court spectators while keeping both sidelines."""
    if source_width <= 0 or source_height <= 0:
        raise ValueError("Source dimensions must be positive.")
    if source_height >= source_width:
        return CropBox(0, 0, _even_floor(source_width), _even_floor(source_height))
    cw = max(2, min(_even_floor(source_width), _even_floor(int(round(source_width * width_fraction)))))
    ch = _even_floor(source_height)
    cx = max(0, (source_width - cw) // 2)
    return CropBox(cx, 0, cw, ch)


def evaluate_transform_at(transform: Mapping[str, object], relative_timestamp_ms: int) -> tuple[str, CropBox | None]:
    """Evaluate a prepared segment transform at a segment-relative timestamp in milliseconds.

    Uses the exact same piecewise-linear position calculation as FFmpeg's crop filter so
    preview overlays and rendered outputs agree pixel-for-pixel.
    """
    mode = str(transform.get("mode", "fit"))
    if mode == "court_fit":
        source_width = int(transform["source_width"])
        source_height = int(transform["source_height"])
        frac = float(transform.get("court_width_fraction", COURT_FIT_WIDTH_FRACTION))
        return "court_fit", court_fit_crop_box(source_width, source_height, frac)
    if mode != "crop":
        return "fit", None
    source_width = int(transform["source_width"])
    source_height = int(transform["source_height"])
    crop_width = int(transform["crop_width"])
    crop_height = int(transform["crop_height"])
    keyframes = transform.get("keyframes")
    if not isinstance(keyframes, Sequence) or not keyframes:
        keyframes = [{"timestamp_ms": 0, "center_x": 0.5, "center_y": 0.5}]

    x_float = _interpolate_axis_position(keyframes, "center_x", source_width, crop_width, relative_timestamp_ms)
    y_float = _interpolate_axis_position(keyframes, "center_y", source_height, crop_height, relative_timestamp_ms)
    x = min(max(0, int(round(x_float))), source_width - crop_width)
    y = min(max(0, int(round(y_float))), source_height - crop_height)
    return "crop", CropBox(x=x, y=y, width=crop_width, height=crop_height)


def _interpolate_axis_position(
    keyframes: Sequence[object],
    coordinate: str,
    source_size: int,
    crop_size: int,
    timestamp_ms: int,
) -> float:
    parsed: list[tuple[int, float]] = []
    for raw in keyframes:
        if isinstance(raw, Mapping):
            t_ms = max(0, int(raw.get("timestamp_ms", 0)))
            center = float(raw.get(coordinate, 0.5))
            pos = max(0.0, min(float(source_size - crop_size), center * source_size - crop_size / 2))
            parsed.append((t_ms, pos))
    if not parsed:
        return max(0.0, (source_size - crop_size) / 2.0)
    parsed.sort(key=lambda entry: entry[0])
    if timestamp_ms <= parsed[0][0]:
        return parsed[0][1]
    if timestamp_ms >= parsed[-1][0]:
        return parsed[-1][1]
    for (t0, p0), (t1, p1) in zip(parsed, parsed[1:]):
        if t0 <= timestamp_ms <= t1:
            span = max(1, t1 - t0)
            return p0 + (p1 - p0) * ((timestamp_ms - t0) / span)
    return parsed[-1][1]


def _protect_axis(center: float, crop_fraction: float, low: float, high: float) -> float:
    if high - low > crop_fraction + 1e-9:
        return center
    half = crop_fraction / 2
    minimum_center = max(half, high - half)
    maximum_center = min(1.0 - half, low + half)
    if minimum_center > maximum_center:
        return center
    return min(max(center, minimum_center), maximum_center)


def _even_ceil(value: int) -> int:
    return value if value % 2 == 0 else value + 1


def _even_floor(value: int) -> int:
    if value < 2:
        return value
    return value if value % 2 == 0 else value - 1
