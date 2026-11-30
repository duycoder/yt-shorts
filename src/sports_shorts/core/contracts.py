"""Normative V1.1 core contracts shared across Phases 1–8 (CORE_CONTRACTS.md).

Provides canonical rational MediaTime, CFR/VFR classification, timeline domains,
piecewise source-to-composition-to-output mapping, versioned OutputProfile,
media capability assessment, and immutable RenderJobManifest models.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Any, Sequence

CONTRACT_SCHEMA_VERSION = 1


class MediaClock(StrEnum):
    SOURCE_VIDEO = "source_video"
    SOURCE_AUDIO = "source_audio"
    COMPOSITION = "composition"
    OUTPUT = "output"


class TimelineDomain(StrEnum):
    SOURCE = "source"
    COMPOSITION = "composition"
    OUTPUT = "output"


class FrameRateType(StrEnum):
    CFR = "cfr"
    VFR = "vfr"
    UNKNOWN = "unknown"


class CoordinateSpace(StrEnum):
    SOURCE_NORMALIZED = "source_normalized"
    OUTPUT_NORMALIZED = "output_normalized"
    PIXEL = "pixel"


class MappingKind(StrEnum):
    LINEAR = "linear"
    SPEED_RAMP = "speed_ramp"
    FREEZE_HOLD = "freeze_hold"
    TRANSITION_OVERLAP = "transition_overlap"


class AspectPolicy(StrEnum):
    PRESERVE_SOURCE = "preserve_source"
    CROP = "crop"
    FIT_BACKGROUND = "fit_background"


class FrameRateMode(StrEnum):
    PRESERVE_SOURCE = "preserve_source"
    CONSTANT = "constant"


class AudioMode(StrEnum):
    PRESERVE = "preserve"
    ENCODE = "encode"
    NONE = "none"


class VideoQualityMode(StrEnum):
    CRF = "crf"
    BITRATE = "bitrate"


@dataclass(frozen=True, slots=True)
class MediaTime:
    """Canonical rational media timestamp per CORE_CONTRACTS.md §3.1."""

    value: int
    time_base_num: int = 1
    time_base_den: int = 1_000
    clock: MediaClock = MediaClock.SOURCE_VIDEO
    stream_id: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, int):
            raise ValueError("MediaTime.value must be an integer.")
        if isinstance(self.time_base_num, bool) or not isinstance(self.time_base_num, int) or self.time_base_num <= 0:
            raise ValueError("MediaTime.time_base_num must be a positive integer.")
        if isinstance(self.time_base_den, bool) or not isinstance(self.time_base_den, int) or self.time_base_den <= 0:
            raise ValueError("MediaTime.time_base_den must be a positive integer.")

    def as_fraction(self) -> Fraction:
        return Fraction(self.value * self.time_base_num, self.time_base_den)

    def to_seconds(self) -> float:
        return float(self.as_fraction())

    def to_ms(self) -> int:
        return round(self.as_fraction() * 1_000)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, MediaTime):
            return NotImplemented
        return self.as_fraction() < other.as_fraction()

    def __le__(self, other: object) -> bool:
        if not isinstance(other, MediaTime):
            return NotImplemented
        return self.as_fraction() <= other.as_fraction()

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, MediaTime):
            return NotImplemented
        return self.as_fraction() > other.as_fraction()

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, MediaTime):
            return NotImplemented
        return self.as_fraction() >= other.as_fraction()

    @classmethod
    def from_ms(
        cls,
        milliseconds: int,
        *,
        clock: MediaClock = MediaClock.SOURCE_VIDEO,
        time_base_num: int = 1,
        time_base_den: int = 1_000,
        stream_id: str | None = None,
    ) -> MediaTime:
        if time_base_num == 1 and time_base_den == 1_000:
            val = int(milliseconds)
        else:
            ticks = Fraction(int(milliseconds), 1_000) / Fraction(time_base_num, time_base_den)
            val = round(ticks)
        return cls(
            value=val,
            time_base_num=time_base_num,
            time_base_den=time_base_den,
            clock=clock,
            stream_id=stream_id,
        )

    @classmethod
    def from_fraction(
        cls,
        seconds: Fraction,
        *,
        clock: MediaClock = MediaClock.SOURCE_VIDEO,
        time_base_num: int = 1,
        time_base_den: int = 90_000,
        stream_id: str | None = None,
    ) -> MediaTime:
        ticks = seconds / Fraction(time_base_num, time_base_den)
        return cls(
            value=round(ticks),
            time_base_num=time_base_num,
            time_base_den=time_base_den,
            clock=clock,
            stream_id=stream_id,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "value": self.value,
            "time_base_num": self.time_base_num,
            "time_base_den": self.time_base_den,
            "clock": self.clock.value,
        }
        if self.stream_id is not None:
            payload["stream_id"] = self.stream_id
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MediaTime:
        return cls(
            value=int(data["value"]),
            time_base_num=int(data.get("time_base_num", 1)),
            time_base_den=int(data.get("time_base_den", 1_000)),
            clock=MediaClock(str(data.get("clock", MediaClock.SOURCE_VIDEO.value))),
            stream_id=data.get("stream_id"),
        )


@dataclass(frozen=True, slots=True)
class MediaCapabilityState:
    """Explicit separation between probeable, previewable, and renderable media states (Phase 1 V1.1)."""

    probeable: bool = True
    previewable: bool = True
    renderable: bool = True
    warnings: tuple[str, ...] = ()
    preview_backend: str = "PySide6 QMediaPlayer (Windows Media Foundation / FFmpeg)"

    def to_dict(self) -> dict[str, Any]:
        return {
            "probeable": self.probeable,
            "previewable": self.previewable,
            "renderable": self.renderable,
            "warnings": list(self.warnings),
            "preview_backend": self.preview_backend,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MediaCapabilityState:
        return cls(
            probeable=bool(data.get("probeable", True)),
            previewable=bool(data.get("previewable", True)),
            renderable=bool(data.get("renderable", True)),
            warnings=tuple(str(w) for w in data.get("warnings", ())),
            preview_backend=str(
                data.get("preview_backend", "PySide6 QMediaPlayer (Windows Media Foundation / FFmpeg)")
            ),
        )


@dataclass(frozen=True, slots=True)
class PiecewiseTimeMapping:
    """Explicit piecewise mapping between source, composition, and output timelines (CORE_CONTRACTS.md §4)."""

    segment_id: str
    source_id: str
    source_in: MediaTime
    source_out: MediaTime
    composition_in: MediaTime
    composition_out: MediaTime
    output_in: MediaTime | None = None
    output_out: MediaTime | None = None
    mapping_kind: MappingKind = MappingKind.LINEAR
    speed_factor: float = 1.0
    linked_candidate_id: str | None = None

    def __post_init__(self) -> None:
        if not self.segment_id.strip() or not self.source_id.strip():
            raise ValueError("PiecewiseTimeMapping requires segment_id and source_id.")
        if self.mapping_kind is MappingKind.FREEZE_HOLD:
            if self.source_out < self.source_in:
                raise ValueError("Freeze-hold mapping cannot have source_out < source_in.")
        elif self.source_out <= self.source_in:
            raise ValueError("PiecewiseTimeMapping requires source_in < source_out.")
        if self.speed_factor < 0.0:
            raise ValueError("speed_factor cannot be negative.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "source_id": self.source_id,
            "source_in": self.source_in.to_dict(),
            "source_out": self.source_out.to_dict(),
            "composition_in": self.composition_in.to_dict(),
            "composition_out": self.composition_out.to_dict(),
            "output_in": self.output_in.to_dict() if self.output_in is not None else None,
            "output_out": self.output_out.to_dict() if self.output_out is not None else None,
            "mapping_kind": self.mapping_kind.value,
            "speed_factor": self.speed_factor,
            "linked_candidate_id": self.linked_candidate_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PiecewiseTimeMapping:
        return cls(
            segment_id=str(data["segment_id"]),
            source_id=str(data["source_id"]),
            source_in=MediaTime.from_dict(data["source_in"]),
            source_out=MediaTime.from_dict(data["source_out"]),
            composition_in=MediaTime.from_dict(data["composition_in"]),
            composition_out=MediaTime.from_dict(data["composition_out"]),
            output_in=MediaTime.from_dict(data["output_in"]) if data.get("output_in") else None,
            output_out=MediaTime.from_dict(data["output_out"]) if data.get("output_out") else None,
            mapping_kind=MappingKind(str(data.get("mapping_kind", MappingKind.LINEAR.value))),
            speed_factor=float(data.get("speed_factor", 1.0)),
            linked_candidate_id=data.get("linked_candidate_id"),
        )


@dataclass(frozen=True, slots=True)
class OutputProfile:
    """Versioned, validated media-encoding OutputProfile per CORE_CONTRACTS.md §6."""

    profile_id: str = "default_mp4_h264"
    version: str = "1.0.0"
    schema_version: int = CONTRACT_SCHEMA_VERSION
    container: str = "mp4"
    video_codec: str = "h264"
    width: int | None = None
    height: int | None = None
    aspect_policy: AspectPolicy = AspectPolicy.PRESERVE_SOURCE
    frame_rate_mode: FrameRateMode = FrameRateMode.PRESERVE_SOURCE
    frame_rate_num: int | None = None
    frame_rate_den: int | None = None
    pixel_format: str = "yuv420p"
    video_quality_mode: VideoQualityMode = VideoQualityMode.CRF
    video_quality_value: str = "20"
    audio_mode: AudioMode = AudioMode.ENCODE
    audio_codec: str | None = "aac"
    audio_sample_rate: int | None = 48_000
    audio_channel_policy: str = "preserve"
    rotation_policy: str = "auto_orient"
    metadata_policy: str = "strip_unsafe"
    fallback_notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.profile_id.strip() or not self.version.strip():
            raise ValueError("OutputProfile requires profile_id and version.")
        if self.schema_version < 1:
            raise ValueError("OutputProfile.schema_version must be >= 1.")
        if (self.width is None) != (self.height is None):
            raise ValueError("OutputProfile width and height must both be set or both be None (preserve source).")
        if self.width is not None and (self.width <= 0 or self.height <= 0):
            raise ValueError("OutputProfile dimensions must be positive.")
        if self.frame_rate_mode is FrameRateMode.CONSTANT:
            if not self.frame_rate_num or not self.frame_rate_den or self.frame_rate_num <= 0 or self.frame_rate_den <= 0:
                raise ValueError("Constant frame rate mode requires positive frame_rate_num and frame_rate_den.")
        if self.audio_mode is AudioMode.ENCODE and not self.audio_codec:
            raise ValueError("AudioMode.ENCODE requires a non-empty audio_codec.")
        if not str(self.video_quality_value).strip():
            raise ValueError("OutputProfile requires a non-empty video_quality_value.")

    @property
    def frame_rate(self) -> float | None:
        if self.frame_rate_num and self.frame_rate_den:
            return float(Fraction(self.frame_rate_num, self.frame_rate_den))
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "version": self.version,
            "schema_version": self.schema_version,
            "container": self.container,
            "video_codec": self.video_codec,
            "width": self.width,
            "height": self.height,
            "aspect_policy": self.aspect_policy.value,
            "frame_rate_mode": self.frame_rate_mode.value,
            "frame_rate_num": self.frame_rate_num,
            "frame_rate_den": self.frame_rate_den,
            "pixel_format": self.pixel_format,
            "video_quality_mode": self.video_quality_mode.value,
            "video_quality_value": self.video_quality_value,
            "audio_mode": self.audio_mode.value,
            "audio_codec": self.audio_codec,
            "audio_sample_rate": self.audio_sample_rate,
            "audio_channel_policy": self.audio_channel_policy,
            "rotation_policy": self.rotation_policy,
            "metadata_policy": self.metadata_policy,
            "fallback_notes": list(self.fallback_notes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OutputProfile:
        return cls(
            profile_id=str(data.get("profile_id", "default_mp4_h264")),
            version=str(data.get("version", "1.0.0")),
            schema_version=int(data.get("schema_version", CONTRACT_SCHEMA_VERSION)),
            container=str(data.get("container", "mp4")),
            video_codec=str(data.get("video_codec", "h264")),
            width=int(data["width"]) if data.get("width") is not None else None,
            height=int(data["height"]) if data.get("height") is not None else None,
            aspect_policy=AspectPolicy(str(data.get("aspect_policy", AspectPolicy.PRESERVE_SOURCE.value))),
            frame_rate_mode=FrameRateMode(str(data.get("frame_rate_mode", FrameRateMode.PRESERVE_SOURCE.value))),
            frame_rate_num=int(data["frame_rate_num"]) if data.get("frame_rate_num") is not None else None,
            frame_rate_den=int(data["frame_rate_den"]) if data.get("frame_rate_den") is not None else None,
            pixel_format=str(data.get("pixel_format", "yuv420p")),
            video_quality_mode=VideoQualityMode(str(data.get("video_quality_mode", VideoQualityMode.CRF.value))),
            video_quality_value=str(data.get("video_quality_value", "20")),
            audio_mode=AudioMode(str(data.get("audio_mode", AudioMode.ENCODE.value))),
            audio_codec=data.get("audio_codec"),
            audio_sample_rate=int(data["audio_sample_rate"]) if data.get("audio_sample_rate") is not None else None,
            audio_channel_policy=str(data.get("audio_channel_policy", "preserve")),
            rotation_policy=str(data.get("rotation_policy", "auto_orient")),
            metadata_policy=str(data.get("metadata_policy", "strip_unsafe")),
            fallback_notes=tuple(str(n) for n in data.get("fallback_notes", ())),
        )

    @classmethod
    def from_render_context(
        cls,
        *,
        source_metadata: Any,
        output_frame_rate: int | None,
        width: int | None = None,
        height: int | None = None,
        framing_mode: str | None = None,
        aspect_ratio: str | None = None,
        has_music_bed: bool = False,
        keep_commentary: bool = True,
        encoder_codec: str = "h264",
    ) -> OutputProfile:
        """Build a deterministic, validated OutputProfile snapshot for a render."""
        fallbacks: list[str] = []
        has_source_audio = bool(source_metadata and getattr(source_metadata, "audio_stream_count", 0) > 0)
        expect_audio = (has_source_audio and keep_commentary) or has_music_bed

        if expect_audio:
            audio_mode = AudioMode.ENCODE
            audio_codec: str | None = "aac"
            audio_sample_rate: int | None = getattr(source_metadata, "audio_sample_rate", None) or 48_000
        else:
            audio_mode = AudioMode.NONE
            audio_codec = None
            audio_sample_rate = None
            if not has_source_audio:
                fallbacks.append("Source has no audio stream; rendering valid video-only MP4 without fabricating audio.")

        if framing_mode == "fit_background":
            aspect_policy = AspectPolicy.FIT_BACKGROUND
        elif framing_mode in {"smart_track", "center_crop", "manual", "broadcast_aware"}:
            aspect_policy = AspectPolicy.CROP
        else:
            aspect_policy = AspectPolicy.PRESERVE_SOURCE

        if output_frame_rate is not None:
            fps_mode = FrameRateMode.CONSTANT
            fps_num: int | None = int(output_frame_rate)
            fps_den: int | None = 1
        else:
            fps_mode = FrameRateMode.PRESERVE_SOURCE
            src_num = getattr(source_metadata, "frame_rate_numerator", 0) if source_metadata else 0
            src_den = getattr(source_metadata, "frame_rate_denominator", 1) if source_metadata else 1
            fps_num = src_num if src_num > 0 else None
            fps_den = src_den if src_num > 0 else None

        profile_id = f"mp4_{aspect_ratio or 'source'}_{aspect_policy.value}".replace(":", "x")
        return cls(
            profile_id=profile_id,
            version="1.1.0",
            container="mp4",
            video_codec=encoder_codec if encoder_codec in {"h264", "avc1"} else "h264",
            width=width,
            height=height,
            aspect_policy=aspect_policy,
            frame_rate_mode=fps_mode,
            frame_rate_num=fps_num,
            frame_rate_den=fps_den,
            pixel_format="yuv420p",
            video_quality_mode=VideoQualityMode.CRF,
            video_quality_value="20",
            audio_mode=audio_mode,
            audio_codec=audio_codec,
            audio_sample_rate=audio_sample_rate,
            audio_channel_policy="preserve",
            rotation_policy="auto_orient",
            metadata_policy="strip_unsafe",
            fallback_notes=tuple(fallbacks),
        )


@dataclass(frozen=True, slots=True)
class RenderJobManifest:
    """Immutable queue-time render manifest per CORE_CONTRACTS.md §10."""

    job_id: str
    attempt_id: str
    project_id: str
    composition_id: str
    revision_id: str
    source_id: str
    source_fingerprint: str | None
    source_path: str
    edl_snapshot: dict[str, Any]
    style_profile_id: str | None
    style_version: str | None
    resolved_assets: tuple[dict[str, Any], ...]
    output_profile: OutputProfile
    piecewise_timing_map: tuple[dict[str, Any], ...]
    render_settings: dict[str, Any]
    app_version: str
    render_engine_version: str
    destination_path: str
    naming_template: str
    created_at: str
    schema_version: int = CONTRACT_SCHEMA_VERSION

    def with_new_attempt(
        self,
        attempt_id: str,
        *,
        destination_path: str | None = None,
    ) -> RenderJobManifest:
        """Create a new attempt manifest without mutating EDL, style, assets, or OutputProfile."""
        return replace(
            self,
            attempt_id=attempt_id,
            destination_path=destination_path if destination_path is not None else self.destination_path,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "project_id": self.project_id,
            "composition_id": self.composition_id,
            "revision_id": self.revision_id,
            "source_id": self.source_id,
            "source_fingerprint": self.source_fingerprint,
            "source_path": self.source_path,
            "edl_snapshot": self.edl_snapshot,
            "style_profile_id": self.style_profile_id,
            "style_version": self.style_version,
            "resolved_assets": list(self.resolved_assets),
            "output_profile": self.output_profile.to_dict(),
            "piecewise_timing_map": list(self.piecewise_timing_map),
            "render_settings": self.render_settings,
            "app_version": self.app_version,
            "render_engine_version": self.render_engine_version,
            "destination_path": self.destination_path,
            "naming_template": self.naming_template,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RenderJobManifest:
        return cls(
            schema_version=int(data.get("schema_version", CONTRACT_SCHEMA_VERSION)),
            job_id=str(data["job_id"]),
            attempt_id=str(data["attempt_id"]),
            project_id=str(data["project_id"]),
            composition_id=str(data["composition_id"]),
            revision_id=str(data.get("revision_id", "")),
            source_id=str(data["source_id"]),
            source_fingerprint=data.get("source_fingerprint"),
            source_path=str(data.get("source_path", "")),
            edl_snapshot=dict(data.get("edl_snapshot", {})),
            style_profile_id=data.get("style_profile_id"),
            style_version=data.get("style_version"),
            resolved_assets=tuple(dict(a) for a in data.get("resolved_assets", ())),
            output_profile=OutputProfile.from_dict(dict(data.get("output_profile", {}))),
            piecewise_timing_map=tuple(dict(m) for m in data.get("piecewise_timing_map", ())),
            render_settings=dict(data.get("render_settings", {})),
            app_version=str(data.get("app_version", "0.1.0")),
            render_engine_version=str(data.get("render_engine_version", "ffmpeg-v1.1")),
            destination_path=str(data.get("destination_path", "")),
            naming_template=str(data.get("naming_template", "")),
            created_at=str(data.get("created_at", "")),
        )


def build_piecewise_timeline_map(
    segments: Sequence[Any],
    *,
    source_time_base_num: int = 1,
    source_time_base_den: int = 1_000,
    stream_id: str | None = "video_stream_0",
    prepared_edits: Any | None = None,
) -> tuple[PiecewiseTimeMapping, ...]:
    """Build explicit source -> composition -> output piecewise mapping records (CORE_CONTRACTS.md §4)."""
    records: list[PiecewiseTimeMapping] = []

    # Map composition_ms -> (segment, offset_in_segment) so timing slices resolve back to source.
    seg_spans: list[tuple[int, int, Any]] = []
    comp_cursor = 0
    for idx, seg in enumerate(segments):
        dur = int(seg.source_end_ms) - int(seg.source_start_ms)
        seg_spans.append((comp_cursor, comp_cursor + dur, seg))
        comp_cursor += dur

    def _source_segment_at(comp_ms: int) -> tuple[Any, int]:
        for start_c, end_c, seg in seg_spans:
            if start_c <= comp_ms < end_c:
                return seg, int(seg.source_start_ms) + (comp_ms - start_c)
        last_start, _last_end, last_seg = seg_spans[-1]
        return last_seg, min(int(last_seg.source_end_ms), int(last_seg.source_start_ms) + max(0, comp_ms - last_start))

    timing_slices = getattr(prepared_edits, "timing_slices", None) if prepared_edits is not None else None
    crossfade_ms = 0
    if prepared_edits is not None:
        trans = getattr(prepared_edits, "transition", None)
        if trans is not None and getattr(trans, "enabled", False):
            crossfade_ms = int(getattr(trans, "duration_ms", 0))

    if timing_slices:
        out_cursor = 0
        for sl in timing_slices:
            kind_raw = str(getattr(sl, "kind", "normal"))
            s_comp = int(getattr(sl, "start_ms", 0))
            e_comp = int(getattr(sl, "end_ms", s_comp))
            out_dur = max(1, int(getattr(sl, "output_duration_ms", max(1, e_comp - s_comp))))
            seg, src_start_ms = _source_segment_at(s_comp)
            seg_id = getattr(seg, "segment_id", None) or f"seg_{getattr(seg, 'output_order', 0):03d}"

            if kind_raw == "freeze":
                src_end_ms = src_start_ms
                mapping_kind = MappingKind.FREEZE_HOLD
                speed_factor = 0.0
            else:
                src_end_ms = min(int(seg.source_end_ms), src_start_ms + max(1, e_comp - s_comp))
                if src_end_ms <= src_start_ms:
                    src_end_ms = min(int(seg.source_end_ms), src_start_ms + 1)
                mapping_kind = MappingKind.SPEED_RAMP if kind_raw == "speed" else MappingKind.LINEAR
                speed_factor = float(getattr(sl, "speed_factor", 1.0))

            records.append(
                PiecewiseTimeMapping(
                    segment_id=seg_id,
                    source_id=str(seg.source_id),
                    source_in=MediaTime.from_ms(
                        src_start_ms,
                        clock=MediaClock.SOURCE_VIDEO,
                        time_base_num=source_time_base_num,
                        time_base_den=source_time_base_den,
                        stream_id=stream_id,
                    ),
                    source_out=MediaTime.from_ms(
                        src_end_ms,
                        clock=MediaClock.SOURCE_VIDEO,
                        time_base_num=source_time_base_num,
                        time_base_den=source_time_base_den,
                        stream_id=stream_id,
                    ),
                    composition_in=MediaTime.from_ms(s_comp, clock=MediaClock.COMPOSITION),
                    composition_out=MediaTime.from_ms(e_comp, clock=MediaClock.COMPOSITION),
                    output_in=MediaTime.from_ms(out_cursor, clock=MediaClock.OUTPUT),
                    output_out=MediaTime.from_ms(out_cursor + out_dur, clock=MediaClock.OUTPUT),
                    mapping_kind=mapping_kind,
                    speed_factor=speed_factor,
                    linked_candidate_id=getattr(seg, "linked_candidate_id", None),
                )
            )
            out_cursor += out_dur
        return tuple(records)

    out_cursor = 0
    for idx, (start_c, end_c, seg) in enumerate(seg_spans):
        dur = end_c - start_c
        seg_id = getattr(seg, "segment_id", None) or f"seg_{idx:03d}"
        overlap_shift = crossfade_ms if idx > 0 and crossfade_ms > 0 else 0
        out_start = max(0, out_cursor - overlap_shift)
        out_end = out_start + dur
        mapping_kind = MappingKind.TRANSITION_OVERLAP if overlap_shift > 0 else MappingKind.LINEAR

        src_in = getattr(seg, "source_start", None) or MediaTime.from_ms(
            int(seg.source_start_ms),
            clock=MediaClock.SOURCE_VIDEO,
            time_base_num=source_time_base_num,
            time_base_den=source_time_base_den,
            stream_id=stream_id,
        )
        src_out = getattr(seg, "source_end", None) or MediaTime.from_ms(
            int(seg.source_end_ms),
            clock=MediaClock.SOURCE_VIDEO,
            time_base_num=source_time_base_num,
            time_base_den=source_time_base_den,
            stream_id=stream_id,
        )
        records.append(
            PiecewiseTimeMapping(
                segment_id=seg_id,
                source_id=str(seg.source_id),
                source_in=src_in,
                source_out=src_out,
                composition_in=MediaTime.from_ms(start_c, clock=MediaClock.COMPOSITION),
                composition_out=MediaTime.from_ms(end_c, clock=MediaClock.COMPOSITION),
                output_in=MediaTime.from_ms(out_start, clock=MediaClock.OUTPUT),
                output_out=MediaTime.from_ms(out_end, clock=MediaClock.OUTPUT),
                mapping_kind=mapping_kind,
                speed_factor=1.0,
                linked_candidate_id=getattr(seg, "linked_candidate_id", None),
            )
        )
        out_cursor = out_end

    return tuple(records)


def hash_file_sha256(path: str | Path) -> str | None:
    """Compute SHA-256 fingerprint of a small/local asset file without raising on missing files."""
    import hashlib

    p = Path(path)
    if not p.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with p.open("rb") as handle:
            while chunk := handle.read(256 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None
