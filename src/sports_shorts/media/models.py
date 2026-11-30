"""Validated models shared by ingestion, persistence, and the UI."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from fractions import Fraction
from typing import Any

from sports_shorts.core.contracts import (
    CONTRACT_SCHEMA_VERSION,
    FrameRateType,
    MediaCapabilityState,
    MediaClock,
    MediaTime,
)


class SourceType(StrEnum):
    LOCAL_FILE = "local_file"
    AUTHORIZED_URL = "authorized_url"


class AuthorizationStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    USER_CONFIRMED = "user_confirmed"
    UNVERIFIED = "unverified"


class ImportStatus(StrEnum):
    IMPORTED = "imported"
    AWAITING_AUTHORIZED_PROVIDER = "awaiting_authorized_provider"


@dataclass(frozen=True, slots=True)
class MediaMetadata:
    duration_ms: int
    width: int
    height: int
    frame_rate_numerator: int
    frame_rate_denominator: int
    video_codec: str
    audio_codec: str | None
    audio_stream_count: int
    pixel_format: str | None
    bit_rate: int | None
    file_size_bytes: int
    container_format: str
    # V1.1 Core Contracts metadata (CORE_CONTRACTS.md §3 & Phase 1 V1.1)
    time_base_num: int = 1
    time_base_den: int = 1_000
    start_time_ms: int = 0
    frame_rate_type: FrameRateType = FrameRateType.UNKNOWN
    rotation_degrees: int = 0
    color_transfer: str | None = None
    color_primaries: str | None = None
    color_space: str | None = None
    bit_depth: int | None = None
    is_hdr: bool = False
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    audio_channel_layout: str | None = None
    video_stream_id: str = "video_stream_0"
    capability: MediaCapabilityState = field(default_factory=MediaCapabilityState)

    def __post_init__(self) -> None:
        if self.duration_ms <= 0:
            raise ValueError("Media duration must be greater than zero.")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Video dimensions must be greater than zero.")
        if self.frame_rate_numerator < 0 or self.frame_rate_denominator <= 0:
            raise ValueError("Frame rate must have a non-negative numerator and positive denominator.")
        if self.audio_stream_count < 0 or self.file_size_bytes < 0:
            raise ValueError("Audio stream count and file size cannot be negative.")
        if self.time_base_num <= 0 or self.time_base_den <= 0:
            raise ValueError("Stream time base numerator and denominator must be positive.")
        normalized_rot = int(self.rotation_degrees) % 360
        if normalized_rot not in {0, 90, 180, 270}:
            normalized_rot = (round(normalized_rot / 90) * 90) % 360
        if normalized_rot != self.rotation_degrees:
            object.__setattr__(self, "rotation_degrees", normalized_rot)

    @property
    def frame_rate(self) -> float | None:
        if self.frame_rate_numerator == 0:
            return None
        return float(Fraction(self.frame_rate_numerator, self.frame_rate_denominator))

    @property
    def duration_media_time(self) -> MediaTime:
        return MediaTime.from_ms(
            self.duration_ms,
            clock=MediaClock.SOURCE_VIDEO,
            time_base_num=self.time_base_num,
            time_base_den=self.time_base_den,
            stream_id=self.video_stream_id,
        )

    @property
    def oriented_dimensions(self) -> tuple[int, int]:
        """Display dimensions after applying container/side-data rotation."""
        if self.rotation_degrees in {90, 270}:
            return (self.height, self.width)
        return (self.width, self.height)

    def to_v11_dict(self) -> dict[str, Any]:
        return {
            "schema_version": CONTRACT_SCHEMA_VERSION,
            "time_base_num": self.time_base_num,
            "time_base_den": self.time_base_den,
            "start_time_ms": self.start_time_ms,
            "frame_rate_type": self.frame_rate_type.value,
            "rotation_degrees": self.rotation_degrees,
            "color_transfer": self.color_transfer,
            "color_primaries": self.color_primaries,
            "color_space": self.color_space,
            "bit_depth": self.bit_depth,
            "is_hdr": self.is_hdr,
            "audio_sample_rate": self.audio_sample_rate,
            "audio_channels": self.audio_channels,
            "audio_channel_layout": self.audio_channel_layout,
            "video_stream_id": self.video_stream_id,
            "capability": self.capability.to_dict(),
        }

    def with_v11_dict(self, data: dict[str, Any]) -> MediaMetadata:
        return replace(
            self,
            time_base_num=max(1, int(data.get("time_base_num", self.time_base_num))),
            time_base_den=max(1, int(data.get("time_base_den", self.time_base_den))),
            start_time_ms=int(data.get("start_time_ms", self.start_time_ms)),
            frame_rate_type=FrameRateType(str(data.get("frame_rate_type", self.frame_rate_type.value))),
            rotation_degrees=int(data.get("rotation_degrees", self.rotation_degrees)),
            color_transfer=data.get("color_transfer", self.color_transfer),
            color_primaries=data.get("color_primaries", self.color_primaries),
            color_space=data.get("color_space", self.color_space),
            bit_depth=int(data["bit_depth"]) if data.get("bit_depth") is not None else self.bit_depth,
            is_hdr=bool(data.get("is_hdr", self.is_hdr)),
            audio_sample_rate=(
                int(data["audio_sample_rate"]) if data.get("audio_sample_rate") is not None else self.audio_sample_rate
            ),
            audio_channels=int(data["audio_channels"]) if data.get("audio_channels") is not None else self.audio_channels,
            audio_channel_layout=data.get("audio_channel_layout", self.audio_channel_layout),
            video_stream_id=str(data.get("video_stream_id", self.video_stream_id)),
            capability=(
                MediaCapabilityState.from_dict(data["capability"])
                if isinstance(data.get("capability"), dict)
                else self.capability
            ),
        )


_NATIVE_PREVIEW_VIDEO_CODECS = frozenset({"h264", "avc1", "hevc", "h265", "vp8", "vp9", "mpeg4", "wmv3", "vc1"})
_RENDERABLE_VIDEO_CODECS = _NATIVE_PREVIEW_VIDEO_CODECS | frozenset(
    {"av1", "prores", "dnxhd", "mpeg2video", "mjpeg", "ffv1", "theora", "huffyuv"}
)


def assess_media_capabilities(metadata: MediaMetadata) -> MediaCapabilityState:
    """Distinguish probeable, previewable, and renderable states with actionable warnings (Phase 1 V1.1)."""
    warnings: list[str] = []
    codec = metadata.video_codec.lower().strip()
    pix = (metadata.pixel_format or "").lower().strip()

    probeable = True
    renderable = codec in _RENDERABLE_VIDEO_CODECS or codec != "unknown"
    previewable = codec in _NATIVE_PREVIEW_VIDEO_CODECS

    if not previewable:
        warnings.append(
            f"Video codec '{metadata.video_codec}' may not preview smoothly in QMediaPlayer, "
            "though FFmpeg rendering remains available."
        )
    if metadata.frame_rate_type is FrameRateType.VFR:
        warnings.append(
            "Variable frame rate (VFR) detected. Decoded presentation timestamps (PTS) will be preserved; "
            "consider constant output FPS if target platforms drift."
        )
    if metadata.rotation_degrees != 0:
        warnings.append(
            f"Container rotation metadata ({metadata.rotation_degrees}°) detected. "
            "Orientation will be normalized automatically during rendering."
        )
    if metadata.is_hdr or (metadata.bit_depth is not None and metadata.bit_depth > 8) or "10" in pix or "12" in pix:
        warnings.append(
            f"HDR or high-bit-depth video ({metadata.color_transfer or pix or '10-bit+'}) detected. "
            "Export converts to 8-bit yuv420p SDR; verify colors in preview."
        )
        if codec in {"hevc", "h265"} and metadata.is_hdr:
            previewable = True  # Modern Windows Media Foundation decodes HEVC HDR on many systems, with tone warning
    if metadata.audio_channels is not None and metadata.audio_channels > 2:
        warnings.append(
            f"Multichannel audio ({metadata.audio_channels} ch, {metadata.audio_channel_layout or 'surround'}) detected; "
            "verify stereo playback compatibility after export."
        )
    if not renderable:
        warnings.append(
            f"Unrecognized video codec '{metadata.video_codec}'; rendering may fail without a compatible FFmpeg decoder."
        )

    return MediaCapabilityState(
        probeable=probeable,
        previewable=previewable,
        renderable=renderable,
        warnings=tuple(warnings),
    )


@dataclass(frozen=True, slots=True)
class MediaSource:
    source_id: str
    source_type: SourceType
    display_name: str
    local_path: str | None
    source_uri: str | None
    authorization_status: AuthorizationStatus
    import_status: ImportStatus
    created_at: str
    sha256: str | None = None
    metadata: MediaMetadata | None = None
    schema_version: int = CONTRACT_SCHEMA_VERSION

    @property
    def source_fingerprint(self) -> str | None:
        return self.sha256

    def __post_init__(self) -> None:
        if not self.source_id.strip():
            raise ValueError("Source ID cannot be empty.")
        if not self.display_name.strip():
            raise ValueError("Source display name cannot be empty.")
        if self.source_type is SourceType.LOCAL_FILE and not self.local_path:
            raise ValueError("A local file source must have a local path.")
        if self.source_type is SourceType.AUTHORIZED_URL and not self.source_uri:
            raise ValueError("An authorized URL source must have a source URI.")
