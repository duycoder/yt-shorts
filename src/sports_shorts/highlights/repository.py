"""SQLite persistence for append-only highlight analysis runs and reviewed candidates."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from sports_shorts.core.errors import AnalysisError
from sports_shorts.highlights.models import (
    AnalysisRun,
    CandidateStatus,
    HighlightCandidate,
    Sensitivity,
    SignalEvidence,
    Sport,
)
from sports_shorts.projects.repository import ProjectRepository


class AnalysisRepository:
    def __init__(self, project_repository: ProjectRepository) -> None:
        self.project_id = project_repository.project.project_id
        self.database_path = project_repository.database_path

    def save_run_and_candidates(
        self,
        run: AnalysisRun,
        candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
    ) -> None:
        for candidate in candidates:
            if candidate.run_id != run.run_id or candidate.source_id != run.source_id:
                raise AnalysisError("Candidate source and run IDs must match their analysis run.")
            candidate.validate_duration(run.source_duration_ms)
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO analysis_runs (
                        run_id, project_id, source_id, sport, sensitivity, source_duration_ms,
                        configuration_json, detector_versions_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run.run_id,
                        self.project_id,
                        run.source_id,
                        run.sport.value,
                        run.sensitivity.value,
                        run.source_duration_ms,
                        json.dumps(run.configuration, ensure_ascii=False, sort_keys=True),
                        json.dumps(run.detector_versions, ensure_ascii=False, sort_keys=True),
                        run.created_at,
                    ),
                )
                for candidate in candidates:
                    self._insert_candidate(connection, candidate)
        except sqlite3.Error as exc:
            raise AnalysisError(f"The highlight analysis could not be saved: {exc}") from exc

    def save_candidates(self, run_id: str, candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...]) -> None:
        run = self.get_run(run_id)
        if run is None:
            raise AnalysisError("The analysis run for this candidate no longer exists.")
        for candidate in candidates:
            if candidate.run_id != run.run_id or candidate.source_id != run.source_id:
                raise AnalysisError("Candidate source and run IDs must match their analysis run.")
            candidate.validate_duration(run.source_duration_ms)
        try:
            with self._connect() as connection:
                for candidate in candidates:
                    self._insert_candidate(connection, candidate)
        except sqlite3.Error as exc:
            raise AnalysisError(f"The reviewed candidate could not be saved: {exc}") from exc

    def update_candidate(self, candidate: HighlightCandidate) -> None:
        run = self.get_run(candidate.run_id)
        if run is None or run.source_id != candidate.source_id:
            raise AnalysisError("The analysis run for this candidate no longer exists.")
        candidate.validate_duration(run.source_duration_ms)
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    """UPDATE highlight_candidates SET
                        start_ms = ?, end_ms = ?, overall_score = ?, confidence_label = ?,
                        evidence_json = ?, detector_versions_json = ?, status = ?, user_notes = ?
                    WHERE candidate_id = ? AND run_id = ? AND source_id = ?""",
                    (
                        candidate.start_ms,
                        candidate.end_ms,
                        candidate.overall_score,
                        candidate.confidence_label,
                        json.dumps([asdict(item) for item in candidate.evidence], ensure_ascii=False),
                        json.dumps(candidate.detector_versions, ensure_ascii=False, sort_keys=True),
                        candidate.status.value,
                        candidate.user_notes,
                        candidate.candidate_id,
                        candidate.run_id,
                        candidate.source_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise AnalysisError("This candidate was not found in the current project.")
        except sqlite3.Error as exc:
            raise AnalysisError(f"The reviewed candidate could not be updated: {exc}") from exc

    def save_review_changes(
        self,
        run_id: str,
        new_candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
        updated_candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
    ) -> None:
        run = self.get_run(run_id)
        if run is None:
            raise AnalysisError("The analysis run for these review changes no longer exists.")
        for candidate in (*new_candidates, *updated_candidates):
            if candidate.run_id != run.run_id or candidate.source_id != run.source_id:
                raise AnalysisError("Candidate source and run IDs must match their analysis run.")
            candidate.validate_duration(run.source_duration_ms)
        try:
            with self._connect() as connection:
                for candidate in updated_candidates:
                    cursor = connection.execute(
                        """UPDATE highlight_candidates SET
                            start_ms = ?, end_ms = ?, overall_score = ?, confidence_label = ?,
                            evidence_json = ?, detector_versions_json = ?, status = ?, user_notes = ?
                        WHERE candidate_id = ? AND run_id = ? AND source_id = ?""",
                        (
                            candidate.start_ms,
                            candidate.end_ms,
                            candidate.overall_score,
                            candidate.confidence_label,
                            json.dumps([asdict(item) for item in candidate.evidence], ensure_ascii=False),
                            json.dumps(candidate.detector_versions, ensure_ascii=False, sort_keys=True),
                            candidate.status.value,
                            candidate.user_notes,
                            candidate.candidate_id,
                            candidate.run_id,
                            candidate.source_id,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise AnalysisError("A candidate selected for review was not found in this project.")
                for candidate in new_candidates:
                    self._insert_candidate(connection, candidate)
        except sqlite3.Error as exc:
            raise AnalysisError(f"The review changes could not be saved atomically: {exc}") from exc

    def get_run(self, run_id: str) -> AnalysisRun | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT * FROM analysis_runs WHERE project_id = ? AND run_id = ?",
                    (self.project_id, run_id),
                ).fetchone()
        except sqlite3.Error as exc:
            raise AnalysisError(f"The saved analysis run could not be loaded: {exc}") from exc
        return _run_from_row(row) if row else None

    def latest_run(self, source_id: str) -> AnalysisRun | None:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    """SELECT * FROM analysis_runs WHERE project_id = ? AND source_id = ?
                    ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                    (self.project_id, source_id),
                ).fetchone()
        except sqlite3.Error as exc:
            raise AnalysisError(f"Saved analyses could not be loaded: {exc}") from exc
        return _run_from_row(row) if row else None

    def list_candidates(self, run_id: str) -> list[HighlightCandidate]:
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    """SELECT c.* FROM highlight_candidates AS c
                    JOIN analysis_runs AS r ON r.run_id = c.run_id
                    WHERE r.project_id = ? AND c.run_id = ?
                    ORDER BY c.overall_score DESC, c.start_ms, c.candidate_id""",
                    (self.project_id, run_id),
                ).fetchall()
        except sqlite3.Error as exc:
            raise AnalysisError(f"Saved candidates could not be loaded: {exc}") from exc
        return [_candidate_from_row(row) for row in rows]

    def has_reviewed_candidates(self, source_id: str) -> bool:
        try:
            with self._connect() as connection:
                row = connection.execute(
                    """SELECT 1 FROM highlight_candidates AS c
                    JOIN analysis_runs AS r ON r.run_id = c.run_id
                    WHERE r.project_id = ? AND c.source_id = ? AND c.status IN ('accepted', 'edited')
                    LIMIT 1""",
                    (self.project_id, source_id),
                ).fetchone()
        except sqlite3.Error as exc:
            raise AnalysisError(f"Review status could not be checked: {exc}") from exc
        return row is not None

    @staticmethod
    def _insert_candidate(connection: sqlite3.Connection, candidate: HighlightCandidate) -> None:
        connection.execute(
            """INSERT INTO highlight_candidates (
                candidate_id, run_id, source_id, start_ms, end_ms, sport, overall_score,
                confidence_label, evidence_json, detector_versions_json, status, user_notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                candidate.candidate_id,
                candidate.run_id,
                candidate.source_id,
                candidate.start_ms,
                candidate.end_ms,
                candidate.sport.value,
                candidate.overall_score,
                candidate.confidence_label,
                json.dumps([asdict(item) for item in candidate.evidence], ensure_ascii=False),
                json.dumps(candidate.detector_versions, ensure_ascii=False, sort_keys=True),
                candidate.status.value,
                candidate.user_notes,
                candidate.created_at,
            ),
        )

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


def _run_from_row(row: sqlite3.Row) -> AnalysisRun:
    return AnalysisRun(
        run_id=row["run_id"],
        source_id=row["source_id"],
        sport=Sport(row["sport"]),
        sensitivity=Sensitivity(row["sensitivity"]),
        source_duration_ms=row["source_duration_ms"],
        configuration=json.loads(row["configuration_json"]),
        detector_versions=json.loads(row["detector_versions_json"]),
        created_at=row["created_at"],
    )


def _candidate_from_row(row: sqlite3.Row) -> HighlightCandidate:
    return HighlightCandidate(
        candidate_id=row["candidate_id"],
        run_id=row["run_id"],
        source_id=row["source_id"],
        start_ms=row["start_ms"],
        end_ms=row["end_ms"],
        sport=Sport(row["sport"]),
        overall_score=row["overall_score"],
        confidence_label=row["confidence_label"],
        evidence=tuple(SignalEvidence(**item) for item in json.loads(row["evidence_json"])),
        detector_versions=json.loads(row["detector_versions_json"]),
        status=CandidateStatus(row["status"]),
        user_notes=row["user_notes"],
        created_at=row["created_at"],
    )
