"""Cancellable background worker for Phase 3 clip generation."""

from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

from sports_shorts.clips.models import RenderConfig
from sports_shorts.clips.renderer import FfmpegRenderer
from sports_shorts.clips.service import ClipGenerationService, RenderResult
from sports_shorts.core.errors import RenderCancelled, SportsShortsError
from sports_shorts.core.runtime_config import RuntimeSettingsStore
from sports_shorts.highlights.models import HighlightCandidate
from sports_shorts.media.models import MediaSource
from sports_shorts.projects.repository import ProjectRepository


class ClipWorker(QThread):
    progress_changed = Signal(int, str)
    generation_succeeded = Signal(object)
    generation_failed = Signal(str)
    generation_cancelled = Signal()

    def __init__(
        self,
        repository: ProjectRepository,
        source: MediaSource,
        candidates: list[HighlightCandidate],
        config: RenderConfig,
        service: ClipGenerationService | None = None,
    ) -> None:
        super().__init__()
        self.repository = repository
        self.source = source
        self.candidates = candidates
        self.config = config
        if service is not None:
            self.service = service
        else:
            prefs = RuntimeSettingsStore().load()
            self.service = ClipGenerationService(
                renderer=FfmpegRenderer(encoder_preference=prefs.encoder_preference)
            )
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            result: RenderResult = self.service.generate(
                self.repository,
                self.source,
                self.candidates,
                self.config,
                progress=self.progress_changed.emit,
                cancel_event=self.cancel_event,
            )
        except RenderCancelled:
            self.generation_cancelled.emit()
        except SportsShortsError as exc:
            self.generation_failed.emit(str(exc))
        except Exception as exc:  # contain unexpected failures within the worker boundary
            self.generation_failed.emit(f"Clip generation failed: {exc}")
        else:
            self.generation_succeeded.emit(result)
