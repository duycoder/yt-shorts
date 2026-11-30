from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sports_shorts.core.errors import MediaProbeTimeout, MediaToolUnavailable, UnsupportedMediaError
from sports_shorts.media.probe import MediaProbe, discover_toolchain


VALID_PROBE_DATA = {
    "streams": [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 1920,
            "height": 1080,
            "avg_frame_rate": "30000/1001",
            "pix_fmt": "yuv420p",
            "bit_rate": "4000000",
            "duration": "12.5",
        },
        {"codec_type": "audio", "codec_name": "aac"},
    ],
    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.5", "bit_rate": "4500000"},
}


class MediaProbeTests(unittest.TestCase):
    def test_parses_video_audio_and_rational_frame_rate(self) -> None:
        metadata = MediaProbe.parse_metadata(VALID_PROBE_DATA, file_size_bytes=7_000_000)
        self.assertEqual(metadata.duration_ms, 12_500)
        self.assertEqual((metadata.width, metadata.height), (1920, 1080))
        self.assertEqual((metadata.frame_rate_numerator, metadata.frame_rate_denominator), (30_000, 1001))
        self.assertAlmostEqual(metadata.frame_rate or 0, 29.97002997, places=5)
        self.assertEqual(metadata.video_codec, "h264")
        self.assertEqual(metadata.audio_codec, "aac")
        self.assertEqual(metadata.audio_stream_count, 1)
        self.assertEqual(metadata.file_size_bytes, 7_000_000)

    def test_video_only_file_has_no_audio_stream(self) -> None:
        payload = {
            "streams": [VALID_PROBE_DATA["streams"][0]],
            "format": {"duration": "12.5", "format_name": "matroska,webm"},
        }
        metadata = MediaProbe.parse_metadata(payload, file_size_bytes=42)
        self.assertEqual(metadata.audio_stream_count, 0)
        self.assertIsNone(metadata.audio_codec)

    def test_rejects_file_without_video_stream(self) -> None:
        with self.assertRaisesRegex(UnsupportedMediaError, "no video stream"):
            MediaProbe.parse_metadata(
                {"streams": [{"codec_type": "audio", "codec_name": "aac"}], "format": {"duration": "1"}},
                file_size_bytes=10,
            )

    def test_rejects_corrupt_or_incomplete_metadata(self) -> None:
        with self.assertRaises(UnsupportedMediaError):
            MediaProbe.parse_metadata({"streams": [], "format": {}}, file_size_bytes=0)

    def test_missing_ffprobe_is_actionable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "video.mp4"
            path.write_bytes(b"video")
            with patch("sports_shorts.media.probe.shutil.which", return_value=None):
                with self.assertRaisesRegex(MediaToolUnavailable, "Install FFmpeg"):
                    MediaProbe().inspect(path)

    def test_ffprobe_timeout_stops_process(self) -> None:
        process = Mock()
        process.poll.return_value = None
        process.communicate.return_value = (b"", b"")
        with patch("sports_shorts.media.probe.subprocess.Popen", return_value=process) as popen:
            with self.assertRaises(MediaProbeTimeout):
                MediaProbe("ffprobe", timeout_seconds=0)._run_ffprobe(
                    "ffprobe", Path("folder with spaces") / "vídeo.mp4", None
                )
        arguments = popen.call_args.args[0]
        self.assertIsInstance(arguments, list)
        self.assertEqual(Path(arguments[-1]).name, "vídeo.mp4")
        self.assertFalse(popen.call_args.kwargs["shell"])
        process.terminate.assert_called_once()

    def test_toolchain_reports_missing_tools_without_throwing(self) -> None:
        with patch("sports_shorts.media.probe.shutil.which", return_value=None):
            result = discover_toolchain()
        self.assertFalse(result.ready)
        self.assertFalse(result.ffmpeg.available)
        self.assertFalse(result.ffprobe.available)

    def test_toolchain_checks_and_reports_both_versions(self) -> None:
        outputs = [
            SimpleNamespace(returncode=0, stdout="ffmpeg version 7.1\nbuild info", stderr=""),
            SimpleNamespace(returncode=0, stdout="ffprobe version 7.1\nbuild info", stderr=""),
        ]
        with patch("sports_shorts.media.probe.shutil.which", side_effect=["C:/tools/ffmpeg.exe", "C:/tools/ffprobe.exe"]):
            with patch("sports_shorts.media.probe.subprocess.run", side_effect=outputs) as run:
                result = discover_toolchain()
        self.assertTrue(result.ready)
        self.assertEqual(result.ffmpeg.version, "ffmpeg version 7.1")
        self.assertEqual(result.ffprobe.version, "ffprobe version 7.1")
        self.assertEqual(run.call_count, 2)


if __name__ == "__main__":
    unittest.main()
