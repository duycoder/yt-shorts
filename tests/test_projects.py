from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sports_shorts.core.errors import ProjectError
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)
from sports_shorts.projects.repository import ProjectRepository


class ProjectRepositoryTests(unittest.TestCase):
    def test_project_and_source_metadata_persist_after_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            location = Path(directory) / "My Sports Project"
            location.mkdir()
            preserved_file = location / "keep-me.txt"
            preserved_file.write_text("existing user content", encoding="utf-8")
            repository = ProjectRepository.create("Match Highlights", location)
            metadata = MediaMetadata(
                duration_ms=62_500,
                width=1920,
                height=1080,
                frame_rate_numerator=30,
                frame_rate_denominator=1,
                video_codec="h264",
                audio_codec="aac",
                audio_stream_count=1,
                pixel_format="yuv420p",
                bit_rate=2_500_000,
                file_size_bytes=100_000,
                container_format="mp4",
            )
            source = MediaSource(
                source_id="source-1",
                source_type=SourceType.LOCAL_FILE,
                display_name="match video.mp4",
                local_path="D:/private folder/match video.mp4",
                source_uri=None,
                authorization_status=AuthorizationStatus.NOT_REQUIRED,
                import_status=ImportStatus.IMPORTED,
                created_at="2026-01-01T00:00:00+00:00",
                sha256="a" * 64,
                metadata=metadata,
            )
            repository.add_source(source)

            reopened = ProjectRepository.open(location)
            sources = reopened.list_sources()
            self.assertEqual(reopened.project.project_id, repository.project.project_id)
            self.assertEqual(reopened.project.name, "Match Highlights")
            self.assertEqual(len(sources), 1)
            self.assertEqual(sources[0].sha256, "a" * 64)
            self.assertEqual(sources[0].metadata, metadata)
            self.assertEqual(preserved_file.read_text(encoding="utf-8"), "existing user content")

    def test_create_does_not_overwrite_an_existing_project_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ProjectRepository.create("Original", root)
            with self.assertRaisesRegex(ProjectError, "file named project.sqlite3 already exists"):
                ProjectRepository.create("Replacement", root)
            self.assertEqual(ProjectRepository.open(root).project.name, "Original")

    def test_open_rejects_a_folder_without_a_project_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ProjectError, "No project.sqlite3"):
                ProjectRepository.open(directory)

    def test_open_migrates_phase_one_database_without_changing_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            location = Path(directory) / "Existing Project"
            location.mkdir()
            preserved_file = location / "user-notes.md"
            preserved_file.write_text("Keep this file", encoding="utf-8")
            repository = ProjectRepository.create("Existing", location)
            with ProjectRepository._raw_connect(repository.database_path) as connection:
                connection.execute("DROP TABLE render_outputs")
                connection.execute("DROP TABLE render_jobs")
                connection.execute("DROP TABLE highlight_candidates")
                connection.execute("DROP TABLE analysis_runs")
                connection.execute("PRAGMA user_version = 1")

            reopened = ProjectRepository.open(location)
            with ProjectRepository._raw_connect(reopened.database_path) as connection:
                schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
                table_names = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
            self.assertEqual(schema_version, 3)
            self.assertIn("analysis_runs", table_names)
            self.assertIn("highlight_candidates", table_names)
            self.assertIn("render_jobs", table_names)
            self.assertIn("render_outputs", table_names)
            self.assertEqual(preserved_file.read_text(encoding="utf-8"), "Keep this file")


if __name__ == "__main__":
    unittest.main()
