"""Orchestrate EDL planning, rendering, integrity checks, and export history."""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace as dataclass_replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sports_shorts.clips.models import RenderConfig, RenderJob, RenderOutput, ShortComposition
from sports_shorts.clips.planner import plan_compositions
from sports_shorts.clips.renderer import FfmpegRenderer, RenderProgress
from sports_shorts.clips.repository import RenderRepository
from sports_shorts.composition.service import CompositionService
from sports_shorts.core.contracts import OutputProfile, build_piecewise_timeline_map
from sports_shorts.core.errors import (
    ClipGenerationError,
    ImportCancelled,
    RenderCancelled,
    SportsShortsError,
)
from sports_shorts.editing.audio import AudioDiagnostics, AudioPeakInspector
from sports_shorts.editing.planner import PreparedCompositionEdits, prepare_composition_edits
from sports_shorts.highlights.models import HighlightCandidate
from sports_shorts.media.models import MediaSource
from sports_shorts.media.probe import MediaProbe
from sports_shorts.projects.repository import ProjectRepository
from sports_shorts.quality.metrics import (
    PerformanceMetric,
    PerformanceMetricsRecorder,
    current_process_rss_mb,
)
from sports_shorts.quality.validator import ExportQualityReport, ExportQualityValidator


@dataclass(frozen=True, slots=True)
class RenderResult:
    job: RenderJob
    compositions: tuple[ShortComposition, ...]
    outputs: tuple[RenderOutput, ...]
    warnings: tuple[str, ...] = ()
    audio_diagnostics: tuple[AudioDiagnostics, ...] = ()
    quality_reports: tuple[ExportQualityReport, ...] = ()


class ClipGenerationService:
    def __init__(
        self,
        renderer: FfmpegRenderer | None = None,
        probe: MediaProbe | None = None,
        composer: CompositionService | None = None,
        audio_inspector: AudioPeakInspector | None = None,
        quality_validator: ExportQualityValidator | None = None,
        metrics_recorder: PerformanceMetricsRecorder | None = None,
    ) -> None:
        self.renderer = renderer or FfmpegRenderer()
        self.probe = probe or MediaProbe()
        self.composer = composer or CompositionService()
        self.audio_inspector = audio_inspector or AudioPeakInspector()
        self.quality_validator = quality_validator or ExportQualityValidator(
            ffmpeg_path=getattr(self.renderer, "ffmpeg_path", None),
            ffprobe_path=getattr(self.probe, "ffprobe_path", None),
            audio_inspector=self.audio_inspector,
        )
        self.metrics_recorder = metrics_recorder or PerformanceMetricsRecorder()

    def generate(
        self,
        project_repository: ProjectRepository,
        source: MediaSource,
        candidates: list[HighlightCandidate] | tuple[HighlightCandidate, ...],
        config: RenderConfig,
        progress: RenderProgress | None = None,
        cancel_event: threading.Event | None = None,
        preplanned_compositions: tuple[ShortComposition, ...] | None = None,
    ) -> RenderResult:
        compositions = (
            preplanned_compositions
            if preplanned_compositions is not None
            else plan_compositions(source, candidates, config)
        )
        _check_cancelled(cancel_event)
        if not source.local_path or not Path(source.local_path).is_file():
            raise ClipGenerationError("The source video is missing or is not a local file.")

        preanalyzed_hits_by_comp_id: dict[str, object] = {}
        tight_trim_warnings: list[str] = []
        if config.rally_hud.tight_trim_enabled:
            from sports_shorts.rally_hud.trim_optimizer import tighten_compositions_with_audio

            if progress:
                progress(1, "Tightening clip start/end around rally hits…")
            compositions, preanalyzed_hits_by_comp_id, trim_warns = tighten_compositions_with_audio(
                source,
                compositions,
                config.rally_hud,
                ffmpeg_path=getattr(self.renderer, "ffmpeg_path", None),
                cancel_event=cancel_event,
            )
            tight_trim_warnings.extend(trim_warns)

        if progress:
            progress(2, "Planning vertical framing…")
        default_sport = candidates[0].sport if candidates else None
        from sports_shorts.highlights.models import Sport

        effective_sport = config.composition.sport_policy or default_sport or Sport.GENERAL
        compositions = self.composer.prepare(
            source,
            compositions,
            config.composition,
            sport=effective_sport,
            progress=(
                (lambda percent, message: progress(int(percent * 0.15), message))
                if progress
                else None
            ),
            cancel_event=cancel_event,
        )

        # Validate Phase 5 editing operations up front before opening a render_jobs row.
        edit_warnings: list[str] = list(tight_trim_warnings)
        prepared_by_comp_id: dict[str, PreparedCompositionEdits] = {}
        candidates_map = {item.candidate_id: item for item in candidates}
        if config.edit_plan.has_active_effects:
            expanded_plan = None
            for comp in compositions:
                prepared = prepare_composition_edits(
                    source,
                    comp,
                    config.edit_plan,
                    output_frame_rate=config.output_frame_rate,
                    candidates_by_id=candidates_map,
                )
                prepared_by_comp_id[comp.composition_id] = prepared
                edit_warnings.extend(prepared.warnings)
                if expanded_plan is None and len(compositions) == 1:
                    expanded_plan = prepared.effective_plan
            if len(compositions) == 1 and expanded_plan is not None and (
                config.edit_plan.zoom_preset.value != "off" or config.edit_plan.slowmo_preset.value != "off"
            ):
                config = dataclass_replace(config, edit_plan=expanded_plan)

        if config.output_filenames is None:
            output_dir = Path(config.output_directory).expanduser().resolve()
            auto_names = _next_available_filenames(output_dir, len(compositions))
            config = dataclass_replace(config, output_filenames=auto_names)

        # Build immutable V1.1 OutputProfile snapshots and piecewise timeline maps for each composition.
        tb_num = source.metadata.time_base_num if source.metadata else 1
        tb_den = source.metadata.time_base_den if source.metadata else 1_000
        stream_id = source.metadata.video_stream_id if source.metadata else "video_stream_0"
        from sports_shorts.editing.models import AudioGainOperation, MusicTrackOperation

        has_music_bed = bool(
            config.edit_plan.has_active_effects
            and any(isinstance(op, MusicTrackOperation) for op in config.edit_plan.enabled_operations())
        )
        keep_commentary = True
        for op in config.edit_plan.enabled_operations():
            if isinstance(op, AudioGainOperation) and not op.keep_commentary:
                keep_commentary = False

        enriched_compositions: list[ShortComposition] = []
        profiles_by_comp_id: dict[str, OutputProfile] = {}
        for comp in compositions:
            prof_dict = comp.output_profile or {}
            out_profile = OutputProfile.from_render_context(
                source_metadata=source.metadata,
                output_frame_rate=config.output_frame_rate,
                width=int(prof_dict["width"]) if prof_dict.get("width") else None,
                height=int(prof_dict["height"]) if prof_dict.get("height") else None,
                framing_mode=str(prof_dict.get("framing_mode") or config.composition.framing_mode.value),
                aspect_ratio=str(prof_dict.get("aspect_ratio") or config.composition.aspect_ratio.value),
                has_music_bed=has_music_bed,
                keep_commentary=keep_commentary,
            )
            pw_map = build_piecewise_timeline_map(
                comp.segments,
                source_time_base_num=tb_num,
                source_time_base_den=tb_den,
                stream_id=stream_id,
                prepared_edits=prepared_by_comp_id.get(comp.composition_id),
            )
            profiles_by_comp_id[comp.composition_id] = out_profile
            enriched_compositions.append(
                dataclass_replace(comp, output_profile_spec=out_profile, piecewise_map=pw_map)
            )
        compositions = tuple(enriched_compositions)

        started_mono = time.monotonic()
        started_at = _utc_now()
        job_config_payload = _config_json(config)
        if compositions:
            first_comp = compositions[0]
            if first_comp.output_profile_spec is not None:
                job_config_payload["output_profile_v11"] = first_comp.output_profile_spec.to_dict()
            job_config_payload["piecewise_timing_map"] = [m.to_dict() for m in first_comp.piecewise_map]
        job = RenderJob(
            job_id=uuid.uuid4().hex,
            project_id=project_repository.project.project_id,
            source_id=source.source_id,
            status="running",
            output_directory=Path(config.output_directory).expanduser().resolve(),
            configuration=job_config_payload,
            created_at=started_at,
        )
        repository = RenderRepository(project_repository)
        repository.create_job(job)
        source_stat_before = Path(source.local_path).stat()
        artifacts = ()
        is_real_ffmpeg = getattr(getattr(self.renderer, "command_runner", None), "__func__", None) is FfmpegRenderer._run_ffmpeg
        encoder_name = lambda: getattr(getattr(self.renderer, "last_used_encoder", None), "codec", "libx264")
        try:
            render_kwargs: dict[str, Any] = {
                "progress": (
                    (lambda percent, message: progress(15 + int(percent * 0.80), message))
                    if progress
                    else None
                ),
                "cancel_event": cancel_event,
            }
            if isinstance(self.renderer, FfmpegRenderer):
                render_kwargs["prepared_edits_by_comp_id"] = prepared_by_comp_id
                if preanalyzed_hits_by_comp_id:
                    render_kwargs["preanalyzed_hits_by_comp_id"] = preanalyzed_hits_by_comp_id
                render_kwargs["sport"] = effective_sport.value
            artifacts = self.renderer.render(
                source,
                compositions,
                config,
                **render_kwargs,
            )
            for hud_warn in getattr(self.renderer, "last_hud_warnings", ()):
                if hud_warn not in edit_warnings:
                    edit_warnings.append(hud_warn)
            if config.rally_hud.export_youtube_metadata:
                yt_packs = getattr(self.renderer, "last_youtube_packs", ())
                if yt_packs:
                    from sports_shorts.clips.publish_planner import (
                        PublishCandidateItem,
                        merge_and_save_publish_schedule,
                    )

                    pub_items = [
                        PublishCandidateItem(
                            filename=pack.video_filename,
                            matchup_key=pack.matchup_key,
                            matchup_display=pack.matchup_display,
                            hook_style_id=pack.hook_style_id,
                            recommended_title=pack.primary_title,
                            duration_s=pack.telemetry.duration_s,
                            total_hits=pack.telemetry.total_hits,
                            hashtags=pack.hashtags,
                        )
                        for pack in yt_packs
                    ]
                    pub_plan, _pub_paths = merge_and_save_publish_schedule(
                        Path(config.output_directory).expanduser().resolve(),
                        pub_items,
                        max_per_day=config.rally_hud.publish_max_per_day,
                    )
                    for div_warn in pub_plan.diversity_warnings:
                        if div_warn not in edit_warnings:
                            edit_warnings.append(div_warn)
            _check_cancelled(cancel_event)
            _verify_source_hash(source, cancel_event, stat_before=source_stat_before)
            outputs: list[RenderOutput] = []
            diagnostics_list: list[AudioDiagnostics] = []
            quality_reports: list[ExportQualityReport] = []
            for index, artifact in enumerate(artifacts):
                _check_cancelled(cancel_event)
                try:
                    metadata = self.probe.inspect(artifact.file_path, cancel_event=cancel_event)
                except ImportCancelled as exc:
                    raise RenderCancelled("Rendering was cancelled while verifying the MP4 outputs.") from exc
                diag: AudioDiagnostics | None = None
                if is_real_ffmpeg and metadata.audio_stream_count > 0:
                    diag = self.audio_inspector.inspect(
                        artifact.file_path,
                        pre_warnings=tuple(dict.fromkeys(edit_warnings)),
                        cancel_event=cancel_event,
                    )
                    diagnostics_list.append(diag)
                    for warning in diag.warnings:
                        if warning not in edit_warnings:
                            edit_warnings.append(warning)
                q_report = self.quality_validator.validate(
                    artifact.file_path,
                    metadata,
                    source=source,
                    composition=artifact.composition,
                    config=config,
                    prepared_edits=prepared_by_comp_id.get(artifact.composition.composition_id),
                    audio_diagnostics=diag,
                    run_media_scans=is_real_ffmpeg,
                    cancel_event=cancel_event,
                    output_profile=profiles_by_comp_id.get(artifact.composition.composition_id)
                    or artifact.composition.output_profile_spec,
                )
                quality_reports.append(q_report)
                for q_warn in q_report.warnings:
                    if q_warn not in edit_warnings:
                        edit_warnings.append(q_warn)
                outputs.append(
                    RenderOutput(
                        output_id=uuid.uuid4().hex,
                        job_id=job.job_id,
                        output_order=index,
                        file_path=artifact.file_path,
                        duration_ms=metadata.duration_ms,
                        width=metadata.width,
                        height=metadata.height,
                        frame_rate=metadata.frame_rate,
                        video_codec=metadata.video_codec,
                        audio_codec=metadata.audio_codec,
                        file_size_bytes=metadata.file_size_bytes,
                        segment_mapping=artifact.composition.segments,
                        created_at=_utc_now(),
                    )
                )
                if progress:
                    progress(95 + int(4 * (index + 1) / max(1, len(artifacts))), "Validating exported MP4 quality…")

            _check_cancelled(cancel_event)
            completed_at = _utc_now()
            repository.complete_job(job.job_id, tuple(outputs), completed_at)
            completed_job = RenderJob(
                job_id=job.job_id,
                project_id=job.project_id,
                source_id=job.source_id,
                status="completed",
                output_directory=job.output_directory,
                configuration=job.configuration,
                created_at=job.created_at,
                completed_at=completed_at,
            )
            self.metrics_recorder.record(
                PerformanceMetric(
                    operation="render_shorts",
                    status="completed",
                    wall_ms=round((time.monotonic() - started_mono) * 1000),
                    media_duration_ms=sum(o.duration_ms for o in outputs),
                    width=outputs[0].width if outputs else 0,
                    height=outputs[0].height if outputs else 0,
                    encoder=encoder_name(),
                    peak_rss_mb=current_process_rss_mb(),
                    output_bytes=sum(o.file_size_bytes for o in outputs),
                )
            )
            if progress:
                progress(100, f"Exported {len(outputs)} validated MP4 file(s).")
            return RenderResult(
                completed_job,
                compositions,
                tuple(outputs),
                warnings=tuple(dict.fromkeys(edit_warnings)),
                audio_diagnostics=tuple(diagnostics_list),
                quality_reports=tuple(quality_reports),
            )
        except RenderCancelled:
            self.renderer.remove_artifacts(artifacts)
            repository.finish_job(job.job_id, "cancelled", _utc_now())
            self.metrics_recorder.record(
                PerformanceMetric(
                    operation="render_shorts",
                    status="cancelled",
                    wall_ms=round((time.monotonic() - started_mono) * 1000),
                    encoder=encoder_name(),
                    peak_rss_mb=current_process_rss_mb(),
                )
            )
            raise
        except Exception as exc:
            self.renderer.remove_artifacts(artifacts)
            message = str(exc) if isinstance(exc, SportsShortsError) else "Unexpected render failure. Check the video and FFmpeg installation."
            try:
                repository.finish_job(job.job_id, "failed", _utc_now(), message[:1_000])
            except ClipGenerationError:
                pass
            self.metrics_recorder.record(
                PerformanceMetric(
                    operation="render_shorts",
                    status="failed",
                    wall_ms=round((time.monotonic() - started_mono) * 1000),
                    encoder=encoder_name(),
                    peak_rss_mb=current_process_rss_mb(),
                )
            )
            if isinstance(exc, SportsShortsError):
                raise
            raise ClipGenerationError(message) from exc


def _config_json(config: RenderConfig) -> dict[str, object]:
    values = asdict(config)
    values["output_directory"] = str(config.output_directory.expanduser().resolve())
    values["mode"] = config.mode.value
    values["overlap_handling"] = config.overlap_handling.value
    values["motion_interpolation"] = config.motion_interpolation.value
    values["composition"] = config.composition.to_dict()
    values["edit_plan"] = config.edit_plan.to_dict()
    values["rally_hud"] = config.rally_hud.to_dict()
    return values


_FULL_HASH_THRESHOLD_BYTES = 256 * 1024 * 1024


def _verify_source_hash(
    source: MediaSource,
    cancel_event: threading.Event | None,
    stat_before=None,
) -> None:
    if not source.local_path or not source.sha256:
        return
    path = Path(source.local_path)
    try:
        stat_after = path.stat()
    except OSError as exc:
        raise ClipGenerationError("The source video could not be rechecked after rendering.") from exc

    # On multi-gigabyte 4K/60-min recordings (>256 MB), avoid re-reading 20+ GB on every render
    # when size and mtime are unchanged and the file remained strictly read-only.
    if (
        stat_before is not None
        and stat_after.st_size > _FULL_HASH_THRESHOLD_BYTES
        and (stat_before.st_size, stat_before.st_mtime_ns) == (stat_after.st_size, stat_after.st_mtime_ns)
    ):
        return

    digest = hashlib.sha256()
    try:
        with path.open("rb") as file:
            while True:
                _check_cancelled(cancel_event)
                block = file.read(4 * 1024 * 1024)
                if not block:
                    break
                digest.update(block)
    except OSError as exc:
        raise ClipGenerationError("The source video could not be rechecked after rendering.") from exc
    if digest.hexdigest() != source.sha256:
        raise ClipGenerationError("The source changed since import or during rendering. Generated outputs were removed.")


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Rendering was cancelled. No incomplete MP4 files were published.")


def _next_available_filenames(output_directory: Path, count: int) -> tuple[str, ...]:
    """Allocate the next unused short_NNN.mp4 filenames inside one shared exports folder."""
    allocated: list[str] = []
    seq = 1
    while len(allocated) < count:
        if seq > 99_999:
            raise ClipGenerationError("Too many exported files in this folder. Clean up old clips or choose a new folder.")
        candidate = f"short_{seq:03d}.mp4"
        if not (output_directory / candidate).exists():
            allocated.append(candidate)
        seq += 1
    return tuple(allocated)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
