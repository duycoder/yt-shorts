"""SQLite export history for rendered Shorts."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from sports_shorts.clips.models import ClipSegment, RenderJob, RenderOutput
from sports_shorts.core.errors import ClipGenerationError
from sports_shorts.projects.repository import ProjectRepository


class RenderRepository:
    def __init__(self, project_repository: ProjectRepository) -> None:
        self.project_id = project_repository.project.project_id
        self.database_path = project_repository.database_path

    def create_job(self, job: RenderJob) -> None:
        if job.project_id != self.project_id or job.status != "running":
            raise ClipGenerationError("A render job must belong to this project and start in the running state.")
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO render_jobs (
                        job_id, project_id, source_id, status, output_directory,
                        configuration_json, created_at, completed_at, error_message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        job.job_id,
                        job.project_id,
                        job.source_id,
                        job.status,
                        str(job.output_directory),
                        json.dumps(job.configuration, ensure_ascii=False, sort_keys=True),
                        job.created_at,
                        job.completed_at,
                        job.error_message,
                    ),
                )
        except sqlite3.Error as exc:
            raise ClipGenerationError(f"The export job could not be recorded: {exc}") from exc

    def complete_job(self, job_id: str, outputs: tuple[RenderOutput, ...], completed_at: str) -> None:
        try:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT project_id, status FROM render_jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if row is None or row["project_id"] != self.project_id or row["status"] != "running":
                    raise ClipGenerationError("The running export job no longer exists in this project.")
                for output in outputs:
                    if output.job_id != job_id:
                        raise ClipGenerationError("Output records must belong to the current export job.")
                    resolved_path = str(output.file_path.resolve())
                    # Remove any stale history record pointing to this exact path (e.g. if the
                    # user deleted the old MP4 and re-exported into the same exports folder).
                    connection.execute(
                        "DELETE FROM render_outputs WHERE file_path = ?",
                        (resolved_path,),
                    )
                    connection.execute(
                        """INSERT INTO render_outputs (
                            output_id, job_id, output_order, file_path, duration_ms, width, height,
                            frame_rate, video_codec, audio_codec, file_size_bytes,
                            segment_mapping_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            output.output_id,
                            output.job_id,
                            output.output_order,
                            resolved_path,
                            output.duration_ms,
                            output.width,
                            output.height,
                            output.frame_rate,
                            output.video_codec,
                            output.audio_codec,
                            output.file_size_bytes,
                            json.dumps([asdict(segment) for segment in output.segment_mapping], ensure_ascii=False),
                            output.created_at,
                        ),
                    )
                connection.execute(
                    "UPDATE render_jobs SET status = 'completed', completed_at = ?, error_message = NULL "
                    "WHERE job_id = ? AND project_id = ?",
                    (completed_at, job_id, self.project_id),
                )
        except ClipGenerationError:
            raise
        except sqlite3.Error as exc:
            raise ClipGenerationError(f"The completed export could not be saved to project history: {exc}") from exc

    def finish_job(self, job_id: str, status: str, completed_at: str, error_message: str | None = None) -> None:
        if status not in {"failed", "cancelled"}:
            raise ValueError("Only failed or cancelled jobs can be finalized without outputs.")
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """UPDATE render_jobs SET status = ?, completed_at = ?, error_message = ?
                    WHERE job_id = ? AND project_id = ? AND status = 'running'""",
                    (status, completed_at, error_message, job_id, self.project_id),
                )
                if cursor.rowcount != 1:
                    raise ClipGenerationError("The running export job could not be finalized.")
        except ClipGenerationError:
            raise
        except sqlite3.Error as exc:
            raise ClipGenerationError(f"The export status could not be saved: {exc}") from exc

    def list_jobs(self, source_id: str | None = None, limit: int = 50) -> list[RenderJob]:
        if not 1 <= limit <= 500:
            raise ValueError("Render history limit must be between 1 and 500.")
        try:
            with self._connect() as connection:
                if source_id:
                    rows = connection.execute(
                        """SELECT * FROM render_jobs WHERE project_id = ? AND source_id = ?
                        ORDER BY created_at DESC, rowid DESC LIMIT ?""",
                        (self.project_id, source_id, limit),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """SELECT * FROM render_jobs WHERE project_id = ?
                        ORDER BY created_at DESC, rowid DESC LIMIT ?""",
                        (self.project_id, limit),
                    ).fetchall()
        except sqlite3.Error as exc:
            raise ClipGenerationError(f"Export history could not be loaded: {exc}") from exc
        return [_job_from_row(row) for row in rows]

    def list_outputs(self, source_id: str | None = None, limit: int = 100) -> list[RenderOutput]:
        if not 1 <= limit <= 1000:
            raise ValueError("Export list limit must be between 1 and 1,000.")
        try:
            with self._connect() as connection:
                if source_id:
                    rows = connection.execute(
                        """SELECT o.* FROM render_outputs AS o
                        JOIN render_jobs AS j ON j.job_id = o.job_id
                        WHERE j.project_id = ? AND j.source_id = ? AND j.status = 'completed'
                        ORDER BY j.created_at DESC, o.output_order LIMIT ?""",
                        (self.project_id, source_id, limit),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """SELECT o.* FROM render_outputs AS o
                        JOIN render_jobs AS j ON j.job_id = o.job_id
                        WHERE j.project_id = ? AND j.status = 'completed'
                        ORDER BY j.created_at DESC, o.output_order LIMIT ?""",
                        (self.project_id, limit),
                    ).fetchall()
        except sqlite3.Error as exc:
            raise ClipGenerationError(f"Exported clips could not be loaded: {exc}") from exc
        return [_output_from_row(row) for row in rows]

    def delete_output(
        self,
        output_id: str,
        *,
        delete_file: bool = True,
        protected_paths: tuple[Path, ...] = (),
    ) -> Path | None:
        """Delete an exported clip from disk (if present) and remove its history row."""
        try:
            with self._connect() as connection:
                row = connection.execute(
                    """SELECT o.file_path FROM render_outputs AS o
                    JOIN render_jobs AS j ON j.job_id = o.job_id
                    WHERE o.output_id = ? AND j.project_id = ?""",
                    (output_id, self.project_id),
                ).fetchone()
                if row is None:
                    return None
                target_path = Path(row["file_path"]).resolve()
                protected = {p.expanduser().resolve() for p in protected_paths}
                if target_path in protected:
                    raise ClipGenerationError("Refusing to delete a protected source video file.")
                if delete_file and target_path.exists():
                    try:
                        target_path.unlink()
                    except OSError as exc:
                        raise ClipGenerationError(
                            f"Could not delete exported file '{target_path.name}'. Close any player using it and try again."
                        ) from exc
                connection.execute(
                    "DELETE FROM render_outputs WHERE output_id = ?",
                    (output_id,),
                )
                return target_path
        except ClipGenerationError:
            raise
        except sqlite3.Error as exc:
            raise ClipGenerationError(f"Could not remove exported clip from project history: {exc}") from exc

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()


def _job_from_row(row: sqlite3.Row) -> RenderJob:
    return RenderJob(
        job_id=row["job_id"],
        project_id=row["project_id"],
        source_id=row["source_id"],
        status=row["status"],
        output_directory=Path(row["output_directory"]),
        configuration=json.loads(row["configuration_json"]),
        created_at=row["created_at"],
        completed_at=row["completed_at"],
        error_message=row["error_message"],
    )


def _output_from_row(row: sqlite3.Row) -> RenderOutput:
    segments = json.loads(row["segment_mapping_json"])
    parsed_segments: list[ClipSegment] = []
    for segment in segments:
        data = {
            **segment,
            "linked_candidate_ids": tuple(segment.get("linked_candidate_ids", ())),
        }
        parsed_segments.append(ClipSegment(**data))
    return RenderOutput(
        output_id=row["output_id"],
        job_id=row["job_id"],
        output_order=row["output_order"],
        file_path=Path(row["file_path"]),
        duration_ms=row["duration_ms"],
        width=row["width"],
        height=row["height"],
        frame_rate=row["frame_rate"],
        video_codec=row["video_codec"],
        audio_codec=row["audio_codec"],
        file_size_bytes=row["file_size_bytes"],
        segment_mapping=tuple(parsed_segments),
        created_at=row["created_at"],
    )
