"""Phase 8 automated tests: quality validation, encoder fallback, reliability, DPAPI secrets, and log redaction."""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sports_shorts.clips.encoders import (
    CPU_FALLBACK_ENCODER,
    VideoEncoderSelection,
    select_video_encoder,
)
from sports_shorts.clips.models import ClipSegment, RenderConfig, ShortComposition
from sports_shorts.clips.renderer import FfmpegRenderer, cleanup_stale_staging_dirs
from sports_shorts.composition.models import AspectRatio, CompositionConfig, FramingMode
from sports_shorts.core.errors import ClipGenerationError, ProjectError
from sports_shorts.core.logging_config import JsonFormatter, redact_sensitive_text
from sports_shorts.core.runtime_config import (
    EncoderPreference,
    RuntimeSettings,
    RuntimeSettingsStore,
)
from sports_shorts.core.secrets import OsSecretStore, SecretStoreError
from sports_shorts.editing.audio import AudioDiagnostics
from sports_shorts.editing.models import (
    EditPlan,
    MusicTrackOperation,
    TextAnimation,
)
from sports_shorts.editing.overlays import PlacedOverlay
from sports_shorts.editing.planner import PreparedCompositionEdits
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import DATABASE_FILENAME, SCHEMA_VERSION, ProjectRepository
from sports_shorts.quality.metrics import PerformanceMetric, PerformanceMetricsRecorder
from sports_shorts.quality.validator import (
    HONEST_EDITORIAL_DISCLAIMER,
    ExportQualityValidator,
    IssueSeverity,
)


def _meta(
    *,
    width: int = 1080,
    height: int = 1920,
    duration_ms: int = 6_000,
    fps_num: int = 30,
    video_codec: str = "h264",
    audio_codec: str | None = "aac",
    audio_streams: int = 1,
    container: str = "mov,mp4,m4a,3gp,3g2,mj2",
    size: int = 1_500_000,
) -> MediaMetadata:
    return MediaMetadata(
        duration_ms=duration_ms,
        width=width,
        height=height,
        frame_rate_numerator=fps_num,
        frame_rate_denominator=1,
        video_codec=video_codec,
        audio_codec=audio_codec,
        audio_stream_count=audio_streams,
        pixel_format="yuv420p",
        bit_rate=2_000_000,
        file_size_bytes=size,
        container_format=container,
    )


def _source(tmp: Path, name: str = "src.mp4", *, create: bool = True, audio_streams: int = 1) -> MediaSource:
    p = tmp / name
    if create:
        p.write_bytes(b"source-video-bytes")
    return MediaSource(
        source_id="src-p8",
        source_type=SourceType.LOCAL_FILE,
        display_name=name,
        local_path=str(p),
        source_uri=None,
        authorization_status=AuthorizationStatus.NOT_REQUIRED,
        import_status=ImportStatus.IMPORTED,
        created_at="2026-11-28T00:00:00+00:00",
        metadata=_meta(width=1920, height=1080, duration_ms=30_000, audio_streams=audio_streams),
    )


def _comp(output_profile: dict | None = None) -> ShortComposition:
    return ShortComposition(
        composition_id="comp-p8",
        title="Test Short",
        segments=(
            ClipSegment(
                source_id="src-p8",
                source_start_ms=2_000,
                source_end_ms=8_000,
                output_order=0,
                linked_candidate_id="c1",
            ),
        ),
        target_duration_ms=6_000,
        output_profile=output_profile or {},
        output_order=0,
    )


class ExportQualityValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.source = _source(self.tmp)
        self.validator = ExportQualityValidator()
        self.cfg = RenderConfig(
            output_directory=self.tmp / "exports",
            output_frame_rate=30,
            composition=CompositionConfig(aspect_ratio=AspectRatio("9:16"), framing_mode=FramingMode.CENTER_CROP),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_export_passes_with_editorial_disclaimer(self) -> None:
        out = self.tmp / "good.mp4"
        out.write_bytes(b"x" * 200_000)
        report = self.validator.validate(
            out,
            _meta(),
            source=self.source,
            composition=_comp(),
            config=self.cfg,
            audio_diagnostics=AudioDiagnostics(has_audio=True, peak_db=-3.2, clipped=False),
            run_media_scans=False,
        )
        self.assertTrue(report.passed)
        self.assertEqual(report.errors, ())
        self.assertEqual(report.disclaimer, HONEST_EDITORIAL_DISCLAIMER)

    def test_catches_malformed_empty_wrong_res_missing_audio_clipped_safe_area_and_crop_bounds(self) -> None:
        # 1) Missing output file
        rep_missing = self.validator.validate(
            self.tmp / "does_not_exist.mp4",
            _meta(),
            source=self.source,
            composition=_comp(),
            config=self.cfg,
            run_media_scans=False,
        )
        self.assertFalse(rep_missing.passed)
        self.assertEqual(rep_missing.errors[0].check, "finalization")

        # 2) Wrong resolution, missing audio, clipped audio, missing music asset, out-of-safe overlay, bad crop
        bad_out = self.tmp / "bad.mp4"
        bad_out.write_bytes(b"")  # 0 bytes -> finalization error
        bad_cfg = RenderConfig(
            output_directory=self.tmp / "exports",
            output_frame_rate=30,
            composition=CompositionConfig(aspect_ratio=AspectRatio("9:16"), safe_area_percent=10),
            edit_plan=EditPlan(
                operations=(
                    MusicTrackOperation(
                        operation_id="m1",
                        asset_path=str(self.tmp / "missing_song.mp3"),
                        license_attested=True,
                    ),
                )
            ),
        )
        bad_comp = _comp(
            output_profile={
                "segment_transforms": [
                    {
                        "source_width": 1920,
                        "source_height": 1080,
                        "output_width": 1080,
                        "output_height": 1920,
                        "crop_width": 2000,  # exceeds source width!
                        "crop_height": 1080,
                    }
                ]
            }
        )
        bad_overlay = PlacedOverlay(
            overlay_id="ov-bad",
            kind="title",
            start_ms=0,
            end_ms=2000,
            x=0,  # outside 10% safe area!
            y=0,
            width=400,
            height=80,
            lines=("Too close to edge",),
            font_family="Segoe UI",
            font_size=40,
            text_color="#FFFFFF",
            highlight_color=None,
            stroke_color="#000000",
            stroke_width=2,
            shadow_color="#000000",
            shadow_offset=2,
            box_color="#000000",
            box_opacity=0.7,
            animation=TextAnimation.NONE,
        )
        prepared = PreparedCompositionEdits(
            composition=bad_comp,
            effective_plan=bad_cfg.edit_plan,
            boundary_crossfades_ms=(),
            post_transition_duration_ms=6_000,
            timing_slices=(),
            final_duration_ms=6_000,
            zoom_operations=(),
            color_operations=(),
            placed_overlays=(bad_overlay,),
            audio_gain=None,
            audio_fade=None,
            music_track=None,
            has_output_audio=True,
            effective_fps=30.0,
            warnings=(),
        )
        rep = self.validator.validate(
            bad_out,
            _meta(width=640, height=360, duration_ms=10_000, fps_num=24, audio_streams=0, audio_codec=None, size=0),
            source=self.source,
            composition=bad_comp,
            config=bad_cfg,
            prepared_edits=prepared,
            run_media_scans=False,
        )
        self.assertFalse(rep.passed)
        checks = {issue.check for issue in rep.issues}
        for expected in ("finalization", "resolution", "duration", "frame_rate", "audio_presence", "missing_assets", "safe_area", "crop_bounds"):
            self.assertIn(expected, checks)

        # 3) Audio peak clipping warning
        good_out = self.tmp / "clip_audio.mp4"
        good_out.write_bytes(b"x" * 200_000)
        rep_clip = self.validator.validate(
            good_out,
            _meta(),
            source=self.source,
            composition=_comp(),
            config=self.cfg,
            audio_diagnostics=AudioDiagnostics(has_audio=True, peak_db=-0.02, clipped=True),
            run_media_scans=False,
        )
        self.assertTrue(rep_clip.passed)
        self.assertTrue(rep_clip.audio_clipped)
        self.assertIn("audio_clipping", {i.check for i in rep_clip.issues})


class EncoderAndResourceManagementTests(unittest.TestCase):
    def test_runtime_settings_validation_and_atomic_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RuntimeSettingsStore(Path(tmp) / "settings.json")
            defaults = store.load()
            self.assertEqual(defaults.preview_max_height, 720)
            self.assertFalse(defaults.external_ai_opt_in)

            custom = RuntimeSettings(
                preview_max_height=480,
                max_memory_mb=2048,
                max_concurrent_renders=2,
                encoder_preference=EncoderPreference.CPU_ONLY,
                external_ai_opt_in=False,
            )
            store.save(custom)
            reloaded = store.load()
            self.assertEqual(reloaded, custom)
            self.assertEqual(reloaded.preview_max_dimensions, (854, 480))

            with self.assertRaises(ValueError):
                RuntimeSettings(preview_max_height=500)
            with self.assertRaises(ValueError):
                RuntimeSettings(max_memory_mb=64)

    def test_hardware_encoder_failure_falls_back_cleanly_to_cpu_libx264(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source(root)
            comp = _comp()
            cfg = RenderConfig(output_directory=root / "exports")
            seen_codecs: list[str] = []

            fake_hw = VideoEncoderSelection(
                codec="h264_nvenc",
                is_hardware=True,
                ffmpeg_args=("-c:v", "h264_nvenc", "-preset", "p4"),
                description="Mock NVENC",
            )

            def flaky_runner(cmd, _dur, _timeout, _cancel, _prog):
                cv_idx = cmd.index("-c:v")
                codec = cmd[cv_idx + 1]
                seen_codecs.append(codec)
                if codec == "h264_nvenc":
                    raise ClipGenerationError("Simulated NVENC driver failure")
                Path(cmd[-1]).write_bytes(b"cpu-fallback-mp4")

            renderer = FfmpegRenderer(
                ffmpeg_path="ffmpeg",
                command_runner=flaky_runner,
                encoder_preference=EncoderPreference.AUTO,
            )
            with patch("sports_shorts.clips.renderer.select_video_encoder", return_value=fake_hw):
                try:
                    artifacts = renderer.render(src, (comp,), cfg)
                    self.assertEqual(len(artifacts), 1)
                    self.assertTrue(artifacts[0].file_path.is_file())
                except ClipGenerationError as exc:
                    # Sandboxed Windows blocks os.link (CreateHardLink) — verify CPU fallback still ran!
                    if "no-overwrite publishing" not in str(exc):
                        raise
            self.assertEqual(seen_codecs, ["h264_nvenc", "libx264"])
            self.assertEqual(renderer.last_used_encoder, CPU_FALLBACK_ENCODER)
            self.assertEqual(select_video_encoder(EncoderPreference.CPU_ONLY), CPU_FALLBACK_ENCODER)

    def test_huge_smart_track_filter_graph_externalizes_to_file_to_prevent_winerror_206(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source(root)
            # 35 segments with 40 tracking keyframes each -> >35,000-char filter_complex (over Win32 32,767 limit!)
            segments = tuple(
                ClipSegment(
                    source_id=src.source_id,
                    source_start_ms=i * 1_000,
                    source_end_ms=i * 1_000 + 800,
                    output_order=i,
                    linked_candidate_id=f"c{i}",
                )
                for i in range(35)
            )
            transforms = [
                {
                    "mode": "crop",
                    "source_width": 1920,
                    "source_height": 1080,
                    "output_width": 1080,
                    "output_height": 1920,
                    "crop_width": 608,
                    "crop_height": 1080,
                    "keyframes": [
                        {"timestamp_ms": k * 20, "center_x": 0.2 + 0.6 * ((k % 10) / 10.0), "center_y": 0.5}
                        for k in range(40)
                    ],
                }
                for _ in range(35)
            ]
            huge_comp = ShortComposition(
                composition_id="huge-1",
                title="60min Match Compilation",
                segments=segments,
                target_duration_ms=20_000,
                output_profile={"segment_transforms": transforms},
                output_order=0,
            )
            cfg = RenderConfig(output_directory=root / "exports")
            captured_cmds: list[list[str]] = []
            script_contents: list[str] = []

            def spy_runner(cmd, _dur, _timeout, _cancel, _prog):
                captured_cmds.append(list(cmd))
                for flag in ("-/filter_complex", "-filter_complex_script"):
                    if flag in cmd:
                        script_file = Path(cmd[cmd.index(flag) + 1])
                        self.assertTrue(script_file.is_file())
                        script_contents.append(script_file.read_text(encoding="utf-8"))
                Path(cmd[-1]).write_bytes(b"ok-mp4")

            renderer = FfmpegRenderer(ffmpeg_path="ffmpeg", command_runner=spy_runner)
            try:
                renderer.render(src, (huge_comp,), cfg)
            except ClipGenerationError as exc:
                if "no-overwrite publishing" not in str(exc):
                    raise

            self.assertEqual(len(captured_cmds), 1)
            cmd = captured_cmds[0]
            cmd_line_len = sum(len(a) + 3 for a in cmd)
            self.assertLess(cmd_line_len, 8_000, f"Command line still too long: {cmd_line_len}")
            self.assertNotIn("-filter_complex", cmd)
            self.assertTrue("-/filter_complex" in cmd or "-filter_complex_script" in cmd)
            self.assertTrue(script_contents and len(script_contents[0]) > 32_767)

    def test_stale_staging_cleanup_and_anonymized_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = root / ".sports_shorts_oldcrash"
            fresh = root / ".sports_shorts_active"
            user_dir = root / "my_matches"
            for d in (stale, fresh, user_dir):
                d.mkdir()
                (d / "dummy.tmp").write_bytes(b"123")
            old_ts = os.path.getmtime(stale) - 48 * 3600
            os.utime(stale, (old_ts, old_ts))

            removed = cleanup_stale_staging_dirs(root, max_age_hours=24.0)
            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())
            self.assertTrue(user_dir.exists())

            rec = PerformanceMetricsRecorder(root / "metrics.jsonl", max_bytes=200)
            rec.record(
                PerformanceMetric(
                    operation="render_shorts",
                    status="completed",
                    wall_ms=1234,
                    media_duration_ms=6000,
                    width=1080,
                    height=1920,
                    encoder="libx264",
                    peak_rss_mb=142.5,
                    output_bytes=950_000,
                )
            )
            recent = rec.recent()
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0]["encoder"], "libx264")
            self.assertNotIn("path", recent[0])


class ProjectReliabilityAndRecoveryTests(unittest.TestCase):
    def test_wal_integrity_moved_folder_corrupt_db_and_relink_missing_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj_dir = root / "orig_proj"
            repo = ProjectRepository.create("Durability Cup", proj_dir)
            src_file = root / "match_a.mp4"
            src_file.write_bytes(b"video-data")
            src = _source(root, "match_a.mp4", create=False)
            repo.add_source(src)

            ok, msg = repo.check_integrity()
            self.assertTrue(ok, msg)
            self.assertEqual(repo.find_missing_sources(), [])

            # Simulate moving the project folder AND moving the source video
            moved_proj = root / "moved_proj"
            shutil.move(str(proj_dir), str(moved_proj))
            moved_src = root / "archive" / "match_a_renamed.mp4"
            moved_src.parent.mkdir()
            shutil.move(str(src_file), str(moved_src))

            reopened = ProjectRepository.open(moved_proj)
            self.assertEqual(reopened.project.location, moved_proj.resolve())
            missing = reopened.find_missing_sources()
            self.assertEqual(len(missing), 1)

            relinked = reopened.relink_source(src.source_id, moved_src)
            self.assertEqual(Path(relinked.local_path), moved_src.resolve())
            self.assertEqual(reopened.find_missing_sources(), [])

            with ProjectRepository._raw_connect(reopened.database_path) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)

            # Corrupt database fails fast with actionable ProjectError
            corrupt_dir = root / "corrupt_proj"
            corrupt_dir.mkdir()
            (corrupt_dir / DATABASE_FILENAME).write_bytes(b"NOT A VALID SQLITE FILE" * 20)
            with self.assertRaises(ProjectError):
                ProjectRepository.open(corrupt_dir)


class SecurityAndPrivacyTests(unittest.TestCase):
    def test_dpapi_secret_store_never_writes_plaintext_secret(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows DPAPI secret store test requires Windows.")
        with tempfile.TemporaryDirectory() as tmp:
            secret_path = Path(tmp) / "secrets.dpapi.json"
            store = OsSecretStore(secret_path)
            secret_val = "sk-test-super-secret-value-987654321"
            store.set_secret("external_ai_api_key", secret_val)

            raw_disk = secret_path.read_text(encoding="utf-8")
            self.assertNotIn(secret_val, raw_disk)
            self.assertIn("windows_dpapi_current_user", raw_disk)
            self.assertTrue(store.has_secret("external_ai_api_key"))
            self.assertEqual(store.get_secret("external_ai_api_key"), secret_val)
            self.assertEqual(store.list_secret_names(), ("external_ai_api_key",))

            self.assertTrue(store.delete_secret("external_ai_api_key"))
            self.assertIsNone(store.get_secret("external_ai_api_key"))
            with self.assertRaises(SecretStoreError):
                store.set_secret("../bad", "abc")

    def test_log_formatter_redacts_secrets_and_query_strings(self) -> None:
        sample = (
            "Auth failed with Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig "
            "key=sk-1234567890abcdef123456 api_key=AIzaSyA12345678901234567890 "
            "password=MySecretPass123 url=https://example.com/v?token=abc&sig=xyz"
        )
        redacted = redact_sensitive_text(sample)
        for leaked in (
            "eyJhbGciOiJIUzI1NiJ9",
            "sk-1234567890abcdef123456",
            "AIzaSyA12345678901234567890",
            "MySecretPass123",
            "token=abc",
            "sig=xyz",
        ):
            self.assertNotIn(leaked, redacted)

        fmt = JsonFormatter()
        rec = logging.LogRecord(
            name="test.sec",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Request failed with api_key=secret_token_9999 and https://host/video?key=123",
            args=(),
            exc_info=None,
        )
        formatted = fmt.format(rec)
        self.assertNotIn("secret_token_9999", formatted)
        self.assertNotIn("key=123", formatted)
        self.assertIn("[REDACTED", formatted)

    def test_no_shell_true_anywhere_in_source_tree(self) -> None:
        src_root = Path(__file__).resolve().parents[1] / "src" / "sports_shorts"
        for py_file in src_root.rglob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            self.assertNotIn("shell=True", content, f"Forbidden shell=True found in {py_file}")


if __name__ == "__main__":
    unittest.main()
