from __future__ import annotations

import hashlib
import tempfile
import threading
import unittest
from pathlib import Path

from sports_shorts.core.errors import ImportCancelled, MediaImportError
from sports_shorts.media.import_service import MediaImportService
from sports_shorts.media.models import MediaMetadata
from sports_shorts.projects.repository import ProjectRepository


class FakeProbe:
    def inspect(self, path, cancel_event=None, progress=None):
        if progress:
            progress(40, "Mock metadata complete")
        return MediaMetadata(
            duration_ms=10_000,
            width=640,
            height=360,
            frame_rate_numerator=25,
            frame_rate_denominator=1,
            video_codec="h264",
            audio_codec=None,
            audio_stream_count=0,
            pixel_format="yuv420p",
            bit_rate=800_000,
            file_size_bytes=Path(path).stat().st_size,
            container_format="mp4",
        )


class MediaImportServiceTests(unittest.TestCase):
    def test_import_hashes_and_persists_unicode_path_without_modifying_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = ProjectRepository.create("Test", root / "project")
            source_path = root / "mátch with spaces.mp4"
            original_bytes = b"authorized source bytes" * 1024
            source_path.write_bytes(original_bytes)
            service = MediaImportService(probe=FakeProbe())  # type: ignore[arg-type]

            source = service.import_local_file(project, source_path)

            self.assertEqual(source.display_name, "mátch with spaces.mp4")
            self.assertEqual(source.local_path, str(source_path.resolve()))
            self.assertEqual(source.sha256, hashlib.sha256(original_bytes).hexdigest())
            self.assertEqual(source_path.read_bytes(), original_bytes)
            self.assertEqual(project.list_sources(), [source])

    def test_cancelled_import_does_not_create_a_project_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = ProjectRepository.create("Test", root / "project")
            source_path = root / "video.mp4"
            source_path.write_bytes(b"video bytes")
            service = MediaImportService(probe=FakeProbe())  # type: ignore[arg-type]
            cancel_event = threading.Event()

            def cancel_when_hashing(percent: int, message: str) -> None:
                if percent == 50:
                    cancel_event.set()

            with self.assertRaises(ImportCancelled):
                service.import_local_file(project, source_path, cancel_event=cancel_event, progress=cancel_when_hashing)
            self.assertEqual(project.list_sources(), [])

    def test_missing_file_is_reported_without_probe_or_database_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = ProjectRepository.create("Test", Path(directory) / "project")
            service = MediaImportService(probe=FakeProbe())  # type: ignore[arg-type]
            with self.assertRaises(MediaImportError):
                service.import_local_file(project, Path(directory) / "missing.mp4")
            self.assertEqual(project.list_sources(), [])


if __name__ == "__main__":
    unittest.main()
