"""Tests for Shorts retention features: Tight Cut & Loop, Viral Hooks, YT Titles & Upload Schedule."""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile as sf

from sports_shorts.clips.models import OutputMode, RenderConfig
from sports_shorts.clips.player_market import (
    PLAYER_MARKET_CATALOG,
    classify_matchup_market,
    suggest_next_matchups,
)
from sports_shorts.clips.publish_planner import (
    PublishCandidateItem,
    build_publish_schedule,
    merge_and_save_publish_schedule,
)
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.clips.service import ClipGenerationService
from sports_shorts.editing.text_presets import HOOK_TEMPLATE_CHOICES, build_viral_hook_overlays
from sports_shorts.highlights.models import CandidateStatus, HighlightCandidate, Sport
from sports_shorts.media.models import AuthorizationStatus, ImportStatus, MediaMetadata, MediaSource, SourceType
from sports_shorts.media.probe import MediaProbe
from sports_shorts.projects.project_service import ProjectService
from sports_shorts.rally_hud.config import RallyHudConfig
from sports_shorts.rally_hud.hook_generator import (
    YouTubeMetadataPack,
    extract_rally_telemetry,
    generate_youtube_metadata_pack,
    parse_matchup_context,
)
from sports_shorts.rally_hud.models import HitDebugEntry, RallyHitMetadata
from sports_shorts.rally_hud.service import process_standalone_rally_video
from sports_shorts.rally_hud.smash_sfx import render_smash_sfx_track_wav, select_smash_timestamps
from sports_shorts.rally_hud.trim_optimizer import compute_tight_trim_bounds
from sports_shorts.styles.registry import StyleRegistry


def _make_rally_video_with_dead_air(
    root: Path,
    ffmpeg_path: str,
    *,
    filename: str = "Denmark Open 2025 Viktor Axelsen DEN 1 vs. Shi Yu Qi CHN 4.mp4",
    duration_s: float = 8.0,
    hit_times: tuple[float, ...] = (2.50, 3.20, 3.90, 4.60, 5.20),
) -> Path:
    sr = 22_050
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    y = (0.06 * np.sin(2.0 * math.pi * 220.0 * t)).astype(np.float32)
    rng = np.random.default_rng(7)
    for ht in hit_times:
        blen = int(round(0.030 * sr))
        start = int(round(ht * sr))
        bt = np.arange(blen, dtype=np.float32) / float(sr)
        decay = np.exp(-bt / 0.0055).astype(np.float32)
        crack = (
            0.55 * np.sin(2.0 * math.pi * 2900.0 * bt)
            + 0.45 * np.sin(2.0 * math.pi * 4300.0 * bt)
            + 0.20 * rng.normal(0.0, 1.0, size=blen).astype(np.float32)
        )
        y[start : start + blen] += 0.82 * crack * decay
    wav_path = root / "rally_dead_air.wav"
    sf.write(str(wav_path), np.clip(y, -0.98, 0.98), sr, subtype="PCM_16")
    mp4_path = root / filename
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
            f"color=c=0x16213E:s=540x960:r=30:d={duration_s}",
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
            str(mp4_path),
        ],
        check=True,
    )
    return mp4_path


class ShortsRetentionUnitTests(unittest.TestCase):
    def test_tight_trim_removes_pre_serve_and_post_point_dead_air(self) -> None:
        hits = (4.50, 6.40, 8.10, 10.20, 15.00, 28.00)
        entries = tuple(
            HitDebugEntry(
                hit_number=i + 1,
                timestamp_s=h,
                gap_from_prev_s=(round(h - hits[i - 1], 3) if i > 0 else None),
                onset_strength=0.75,
            )
            for i, h in enumerate(hits)
        )
        res = compute_tight_trim_bounds(
            10_000,
            43_200,  # 33.2s segment (4.5s pre-serve dead air, 5.2s post-point tail)
            hits,
            entries=entries,
            lead_in_ms=500,
            floor_tail_ms=750,
            min_duration_ms=2_000,
        )
        self.assertTrue(res.applied)
        self.assertEqual(res.trimmed_start_ms, 14_000)  # 10000 + (4500 - 500)
        self.assertEqual(res.trimmed_end_ms, 38_750)    # 10000 + (28000 + 750)
        self.assertEqual(res.trimmed_start_delta_ms, 4_000)
        self.assertEqual(res.trimmed_end_delta_ms, 4_450)
        self.assertAlmostEqual(res.adjusted_hit_timestamps[0], 0.50, delta=0.01)
        self.assertAlmostEqual(res.adjusted_hit_timestamps[-1], 24.00, delta=0.01)
        self.assertEqual(len(res.adjusted_entries), len(hits))

        # Fewer than 2 hits must safely keep original bounds
        safe = compute_tight_trim_bounds(10_000, 20_000, (3.2,))
        self.assertFalse(safe.applied)
        self.assertEqual((safe.trimmed_start_ms, safe.trimmed_end_ms), (10_000, 20_000))

    def test_hook_generator_parses_matchup_telemetry_and_rotates_titles(self) -> None:
        ctx = parse_matchup_context(
            "Kumamoto Masters Japan 2023 Viktor Axelsen DEN 1 vs. Shi Yu Qi CHN 4 F (1).mp4"
        )
        self.assertEqual(ctx.tournament, "Kumamoto Masters Japan 2023")
        self.assertEqual(ctx.player_a, "Viktor Axelsen")
        self.assertEqual(ctx.player_b, "Shi Yu Qi")
        self.assertEqual(ctx.matchup_key, "shi yu qi vs viktor axelsen")

        # Never fabricates player names for generic self-recorded clips
        generic = parse_matchup_context("club_training_session_04.mp4")
        self.assertEqual(generic.player_a, "")
        self.assertEqual(generic.player_b, "")
        self.assertEqual(generic.matchup_display, "")

        # Lightning rally telemetry
        fast_hits = (0.50, 0.82, 1.13, 1.44, 1.76, 2.50, 3.20, 4.00, 4.70)
        meta = RallyHitMetadata(video_id="short_001", duration=5.5, total_hits=len(fast_hits), hit_timestamps=fast_hits)
        tel = extract_rally_telemetry(meta, hit_strengths=(0.4, 0.5, 0.6, 0.7, 0.8, 0.5, 0.6, 0.7, 0.92))
        self.assertEqual(tel.rally_archetype, "lightning")
        self.assertGreaterEqual(tel.fastest_burst_hits, 5)
        self.assertLessEqual(tel.fastest_burst_gap_s or 1.0, 0.35)

        packs = [
            generate_youtube_metadata_pack(
                f"short_{idx + 1:03d}.mp4",
                meta,
                hit_strengths=(0.4, 0.5, 0.6, 0.7, 0.8, 0.5, 0.6, 0.7, 0.92),
                source_display_name="Kumamoto Masters Japan 2023 Viktor Axelsen DEN 1 vs. Shi Yu Qi CHN 4.mp4",
                clip_index=idx,
            )
            for idx in range(4)
        ]
        # Distinct rotated hook styles and curiosity-first titles <= 100 chars with player names preserved
        self.assertEqual(len({p.hook_style_id for p in packs}), 4)
        self.assertEqual(len({p.primary_title for p in packs[:3]}), 3)
        for p in packs:
            self.assertLessEqual(len(p.primary_title), 100)
            self.assertIn("Viktor Axelsen", p.primary_title)
            self.assertNotIn("EP.", p.primary_title)

        with tempfile.TemporaryDirectory() as tmp:
            fake_mp4 = Path(tmp) / "short_001.mp4"
            txt_p, json_p = packs[0].save_sidecars(fake_mp4)
            self.assertTrue(txt_p.is_file())
            self.assertTrue(json_p.is_file())
            reloaded = YouTubeMetadataPack.load_for_video(fake_mp4)
            self.assertEqual(reloaded, packs[0])

    def test_viral_hook_overlay_templates_are_snappy_and_clear_of_bottom_counter(self) -> None:
        self.assertEqual(len(HOOK_TEMPLATE_CHOICES), 4)
        for hook_id, _label in HOOK_TEMPLATE_CHOICES:
            layers = build_viral_hook_overlays(
                hook_id,
                headline="26-SHOT RALLY 🔥",
                subtitle="Viktor Axelsen vs Shi Yu Qi",
                tournament="Denmark Open 2025",
                clip_duration_ms=20_000,
            )
            self.assertGreaterEqual(len(layers), 2)
            for layer in layers:
                self.assertLessEqual(layer.timeline_end_ms, 3_000)
                self.assertLessEqual(layer.anchor_y or 0.0, 0.32)

    def test_publish_planner_spaces_uploads_interleaves_matchups_and_flags_streaks(self) -> None:
        mixed = [
            PublishCandidateItem("s1.mp4", "axelsen vs shi", "Viktor Axelsen vs Shi Yu Qi", "shot_count_hook", "T1", 22.0, 24),
            PublishCandidateItem("s2.mp4", "axelsen vs shi", "Viktor Axelsen vs Shi Yu Qi", "climax_hook", "T2", 18.0, 19),
            PublishCandidateItem("s3.mp4", "lee vs momota", "Lee Zii Jia vs Kento Momota", "speed_hook", "T3", 15.0, 17),
            PublishCandidateItem("s4.mp4", "an vs chen", "An Se Young vs Chen Yu Fei", "shot_count_hook", "T4", 26.0, 28),
        ]
        plan = build_publish_schedule(mixed, start_from=datetime(2026, 12, 2, 9, 0), max_per_day=2, daily_hours=(11, 19))
        self.assertEqual(len(plan.slots), 4)
        self.assertEqual(plan.diversity_warnings, ())
        # Consecutive slots must never repeat the same matchup
        for prev, nxt in zip(plan.slots, plan.slots[1:]):
            self.assertNotEqual(prev.matchup_key, nxt.matchup_key)
        # Verify >= 8h spacing between slots
        dts = [datetime.strptime(s.publish_at_local, "%Y-%m-%d %H:%M") for s in plan.slots]
        for a, b in zip(dts, dts[1:]):
            self.assertGreaterEqual((b - a).total_seconds() / 3600.0, 8.0)

        # Single-matchup batch of 3+ triggers diversity warning
        same_only = [
            PublishCandidateItem(f"r{i}.mp4", "axelsen vs shi", "Viktor Axelsen vs Shi Yu Qi", "shot_count_hook", f"T{i}", 20.0, 20)
            for i in range(3)
        ]
        warn_plan = build_publish_schedule(same_only, start_from=datetime(2026, 12, 2, 9, 0))
        self.assertTrue(any("same matchup" in w.lower() for w in warn_plan.diversity_warnings))

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            for item in mixed[:2]:
                (out_dir / item.filename).write_bytes(b"mp4")
            p1, (md_p, csv_p, json_p) = merge_and_save_publish_schedule(
                out_dir, mixed[:2], start_from=datetime(2026, 12, 2, 9, 0)
            )
            self.assertEqual(len(p1.slots), 2)
            self.assertTrue(md_p.is_file() and csv_p.is_file() and json_p.is_file())
            # Exporting a second match into the same folder merges & interleaves cleanly
            for item in mixed[2:]:
                (out_dir / item.filename).write_bytes(b"mp4")
            p2, _ = merge_and_save_publish_schedule(
                out_dir, mixed[2:], start_from=datetime(2026, 12, 2, 9, 0)
            )
            self.assertEqual(len(p2.slots), 4)
            for prev, nxt in zip(p2.slots, p2.slots[1:]):
                self.assertNotEqual(prev.matchup_key, nxt.matchup_key)

    def test_shorts_viral_loop_preset_and_dialog_controls(self) -> None:
        registry = StyleRegistry()
        preset = registry.get("shorts_viral_loop")
        self.assertEqual(preset.style_id, "shorts_viral_loop")
        self.assertEqual(preset.pacing.pre_roll_ms, 0)
        self.assertEqual(preset.pacing.post_roll_ms, 0)
        self.assertEqual(preset.slow_motion.frequency_preset.value, "off")

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from sports_shorts.ui.clip_generation_dialog import ClipGenerationDialog
        from sports_shorts.ui.text_overlay_editor_dialog import CreateTextSequenceDialog

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session = ProjectService().create("Viral Loop UI", root / "proj")
            fake_vid = root / "match.mp4"
            fake_vid.write_bytes(b"dummy")
            source = MediaSource(
                source_id="src_ui",
                source_type=SourceType.LOCAL_FILE,
                display_name="match.mp4",
                local_path=str(fake_vid),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-12-02T00:00:00Z",
                sha256="abc",
                metadata=MediaMetadata(
                    duration_ms=10_000,
                    width=1920,
                    height=1080,
                    frame_rate_numerator=30,
                    frame_rate_denominator=1,
                    video_codec="h264",
                    audio_codec="aac",
                    audio_stream_count=1,
                    pixel_format="yuv420p",
                    bit_rate=10_000_000,
                    file_size_bytes=1_000_000,
                    container_format="mp4",
                ),
            )
            cand = HighlightCandidate(
                candidate_id="c1",
                run_id="r1",
                source_id="src_ui",
                start_ms=0,
                end_ms=10_000,
                sport=Sport.BADMINTON,
                overall_score=90.0,
                confidence_label="review aid",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.ACCEPTED,
            )
            dlg = ClipGenerationDialog(session.repository, source, (cand,))
            # Defaults remain OFF
            self.assertFalse(dlg.tight_trim_checkbox.isChecked())
            self.assertFalse(dlg.yt_metadata_checkbox.isChecked())
            self.assertFalse(dlg._rally_hud_config().has_any_feature)

            # Applying Shorts Viral Loop turns on the complete retention bundle
            dlg.apply_style_profile(preset)
            hud_cfg = dlg._rally_hud_config()
            self.assertTrue(hud_cfg.enable_hit_counter)
            self.assertAlmostEqual(hud_cfg.counter_y_ratio, 0.68)
            self.assertEqual(hud_cfg.counter_label_format, "SHOT {count}")
            self.assertTrue(hud_cfg.enable_progress_bar)
            self.assertTrue(hud_cfg.tight_trim_enabled)
            self.assertTrue(hud_cfg.loop_audio_polish)
            self.assertTrue(hud_cfg.enable_smash_sfx)
            self.assertTrue(hud_cfg.export_youtube_metadata)
            self.assertEqual(hud_cfg.publish_max_per_day, 1)
            dlg.best_moment_edit.setText("Insane diving save")
            self.assertEqual(dlg._rally_hud_config().best_moment_note, "Insane diving save")
            dlg.close()

            from sports_shorts.ui.player_market_dialog import PlayerMarketDialog

            mkt_dlg = PlayerMarketDialog(output_directory=root)
            self.assertEqual(mkt_dlg.catalog_table.rowCount(), len(PLAYER_MARKET_CATALOG))
            ws_idx = mkt_dlg.disc_filter_combo.findData("WS")
            mkt_dlg.disc_filter_combo.setCurrentIndex(ws_idx)
            self.assertGreaterEqual(mkt_dlg.catalog_table.rowCount(), 4)
            self.assertLess(mkt_dlg.catalog_table.rowCount(), len(PLAYER_MARKET_CATALOG))
            self.assertEqual(mkt_dlg.suggestions_table.rowCount(), 4)
            mkt_dlg.close()

            seq_dlg = CreateTextSequenceDialog(15_000)
            self.assertEqual(seq_dlg.hook_template_id(), "classic")
            idx = seq_dlg.hook_template_combo.findData("shot_count_hook")
            seq_dlg.hook_template_combo.setCurrentIndex(idx)
            self.assertEqual(seq_dlg.hook_template_id(), "shot_count_hook")
            self.assertAlmostEqual(seq_dlg.hold_spin.value(), 2.6, places=1)
            seq_dlg.close()

    def test_player_market_classification_1_per_day_plan_best_moment_and_smash_sfx(self) -> None:
        # Core / Bridge / Wildcard / Original market classification
        core = classify_matchup_market("Viktor Axelsen vs Shi Yu Qi", "shi yu qi vs viktor axelsen")
        self.assertEqual(core.slot_role, "core")
        self.assertEqual(core.rpm_tier, "High")

        bridge = classify_matchup_market("Viktor Axelsen vs Jonatan Christie", "jonatan christie vs viktor axelsen")
        self.assertEqual(bridge.slot_role, "bridge")

        wildcard = classify_matchup_market("An Se Young vs Akane Yamaguchi", "akane yamaguchi vs an se young")
        self.assertEqual(wildcard.slot_role, "wildcard_test")
        self.assertEqual(wildcard.rpm_tier, "High")

        original = classify_matchup_market("", "club_friendly_match")
        self.assertEqual(original.slot_role, "original")

        sugs = suggest_next_matchups(["shi yu qi vs viktor axelsen"], limit=4)
        self.assertEqual(len(sugs), 4)
        self.assertTrue(any(s.role == "Core Bridge" for s in sugs))

        # Week 1 cadence: 1 Short/day at 19:00 with role/RPM tags and next recommendations in Markdown
        items = [
            PublishCandidateItem("c1.mp4", "shi yu qi vs viktor axelsen", "Viktor Axelsen vs Shi Yu Qi", "shot_count_hook", "T1", 22.0, 24),
            PublishCandidateItem("c2.mp4", "akane yamaguchi vs an se young", "An Se Young vs Akane Yamaguchi", "climax_hook", "T2", 29.0, 36),
        ]
        plan_1d = build_publish_schedule(items, start_from=datetime(2026, 12, 2, 10, 0), max_per_day=1)
        self.assertEqual(plan_1d.daily_hours, (19,))
        self.assertEqual(plan_1d.slots[0].publish_at_local, "2026-12-02 19:00")
        self.assertEqual(plan_1d.slots[1].publish_at_local, "2026-12-03 19:00")
        md_text = plan_1d.format_markdown()
        self.assertIn("Next Recommended Player Tests", md_text)
        self.assertIn("Stayed to watch **>= 72%**", md_text)

        # Week 3 Best Moment title helper
        meta = RallyHitMetadata(video_id="short_001", duration=18.0, total_hits=16, hit_timestamps=tuple(round(0.5 + i * 1.0, 2) for i in range(16)))
        yt_pack = generate_youtube_metadata_pack(
            "short_001.mp4",
            meta,
            source_display_name="Denmark Open 2025 Viktor Axelsen vs Shi Yu Qi.mp4",
            best_moment="Insane diving save",
        )
        self.assertTrue(yt_pack.primary_title.startswith("Insane diving save!"))
        self.assertIn("Viktor Axelsen", yt_pack.primary_title)
        self.assertLessEqual(len(yt_pack.primary_title), 100)
        self.assertEqual(yt_pack.hook_headline, "INSANE DIVING SAVE")

        # Week 2 Procedural Smash SFX selection & WAV synthesis
        smashes = select_smash_timestamps(
            (1.0, 2.0, 4.2, 5.0, 8.1, 11.5),
            (0.45, 0.88, 0.85, 0.94, 0.91, 0.60),
            threshold=0.78,
            max_sfx=3,
            min_spacing_s=2.5,
        )
        # 5.0 (0.94) beats 4.2 (0.85) within 2.5s; 2.0 (0.88) & 8.1 (0.91) kept -> (2.0, 5.0, 8.1)
        self.assertEqual(smashes, (2.0, 5.0, 8.1))
        with tempfile.TemporaryDirectory() as tmp:
            sfx_wav = render_smash_sfx_track_wav(10.0, smashes, Path(tmp) / "smash.wav", gain=0.24)
            self.assertIsNotNone(sfx_wav)
            assert sfx_wav is not None and sfx_wav.is_file()
            data, sr = sf.read(str(sfx_wav), dtype="float32")
            self.assertEqual(sr, 44_100)
            self.assertEqual(data.ndim, 2)
            # Energy right at t=5.0s, silence at t=0.5s
            self.assertLess(float(np.max(np.abs(data[int(0.4 * sr) : int(0.8 * sr)]))), 1e-4)
            self.assertGreater(float(np.max(np.abs(data[int(4.98 * sr) : int(5.08 * sr)]))), 0.10)


class ShortsRetentionFfmpegIntegrationTests(unittest.TestCase):
    def test_tight_trim_loop_and_youtube_pack_end_to_end_standalone_and_in_app(self) -> None:
        ffmpeg_path = shutil.which("ffmpeg")
        if not ffmpeg_path:
            self.skipTest("FFmpeg is not available on PATH.")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_mp4 = _make_rally_video_with_dead_air(root, ffmpeg_path)
            probe = MediaProbe()
            meta = probe.inspect(src_mp4)
            self.assertGreaterEqual(meta.duration_ms, 7_800)

            # 1) Standalone CLI/service with Tight Cut + Loop Audio + Hit Counter + YT Metadata
            out_standalone = root / "tight_standalone.mp4"
            cfg = RallyHudConfig(
                enable_hit_counter=True,
                counter_label_format="SHOT {count}",
                enable_progress_bar=True,
                tight_trim_enabled=True,
                trim_lead_in_ms=500,
                trim_floor_tail_ms=750,
                loop_audio_polish=True,
                enable_smash_sfx=True,
                smash_sfx_threshold=0.40,
                export_youtube_metadata=True,
                best_moment_note="Insane diving save",
                publish_max_per_day=1,
            )
            st_res = process_standalone_rally_video(
                src_mp4,
                output_video=out_standalone,
                config=cfg,
                ffmpeg_path=ffmpeg_path,
            )
            self.assertTrue(out_standalone.is_file())
            st_meta = probe.inspect(out_standalone)
            # 2.5s..5.2s hits -> [2.0s..5.95s] => ~3.95s (trimmed ~4s of dead air from 8.0s!)
            self.assertGreaterEqual(st_meta.duration_ms, 3_500)
            self.assertLessEqual(st_meta.duration_ms, 4_500)
            self.assertIsNotNone(st_res.metadata)
            assert st_res.metadata is not None
            self.assertEqual(st_res.metadata.total_hits, 5)
            self.assertAlmostEqual(st_res.metadata.hit_timestamps[0], 0.50, delta=0.10)
            self.assertTrue((root / "tight_standalone.youtube.txt").is_file())
            self.assertTrue((root / "tight_standalone.youtube.json").is_file())
            self.assertIsNotNone(st_res.youtube_metadata)

            # 2) Full in-app ClipGenerationService with Tight Cut + YT Titles + Upload Schedule
            session = ProjectService().create("Retention Export", root / "proj")
            sha = hashlib.sha256(src_mp4.read_bytes()).hexdigest()
            source = MediaSource(
                source_id="src_ret_1",
                source_type=SourceType.LOCAL_FILE,
                display_name=src_mp4.name,
                local_path=str(src_mp4),
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-12-02T00:00:00Z",
                sha256=sha,
                metadata=meta,
            )
            session.repository.add_source(source)
            cand = HighlightCandidate(
                candidate_id="cand_ret_1",
                run_id="run_ret_1",
                source_id="src_ret_1",
                start_ms=0,
                end_ms=meta.duration_ms,
                sport=Sport.BADMINTON,
                overall_score=92.0,
                confidence_label="review aid",
                evidence=(),
                detector_versions={"test": "1"},
                status=CandidateStatus.ACCEPTED,
            )
            exports_dir = root / "exports"
            render_cfg = RenderConfig(
                output_directory=exports_dir,
                mode=OutputMode.PER_CANDIDATE,
                output_frame_rate=30,
                rally_hud=cfg,
            )
            service = ClipGenerationService(renderer=FfmpegRenderer(ffmpeg_path=ffmpeg_path))
            result = service.generate(session.repository, source, (cand,), render_cfg)
            self.assertEqual(len(result.outputs), 1)
            out_file = result.outputs[0].file_path
            self.assertTrue(out_file.is_file())
            self.assertLessEqual(result.outputs[0].duration_ms, 4_500)
            self.assertGreaterEqual(result.outputs[0].duration_ms, 3_500)
            self.assertTrue((exports_dir / "short_001.hits.json").is_file())
            self.assertTrue((exports_dir / "short_001.youtube.txt").is_file())
            self.assertTrue((exports_dir / "short_001.youtube.json").is_file())
            self.assertTrue((exports_dir / "publish_schedule.md").is_file())
            self.assertTrue((exports_dir / "publish_schedule.csv").is_file())
            self.assertTrue((exports_dir / "publish_schedule.json").is_file())


if __name__ == "__main__":
    unittest.main()
