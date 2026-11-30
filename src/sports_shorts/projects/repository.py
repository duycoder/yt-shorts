"""SQLite persistence for Phase 1 project and source records."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from sports_shorts import __version__
from sports_shorts.core.errors import ProjectError
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaMetadata,
    MediaSource,
    SourceType,
)

DATABASE_FILENAME = "project.sqlite3"
SCHEMA_VERSION = 3


@dataclass(frozen=True, slots=True)
class Project:
    project_id: str
    name: str
    location: Path
    created_at: str


class ProjectRepository:
    def __init__(self, project: Project, database_path: Path) -> None:
        self.project = project
        self.database_path = database_path

    @classmethod
    def create(cls, name: str, location: str | Path) -> ProjectRepository:
        cleaned_name = name.strip()
        if not cleaned_name or len(cleaned_name) > 120:
            raise ProjectError("Project name must contain between 1 and 120 characters.")
        root = Path(location).expanduser().resolve()
        if root.exists() and not root.is_dir():
            raise ProjectError("Choose a folder for the project location.")
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ProjectError(f"The project folder could not be created: {exc}") from exc
        database_path = root / DATABASE_FILENAME
        try:
            with database_path.open("xb"):
                pass
        except FileExistsError as exc:
            raise ProjectError(
                f"A file named {DATABASE_FILENAME} already exists in this folder. Open the project or choose another folder."
            ) from exc
        except OSError as exc:
            raise ProjectError(f"The project database file could not be created: {exc}") from exc
        created_identity = database_path.stat()

        project = Project(
            project_id=uuid.uuid4().hex,
            name=cleaned_name,
            location=root,
            created_at=_utc_now(),
        )
        repository = cls(project, database_path)
        try:
            repository._initialize_schema()
            with repository._connect() as connection:
                connection.execute(
                    "INSERT INTO projects(project_id, name, root_path, created_at, app_version) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (project.project_id, project.name, str(root), project.created_at, __version__),
                )
        except (sqlite3.Error, ProjectError) as exc:
            try:
                current_identity = database_path.stat()
                if (current_identity.st_dev, current_identity.st_ino) == (created_identity.st_dev, created_identity.st_ino):
                    database_path.unlink()
            except OSError:
                pass
            if isinstance(exc, ProjectError):
                raise
            raise ProjectError(f"The project database could not be initialized: {exc}") from exc
        return repository

    @classmethod
    def open(cls, location: str | Path) -> ProjectRepository:
        root = Path(location).expanduser().resolve()
        database_path = root / DATABASE_FILENAME
        if not database_path.is_file():
            raise ProjectError(f"No {DATABASE_FILENAME} file was found in this folder.")
        try:
            with cls._raw_connect(database_path) as connection:
                check_rows = [r[0] for r in connection.execute("PRAGMA quick_check").fetchall()]
                if check_rows != ["ok"]:
                    raise ProjectError(
                        "The project database failed an integrity check and may be corrupted: "
                        + "; ".join(str(item) for item in check_rows[:3])
                    )
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version > SCHEMA_VERSION:
                    raise ProjectError(
                        f"This project was created with a newer schema (version {version}) and cannot be opened here."
                    )
                row = connection.execute(
                    "SELECT project_id, name, root_path, created_at FROM projects LIMIT 1"
                ).fetchone()
                if row is not None and str(row["root_path"]) != str(root):
                    connection.execute(
                        "UPDATE projects SET root_path = ? WHERE project_id = ?",
                        (str(root), row["project_id"]),
                    )
        except ProjectError:
            raise
        except sqlite3.Error as exc:
            raise ProjectError(f"The project database could not be read: {exc}") from exc
        if row is None:
            raise ProjectError("This folder does not contain a valid AI Sports Shorts project.")
        if version < SCHEMA_VERSION:
            cls._migrate_schema(database_path, version)
        project = Project(row["project_id"], row["name"], root, row["created_at"])
        return cls(project, database_path)

    def check_integrity(self) -> tuple[bool, str]:
        """Verify SQLite structural and foreign-key integrity without modifying project data."""
        try:
            with self._connect() as connection:
                qc = [str(r[0]) for r in connection.execute("PRAGMA quick_check").fetchall()]
                fk = connection.execute("PRAGMA foreign_key_check").fetchall()
                if qc != ["ok"]:
                    return False, "Integrity check failed: " + "; ".join(qc[:3])
                if fk:
                    return False, f"Foreign key check reported {len(fk)} broken reference(s)."
                return True, "Database integrity OK (WAL durability active)."
        except sqlite3.Error as exc:
            return False, f"Could not inspect database integrity: {exc}"

    def find_missing_sources(self) -> list[MediaSource]:
        """Return imported local sources whose files have been moved, renamed, or deleted."""
        missing: list[MediaSource] = []
        for src in self.list_sources():
            if src.source_type is SourceType.LOCAL_FILE and (not src.local_path or not Path(src.local_path).is_file()):
                missing.append(src)
        return missing

    def relink_source(self, source_id: str, new_local_path: str | Path) -> MediaSource:
        """Update a moved local source's file path after confirming the replacement exists."""
        resolved = Path(new_local_path).expanduser().resolve()
        if not resolved.is_file():
            raise ProjectError("The selected replacement video file does not exist.")
        try:
            with self._connect() as connection:
                updated = connection.execute(
                    "UPDATE sources SET local_path = ?, display_name = ? WHERE project_id = ? AND source_id = ?",
                    (str(resolved), resolved.name, self.project.project_id, source_id),
                )
                if updated.rowcount == 0:
                    raise ProjectError("The selected source was not found in this project.")
                row = connection.execute(
                    "SELECT * FROM sources WHERE project_id = ? AND source_id = ?",
                    (self.project.project_id, source_id),
                ).fetchone()
        except ProjectError:
            raise
        except sqlite3.Error as exc:
            raise ProjectError(f"Could not relink the source file: {exc}") from exc
        if row is None:
            raise ProjectError("The relinked source could not be reloaded.")
        return _source_from_row(row)

    def add_source(self, source: MediaSource) -> None:
        metadata = source.metadata
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO sources (
                        source_id, project_id, source_type, display_name, local_path, source_uri,
                        authorization_status, import_status, created_at, sha256, duration_ms,
                        width, height, frame_rate_numerator, frame_rate_denominator,
                        video_codec, audio_codec, audio_stream_count, pixel_format, bit_rate,
                        file_size_bytes, container_format
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        source.source_id,
                        self.project.project_id,
                        source.source_type.value,
                        source.display_name,
                        source.local_path,
                        source.source_uri,
                        source.authorization_status.value,
                        source.import_status.value,
                        source.created_at,
                        source.sha256,
                        metadata.duration_ms if metadata else None,
                        metadata.width if metadata else None,
                        metadata.height if metadata else None,
                        metadata.frame_rate_numerator if metadata else None,
                        metadata.frame_rate_denominator if metadata else None,
                        metadata.video_codec if metadata else None,
                        metadata.audio_codec if metadata else None,
                        metadata.audio_stream_count if metadata else None,
                        metadata.pixel_format if metadata else None,
                        metadata.bit_rate if metadata else None,
                        metadata.file_size_bytes if metadata else None,
                        metadata.container_format if metadata else None,
                    ),
                )
        except sqlite3.Error as exc:
            raise ProjectError(f"The source could not be saved to this project: {exc}") from exc
        if metadata is not None:
            self._save_v11_media_metadata(source.source_id, metadata.to_v11_dict())

    def list_sources(self) -> list[MediaSource]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM sources WHERE project_id = ? ORDER BY created_at DESC, source_id",
                    (self.project.project_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise ProjectError(f"Project sources could not be loaded: {exc}") from exc
        v11_map = self._load_v11_media_metadata()
        sources: list[MediaSource] = []
        for row in rows:
            src = _source_from_row(row)
            extra = v11_map.get(src.source_id)
            if src.metadata is not None and isinstance(extra, dict):
                from dataclasses import replace as _replace

                src = _replace(src, metadata=src.metadata.with_v11_dict(extra))
            sources.append(src)
        return sources

    def _v11_media_sidecar_path(self) -> Path:
        return self.project.location / "media_v11_metadata.json"

    def _load_v11_media_metadata(self) -> dict[str, dict]:
        path = self._v11_media_sidecar_path()
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("sources"), dict):
                return raw["sources"]
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def _save_v11_media_metadata(self, source_id: str, extra: dict) -> None:
        import os
        import tempfile

        path = self._v11_media_sidecar_path()
        current = self._load_v11_media_metadata()
        current[source_id] = extra
        payload = {"schema_version": 1, "sources": current}
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".media_v11_", suffix=".tmp", dir=path.parent)
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                os.replace(tmp_path, path)
            finally:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _initialize_schema(self) -> None:
        with self._connect() as connection:
            current_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if current_version != 0:
                raise ProjectError("This folder already contains an initialized project database.")
            connection.executescript(
                """
                CREATE TABLE projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    root_path TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    app_version TEXT NOT NULL
                );
                CREATE TABLE sources (
                    source_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                    source_type TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    local_path TEXT,
                    source_uri TEXT,
                    authorization_status TEXT NOT NULL,
                    import_status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    sha256 TEXT,
                    duration_ms INTEGER,
                    width INTEGER,
                    height INTEGER,
                    frame_rate_numerator INTEGER,
                    frame_rate_denominator INTEGER,
                    video_codec TEXT,
                    audio_codec TEXT,
                    audio_stream_count INTEGER,
                    pixel_format TEXT,
                    bit_rate INTEGER,
                    file_size_bytes INTEGER,
                    container_format TEXT
                );
                CREATE INDEX sources_project_created ON sources(project_id, created_at);
                """
            )
            self._create_analysis_schema(connection)
            self._create_render_schema(connection)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @classmethod
    def _migrate_schema(cls, database_path: Path, old_version: int) -> None:
        if old_version not in {1, 2}:
            raise ProjectError(f"Project database schema version {old_version} cannot be migrated safely.")
        try:
            with cls._raw_connect(database_path) as connection:
                connection.execute("BEGIN IMMEDIATE")
                if old_version < 2:
                    cls._create_analysis_schema(connection)
                    connection.execute("PRAGMA user_version = 2")
                if old_version < 3:
                    cls._create_render_schema(connection)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except sqlite3.Error as exc:
            raise ProjectError(f"The project database could not be upgraded safely: {exc}") from exc

    @staticmethod
    def _create_analysis_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS analysis_runs (
                run_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
                sport TEXT NOT NULL,
                sensitivity TEXT NOT NULL,
                source_duration_ms INTEGER NOT NULL CHECK(source_duration_ms > 0),
                configuration_json TEXT NOT NULL,
                detector_versions_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS highlight_candidates (
                candidate_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES analysis_runs(run_id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
                start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
                end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
                sport TEXT NOT NULL,
                overall_score REAL NOT NULL CHECK(overall_score >= 0 AND overall_score <= 100),
                confidence_label TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                detector_versions_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('proposed', 'accepted', 'rejected', 'edited')),
                user_notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS analysis_runs_source_created ON analysis_runs(source_id, created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS candidates_run_rank ON highlight_candidates(run_id, overall_score DESC, start_ms)"
        )

    @staticmethod
    def _create_render_schema(connection: sqlite3.Connection) -> None:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS render_jobs (
                job_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
                status TEXT NOT NULL CHECK(status IN ('running', 'completed', 'failed', 'cancelled')),
                output_directory TEXT NOT NULL,
                configuration_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                error_message TEXT
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS render_outputs (
                output_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL REFERENCES render_jobs(job_id) ON DELETE CASCADE,
                output_order INTEGER NOT NULL CHECK(output_order >= 0),
                file_path TEXT NOT NULL UNIQUE,
                duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
                width INTEGER NOT NULL CHECK(width > 0),
                height INTEGER NOT NULL CHECK(height > 0),
                frame_rate REAL,
                video_codec TEXT NOT NULL,
                audio_codec TEXT,
                file_size_bytes INTEGER NOT NULL CHECK(file_size_bytes >= 0),
                segment_mapping_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(job_id, output_order)
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS render_jobs_source_created ON render_jobs(project_id, source_id, created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS render_outputs_job_order ON render_outputs(job_id, output_order)"
        )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._raw_connect(self.database_path) as connection:
            yield connection

    @staticmethod
    @contextmanager
    def _raw_connect(database_path: Path) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(database_path, timeout=5.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = NORMAL")
            except sqlite3.OperationalError:
                pass
            with connection:
                yield connection
        finally:
            connection.close()


def _source_from_row(row: sqlite3.Row) -> MediaSource:
    metadata = None
    if row["duration_ms"] is not None:
        metadata = MediaMetadata(
            duration_ms=row["duration_ms"],
            width=row["width"],
            height=row["height"],
            frame_rate_numerator=row["frame_rate_numerator"],
            frame_rate_denominator=row["frame_rate_denominator"],
            video_codec=row["video_codec"],
            audio_codec=row["audio_codec"],
            audio_stream_count=row["audio_stream_count"],
            pixel_format=row["pixel_format"],
            bit_rate=row["bit_rate"],
            file_size_bytes=row["file_size_bytes"],
            container_format=row["container_format"],
        )
    return MediaSource(
        source_id=row["source_id"],
        source_type=SourceType(row["source_type"]),
        display_name=row["display_name"],
        local_path=row["local_path"],
        source_uri=row["source_uri"],
        authorization_status=AuthorizationStatus(row["authorization_status"]),
        import_status=ImportStatus(row["import_status"]),
        created_at=row["created_at"],
        sha256=row["sha256"],
        metadata=metadata,
    )


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
