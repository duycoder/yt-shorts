"""Non-destructive local media import and stable source identity."""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sports_shorts.core.errors import ImportCancelled, MediaImportError
from sports_shorts.media.models import (
    AuthorizationStatus,
    ImportStatus,
    MediaSource,
    SourceType,
)
from sports_shorts.media.probe import MediaProbe, ProgressCallback
from sports_shorts.media.source_adapters.local_file import LocalFileAdapter
from sports_shorts.projects.repository import ProjectRepository

logger = logging.getLogger(__name__)


class MediaImportService:
    def __init__(self, probe: MediaProbe | None = None, local_adapter: LocalFileAdapter | None = None) -> None:
        self.probe = probe or MediaProbe()
        self.local_adapter = local_adapter or LocalFileAdapter()

    def import_local_file(
        self,
        repository: ProjectRepository,
        file_path: str | Path,
        progress: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> MediaSource:
        path = self.local_adapter.resolve(file_path)
        before = path.stat()
        self._check_cancelled(cancel_event)
        metadata = self.probe.inspect(
            path,
            cancel_event=cancel_event,
            progress=progress,
        )
        if progress:
            progress(50, "Recording a SHA-256 source identity…")
        digest = _hash_file(path, before.st_size, progress, cancel_event)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise MediaImportError("The source changed while it was being imported. No project record was saved.")
        self._check_cancelled(cancel_event)

        source = MediaSource(
            source_id=uuid.uuid4().hex,
            source_type=SourceType.LOCAL_FILE,
            display_name=path.name,
            local_path=str(path),
            source_uri=None,
            authorization_status=AuthorizationStatus.NOT_REQUIRED,
            import_status=ImportStatus.IMPORTED,
            created_at=datetime.now(timezone.utc).isoformat(),
            sha256=digest,
            metadata=metadata,
        )
        repository.add_source(source)
        logger.info(
            "Imported local source",
            extra={"event": "source_imported", "project_id": repository.project.project_id, "source_id": source.source_id},
        )
        if progress:
            progress(100, "Source imported.")
        return source

    @staticmethod
    def _check_cancelled(cancel_event: threading.Event | None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise ImportCancelled("Video import was cancelled. No project record was saved.")


def _hash_file(
    path: Path,
    file_size: int,
    progress: ProgressCallback | None,
    cancel_event: threading.Event | None,
) -> str:
    digest = hashlib.sha256()
    bytes_read = 0
    try:
        with path.open("rb") as source_file:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise ImportCancelled("Video import was cancelled. No project record was saved.")
                chunk = source_file.read(4 * 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                bytes_read += len(chunk)
                if progress and file_size:
                    percent = min(95, 50 + int(45 * bytes_read / file_size))
                    progress(percent, "Recording a SHA-256 source identity…")
    except OSError as exc:
        raise MediaImportError(f"The selected file could not be read: {exc}") from exc
    return digest.hexdigest()
