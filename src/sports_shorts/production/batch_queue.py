"""Persistent, bounded-concurrency batch render queue with safe restart recovery."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Mapping

from sports_shorts import __version__
from sports_shorts.clips.models import RenderConfig
from sports_shorts.clips.renderer import cleanup_stale_staging_dirs
from sports_shorts.clips.service import ClipGenerationService
from sports_shorts.composition.geometry import output_dimensions
from sports_shorts.core.contracts import (
    OutputProfile,
    RenderJobManifest,
    build_piecewise_timeline_map,
    hash_file_sha256,
)
from sports_shorts.core.errors import ProductionError, RenderCancelled, SportsShortsError
from sports_shorts.editing.models import AudioGainOperation, MusicTrackOperation
from sports_shorts.highlights.models import HighlightCandidate
from sports_shorts.media.models import MediaSource
from sports_shorts.production.naming import render_output_filename, resolve_safe_output_path
from sports_shorts.production.timeline import TimelineDocument
from sports_shorts.projects.repository import ProjectRepository

QUEUE_SCHEMA_VERSION = 2


def max_concurrency_limit(cpu_count: int | None = None) -> int:
    """Upper bound on concurrent FFmpeg renders based on available logical CPUs."""
    cores = cpu_count if cpu_count is not None else (os.cpu_count() or 2)
    return max(1, min(4, max(1, cores // 2)))


def recommended_max_concurrency(cpu_count: int | None = None) -> int:
    """Conservative default concurrency that keeps 4K/60m renders responsive without thrashing."""
    cores = cpu_count if cpu_count is not None else (os.cpu_count() or 2)
    if cores >= 8:
        return min(2, max_concurrency_limit(cores))
    return 1


class BatchJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    INTERRUPTED = "interrupted"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class BatchRenderJob:
    job_id: str
    project_id: str
    source_id: str
    composition_id: str
    title: str
    style_id: str | None
    style_version: str | None
    style_intensity: float
    output_directory: str
    naming_template: str
    output_path: str
    output_frame_rate: int | None
    document_snapshot: dict[str, Any]
    status: BatchJobStatus = BatchJobStatus.QUEUED
    progress: int = 0
    status_message: str = "Queued"
    error_details: str = ""
    created_at: str = ""
    started_at: str | None = None
    completed_at: str | None = None
    attempts: int = 0
    # V1.1 Core Contracts fields (CORE_CONTRACTS.md §10)
    revision_id: str = ""
    attempt_id: str = ""
    manifest: dict[str, Any] | None = None
    # V1.2 semantic highlight provenance (optional; backward-compatible)
    highlight_mode_id: str | None = None
    subject_label: str | None = None
    request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "source_id": self.source_id,
            "composition_id": self.composition_id,
            "revision_id": self.revision_id,
            "attempt_id": self.attempt_id,
            "title": self.title,
            "style_id": self.style_id,
            "style_version": self.style_version,
            "style_intensity": self.style_intensity,
            "output_directory": self.output_directory,
            "naming_template": self.naming_template,
            "output_path": self.output_path,
            "output_frame_rate": self.output_frame_rate,
            "document_snapshot": self.document_snapshot,
            "manifest": self.manifest,
            "status": self.status.value,
            "progress": self.progress,
            "status_message": self.status_message,
            "error_details": self.error_details,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "attempts": self.attempts,
        }
        if self.highlight_mode_id:
            payload["highlight_mode_id"] = self.highlight_mode_id
        if self.subject_label:
            payload["subject_label"] = self.subject_label
        if self.request_id:
            payload["request_id"] = self.request_id
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BatchRenderJob:
        raw_manifest = data.get("manifest")
        return cls(
            job_id=str(data["job_id"]),
            project_id=str(data["project_id"]),
            source_id=str(data["source_id"]),
            composition_id=str(data["composition_id"]),
            title=str(data.get("title", "Short")),
            style_id=data.get("style_id"),
            style_version=data.get("style_version"),
            style_intensity=float(data.get("style_intensity", 1.0)),
            output_directory=str(data["output_directory"]),
            naming_template=str(data["naming_template"]),
            output_path=str(data["output_path"]),
            output_frame_rate=int(data["output_frame_rate"]) if data.get("output_frame_rate") is not None else None,
            document_snapshot=dict(data["document_snapshot"]),
            status=BatchJobStatus(str(data.get("status", "queued"))),
            progress=int(data.get("progress", 0)),
            status_message=str(data.get("status_message", "")),
            error_details=str(data.get("error_details", "")),
            created_at=str(data.get("created_at", "")),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            attempts=int(data.get("attempts", 0)),
            revision_id=str(data.get("revision_id", "")),
            attempt_id=str(data.get("attempt_id", "")),
            manifest=dict(raw_manifest) if isinstance(raw_manifest, dict) else None,
            highlight_mode_id=str(data["highlight_mode_id"]) if data.get("highlight_mode_id") else None,
            subject_label=str(data["subject_label"]) if data.get("subject_label") else None,
            request_id=str(data["request_id"]) if data.get("request_id") else None,
        )


class BatchQueueRepository:
    """Atomic JSON persistence and restart recovery for project batch render queues."""

    def __init__(self, project_repository: ProjectRepository) -> None:
        self.project = project_repository.project
        self.queue_path = self.project.location / "batch_queue.json"

    def load_jobs(self) -> list[BatchRenderJob]:
        if not self.queue_path.is_file():
            return []
        try:
            raw = json.loads(self.queue_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ProductionError("Batch queue file is malformed.")
            version = int(raw.get("schema_version", QUEUE_SCHEMA_VERSION))
            if version > QUEUE_SCHEMA_VERSION:
                raise ProductionError(f"Unsupported batch queue schema version: {version}")
            return [BatchRenderJob.from_dict(item) for item in raw.get("jobs", ())]
        except ProductionError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ProductionError(f"Could not read persisted batch queue: {exc}") from exc

    def save_jobs(self, jobs: list[BatchRenderJob]) -> Path:
        payload = {
            "schema_version": QUEUE_SCHEMA_VERSION,
            "project_id": self.project.project_id,
            "jobs": [job.to_dict() for job in jobs],
        }
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        try:
            self.queue_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".batch_queue_", suffix=".tmp", dir=self.queue_path.parent)
            temp_path = Path(temp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                os.replace(temp_path, self.queue_path)
            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)
        except OSError as exc:
            raise ProductionError(f"Could not persist batch queue state: {exc}") from exc
        return self.queue_path

    def recover_after_restart(
        self,
        sources_by_id: Mapping[str, MediaSource],
    ) -> tuple[list[BatchRenderJob], tuple[str, ...]]:
        """Recover interrupted RUNNING jobs or clearly report non-recoverable jobs after restart."""
        jobs = self.load_jobs()
        notes: list[str] = []
        changed = False
        recovered: list[BatchRenderJob] = []

        for job in jobs:
            if job.status in {BatchJobStatus.RUNNING, BatchJobStatus.QUEUED, BatchJobStatus.INTERRUPTED}:
                src = sources_by_id.get(job.source_id)
                source_ok = bool(src and src.local_path and Path(src.local_path).is_file())
                doc_ok = True
                try:
                    TimelineDocument.from_dict(job.document_snapshot)
                    if job.manifest is not None:
                        RenderJobManifest.from_dict(job.manifest)
                except Exception:
                    doc_ok = False

                if job.output_directory and job.status is BatchJobStatus.RUNNING:
                    cleanup_stale_staging_dirs(Path(job.output_directory), max_age_hours=0.0)

                if not source_ok:
                    changed = True
                    msg = "Non-recoverable after restart: source video file is missing."
                    notes.append(f"Job {job.job_id[:8]} ({job.title}): {msg}")
                    recovered.append(
                        replace(
                            job,
                            status=BatchJobStatus.FAILED,
                            progress=0,
                            status_message="Failed (source missing)",
                            error_details=msg,
                            completed_at=_utc_now(),
                        )
                    )
                elif not doc_ok:
                    changed = True
                    msg = "Non-recoverable after restart: saved timeline snapshot or manifest is corrupt."
                    notes.append(f"Job {job.job_id[:8]} ({job.title}): {msg}")
                    recovered.append(
                        replace(
                            job,
                            status=BatchJobStatus.FAILED,
                            progress=0,
                            status_message="Failed (corrupt job state)",
                            error_details=msg,
                            completed_at=_utc_now(),
                        )
                    )
                elif job.status is BatchJobStatus.RUNNING:
                    changed = True
                    note = (
                        "Interrupted at shutdown (no mid-render checkpoint); "
                        "restart from beginning with a new attempt."
                    )
                    notes.append(f"Job {job.job_id[:8]} ({job.title}): {note}")
                    recovered.append(
                        replace(
                            job,
                            status=BatchJobStatus.INTERRUPTED,
                            progress=0,
                            status_message=note,
                            error_details="",
                            started_at=None,
                        )
                    )
                else:
                    recovered.append(job)
            else:
                recovered.append(job)

        if changed:
            self.save_jobs(recovered)
        return recovered, tuple(notes)


QueueUpdateCallback = Callable[[BatchRenderJob], None]


class BatchQueueManager:
    """Thread-safe persistent batch render orchestrator with bounded concurrency."""

    def __init__(
        self,
        project_repository: ProjectRepository,
        sources_by_id: Mapping[str, MediaSource],
        candidates_by_source: Mapping[str, list[HighlightCandidate]] | None = None,
        clip_service: ClipGenerationService | None = None,
        max_concurrency: int | None = None,
        on_update: QueueUpdateCallback | None = None,
    ) -> None:
        self.project_repository = project_repository
        self.sources_by_id = dict(sources_by_id)
        self.candidates_by_source = {k: list(v) for k, v in (candidates_by_source or {}).items()}
        self.clip_service = clip_service or ClipGenerationService()
        self.repository = BatchQueueRepository(project_repository)
        self.on_update = on_update
        self._lock = threading.RLock()
        self._concurrency_cap = max_concurrency_limit()
        requested = recommended_max_concurrency() if max_concurrency is None else int(max_concurrency)
        self._max_concurrency = max(1, min(self._concurrency_cap, requested))
        self._executor = ThreadPoolExecutor(max_workers=self._concurrency_cap, thread_name_prefix="batch-render")
        self._cancel_events: dict[str, threading.Event] = {}
        self._active_workers: dict[str, threading.Event] = {}
        self._futures: dict[str, Future[None]] = {}
        self._jobs: dict[str, BatchRenderJob] = {}
        self._order: list[str] = []
        self._recovery_notes: tuple[str, ...] = ()
        self._paused_queue = False

        recovered, notes = self.repository.recover_after_restart(self.sources_by_id)
        self._recovery_notes = notes
        for job in recovered:
            self._jobs[job.job_id] = job
            self._order.append(job.job_id)

    @property
    def recovery_notes(self) -> tuple[str, ...]:
        return self._recovery_notes

    @property
    def max_concurrency(self) -> int:
        return self._max_concurrency

    @property
    def concurrency_cap(self) -> int:
        return self._concurrency_cap

    def set_max_concurrency(self, limit: int) -> None:
        with self._lock:
            self._max_concurrency = max(1, min(self._concurrency_cap, int(limit)))
            self._dispatch_locked()

    def list_jobs(self) -> list[BatchRenderJob]:
        with self._lock:
            return [self._jobs[jid] for jid in self._order if jid in self._jobs]

    def get_job(self, job_id: str) -> BatchRenderJob:
        with self._lock:
            if job_id not in self._jobs:
                raise ProductionError(f"Batch job {job_id!r} not found.")
            return self._jobs[job_id]

    def preview_output_path(
        self,
        document: TimelineDocument,
        output_directory: str | Path,
        naming_template: str | None = None,
    ) -> Path:
        with self._lock:
            reserved = {
                Path(job.output_path)
                for job in self._jobs.values()
                if job.status
                in {BatchJobStatus.QUEUED, BatchJobStatus.RUNNING, BatchJobStatus.PAUSED, BatchJobStatus.INTERRUPTED}
            }
            seq = len(self._jobs) + 1
            style_id = (
                str(document.style_metadata.get("style_id", "custom"))
                if isinstance(document.style_metadata, dict)
                else "custom"
            )
            filename = render_output_filename(
                naming_template or document.naming_template,
                project_name=self.project_repository.project.name,
                sport=document.sport.value,
                style_id=style_id,
                sequence=seq,
            )
            return resolve_safe_output_path(output_directory, filename, reserved_paths=reserved, avoid_collisions=True)

    def enqueue(
        self,
        document: TimelineDocument,
        output_directory: str | Path,
        *,
        naming_template: str | None = None,
        output_frame_rate: int | None = None,
        auto_start: bool = False,
    ) -> BatchRenderJob:
        if document.source_id not in self.sources_by_id:
            raise ProductionError("Cannot queue render: source media is not loaded in this project.")
        template = naming_template or document.naming_template
        out_dir = Path(output_directory).expanduser().resolve()
        with self._lock:
            resolved_path = self.preview_output_path(document, out_dir, template)
            style_meta = document.style_metadata if isinstance(document.style_metadata, dict) else {}
            source = self.sources_by_id[document.source_id]
            job_id = uuid.uuid4().hex[:12]
            revision_id = f"rev_{uuid.uuid4().hex[:10]}"
            initial_attempt_id = f"att-000-{uuid.uuid4().hex[:8]}"
            created_at = _utc_now()
            doc_snapshot = document.to_dict()
            manifest = _build_job_manifest(
                job_id=job_id,
                attempt_id=initial_attempt_id,
                project_id=self.project_repository.project.project_id,
                revision_id=revision_id,
                source=source,
                document=document,
                document_snapshot=doc_snapshot,
                output_frame_rate=output_frame_rate,
                destination_path=str(resolved_path),
                naming_template=template,
                created_at=created_at,
            )
            job = BatchRenderJob(
                job_id=job_id,
                project_id=self.project_repository.project.project_id,
                source_id=document.source_id,
                composition_id=document.document_id,
                title=document.title,
                style_id=str(style_meta["style_id"]) if "style_id" in style_meta else None,
                style_version=str(style_meta["version"]) if "version" in style_meta else None,
                style_intensity=float(style_meta.get("intensity", 1.0)),
                output_directory=str(out_dir),
                naming_template=template,
                output_path=str(resolved_path),
                output_frame_rate=output_frame_rate,
                document_snapshot=doc_snapshot,
                status=BatchJobStatus.QUEUED,
                progress=0,
                highlight_mode_id=document.highlight_mode_id,
                subject_label=document.subject_label,
                request_id=document.request_id,
                status_message="Queued",
                created_at=created_at,
                revision_id=revision_id,
                attempt_id=initial_attempt_id,
                manifest=manifest.to_dict(),
            )
            self._jobs[job.job_id] = job
            self._order.append(job.job_id)
            self._persist_locked()
            self._notify(job)
            if auto_start and not self._paused_queue:
                self._dispatch_locked()
            return job

    def start_queue(self, *, restart_interrupted: bool = True) -> None:
        with self._lock:
            self._paused_queue = False
            if restart_interrupted:
                for jid in list(self._order):
                    job = self._jobs.get(jid)
                    if job is not None and job.status is BatchJobStatus.INTERRUPTED:
                        self.retry_job(jid, auto_start=False)
            self._dispatch_locked()

    def pause_job(self, job_id: str) -> BatchRenderJob:
        with self._lock:
            job = self.get_job(job_id)
            if job.status is BatchJobStatus.QUEUED:
                updated = replace(job, status=BatchJobStatus.PAUSED, status_message="Paused")
                self._update_job_locked(updated)
                return updated
            if job.status is BatchJobStatus.RUNNING:
                # Safe pause of an active FFmpeg render stops it cleanly and preserves PAUSED state for resume.
                ev = self._cancel_events.get(job_id)
                if ev is not None:
                    ev.set()
                updated = replace(job, status=BatchJobStatus.PAUSED, status_message="Pausing safely…")
                self._update_job_locked(updated)
                return updated
            return job

    def resume_job(self, job_id: str, *, auto_start: bool = True) -> BatchRenderJob:
        with self._lock:
            job = self.get_job(job_id)
            if job.status is not BatchJobStatus.PAUSED:
                return job
            updated = replace(job, status=BatchJobStatus.QUEUED, progress=0, status_message="Resumed (queued)")
            self._update_job_locked(updated)
            if auto_start and not self._paused_queue:
                self._dispatch_locked()
            return updated

    def cancel_job(self, job_id: str) -> BatchRenderJob:
        with self._lock:
            job = self.get_job(job_id)
            if job.status in {BatchJobStatus.COMPLETED, BatchJobStatus.FAILED, BatchJobStatus.CANCELLED}:
                return job
            ev = self._cancel_events.get(job_id)
            if ev is not None:
                ev.set()
            updated = replace(
                job,
                status=BatchJobStatus.CANCELLED,
                status_message="Cancelled safely",
                completed_at=_utc_now(),
            )
            self._update_job_locked(updated)
            self._dispatch_locked()
            return updated

    def retry_job(self, job_id: str, *, auto_start: bool = True) -> BatchRenderJob:
        with self._lock:
            job = self.get_job(job_id)
            if job.status not in {BatchJobStatus.FAILED, BatchJobStatus.CANCELLED, BatchJobStatus.INTERRUPTED}:
                raise ProductionError("Only failed, cancelled, or interrupted jobs can be retried.")
            # Re-verify collision-free output path before re-queueing so no existing file is ever overwritten!
            reserved = {
                Path(other.output_path)
                for oid, other in self._jobs.items()
                if oid != job_id
                and other.status
                in {BatchJobStatus.QUEUED, BatchJobStatus.RUNNING, BatchJobStatus.PAUSED, BatchJobStatus.INTERRUPTED}
            }
            safe_path = resolve_safe_output_path(
                job.output_directory,
                Path(job.output_path).name,
                reserved_paths=reserved,
                avoid_collisions=True,
            )
            next_attempt_id = f"att-{job.attempts + 1:03d}-{uuid.uuid4().hex[:8]}"
            updated_manifest = job.manifest
            if isinstance(job.manifest, dict):
                updated_manifest = (
                    RenderJobManifest.from_dict(job.manifest)
                    .with_new_attempt(next_attempt_id, destination_path=str(safe_path))
                    .to_dict()
                )
            updated = replace(
                job,
                output_path=str(safe_path),
                attempt_id=next_attempt_id,
                manifest=updated_manifest,
                status=BatchJobStatus.QUEUED,
                progress=0,
                status_message="Re-queued for fresh attempt",
                error_details="",
                started_at=None,
                completed_at=None,
            )
            self._update_job_locked(updated)
            if auto_start and not self._paused_queue:
                self._dispatch_locked()
            return updated

    def remove_job(self, job_id: str) -> None:
        with self._lock:
            job = self.get_job(job_id)
            if job.status is BatchJobStatus.RUNNING or job_id in self._active_workers:
                raise ProductionError("Wait for a running or cancelling job to stop before removing it from the queue.")
            del self._jobs[job_id]
            self._order = [jid for jid in self._order if jid != job_id]
            self._persist_locked()

    def wait_until_idle(self, timeout_seconds: float = 120.0) -> None:
        deadline = datetime.now(timezone.utc).timestamp() + timeout_seconds
        while True:
            with self._lock:
                active = [f for f in self._futures.values() if not f.done()]
                queued = [j for j in self._jobs.values() if j.status is BatchJobStatus.QUEUED]
            if not active and (not queued or self._paused_queue):
                return
            if datetime.now(timezone.utc).timestamp() >= deadline:
                raise TimeoutError("Timed out waiting for batch render queue to finish.")
            for fut in active:
                try:
                    fut.result(timeout=0.1)
                except Exception:
                    pass

    def shutdown(self) -> None:
        with self._lock:
            self._paused_queue = True
            for ev in self._cancel_events.values():
                ev.set()
        self._executor.shutdown(wait=True, cancel_futures=True)

    # ------------------------------------------------------------------
    # Internal worker execution
    # ------------------------------------------------------------------
    def _dispatch_locked(self) -> None:
        if self._paused_queue:
            return
        active_count = len(self._active_workers)
        if active_count >= self._max_concurrency:
            return
        for jid in self._order:
            if active_count >= self._max_concurrency:
                break
            job = self._jobs.get(jid)
            if job is None or job.status is not BatchJobStatus.QUEUED:
                continue
            if jid in self._active_workers:
                # Previous worker is still unwinding after pause/cancel; its finally block will re-dispatch.
                continue
            ev = threading.Event()
            self._cancel_events[jid] = ev
            self._active_workers[jid] = ev
            next_attempt = job.attempts + 1
            run_attempt_id = f"att-{next_attempt:03d}-{uuid.uuid4().hex[:8]}"
            updated_manifest = job.manifest
            if isinstance(job.manifest, dict):
                updated_manifest = (
                    RenderJobManifest.from_dict(job.manifest)
                    .with_new_attempt(run_attempt_id, destination_path=job.output_path)
                    .to_dict()
                )
            started = replace(
                job,
                status=BatchJobStatus.RUNNING,
                progress=1,
                status_message="Starting render…",
                error_details="",
                started_at=_utc_now(),
                attempts=next_attempt,
                attempt_id=run_attempt_id,
                manifest=updated_manifest,
            )
            self._update_job_locked(started)
            self._futures[jid] = self._executor.submit(self._run_worker, jid, ev)
            active_count += 1

    def _run_worker(self, job_id: str, cancel_event: threading.Event) -> None:
        try:
            job = self.get_job(job_id)
            source = self.sources_by_id.get(job.source_id)
            if source is None:
                raise ProductionError("Source video record was not found in the open project.")
            frozen_edl = (
                job.manifest["edl_snapshot"]
                if isinstance(job.manifest, dict) and isinstance(job.manifest.get("edl_snapshot"), dict)
                else job.document_snapshot
            )
            doc = TimelineDocument.from_dict(frozen_edl)
            short_comp = doc.to_short_composition(source, output_frame_rate=job.output_frame_rate)
            if isinstance(job.manifest, dict) and isinstance(job.manifest.get("output_profile"), dict):
                frozen_profile = OutputProfile.from_dict(job.manifest["output_profile"])
                short_comp = replace(
                    short_comp,
                    revision_id=str(job.manifest.get("revision_id") or short_comp.revision_id),
                    output_profile_spec=frozen_profile,
                )

            # Final collision safety check right before launching FFmpeg (never overwrite silently!)
            target_path = Path(job.output_path)
            if target_path.exists():
                raise ProductionError(
                    f"Output file already exists and was not overwritten: {target_path.name}"
                )

            render_cfg = RenderConfig(
                output_directory=Path(job.output_directory),
                output_frame_rate=job.output_frame_rate,
                composition=doc.composition_config,
                edit_plan=doc.edit_plan,
                style_metadata=doc.style_metadata,
                output_filenames=(target_path.name,),
            )

            def on_progress(percent: int, message: str) -> None:
                with self._lock:
                    if self._active_workers.get(job_id) is not cancel_event:
                        return
                    cur = self._jobs.get(job_id)
                    if cur and cur.status is BatchJobStatus.RUNNING:
                        upd = replace(cur, progress=max(1, min(99, percent)), status_message=message)
                        self._jobs[job_id] = upd
                        self._notify(upd)

            cands = self.candidates_by_source.get(job.source_id, [])
            result = self.clip_service.generate(
                self.project_repository,
                source,
                cands,
                render_cfg,
                progress=on_progress,
                cancel_event=cancel_event,
                preplanned_compositions=(short_comp,),
            )
            warn_txt = f" ({'; '.join(result.warnings)})" if result.warnings else ""
            with self._lock:
                cur = self._jobs.get(job_id)
                if cur is not None and self._active_workers.get(job_id) is cancel_event:
                    done = replace(
                        cur,
                        status=BatchJobStatus.COMPLETED,
                        progress=100,
                        status_message=f"Completed{warn_txt}",
                        error_details="",
                        completed_at=_utc_now(),
                    )
                    self._update_job_locked(done)
        except RenderCancelled:
            with self._lock:
                cur = self._jobs.get(job_id)
                if cur is not None and self._active_workers.get(job_id) is cancel_event:
                    if cur.status is BatchJobStatus.PAUSED:
                        paused = replace(cur, progress=0, status_message="Paused safely")
                        self._update_job_locked(paused)
                    elif cur.status is BatchJobStatus.QUEUED:
                        # User already resumed or retried while this worker was cancelling; leave QUEUED for re-dispatch.
                        pass
                    else:
                        cancelled = replace(
                            cur,
                            status=BatchJobStatus.CANCELLED,
                            progress=0,
                            status_message="Cancelled safely",
                            completed_at=_utc_now(),
                        )
                        self._update_job_locked(cancelled)
        except Exception as exc:
            message = str(exc) if isinstance(exc, SportsShortsError) else f"Render error: {exc}"
            with self._lock:
                cur = self._jobs.get(job_id)
                if (
                    cur is not None
                    and self._active_workers.get(job_id) is cancel_event
                    and cur.status not in {BatchJobStatus.CANCELLED, BatchJobStatus.PAUSED, BatchJobStatus.QUEUED}
                ):
                    failed = replace(
                        cur,
                        status=BatchJobStatus.FAILED,
                        status_message="Failed",
                        error_details=message[:600],
                        completed_at=_utc_now(),
                    )
                    self._update_job_locked(failed)
        finally:
            with self._lock:
                if self._cancel_events.get(job_id) is cancel_event:
                    self._cancel_events.pop(job_id, None)
                if self._active_workers.get(job_id) is cancel_event:
                    self._active_workers.pop(job_id, None)
                self._dispatch_locked()

    def _update_job_locked(self, job: BatchRenderJob) -> None:
        self._jobs[job.job_id] = job
        self._persist_locked()
        self._notify(job)

    def _persist_locked(self) -> None:
        ordered = [self._jobs[jid] for jid in self._order if jid in self._jobs]
        self.repository.save_jobs(ordered)

    def _notify(self, job: BatchRenderJob) -> None:
        if self.on_update is not None:
            try:
                self.on_update(job)
            except Exception:
                pass


def _build_job_manifest(
    *,
    job_id: str,
    attempt_id: str,
    project_id: str,
    revision_id: str,
    source: MediaSource,
    document: TimelineDocument,
    document_snapshot: dict[str, Any],
    output_frame_rate: int | None,
    destination_path: str,
    naming_template: str,
    created_at: str,
) -> RenderJobManifest:
    style_meta = document.style_metadata if isinstance(document.style_metadata, dict) else {}
    resolved_assets: list[dict[str, Any]] = []
    has_music_bed = False
    keep_commentary = True
    for op in document.edit_plan.enabled_operations():
        if isinstance(op, MusicTrackOperation):
            has_music_bed = True
            if op.asset_path:
                resolved_assets.append(
                    {
                        "asset_id": f"music_{Path(op.asset_path).stem}",
                        "asset_type": "music",
                        "path": str(Path(op.asset_path).expanduser().resolve()),
                        "sha256": hash_file_sha256(op.asset_path),
                        "required": True,
                    }
                )
        elif isinstance(op, AudioGainOperation):
            keep_commentary = op.keep_commentary

    out_w: int | None = None
    out_h: int | None = None
    if source.metadata is not None:
        ow, oh = output_dimensions(
            source.metadata.width,
            source.metadata.height,
            document.composition_config.aspect_ratio,
            output_width=document.composition_config.output_width,
        )
        out_w, out_h = ow, oh

    out_profile = OutputProfile.from_render_context(
        source_metadata=source.metadata,
        output_frame_rate=output_frame_rate,
        width=out_w,
        height=out_h,
        framing_mode=document.composition_config.framing_mode.value,
        aspect_ratio=document.composition_config.aspect_ratio.value,
        has_music_bed=has_music_bed,
        keep_commentary=keep_commentary,
    )
    tb_num = source.metadata.time_base_num if source.metadata else 1
    tb_den = source.metadata.time_base_den if source.metadata else 1_000
    stream_id = source.metadata.video_stream_id if source.metadata else "video_stream_0"
    pw_map = build_piecewise_timeline_map(
        document.segments,
        source_time_base_num=tb_num,
        source_time_base_den=tb_den,
        stream_id=stream_id,
    )
    return RenderJobManifest(
        job_id=job_id,
        attempt_id=attempt_id,
        project_id=project_id,
        composition_id=document.document_id,
        revision_id=revision_id,
        source_id=source.source_id,
        source_fingerprint=source.sha256,
        source_path=str(Path(source.local_path).expanduser().resolve()) if source.local_path else "",
        edl_snapshot=document_snapshot,
        style_profile_id=str(style_meta["style_id"]) if "style_id" in style_meta else None,
        style_version=str(style_meta["version"]) if "version" in style_meta else None,
        resolved_assets=tuple(resolved_assets),
        output_profile=out_profile,
        piecewise_timing_map=tuple(m.to_dict() for m in pw_map),
        render_settings={
            "output_frame_rate": output_frame_rate,
            "framing_mode": document.composition_config.framing_mode.value,
            "aspect_ratio": document.composition_config.aspect_ratio.value,
            "style_intensity": float(style_meta.get("intensity", 1.0)),
            "highlight_mode_id": document.highlight_mode_id,
            "subject_label": document.subject_label,
            "request_id": document.request_id,
        },
        app_version=__version__,
        render_engine_version="ffmpeg-v1.1",
        destination_path=destination_path,
        naming_template=naming_template,
        created_at=created_at,
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
