"""Background media import worker so probing and hashing do not block the UI."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from sports_shorts.core.errors import ImportCancelled, SportsShortsError
from sports_shorts.media.import_service import MediaImportService
from sports_shorts.media.models import MediaSource
from sports_shorts.projects.repository import ProjectRepository


class ImportWorker(QThread):
    progress_changed = Signal(int, str)
    import_succeeded = Signal(object)
    import_failed = Signal(str)
    import_cancelled = Signal()

    def __init__(
        self,
        repository: ProjectRepository,
        file_path: str | Path,
        service: MediaImportService | None = None,
    ) -> None:
        super().__init__()
        self.repository = repository
        self.file_path = file_path
        self.service = service or MediaImportService()
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            source: MediaSource = self.service.import_local_file(
                self.repository,
                self.file_path,
                progress=self.progress_changed.emit,
                cancel_event=self.cancel_event,
            )
        except ImportCancelled:
            self.import_cancelled.emit()
        except SportsShortsError as exc:
            self.import_failed.emit(str(exc))
        except Exception as exc:  # keep unexpected failures inside the worker boundary
            self.import_failed.emit(f"The video could not be imported: {exc}")
        else:
            self.import_succeeded.emit(source)
