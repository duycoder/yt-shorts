"""Cancellable background worker for local highlight analysis."""

from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

from sports_shorts.core.errors import AnalysisCancelled, SportsShortsError
from sports_shorts.highlights.models import AnalysisConfig
from sports_shorts.highlights.semantic_models import HighlightRequest
from sports_shorts.highlights.service import AnalysisResult, HighlightAnalysisService
from sports_shorts.media.models import MediaSource
from sports_shorts.projects.repository import ProjectRepository


class AnalysisWorker(QThread):
    progress_changed = Signal(int, str)
    analysis_succeeded = Signal(object)
    analysis_failed = Signal(str)
    analysis_cancelled = Signal()

    def __init__(
        self,
        repository: ProjectRepository,
        source: MediaSource,
        config: AnalysisConfig,
        service: HighlightAnalysisService | None = None,
        request: HighlightRequest | None = None,
    ) -> None:
        super().__init__()
        self.repository = repository
        self.source = source
        self.config = config
        self.service = service or HighlightAnalysisService()
        self.request = request
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            result: AnalysisResult = self.service.analyze(
                self.repository,
                self.source,
                self.config,
                progress=self.progress_changed.emit,
                cancel_event=self.cancel_event,
                request=self.request,
            )
        except AnalysisCancelled:
            self.analysis_cancelled.emit()
        except SportsShortsError as exc:
            self.analysis_failed.emit(str(exc))
        except Exception as exc:  # contain unexpected failures within the worker boundary
            self.analysis_failed.emit(f"Highlight analysis failed: {exc}")
        else:
            self.analysis_succeeded.emit(result)
