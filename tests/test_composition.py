"""Unit tests for Phase 4 smart video composition, tracking, scoreboard protection, and render parity."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from sports_shorts.clips.models import ClipSegment, OutputMode, RenderConfig, RenderedArtifact
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.renderer import FfmpegRenderer, _position_expression
from sports_shorts.clips.repository import RenderRepository
from sports_shorts.clips.service import ClipGenerationService
from sports_shorts.composition.broadcast import StaticOverlayRegionDetector
from sports_shorts.composition.geometry import (
    COURT_FIT_WIDTH_FRACTION,
    court_fit_crop_box,
    crop_box,
    crop_dimensions,
    evaluate_transform_at,
    interpolate_center,
    output_dimensions,
    protected_region_fits,
    safe_area_box,
)
from sports_shorts.composition.models import (
    AspectRatio,
    BackgroundStyle,
    CompositionConfig,
    CropKeyframe,
    FallbackBehavior,
    FramingMode,
    NormalizedRect,
    TrackingPoint,
    TrackingResult,
)
from sports_shorts.composition.policies import POLICIES, apply_policy_defaults, policy_for
from sports_shorts.composition.service import CompositionService
from sports_shorts.composition.tracker import FRAME_HEIGHT, FRAME_WIDTH, MotionCentroidTracker
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository


def _make_frame(
    width: int = FRAME_WIDTH,
    height: int = FRAME_HEIGHT,
    bg: int = 30,
    rects: list[tuple[float, float, float, float, int]] | None = None,
    checker_rect: tuple[float, float, float, float] | None = None,
) -> bytes:
    """Create a synthetic grayscale frame with optional bright moving blocks and high-contrast overlay."""
    buf = bytearray([bg] * (width * height))
    for left, top, right, bottom, val in rects or ():
        x0 = max(0, min(width, int(round(left * width))))
        x1 = max(0, min(width, int(round(right * width))))
        y0 = max(0, min(height, int(round(top * height))))
        y1 = max(0, min(height, int(round(bottom * height))))
        for y in range(y0, y1):
            row = y * width
            for x in range(x0, x1):
                buf[row + x] = val
    if checker_rect is not None:
        left, top, right, bottom = checker_rect
        x0 = max(0, min(width, int(round(left * width))))
        x1 = max(0, min(width, int(round(right * width))))
        y0 = max(0, min(height, int(round(top * height))))
        y1 = max(0, min(height, int(round(bottom * height))))
        for y in range(y0, y1):
            row = y * width
            for x in range(x0, x1):
                # High-contrast alternating bars resembling scoreboard box & text.
                buf[row + x] = 240 if ((x + y) % 2 == 0) else 15
    return bytes(buf)


def _eval_ffmpeg_expr(expr: str, t_value: float) -> float:
    """Safely evaluate FFmpeg arithmetic + if(lt(t,a),b,c) expression for parity tests."""
    # Replace if(lt(t,a),b,c) using a tiny recursive descent parser.
    tokens = re.findall(r"[A-Za-z_]+|\d+\.\d+|\d+|[(),+\-*/]", expr)
    pos = 0

    def parse_expr() -> float:
        nonlocal pos
        val = parse_term()
        while pos < len(tokens) and tokens[pos] in {"+", "-"}:
            op = tokens[pos]
            pos += 1
            rhs = parse_term()
            val = val + rhs if op == "+" else val - rhs
        return val

    def parse_term() -> float:
        nonlocal pos
        val = parse_factor()
        while pos < len(tokens) and tokens[pos] in {"*", "/"}:
            op = tokens[pos]
            pos += 1
            rhs = parse_factor()
            val = val * rhs if op == "*" else val / rhs
        return val

    def parse_factor() -> float:
        nonlocal pos
        tok = tokens[pos]
        if tok == "-":
            pos += 1
            return -parse_factor()
        if tok == "+":
            pos += 1
            return parse_factor()
        if tok == "(":
            pos += 1
            val = parse_expr()
            assert tokens[pos] == ")"
            pos += 1
            return val
        if tok == "t":
            pos += 1
            return t_value
        if tok == "if":
            pos += 1
            assert tokens[pos] == "("
            pos += 1
            cond = parse_expr()
            assert tokens[pos] == ","
            pos += 1
            then_val = parse_expr()
            assert tokens[pos] == ","
            pos += 1
            else_val = parse_expr()
            assert tokens[pos] == ")"
            pos += 1
            return then_val if cond != 0.0 else else_val
        if tok == "lt":
            pos += 1
            assert tokens[pos] == "("
            pos += 1
            a = parse_expr()
            assert tokens[pos] == ","
            pos += 1
            b = parse_expr()
            assert tokens[pos] == ")"
            pos += 1
            return 1.0 if a < b else 0.0
        pos += 1
        return float(tok)

    result = parse_expr()
    assert pos == len(tokens), f"Unparsed tokens: {tokens[pos:]}"
    return result


def _max_if_nesting(expr: str) -> int:
    depth = 0
    best = 0
    index = 0
    stack: list[bool] = []
    while index < len(expr):
        if expr.startswith("if(", index):
            depth += 1
            best = max(best, depth)
            stack.append(True)
            index += 3
        elif expr[index] == "(":
            stack.append(False)
            index += 1
        elif expr[index] == ")":
            if stack and stack.pop():
                depth -= 1
            index += 1
        else:
            index += 1
    return best


def _source(width: int = 1920, height: int = 1080, duration_ms: int = 30_000, path: Path | None = None, sha256: str | None = None) -> MediaSource:
    return MediaSource(
        source_id="src-1",
        source_type=SourceType.LOCAL_FILE,
        display_name="match.mp4",
        local_path=str(path or Path("match.mp4")),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-01-01T00:00:00+00:00",
        sha256=sha256,
        metadata=MediaMetadata(
            duration_ms=duration_ms,
            width=width,
            height=height,
            frame_rate_numerator=30,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec="aac",
            audio_stream_count=1,
            pixel_format="yuv420p",
            bit_rate=2_000_000,
            file_size_bytes=500_000,
            container_format="mp4",
        ),
    )


def _candidate(start_ms: int = 2_000, end_ms: int = 8_000, sport: Sport = Sport.FOOTBALL) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id="cand-1",
        run_id="run-1",
        source_id="src-1",
        start_ms=start_ms,
        end_ms=end_ms,
        sport=sport,
        overall_score=82.0,
        confidence_label="heuristic review aid",
        evidence=(),
        detector_versions={"test": "1"},
        status=CandidateStatus.ACCEPTED,
        created_at="2026-01-01T00:00:00+00:00",
    )


class CompositionGeometryTests(unittest.TestCase):
    def test_landscape_portrait_square_and_odd_sources_never_exceed_bounds(self) -> None:
        sources = [
            (1920, 1080),  # landscape HD
            (640, 360),    # landscape SD
            (1080, 1920),  # portrait
            (1080, 1080),  # square
            (641, 361),    # odd landscape
            (1081, 1921),  # odd portrait
            (501, 501),    # odd square
        ]
        centers = [(0.0, 0.0), (1.0, 1.0), (0.0, 0.5), (1.0, 0.5), (0.5, 0.5), (0.15, 0.85)]
        for src_w, src_h in sources:
            for aspect in AspectRatio:
                out_w, out_h = output_dimensions(src_w, src_h, aspect, output_width=1080)
                self.assertEqual(out_w % 2, 0)
                self.assertEqual(out_h % 2, 0)
                if aspect is AspectRatio.VERTICAL:
                    self.assertEqual((out_w, out_h), (1080, 1920))
                elif aspect is AspectRatio.SQUARE:
                    self.assertEqual((out_w, out_h), (1080, 1080))
                for cx, cy in centers:
                    box = crop_box(src_w, src_h, out_w, out_h, cx, cy)
                    self.assertGreaterEqual(box.x, 0)
                    self.assertGreaterEqual(box.y, 0)
                    self.assertGreater(box.width, 0)
                    self.assertGreater(box.height, 0)
                    self.assertLessEqual(box.x + box.width, src_w)
                    self.assertLessEqual(box.y + box.height, src_h)

    def test_protected_region_shifts_crop_and_detects_oversized_regions(self) -> None:
        # 1920x1080 -> 9:16 crop width is 608 px (~31.67% of 1920).
        out_w, out_h = output_dimensions(1920, 1080, AspectRatio.VERTICAL, 1080)
        crop_w, crop_h = crop_dimensions(1920, 1080, out_w, out_h)
        scoreboard = NormalizedRect(0.02, 0.02, 0.24, 0.14)
        self.assertTrue(protected_region_fits(1920, 1080, crop_w, crop_h, scoreboard))

        # Even if subject is on the far right (0.9), crop shifts left to keep scoreboard inside.
        box = crop_box(1920, 1080, out_w, out_h, center_x=0.9, center_y=0.5, protected_region=scoreboard)
        self.assertTrue(box.contains_rect(1920, 1080, scoreboard))
        self.assertLessEqual(box.x + box.width, 1920)

        wide_banner = NormalizedRect(0.05, 0.02, 0.85, 0.12)
        self.assertFalse(protected_region_fits(1920, 1080, crop_w, crop_h, wide_banner))

    def test_safe_area_box_is_strictly_inside_crop(self) -> None:
        box = crop_box(1920, 1080, 1080, 1920, 0.5, 0.5)
        safe = safe_area_box(box, 10)
        self.assertGreater(safe.x, box.x)
        self.assertGreater(safe.y, box.y)
        self.assertLess(safe.x + safe.width, box.x + box.width)
        self.assertLess(safe.y + safe.height, box.y + box.height)


class MotionTrackerTests(unittest.TestCase):
    def test_tracks_off_center_moving_subject_without_center_bias(self) -> None:
        # Subject starts at left edge (x=0.12) and moves smoothly to right (x=0.82).
        xs = [0.12, 0.18, 0.28, 0.40, 0.54, 0.68, 0.80, 0.86]
        frames = [
            (index * 500, _make_frame(rects=[(x - 0.04, 0.42, x + 0.04, 0.62, 230)]))
            for index, x in enumerate(xs)
        ]
        config = CompositionConfig(
            framing_mode=FramingMode.SMART_TRACK,
            max_movement_per_second=0.60,
            look_ahead_ms=500,
            confidence_threshold=0.15,
            sport_policy=Sport.GENERAL,
        )
        result = MotionCentroidTracker().track(frames, FRAME_WIDTH, FRAME_HEIGHT, config, Sport.GENERAL)
        self.assertFalse(result.used_fallback)
        self.assertGreaterEqual(result.mean_confidence, 0.15)
        # First point must start near left subject, NOT assumed at center 0.5!
        self.assertLess(result.points[0].center_x, 0.25)
        # Final point follows subject to the right half!
        self.assertGreater(result.points[-1].center_x, 0.65)
        self.assertGreater(result.points[-1].center_x, result.points[0].center_x + 0.4)

    def test_velocity_limit_and_jitter_smoothing(self) -> None:
        # Oscillating noisy subject jumping wildly between 0.15 and 0.85 every 250ms.
        positions = [0.20, 0.80, 0.20, 0.80, 0.20, 0.80, 0.20, 0.80]
        frames = [
            (index * 250, _make_frame(rects=[(x - 0.05, 0.40, x + 0.05, 0.60, 235)]))
            for index, x in enumerate(positions)
        ]
        max_speed = 0.30
        config = CompositionConfig(
            framing_mode=FramingMode.SMART_TRACK,
            max_movement_per_second=max_speed,
            look_ahead_ms=0,
            tracking_sample_rate_hz=4,
            sport_policy=Sport.GENERAL,
        )
        result = MotionCentroidTracker().track(frames, FRAME_WIDTH, FRAME_HEIGHT, config, Sport.GENERAL)
        for left, right in zip(result.points, result.points[1:]):
            dt = (right.timestamp_ms - left.timestamp_ms) / 1_000.0
            self.assertLessEqual(abs(right.center_x - left.center_x), max_speed * dt + 1e-6)
            self.assertLessEqual(abs(right.center_y - left.center_y), max_speed * dt + 1e-6)

    def test_look_ahead_anticipates_motion(self) -> None:
        # Stationary at 0.20 for 2 frames then jumps to 0.75 at t=1000ms.
        xs = [0.20, 0.22, 0.75, 0.78, 0.80]
        frames = [
            (index * 500, _make_frame(rects=[(x - 0.04, 0.42, x + 0.04, 0.62, 230)]))
            for index, x in enumerate(xs)
        ]
        no_look = MotionCentroidTracker().track(
            frames,
            FRAME_WIDTH,
            FRAME_HEIGHT,
            CompositionConfig(look_ahead_ms=0, sport_policy=Sport.GENERAL, max_movement_per_second=0.8),
        )
        with_look = MotionCentroidTracker().track(
            frames,
            FRAME_WIDTH,
            FRAME_HEIGHT,
            CompositionConfig(look_ahead_ms=500, sport_policy=Sport.GENERAL, max_movement_per_second=0.8),
        )
        # At t=500ms (index 1), look-ahead already begins panning toward 0.75.
        self.assertGreater(with_look.points[1].center_x, no_look.points[1].center_x + 0.05)

    def test_missing_detections_hold_position_and_all_static_triggers_fallback(self) -> None:
        # Subject at x=0.82 moves for 2 frames, then freezes (no motion diff) for 2 frames, then moves at 0.84.
        f0 = _make_frame(rects=[(0.78, 0.40, 0.86, 0.60, 230)])
        f1 = _make_frame(rects=[(0.80, 0.40, 0.88, 0.60, 230)])
        f2 = f1  # identical -> missing motion detection!
        f3 = f1  # identical -> missing motion detection!
        f4 = _make_frame(rects=[(0.82, 0.40, 0.90, 0.60, 230)])
        frames = [(0, f0), (500, f1), (1000, f2), (1500, f3), (2000, f4)]
        result = MotionCentroidTracker().track(
            frames,
            FRAME_WIDTH,
            FRAME_HEIGHT,
            CompositionConfig(look_ahead_ms=0, confidence_threshold=0.05, sport_policy=Sport.GENERAL),
        )
        # Must hold near right side (> 0.75) during missing frames instead of drifting back to 0.5!
        for point in result.points:
            self.assertGreater(point.center_x, 0.75)

        # Completely static frames -> fallback!
        static_frames = [(i * 500, f0) for i in range(4)]
        static_result = MotionCentroidTracker().track(
            static_frames, FRAME_WIDTH, FRAME_HEIGHT, CompositionConfig(framing_mode=FramingMode.SMART_TRACK)
        )
        self.assertTrue(static_result.used_fallback)
        self.assertEqual(static_result.mean_confidence, 0.0)

        # Empty frames -> fallback!
        empty_result = MotionCentroidTracker().track(
            [], FRAME_WIDTH, FRAME_HEIGHT, CompositionConfig(framing_mode=FramingMode.SMART_TRACK)
        )
        self.assertTrue(empty_result.used_fallback)

    def test_frame_edge_subject_stays_tracked_and_in_bounds(self) -> None:
        frames = [
            (0, _make_frame(rects=[(0.00, 0.40, 0.06, 0.60, 235)])),
            (500, _make_frame(rects=[(0.01, 0.42, 0.07, 0.62, 235)])),
            (1000, _make_frame(rects=[(0.00, 0.44, 0.06, 0.64, 235)])),
            (1500, _make_frame(rects=[(0.01, 0.46, 0.07, 0.66, 235)])),
        ]
        result = MotionCentroidTracker().track(
            frames,
            FRAME_WIDTH,
            FRAME_HEIGHT,
            CompositionConfig(framing_mode=FramingMode.SMART_TRACK, confidence_threshold=0.10),
        )
        self.assertFalse(result.used_fallback)
        self.assertLess(result.points[-1].center_x, 0.12)
        for pt in result.points:
            box = crop_box(1920, 1080, 1080, 1920, pt.center_x, pt.center_y)
            self.assertEqual(box.x, 0)
            self.assertLessEqual(box.x + box.width, 1920)

    def test_multiple_subjects_sport_policy_differences(self) -> None:
        # Two equal-size players moving on opposite sides of the court (x=0.12 and x=0.88).
        frames = []
        for index in range(5):
            dy = 0.04 if index % 2 == 0 else -0.04
            frames.append(
                (
                    index * 500,
                    _make_frame(
                        rects=[
                            (0.08, 0.42 + dy, 0.16, 0.60 + dy, 235),
                            (0.84, 0.42 - dy, 0.92, 0.60 - dy, 235),
                        ]
                    ),
                )
            )
        # Badminton policy should detect wide split across court and trigger safe full-frame fallback!
        badminton = MotionCentroidTracker().track(
            frames,
            FRAME_WIDTH,
            FRAME_HEIGHT,
            apply_policy_defaults(CompositionConfig(framing_mode=FramingMode.SMART_TRACK), Sport.BADMINTON),
            Sport.BADMINTON,
        )
        self.assertTrue(badminton.used_fallback)
        self.assertIn("Badminton", badminton.fallback_reason)

        # Now test Basketball with a dominant ball-handler (large cluster at x=0.78) + minor distant player (x=0.12).
        bball_frames = []
        for index in range(5):
            shift = 0.03 * (index % 2)
            bball_frames.append(
                (
                    index * 500,
                    _make_frame(
                        rects=[
                            (0.72, 0.30 + shift, 0.88, 0.68 + shift, 240),  # primary cluster
                            (0.10, 0.48 + shift, 0.15, 0.56 + shift, 210),  # minor distant player
                        ]
                    ),
                )
            )
        basketball = MotionCentroidTracker().track(
            bball_frames,
            FRAME_WIDTH,
            FRAME_HEIGHT,
            apply_policy_defaults(CompositionConfig(framing_mode=FramingMode.SMART_TRACK), Sport.BASKETBALL),
            Sport.BASKETBALL,
        )
        self.assertFalse(basketball.used_fallback)
        self.assertGreater(basketball.points[-1].center_x, 0.68)

    def test_badminton_roi_ignores_led_ad_boards_and_banners_and_clamps_pan(self) -> None:
        # Simulate flashing broadcast LED sponsor boards (y=0.18..0.39, e.g. HSBC/VICTOR/SBOTOP),
        # off-court right photographers/side A-boards (x=0.79..0.95), and bottom-right animated
        # player flag banner (y=0.78..0.88, e.g. Viktor AXELSEN) while a player moves at left-center (x~0.42).
        frames = []
        for index in range(6):
            strobe = 245 if index % 2 == 0 else 45
            dy = 0.03 * (index % 2)
            frames.append(
                (
                    index * 200,
                    _make_frame(
                        rects=[
                            (0.50, 0.18, 0.94, 0.39, strobe),  # Both top LED sponsor board rows
                            (0.79, 0.40, 0.95, 0.72, 250 - strobe),  # Off-court right photographers / A-boards
                            (0.58, 0.78, 0.92, 0.88, 250 - strobe),  # Bottom-right animated player banner
                            (0.38, 0.45 + dy, 0.46, 0.72 + dy, 235),  # Actual player on left-center court
                        ]
                    ),
                )
            )
        cfg = apply_policy_defaults(CompositionConfig(framing_mode=FramingMode.SMART_TRACK), Sport.BADMINTON)
        result = MotionCentroidTracker().track(frames, FRAME_WIDTH, FRAME_HEIGHT, cfg, Sport.BADMINTON)
        self.assertFalse(result.used_fallback)
        # Tracker MUST ignore LED boards, side photographers & bottom banner and stay on the left-center player!
        for pt in result.points:
            self.assertLess(pt.center_x, 0.48)
            self.assertGreaterEqual(pt.center_x, 0.41)

        # Even if a player dives all the way to the right sideline (x ~ 0.74), Badminton's tight court-locked
        # clamp keeps center_x <= 0.59 (crop right <= 0.75) so empty off-court floor past the net post never appears!
        far_right_frames = [
            (
                index * 200,
                _make_frame(rects=[(0.70, 0.44 + 0.04 * (index % 2), 0.77, 0.70 + 0.04 * (index % 2), 240)]),
            )
            for index in range(5)
        ]
        clamped = MotionCentroidTracker().track(far_right_frames, FRAME_WIDTH, FRAME_HEIGHT, cfg, Sport.BADMINTON)
        for pt in clamped.points:
            self.assertLessEqual(pt.center_x, 0.59 + 1e-6)
            self.assertGreaterEqual(pt.center_x, 0.41 - 1e-6)

    def test_badminton_rally_stays_9x16_close_up_and_follows_shuttle_and_dive(self) -> None:
        # Simulate a real 5 Hz badminton rally:
        # - Two players inside the court (far player steady near center, near player lunging left then right)
        # - Small bright white shuttlecock (3x2 px, luma 248) inside court air zone flying left then right
        # - Flashing top LED boards (y=0.18..0.39) and right-side photographers (x=0.79..0.95) throughout
        frames: list[tuple[int, bytes]] = []
        left_shuttle_xs = [0.46, 0.38, 0.32, 0.28, 0.28, 0.30]
        left_player_xs = [0.46, 0.40, 0.34, 0.29, 0.28, 0.30]
        for idx, (sx, px) in enumerate(zip(left_shuttle_xs, left_player_xs)):
            strobe = 240 if idx % 2 == 0 else 40
            rects = [
                (0.50, 0.18, 0.94, 0.39, strobe),  # LED board noise (ignored)
                (0.79, 0.42, 0.95, 0.72, 250 - strobe),  # Off-court right noise (ignored)
                (0.50, 0.41, 0.56, 0.54, 160),  # Far player steady near center
                (px - 0.04, 0.48, px + 0.04, 0.72, 235),  # Near player diving LEFT
                (sx - 0.01, 0.44, sx + 0.01, 0.47, 248),  # Small bright white shuttlecock!
            ]
            frames.append((idx * 200, _make_frame(rects=rects)))
        right_shuttle_xs = [0.44, 0.56, 0.64, 0.68, 0.68, 0.66, 0.66]
        right_player_xs = [0.44, 0.54, 0.62, 0.67, 0.68, 0.66, 0.67]
        for offset, (sx, px) in enumerate(zip(right_shuttle_xs, right_player_xs)):
            idx = len(left_shuttle_xs) + offset
            strobe = 240 if idx % 2 == 0 else 40
            rects = [
                (0.50, 0.18, 0.94, 0.39, strobe),  # LED board noise (ignored)
                (0.79, 0.42, 0.95, 0.72, 250 - strobe),  # Off-court right noise (ignored)
                (0.46, 0.41, 0.52, 0.54, 160),  # Far player steady near center
                (px - 0.04, 0.48, px + 0.04, 0.72, 235),  # Active player lunging RIGHT
                (sx - 0.01, 0.44, sx + 0.01, 0.47, 248),  # Small bright white shuttlecock!
            ]
            frames.append((idx * 200, _make_frame(rects=rects)))

        # Even if user came from Clean Professional (low_confidence_fallback=FIT_BACKGROUND),
        # real badminton rally MUST NOT fall back to full-frame letterbox!
        cfg = replace(
            apply_policy_defaults(CompositionConfig(), Sport.BADMINTON),
            framing_mode=FramingMode.SMART_TRACK,
            low_confidence_fallback=FallbackBehavior.FIT_BACKGROUND,
        )
        result = MotionCentroidTracker().track(frames, FRAME_WIDTH, FRAME_HEIGHT, cfg, Sport.BADMINTON)
        self.assertFalse(result.used_fallback)
        # During left dive, 9:16 crop panned LEFT (<= 0.44 and >= 0.41)
        left_min_x = min(pt.center_x for pt in result.points if 400 <= pt.timestamp_ms <= 1_200)
        self.assertLessEqual(left_min_x, 0.44)
        self.assertGreaterEqual(left_min_x, 0.41 - 1e-6)
        # During right attack, 9:16 crop panned RIGHT (>= 0.56 and <= 0.59 — never past right net post!)
        right_max_x = max(pt.center_x for pt in result.points if pt.timestamp_ms >= 1_600)
        self.assertGreaterEqual(right_max_x, 0.56)
        self.assertLessEqual(right_max_x, 0.59 + 1e-6)

        # Verify CompositionService produces full-height 9:16 close-up ("crop"), NOT letterbox ("fit")!
        seg = ClipSegment("src-1", 0, 2_400, 0, "cand-1")
        transform = CompositionService().plan_segment_transform_from_tracking(
            1920, 1080, seg, cfg, Sport.BADMINTON, tracking=result
        )
        self.assertEqual(transform["mode"], "crop")
        self.assertFalse(transform["tracking_fallback"])


class BroadcastDetectorTests(unittest.TestCase):
    def test_detects_static_corner_scoreboard_over_moving_action(self) -> None:
        scoreboard = (0.02, 0.03, 0.26, 0.14)
        frames = [
            (
                index * 500,
                _make_frame(
                    rects=[(0.25 + index * 0.10, 0.35, 0.40 + index * 0.10, 0.70, 220)],
                    checker_rect=scoreboard,
                ),
            )
            for index in range(5)
        ]
        regions = StaticOverlayRegionDetector().detect(frames, FRAME_WIDTH, FRAME_HEIGHT)
        self.assertGreaterEqual(len(regions), 1)
        top = regions[0]
        self.assertEqual(top.label, "top-left scoreboard")
        self.assertGreaterEqual(top.confidence, 0.35)
        self.assertLess(top.rect.left, 0.10)
        self.assertLess(top.rect.top, 0.10)

    def test_static_video_does_not_false_positive_scoreboard(self) -> None:
        frame = _make_frame(checker_rect=(0.02, 0.03, 0.26, 0.14))
        frames = [(index * 500, frame) for index in range(4)]
        regions = StaticOverlayRegionDetector().detect(frames, FRAME_WIDTH, FRAME_HEIGHT)
        self.assertEqual(regions, ())


class CompositionServiceAndRenderParityTests(unittest.TestCase):
    def test_all_five_modes_and_balanced_expression_parity(self) -> None:
        source = _source(1920, 1080, 20_000)
        candidate = _candidate(2_000, 10_000, Sport.BASKETBALL)
        segment = ClipSegment(source.source_id, 2_000, 10_000, 0, candidate.candidate_id)

        class FakeSampler:
            def __init__(self, frames):
                self._frames = frames

            def sample(self, *_args, **_kwargs):
                return self._frames

        # Moving subject + top-left scoreboard
        scoreboard = (0.02, 0.03, 0.24, 0.14)
        sampled = tuple(
            (
                2_000 + index * 500,
                _make_frame(
                    rects=[(0.20 + index * 0.04, 0.40, 0.32 + index * 0.04, 0.68, 235)],
                    checker_rect=scoreboard,
                ),
            )
            for index in range(16)
        )
        service = CompositionService(sampler=FakeSampler(sampled))

        # 1. FIT_BACKGROUND (blur & solid)
        for bg in (BackgroundStyle.BLUR, BackgroundStyle.SOLID):
            cfg = RenderConfig(
                Path("exports"),
                composition=CompositionConfig(framing_mode=FramingMode.FIT_BACKGROUND, background_style=bg),
            )
            planned = service.prepare(source, plan_compositions(source, [candidate], cfg), cfg.composition, Sport.BASKETBALL)
            transform = planned[0].output_profile["segment_transforms"][0]
            self.assertEqual(transform["mode"], "fit")
            cmd = FfmpegRenderer.build_command("ffmpeg", Path("match.mp4"), planned[0], True, None, Path("out.mp4"))
            graph = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("boxblur=" if bg is BackgroundStyle.BLUR else "color=black", graph)
            self.assertIn("1080:1920", graph)

        # 2. CENTER_CROP
        center_cfg = RenderConfig(Path("exports"), composition=CompositionConfig(framing_mode=FramingMode.CENTER_CROP))
        center_plan = service.prepare(source, plan_compositions(source, [candidate], center_cfg), center_cfg.composition)
        t_center = center_plan[0].output_profile["segment_transforms"][0]
        self.assertEqual(t_center["mode"], "crop")
        mode_eval, box_eval = evaluate_transform_at(t_center, 4_000)
        self.assertEqual(mode_eval, "crop")
        self.assertEqual(box_eval.x, (1920 - box_eval.width) // 2)

        # 3. MANUAL keyframed crop + preview/FFmpeg parity
        manual_cfg = RenderConfig(
            Path("exports"),
            composition=CompositionConfig(
                framing_mode=FramingMode.MANUAL,
                manual_keyframes=(
                    CropKeyframe(2_000, 0.20, 0.50),
                    CropKeyframe(6_000, 0.80, 0.50),
                    CropKeyframe(10_000, 0.35, 0.50),
                ),
            ),
        )
        manual_plan = service.prepare(source, plan_compositions(source, [candidate], manual_cfg), manual_cfg.composition)
        t_manual = manual_plan[0].output_profile["segment_transforms"][0]
        x_expr = _position_expression(t_manual["keyframes"], "center_x", 1920, int(t_manual["crop_width"]))
        y_expr = _position_expression(t_manual["keyframes"], "center_y", 1080, int(t_manual["crop_height"]))
        self.assertEqual(y_expr, "0.0000")  # Constant Y collapses cleanly!
        for sample_ms in (0, 1_000, 2_500, 4_000, 6_000, 8_000):
            _, preview_box = evaluate_transform_at(t_manual, sample_ms)
            rendered_x = round(_eval_ffmpeg_expr(x_expr, sample_ms / 1_000.0))
            rendered_y = round(_eval_ffmpeg_expr(y_expr, sample_ms / 1_000.0))
            self.assertEqual(preview_box.x, rendered_x)
            self.assertEqual(preview_box.y, rendered_y)

        # 4. SMART_TRACK
        smart_cfg = RenderConfig(
            Path("exports"),
            composition=CompositionConfig(framing_mode=FramingMode.SMART_TRACK, confidence_threshold=0.10),
        )
        smart_plan = service.prepare(source, plan_compositions(source, [candidate], smart_cfg), smart_cfg.composition, Sport.BASKETBALL)
        t_smart = smart_plan[0].output_profile["segment_transforms"][0]
        self.assertEqual(t_smart["mode"], "crop")
        self.assertFalse(t_smart["tracking_fallback"])
        x_smart_expr = _position_expression(t_smart["keyframes"], "center_x", 1920, int(t_smart["crop_width"]))
        for sample_ms in range(0, 8_001, 500):
            _, preview_box = evaluate_transform_at(t_smart, sample_ms)
            rendered_x = round(_eval_ffmpeg_expr(x_smart_expr, sample_ms / 1_000.0))
            self.assertEqual(preview_box.x, rendered_x)
            self.assertGreaterEqual(preview_box.x, 0)
            self.assertLessEqual(preview_box.x + preview_box.width, 1920)

        # 5. BROADCAST_AWARE auto-detects and protects scoreboard inside crop!
        bcast_cfg = RenderConfig(
            Path("exports"),
            composition=CompositionConfig(framing_mode=FramingMode.BROADCAST_AWARE, confidence_threshold=0.10),
        )
        bcast_plan = service.prepare(source, plan_compositions(source, [candidate], bcast_cfg), bcast_cfg.composition, Sport.BASKETBALL)
        t_bcast = bcast_plan[0].output_profile["segment_transforms"][0]
        self.assertEqual(t_bcast["mode"], "crop")
        self.assertIsNotNone(t_bcast["protected_region"])
        self.assertTrue(str(t_bcast["protected_region_source"]).startswith("auto:"))
        protected = NormalizedRect(**t_bcast["protected_region"])
        for sample_ms in (0, 2_000, 5_000, 8_000):
            _, bcast_box = evaluate_transform_at(t_bcast, sample_ms)
            self.assertTrue(bcast_box.contains_rect(1920, 1080, protected))

        # 6. Center-crop fallback when configured on low confidence
        static_sampler = FakeSampler(tuple((2_000 + i * 500, _make_frame()) for i in range(6)))
        fallback_service = CompositionService(sampler=static_sampler)
        fallback_cfg = CompositionConfig(
            framing_mode=FramingMode.SMART_TRACK,
            low_confidence_fallback=FallbackBehavior.CENTER_CROP,
        )
        fb_plan = fallback_service.prepare(
            source,
            plan_compositions(source, [candidate], RenderConfig(Path("exports"), composition=fallback_cfg)),
            fallback_cfg,
        )
        t_fb = fb_plan[0].output_profile["segment_transforms"][0]
        self.assertTrue(t_fb["tracking_fallback"])
        self.assertEqual(t_fb["mode"], "crop")
        _, fb_box = evaluate_transform_at(t_fb, 1_000)
        self.assertEqual(fb_box.x, (1920 - fb_box.width) // 2)

    def test_balanced_ffmpeg_expression_keeps_logarithmic_depth_for_120_keyframes(self) -> None:
        keyframes = [
            {"timestamp_ms": i * 250, "center_x": 0.2 + 0.6 * ((i % 20) / 19.0), "center_y": 0.5}
            for i in range(120)
        ]
        expr = _position_expression(keyframes, "center_x", 1920, 608)
        depth = _max_if_nesting(expr)
        self.assertLessEqual(depth, 8)  # log2(120) <= 7-8 instead of 119!
        # Spot-check evaluated values at start, middle, and end.
        for ms in (0, 375, 4_750, 15_125, 29_750):
            transform = {
                "mode": "crop",
                "source_width": 1920,
                "source_height": 1080,
                "crop_width": 608,
                "crop_height": 1080,
                "keyframes": keyframes,
            }
            _, box = evaluate_transform_at(transform, ms)
            val = round(_eval_ffmpeg_expr(expr, ms / 1_000.0))
            self.assertEqual(box.x, val)

    def test_clip_service_persists_json_safe_composition_config_and_keeps_source_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = ProjectRepository.create("Phase 4 Test", root / "project")
            source_path = root / "source.mp4"
            source_path.write_bytes(b"immutable source bytes")
            digest = hashlib.sha256(b"immutable source bytes").hexdigest()
            source = _source(1920, 1080, 20_000, path=source_path, sha256=digest)
            repository.add_source(source)

            comp_cfg = CompositionConfig(
                aspect_ratio=AspectRatio.VERTICAL,
                framing_mode=FramingMode.MANUAL,
                manual_keyframes=(CropKeyframe(2_000, 0.25, 0.5), CropKeyframe(6_000, 0.75, 0.5)),
                protected_region=NormalizedRect(0.02, 0.02, 0.20, 0.12),
                sport_policy=Sport.FOOTBALL,
            )
            config = RenderConfig(root / "exports", composition=comp_cfg)
            output_path = root / "exports" / "short_001.mp4"
            output_path.parent.mkdir()
            output_path.write_bytes(b"rendered short")

            class FakeRenderer:
                def render(self, _src, compositions, _cfg, **_kwargs):
                    art = RenderedArtifact(
                        compositions[0],
                        output_path,
                        (output_path.stat().st_dev, output_path.stat().st_ino),
                    )
                    return (art,)

                @staticmethod
                def remove_artifacts(_artifacts):
                    return None

            class FakeProbe:
                @staticmethod
                def inspect(path, **_kwargs):
                    return replace(
                        source.metadata,
                        width=1080,
                        height=1920,
                        duration_ms=6_000,
                        file_size_bytes=Path(path).stat().st_size,
                    )

            result = ClipGenerationService(FakeRenderer(), FakeProbe()).generate(
                repository, source, [_candidate(2_000, 8_000, Sport.FOOTBALL)], config
            )
            self.assertEqual(result.outputs[0].width, 1080)
            self.assertEqual(result.outputs[0].height, 1920)
            saved_job = RenderRepository(repository).list_jobs(source.source_id)[0]
            # Verify round-trip JSON cleanliness.
            round_tripped = json.loads(json.dumps(saved_job.configuration))
            self.assertEqual(round_tripped["composition"]["aspect_ratio"], "9:16")
            self.assertEqual(round_tripped["composition"]["framing_mode"], "manual")
            self.assertEqual(round_tripped["composition"]["sport_policy"], "football")
            self.assertEqual(hashlib.sha256(source_path.read_bytes()).hexdigest(), digest)

    def test_court_fit_geometry_service_and_real_ffmpeg_export(self) -> None:
        import shutil
        import subprocess
        from sports_shorts.media.probe import MediaProbe

        # 1. Geometry check on 1920x1080 -> centered 62% width = 1190x1080 (x=365)
        box = court_fit_crop_box(1920, 1080)
        self.assertEqual(box.width, 1190)
        self.assertEqual(box.height, 1080)
        self.assertEqual(box.x, 365)
        self.assertEqual(box.y, 0)
        self.assertAlmostEqual(COURT_FIT_WIDTH_FRACTION, 0.62, places=2)

        # 2. CompositionService + FFmpeg graph check for BLUR and SOLID
        source = _source(1920, 1080, 10_000)
        candidate = _candidate(1_000, 4_000, Sport.BADMINTON)
        service = CompositionService()
        for bg in (BackgroundStyle.BLUR, BackgroundStyle.SOLID):
            cfg = RenderConfig(
                Path("exports"),
                composition=CompositionConfig(framing_mode=FramingMode.COURT_FIT, background_style=bg),
            )
            planned = service.prepare(source, plan_compositions(source, [candidate], cfg), cfg.composition, Sport.BADMINTON)
            transform = planned[0].output_profile["segment_transforms"][0]
            self.assertEqual(transform["mode"], "court_fit")
            eff_mode, eff_box = evaluate_transform_at(transform, 500)
            self.assertEqual(eff_mode, "court_fit")
            self.assertEqual(eff_box, box)
            cmd = FfmpegRenderer.build_command("ffmpeg", Path("match.mp4"), planned[0], True, None, Path("out.mp4"))
            graph = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("crop=1190:1080:365:0", graph)
            self.assertIn("boxblur=" if bg is BackgroundStyle.BLUR else "color=black", graph)
            self.assertIn("1080:1920", graph)

        # 3. Real FFmpeg render verifying BOTH left (green) and right (red) court sidelines stay visible!
        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        if not ffmpeg_path or not ffprobe_path:
            self.skipTest("FFmpeg/ffprobe not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src_mp4 = root / "badminton_court.mp4"
            # 960x540 landscape: dark outer edges (x<20% and x>80%), green left court (x=22%..34%),
            # red right court (x=66%..78%), slate center court.
            create_cmd = [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=#1e293b:s=960x540:r=24:d=2.0",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=mono",
                "-t",
                "2.0",
                "-vf",
                "drawbox=x=216:y=0:w=110:h=540:color=#22c55e@1.0:t=fill,"
                "drawbox=x=634:y=0:w=110:h=540:color=#ef4444@1.0:t=fill",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(src_mp4),
            ]
            subprocess.run(create_cmd, check=True, capture_output=True)
            real_meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(src_mp4)
            real_source = MediaSource(
                source_id="src-court",
                source_type=SourceType.LOCAL_FILE,
                display_name=src_mp4.name,
                local_path=str(src_mp4),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=real_meta,
            )
            real_cand = _candidate(0, 1_800, Sport.BADMINTON)
            real_cand = replace(real_cand, source_id="src-court")
            render_cfg = RenderConfig(
                output_directory=root / "exports",
                composition=CompositionConfig(
                    aspect_ratio=AspectRatio.VERTICAL,
                    framing_mode=FramingMode.COURT_FIT,
                    background_style=BackgroundStyle.BLUR,
                ),
            )
            planned = service.prepare(real_source, plan_compositions(real_source, [real_cand], render_cfg), render_cfg.composition, Sport.BADMINTON)
            artifacts = FfmpegRenderer(ffmpeg_path=ffmpeg_path).render(real_source, planned, render_cfg)
            self.assertEqual(len(artifacts), 1)
            out_path = artifacts[0].file_path
            probed = MediaProbe(ffprobe_path=ffprobe_path).inspect(out_path)
            self.assertEqual((probed.width, probed.height), (1080, 1920))

            # Sample RGB pixels at vertical center (y=960) on left court (x=150) & right court (x=930)
            raw_cmd = [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                "0.5",
                "-i",
                str(out_path),
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
            raw_rgb = subprocess.run(raw_cmd, check=True, capture_output=True).stdout
            self.assertEqual(len(raw_rgb), 1080 * 1920 * 3)
            left_idx = (960 * 1080 + 150) * 3
            right_idx = (960 * 1080 + 930) * 3
            lr, lg, lb = raw_rgb[left_idx], raw_rgb[left_idx + 1], raw_rgb[left_idx + 2]
            rr, rg, rb = raw_rgb[right_idx], raw_rgb[right_idx + 1], raw_rgb[right_idx + 2]
            self.assertGreater(lg, lr + 50, f"Expected green left court sideline inside COURT_FIT, got RGB({lr},{lg},{lb})")
            self.assertGreater(rr, rg + 50, f"Expected red right court sideline inside COURT_FIT, got RGB({rr},{rg},{rb})")

    def test_badminton_smart_track_real_ffmpeg_9x16_closeup_pans_left_to_right_without_letterbox(self) -> None:
        import shutil
        import subprocess
        from sports_shorts.media.probe import MediaProbe

        ffmpeg_path = shutil.which("ffmpeg")
        ffprobe_path = shutil.which("ffprobe")
        if not ffmpeg_path or not ffprobe_path:
            self.skipTest("FFmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            src_mp4 = root / "badminton_pan_rally.mp4"
            # 3.0s 960x540 animated badminton court video:
            # - Dark-red court floor (#7f1d1d)
            # - Top flashing LED sponsor bar (y=105..175, strobe every 0.2s) -> MUST be ignored by ROI!
            # - t=0.0..1.5s: green player lunging/moving on LEFT court (x ~ 250..320, y=240..370)
            # - t=1.5..3.0s: yellow player lunging/moving on RIGHT court (x ~ 620..690, y=240..370)
            # - White shuttle dot (12x10) flying from left court to right court across net
            filter_complex = (
                "[0:v][1:v]overlay=x='255+40*sin(t*7)':y='250+20*cos(t*9)':enable='lt(t,1.5)'[v1];"
                "[v1][2:v]overlay=x='615+40*sin(t*7)':y='250+20*cos(t*9)':enable='gte(t,1.5)'[v2];"
                "[v2][3:v]overlay=x='if(lt(t,1.5),270+30*sin(t*8),640+30*sin(t*8))':y=155[v3];"
                "[v3][4:v]overlay=x=540:y=110:enable='lt(mod(t,0.4),0.2)'[vout]"
            )
            subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#7f1d1d:s=960x540:r=24:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#22c55e:s=84x126:r=24:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#eab308:s=84x126:r=24:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#ffffff:s=12x10:r=24:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#f8fafc:s=360x64:r=24:d=3.0",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=44100:cl=mono",
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[vout]",
                    "-map",
                    "5:a",
                    "-t",
                    "3.0",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(src_mp4),
                ],
                check=True,
                capture_output=True,
            )
            meta = MediaProbe(ffprobe_path=ffprobe_path).inspect(src_mp4)
            source = MediaSource(
                source_id="src-pan",
                source_type=SourceType.LOCAL_FILE,
                display_name=src_mp4.name,
                local_path=str(src_mp4),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                metadata=meta,
            )
            cand = replace(_candidate(0, 2_800, Sport.BADMINTON), source_id="src-pan")
            comp_cfg = apply_policy_defaults(CompositionConfig(aspect_ratio=AspectRatio.VERTICAL), Sport.BADMINTON)
            self.assertIs(comp_cfg.framing_mode, FramingMode.SMART_TRACK)
            self.assertIs(comp_cfg.low_confidence_fallback, FallbackBehavior.CENTER_CROP)
            render_cfg = RenderConfig(output_directory=root / "exports", composition=comp_cfg)
            service = CompositionService()
            planned = service.prepare(source, plan_compositions(source, [cand], render_cfg), comp_cfg, Sport.BADMINTON)
            transform = planned[0].output_profile["segment_transforms"][0]
            # Must be FULL-SCREEN 9:16 close-up crop (NO letterbox blur!)
            self.assertEqual(transform["mode"], "crop")
            self.assertFalse(transform["tracking_fallback"])
            _, box_left = evaluate_transform_at(transform, 700)
            _, box_right = evaluate_transform_at(transform, 2_300)
            self.assertIsNotNone(box_left)
            self.assertIsNotNone(box_right)
            self.assertLess(box_left.x + box_left.width / 2, 960 * 0.44)
            self.assertGreater(box_right.x + box_right.width / 2, 960 * 0.56)
            self.assertLessEqual(box_right.x + box_right.width / 2, 960 * 0.60)

            artifacts = FfmpegRenderer(ffmpeg_path=ffmpeg_path).render(source, planned, render_cfg)
            out_mp4 = artifacts[0].file_path
            probed = MediaProbe(ffprobe_path=ffprobe_path).inspect(out_mp4)
            self.assertEqual((probed.width, probed.height), (1080, 1920))

            # Verify exported pixels at t=0.7s contain the green left player & at t=2.3s contain the yellow right player
            def sample_center_rgb(sec: float) -> tuple[int, int, int]:
                raw = subprocess.run(
                    [
                        ffmpeg_path,
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-ss",
                        f"{sec:.2f}",
                        "-i",
                        str(out_mp4),
                        "-frames:v",
                        "1",
                        "-f",
                        "rawvideo",
                        "-pix_fmt",
                        "rgb24",
                        "-",
                    ],
                    check=True,
                    capture_output=True,
                ).stdout
                best_green = 0
                best_yellow = 0
                for y in range(850, 1450, 20):
                    for x in range(150, 930, 20):
                        i = (y * 1080 + x) * 3
                        r, g, b = raw[i], raw[i + 1], raw[i + 2]
                        best_green = max(best_green, g - r)
                        best_yellow = max(best_yellow, min(r, g) - b)
                return best_green, best_yellow, len(raw)

            g_left, _, sz1 = sample_center_rgb(0.75)
            _, y_right, sz2 = sample_center_rgb(2.30)
            self.assertEqual(sz1, 1080 * 1920 * 3)
            self.assertEqual(sz2, 1080 * 1920 * 3)
            self.assertGreater(g_left, 60, "Expected 9:16 Smart Track crop to follow LEFT green player")
            self.assertGreater(y_right, 90, "Expected 9:16 Smart Track crop to follow RIGHT yellow player")


if __name__ == "__main__":
    unittest.main()
