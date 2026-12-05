"""Unit and real-FFmpeg integration tests for Rally Hit Counter & Progress Bar (Phase 1)."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from sports_shorts.clips.models import ClipSegment, RenderConfig, ShortComposition
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.core.contracts import MappingKind, MediaClock, MediaTime, PiecewiseTimeMapping
from sports_shorts.media.models import AuthorizationStatus, ImportStatus, MediaMetadata, MediaSource, SourceType
from sports_shorts.media.probe import MediaProbe
from sports_shorts.rally_hud.ass_generator import (
    color_for_hit_count,
    compute_hit_counter_position,
    generate_hit_counter_ass,
)
from sports_shorts.rally_hud.audio_analyzer import (
    detect_rally_hits_from_wav,
    remap_source_hits_to_output_timeline,
    sweep_delta_on_wav,
)
from sports_shorts.rally_hud.config import ProgressBarMode, RallyHudConfig, default_config_path
from sports_shorts.rally_hud.models import RallyHitMetadata
from sports_shorts.rally_hud.progress_bar import build_progress_fraction_expr
from sports_shorts.rally_hud.service import process_standalone_rally_video


def _synthesize_badminton_wav(
    path: Path,
    *,
    duration_s: float = 5.0,
    sr: int = 22_050,
    hit_times: tuple[float, ...] = (0.60, 1.30, 2.00, 2.75, 3.45, 4.20),
    echo_offset_s: float | None = 0.10,
) -> Path:
    """Create a deterministic synthetic mono WAV with harmonic venue/voice hum + high-band shuttle hits."""
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    # Continuous low/mid harmonic commentary + venue hum (220 Hz + 440 Hz)
    y = (0.14 * np.sin(2.0 * math.pi * 220.0 * t) + 0.08 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32)

    rng = np.random.default_rng(42)

    def add_hit(hit_t: float, amp: float) -> None:
        burst_len = int(round(0.032 * sr))
        start = int(round(hit_t * sr))
        if start < 0 or start + burst_len >= n:
            return
        bt = np.arange(burst_len, dtype=np.float32) / float(sr)
        decay = np.exp(-bt / 0.006).astype(np.float32)
        # Sharp percussive shuttle crack inside 1500-6000 Hz
        crack = (
            0.55 * np.sin(2.0 * math.pi * 2800.0 * bt)
            + 0.45 * np.sin(2.0 * math.pi * 4100.0 * bt)
            + 0.25 * rng.normal(0.0, 1.0, size=burst_len).astype(np.float32)
        )
        y[start : start + burst_len] += amp * crack * decay

    for idx, ht in enumerate(hit_times):
        add_hit(ht, amp=0.75)
        if echo_offset_s is not None and idx == 1:
            # Echo within min_wait_sec (0.28s) that must NOT be double-counted
            add_hit(ht + echo_offset_s, amp=0.50)

    y = np.clip(y, -0.98, 0.98)
    sf.write(str(path), y, sr, subtype="PCM_16")
    return path


class RallyHudUnitTests(unittest.TestCase):
    def test_default_config_is_disabled_and_validates_schema(self) -> None:
        cfg = RallyHudConfig.load_json(default_config_path())
        self.assertFalse(cfg.enable_hit_counter)
        self.assertFalse(cfg.enable_progress_bar)
        self.assertFalse(cfg.is_enabled)
        self.assertEqual(cfg.sample_rate, 22_050)
        self.assertAlmostEqual(cfg.hpss_margin, 3.0)
        self.assertAlmostEqual(cfg.bandpass_low_hz, 1500.0)
        self.assertAlmostEqual(cfg.bandpass_high_hz, 6000.0)
        self.assertAlmostEqual(cfg.min_wait_sec, 0.28)
        self.assertAlmostEqual(cfg.delta, 0.15)
        self.assertIs(cfg.progress_bar_mode, ProgressBarMode.SMOOTH)

        with self.assertRaises(ValueError):
            RallyHudConfig(bandpass_low_hz=7000.0, bandpass_high_hz=6000.0)
        with self.assertRaises(ValueError):
            RallyHudConfig(color_low_hex="red")
        with self.assertRaises(ValueError):
            RallyHudConfig(counter_y_ratio=0.85)  # violates bottom 25% YouTube Shorts safe zone

    def test_audio_onset_detection_filters_harmonics_and_echoes_and_sweeps_delta(self) -> None:
        expected = (0.60, 1.30, 2.00, 2.75, 3.45, 4.20)
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = _synthesize_badminton_wav(Path(tmp) / "rally.wav", hit_times=expected, echo_offset_s=0.10)
            cfg = RallyHudConfig(enable_hit_counter=True, min_wait_sec=0.28, delta=0.15, hpss_margin=3.0)
            meta, dbg = detect_rally_hits_from_wav(wav_path, video_id="rally_001", config=cfg)

            self.assertEqual(meta.video_id, "rally_001")
            self.assertEqual(meta.total_hits, len(expected))
            for detected, target in zip(meta.hit_timestamps, expected, strict=True):
                self.assertAlmostEqual(detected, target, delta=0.08)

            # Verify JSON contract matches exact specification fields
            json_path = meta.save_json(Path(tmp) / "rally_001.hits.json")
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(set(raw.keys()), {"video_id", "duration", "total_hits", "hit_timestamps"})
            self.assertEqual(raw["total_hits"], len(expected))
            self.assertEqual(RallyHitMetadata.load_json(json_path), meta)
            self.assertIn("Total hits:     6", dbg.format_report())

            # Sweep multiple deltas reusing one HPSS+bandpass pass
            sweep = sweep_delta_on_wav(wav_path, video_id="rally_001", deltas=(0.10, 0.15, 0.40), config=cfg)
            self.assertEqual([d for d, _, _ in sweep], [0.10, 0.15, 0.40])
            self.assertGreaterEqual(sweep[0][1].total_hits, sweep[2][1].total_hits)

    def test_audio_onset_rejects_pre_serve_sibilants_and_post_point_applause(self) -> None:
        """Long speech fricatives/sibilants (90-150ms) and applause (350ms) must not trigger false hits."""
        sr = 22_050
        duration_s = 8.0
        n = int(round(duration_s * sr))
        t = np.arange(n, dtype=np.float32) / float(sr)
        y = (0.10 * np.sin(2.0 * math.pi * 240.0 * t)).astype(np.float32)
        rng = np.random.default_rng(123)

        # Add pre-serve commentator sibilants (100-150ms wideband 2-5kHz friction bursts)
        for sib_t, sib_dur in ((0.35, 0.11), (1.10, 0.14), (1.95, 0.12)):
            blen = int(round(sib_dur * sr))
            start = int(round(sib_t * sr))
            bt = np.arange(blen, dtype=np.float32) / float(sr)
            env = np.hanning(blen).astype(np.float32)
            sib = (
                0.35 * rng.normal(0.0, 1.0, size=blen).astype(np.float32)
                + 0.25 * np.sin(2.0 * math.pi * 3400.0 * bt)
            )
            y[start : start + blen] += 0.45 * sib * env

        # Add 4 crisp shuttle-racket impulses (~20ms sharp decay)
        expected_hits = (3.20, 4.10, 5.05, 5.90)
        for ht in expected_hits:
            blen = int(round(0.030 * sr))
            start = int(round(ht * sr))
            bt = np.arange(blen, dtype=np.float32) / float(sr)
            decay = np.exp(-bt / 0.0055).astype(np.float32)
            crack = (
                0.55 * np.sin(2.0 * math.pi * 2900.0 * bt)
                + 0.45 * np.sin(2.0 * math.pi * 4300.0 * bt)
                + 0.25 * rng.normal(0.0, 1.0, size=blen).astype(np.float32)
            )
            y[start : start + blen] += 0.80 * crack * decay

        # Add post-point crowd applause (350ms sustained burst)
        appl_len = int(round(0.35 * sr))
        appl_start = int(round(6.80 * sr))
        appl_env = np.hanning(appl_len).astype(np.float32)
        y[appl_start : appl_start + appl_len] += (
            0.35 * rng.normal(0.0, 1.0, size=appl_len).astype(np.float32) * appl_env
        )

        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "commentary_rally.wav"
            sf.write(str(wav_path), np.clip(y, -0.98, 0.98), sr, subtype="PCM_16")
            cfg = RallyHudConfig(enable_hit_counter=True, min_wait_sec=0.28, delta=0.15)
            meta, _dbg = detect_rally_hits_from_wav(wav_path, video_id="commentary_rally", config=cfg)

            self.assertEqual(meta.total_hits, len(expected_hits))
            self.assertTrue(all(ts >= 3.0 for ts in meta.hit_timestamps))
            self.assertTrue(all(ts <= 6.2 for ts in meta.hit_timestamps))
            for detected, target in zip(meta.hit_timestamps, expected_hits, strict=True):
                self.assertAlmostEqual(detected, target, delta=0.08)

    def test_ass_generator_time_aware_intro_dodging_and_bottom_default(self) -> None:
        # Upper intro stack (0.2s..4.7s) + lower-third series tag (Y=80%, 1506..1566px)
        intro_timed = (
            (153, 225, 774, 106, 0.20, 4.70),
            (79, 281, 922, 152, 0.55, 4.70),
            (48, 439, 984, 152, 1.25, 4.70),
            (86, 1506, 908, 60, 1.60, 4.70),
        )

        # Default bottom safe zone (counter_y_ratio=0.68 -> y=1306 on 1080x1920):
        # Zero overlap with upper intro OR bottom Y=80% tag, stays cleanly above YT Shorts bottom 25% UI
        cfg_bottom = RallyHudConfig(enable_hit_counter=True)
        self.assertAlmostEqual(cfg_bottom.counter_y_ratio, 0.68)
        meta_early = RallyHitMetadata(video_id="early", duration=20.0, total_hits=2, hit_timestamps=(2.00, 5.20))
        ass_bottom = generate_hit_counter_ass(
            meta_early, cfg_bottom, output_width=1080, output_height=1920, timed_protected_rects=intro_timed
        )
        self.assertIn("Dialogue: 0,0:00:02.00,0:00:05.20,HitCounter,,0,0,0,,{\\an8\\pos(540,1306)", ass_bottom)
        self.assertIn("Dialogue: 0,0:00:05.20,0:00:20.00,HitCounter,,0,0,0,,{\\an8\\pos(540,1306)", ass_bottom)

        # Bottom counter dodges cleanly ABOVE an overlapping lower caption box at y=1290..1400
        bx, by = compute_hit_counter_position(
            1080, 1920, cfg_bottom, protected_rects=((120, 1290, 840, 110),)
        )
        self.assertEqual(bx, 540)
        self.assertLess(by, 1290 - 100)

        # Top mode (counter_y_ratio=0.13) retains time-aware dodging for fading & opaque intro cards
        cfg_top = RallyHudConfig(enable_hit_counter=True, counter_y_ratio=0.13)
        meta_tail = RallyHitMetadata(video_id="tail", duration=20.0, total_hits=3, hit_timestamps=(4.50, 6.40, 8.20))
        ass_tail = generate_hit_counter_ass(
            meta_tail, cfg_top, output_width=1080, output_height=1920, timed_protected_rects=intro_timed
        )
        self.assertIn("Dialogue: 0,0:00:04.70,0:00:06.40,HitCounter,,0,0,0,,{\\an8\\pos(540,250)", ass_tail)
        self.assertIn("Dialogue: 0,0:00:06.40,0:00:08.20,HitCounter,,0,0,0,,{\\an8\\pos(540,250)", ass_tail)

        ass_early = generate_hit_counter_ass(
            meta_early, cfg_top, output_width=1080, output_height=1920, timed_protected_rects=intro_timed
        )
        self.assertIn("Dialogue: 0,0:00:02.00,0:00:05.20,HitCounter,,0,0,0,,{\\an8\\pos(540,615)", ass_early)
        self.assertIn("Dialogue: 0,0:00:05.20,0:00:20.00,HitCounter,,0,0,0,,{\\an8\\pos(540,250)", ass_early)

        # Persistent full-clip upper banner (>= 40% of hit span) keeps top counter steadily dodged
        persistent = ((200, 180, 680, 140, 0.0, 20.0),)
        ass_perm = generate_hit_counter_ass(
            meta_early, cfg_top, output_width=1080, output_height=1920, timed_protected_rects=persistent
        )
        self.assertIn("\\pos(540,344)", ass_perm)
        self.assertNotIn("\\pos(540,250)", ass_perm)

    def test_silent_wav_returns_zero_hits_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "silent.wav"
            sf.write(str(wav_path), np.zeros(22_050 * 2, dtype=np.float32), 22_050, subtype="PCM_16")
            meta, dbg = detect_rally_hits_from_wav(wav_path, video_id="silent_001")
            self.assertEqual(meta.total_hits, 0)
            self.assertEqual(meta.hit_timestamps, ())
            self.assertTrue(any("silent" in w.lower() for w in dbg.warnings))

    def test_ass_generator_heat_colors_pop_animation_and_safe_zone_dodge(self) -> None:
        hits = tuple(round(0.5 + idx * 0.4, 3) for idx in range(32))
        meta = RallyHitMetadata(video_id="long_rally", duration=15.0, total_hits=32, hit_timestamps=hits)
        cfg = RallyHudConfig(enable_hit_counter=True)

        self.assertEqual(color_for_hit_count(1, cfg), "#FFFFFF")
        self.assertEqual(color_for_hit_count(14, cfg), "#FFFFFF")
        self.assertEqual(color_for_hit_count(15, cfg), "#FFAE00")
        self.assertEqual(color_for_hit_count(29, cfg), "#FFAE00")
        self.assertEqual(color_for_hit_count(30, cfg), "#FF2A2A")

        # Simulate a top-center scoreboard at y=180..320 when counter is placed at top
        pos_x, pos_y = compute_hit_counter_position(
            1080, 1920, RallyHudConfig(enable_hit_counter=True, counter_y_ratio=0.13), protected_rects=((300, 180, 480, 140),)
        )
        self.assertLessEqual(pos_x, int(1080 * 0.78))
        self.assertLess(pos_y, int(1920 * 0.70))
        self.assertGreaterEqual(pos_y, 320)

        ass_text = generate_hit_counter_ass(meta, cfg, output_width=1080, output_height=1920)
        self.assertIn("[Script Info]", ass_text)
        self.assertIn("PlayResX: 1080", ass_text)
        self.assertIn("PlayResY: 1920", ass_text)
        self.assertIn(r"\fscx125\fscy125\t(0,100,\fscx100\fscy100)", ass_text)
        self.assertIn(r"\1c&HFFFFFF&", ass_text)  # hits 1-14 white
        self.assertIn(r"\1c&H00AEFF&", ass_text)  # hits 15-29 gold/orange (BGR)
        self.assertIn(r"\1c&H2A2AFF&", ass_text)  # hits >=30 red (BGR)
        self.assertIn("HITS: 32", ass_text)

    def test_piecewise_time_remapping_aligns_hits_under_slowmo_and_freeze(self) -> None:
        # Source 10s..12s (normal 1x -> output 0s..2s), freeze 1s (output 2s..3s), source 12s..14s (0.5x -> output 3s..7s)
        pw_map = (
            PiecewiseTimeMapping(
                segment_id="seg_1",
                source_id="src_1",
                source_in=MediaTime.from_ms(10_000, clock=MediaClock.SOURCE_VIDEO),
                source_out=MediaTime.from_ms(12_000, clock=MediaClock.SOURCE_VIDEO),
                composition_in=MediaTime.from_ms(0, clock=MediaClock.COMPOSITION),
                composition_out=MediaTime.from_ms(2_000, clock=MediaClock.COMPOSITION),
                output_in=MediaTime.from_ms(0, clock=MediaClock.OUTPUT),
                output_out=MediaTime.from_ms(2_000, clock=MediaClock.OUTPUT),
                speed_factor=1.0,
                mapping_kind=MappingKind.LINEAR,
            ),
            PiecewiseTimeMapping(
                segment_id="seg_freeze",
                source_id="src_1",
                source_in=MediaTime.from_ms(12_000, clock=MediaClock.SOURCE_VIDEO),
                source_out=MediaTime.from_ms(12_000, clock=MediaClock.SOURCE_VIDEO),
                composition_in=MediaTime.from_ms(2_000, clock=MediaClock.COMPOSITION),
                composition_out=MediaTime.from_ms(2_000, clock=MediaClock.COMPOSITION),
                output_in=MediaTime.from_ms(2_000, clock=MediaClock.OUTPUT),
                output_out=MediaTime.from_ms(3_000, clock=MediaClock.OUTPUT),
                speed_factor=0.0,
                mapping_kind=MappingKind.FREEZE_HOLD,
            ),
            PiecewiseTimeMapping(
                segment_id="seg_slow",
                source_id="src_1",
                source_in=MediaTime.from_ms(12_000, clock=MediaClock.SOURCE_VIDEO),
                source_out=MediaTime.from_ms(14_000, clock=MediaClock.SOURCE_VIDEO),
                composition_in=MediaTime.from_ms(2_000, clock=MediaClock.COMPOSITION),
                composition_out=MediaTime.from_ms(4_000, clock=MediaClock.COMPOSITION),
                output_in=MediaTime.from_ms(3_000, clock=MediaClock.OUTPUT),
                output_out=MediaTime.from_ms(7_000, clock=MediaClock.OUTPUT),
                speed_factor=0.5,
                mapping_kind=MappingKind.SPEED_RAMP,
            ),
        )
        # Source hit at 11.0s -> output 1.0s; source hit at 13.0s (midway in 0.5x slice) -> output 5.0s
        remapped = remap_source_hits_to_output_timeline((11.0, 13.0), pw_map, final_duration_s=7.0)
        self.assertEqual(remapped, (1.0, 5.0))

        step_expr = build_progress_fraction_expr(7.0, ProgressBarMode.STEPPED, remapped)
        self.assertIn("if(lt(t\\,", step_expr)


class RallyHudFfmpegIntegrationTests(unittest.TestCase):
    def test_standalone_analyze_and_real_ffmpeg_render_smooth_and_stepped(self) -> None:
        ffmpeg_path = shutil.which("ffmpeg")
        if not ffmpeg_path:
            self.skipTest("FFmpeg is not available on PATH.")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav_path = _synthesize_badminton_wav(
                root / "src_audio.wav",
                duration_s=4.0,
                hit_times=(0.60, 1.40, 2.20, 3.00),
                echo_offset_s=0.10,
            )
            rally_mp4 = root / "rally_sample.mp4"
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
                    "color=c=0x101828:s=540x960:r=30:d=4",
                    "-i",
                    str(wav_path),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-shortest",
                    str(rally_mp4),
                ],
                check=True,
            )

            debug_dir = root / "debug"
            cfg_smooth = RallyHudConfig(
                enable_hit_counter=True,
                enable_progress_bar=True,
                progress_bar_mode=ProgressBarMode.SMOOTH,
                progress_bar_height_px=12,
                progress_bar_margin_x_px=0,
                progress_bar_y_ratio=0.05,
                progress_bar_fill_hex="#FFD60A",
            )

            # 1) Analyze-only pass with debug artifacts & delta sweep
            an_res = process_standalone_rally_video(
                rally_mp4,
                config=cfg_smooth,
                analyze_only=True,
                debug_dir=debug_dir,
                write_click_track=True,
                sweep_deltas=(0.10, 0.15, 0.25),
            )
            self.assertIsNone(an_res.output_path)
            self.assertIsNotNone(an_res.metadata)
            assert an_res.metadata is not None
            self.assertEqual(an_res.metadata.total_hits, 4)
            self.assertTrue((debug_dir / "rally_sample.hits.json").is_file())
            self.assertTrue((debug_dir / "rally_sample.debug.txt").is_file())
            self.assertTrue((debug_dir / "rally_sample.delta_sweep.txt").is_file())
            self.assertTrue((debug_dir / "rally_sample.clicks.wav").is_file())

            # 2) Render smooth mode reusing the intermediate JSON (no re-analysis)
            smooth_mp4 = root / "rally_smooth.mp4"
            res_smooth = process_standalone_rally_video(
                rally_mp4,
                output_video=smooth_mp4,
                config=cfg_smooth,
                hits_json_path=an_res.json_path,
                debug_dir=debug_dir,
            )
            self.assertTrue(smooth_mp4.is_file())
            self.assertTrue((debug_dir / "rally_sample.hits.ass").is_file())
            probe_smooth = MediaProbe().inspect(smooth_mp4)
            self.assertEqual((probe_smooth.width, probe_smooth.height), (540, 960))
            self.assertGreater(probe_smooth.audio_stream_count, 0)

            # Verify progress bar pixels actually grow dynamically from t=0.8s to t=3.2s
            bar_y = int(round(960 * 0.05)) + 3

            def lit_yellow_pixels(video: Path, ts: float) -> int:
                raw = subprocess.check_output(
                    [
                        ffmpeg_path,
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-ss",
                        f"{ts:.2f}",
                        "-i",
                        str(video),
                        "-frames:v",
                        "1",
                        "-f",
                        "rawvideo",
                        "-pix_fmt",
                        "rgb24",
                        "-",
                    ]
                )
                row = raw[bar_y * 540 * 3 : (bar_y + 1) * 540 * 3]
                return sum(1 for x in range(540) if row[x * 3] > 180 and row[x * 3 + 1] > 150)

            early_px = lit_yellow_pixels(smooth_mp4, 0.80)
            late_px = lit_yellow_pixels(smooth_mp4, 3.20)
            self.assertGreater(early_px, 40)
            self.assertGreater(late_px, early_px + 200)

            # 3) Render stepped mode reusing JSON
            stepped_mp4 = root / "rally_stepped.mp4"
            cfg_stepped = RallyHudConfig(
                enable_hit_counter=True,
                enable_progress_bar=True,
                progress_bar_mode=ProgressBarMode.STEPPED,
            )
            process_standalone_rally_video(
                rally_mp4,
                output_video=stepped_mp4,
                config=cfg_stepped,
                hits_json_path=an_res.json_path,
            )
            self.assertTrue(stepped_mp4.is_file())
            self.assertGreater(stepped_mp4.stat().st_size, 10_000)

    def test_in_app_renderer_default_off_unchanged_and_opt_in_exports_hud_and_json(self) -> None:
        ffmpeg_path = shutil.which("ffmpeg")
        if not ffmpeg_path:
            self.skipTest("FFmpeg is not available on PATH.")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav_path = _synthesize_badminton_wav(root / "a.wav", duration_s=3.0, hit_times=(0.50, 1.30, 2.10))
            src_mp4 = root / "match.mp4"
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
                    "color=c=0x1E293B:s=540x960:r=30:d=3",
                    "-i",
                    str(wav_path),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-shortest",
                    str(src_mp4),
                ],
                check=True,
            )
            meta = MediaProbe().inspect(src_mp4)
            source = MediaSource(
                source_id="src_1",
                source_type=SourceType.LOCAL_FILE,
                display_name="match.mp4",
                local_path=str(src_mp4),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-12-01T00:00:00Z",
                sha256="dummy",
                metadata=meta,
            )
            comp = ShortComposition(
                composition_id="comp_1",
                title="Short 001",
                segments=(
                    ClipSegment(
                        source_id="src_1",
                        source_start_ms=0,
                        source_end_ms=3_000,
                        output_order=0,
                        linked_candidate_id="cand_1",
                    ),
                ),
                target_duration_ms=3_000,
                output_profile={"width": 540, "height": 960},
                output_order=0,
            )

            # Default OFF: build_command must not touch the filter graph
            default_cmd = FfmpegRenderer.build_command(
                ffmpeg_path, src_mp4, comp, True, 30, root / "default.mp4"
            )
            joined_default = " ".join(default_cmd)
            self.assertNotIn("ass=", joined_default)
            self.assertNotIn("rhud_", joined_default)

            # Opt-in ON: exports MP4 + intermediate .hits.json
            exports = root / "exports"
            cfg = RenderConfig(
                output_directory=exports,
                output_frame_rate=30,
                rally_hud=RallyHudConfig(enable_hit_counter=True, enable_progress_bar=True),
            )
            renderer = FfmpegRenderer(ffmpeg_path=ffmpeg_path)
            artifacts = renderer.render(source, (comp,), cfg)
            self.assertEqual(len(artifacts), 1)
            self.assertTrue(artifacts[0].file_path.is_file())
            self.assertTrue((exports / "short_001.hits.json").is_file())
            saved_hits = RallyHitMetadata.load_json(exports / "short_001.hits.json")
            self.assertEqual(saved_hits.total_hits, 3)


if __name__ == "__main__":
    unittest.main()
