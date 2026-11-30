"""Comprehensive Phase 8 post-export technical quality validation."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from sports_shorts.clips.models import RenderConfig, ShortComposition
from sports_shorts.composition.geometry import output_dimensions
from sports_shorts.core.contracts import AudioMode, FrameRateMode, OutputProfile
from sports_shorts.editing.audio import AudioDiagnostics, AudioPeakInspector
from sports_shorts.editing.models import (
    AudioGainOperation,
    FreezeFrameOperation,
    MusicTrackOperation,
)
from sports_shorts.editing.overlays import safe_output_rect
from sports_shorts.editing.planner import PreparedCompositionEdits
from sports_shorts.media.models import MediaMetadata, MediaSource

BLACK_DETECT_RE = re.compile(r"black_duration:([0-9.]+)")
FREEZE_DETECT_RE = re.compile(r"freeze_duration:([0-9.]+)")

HONEST_EDITORIAL_DISCLAIMER = (
    "Automated validation verifies technical readability, geometry, timing, and audio levels; "
    "it cannot guarantee editorial or creative quality."
)


class IssueSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class QualityCheckIssue:
    check: str
    severity: IssueSeverity
    message: str
    action: str = ""


@dataclass(frozen=True, slots=True)
class ExportQualityReport:
    file_path: Path
    passed: bool
    issues: tuple[QualityCheckIssue, ...]
    av_sync_diff_ms: float | None = None
    black_duration_s: float = 0.0
    freeze_duration_s: float = 0.0
    audio_peak_db: float | None = None
    audio_clipped: bool = False
    file_size_bytes: int = 0
    disclaimer: str = HONEST_EDITORIAL_DISCLAIMER
    output_profile_snapshot: dict[str, Any] | None = None
    actual_properties: dict[str, Any] | None = None

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(
            f"[{item.check}] {item.message}" + (f" ({item.action})" if item.action else "")
            for item in self.issues
            if item.severity in {IssueSeverity.WARNING, IssueSeverity.ERROR}
        )

    @property
    def errors(self) -> tuple[QualityCheckIssue, ...]:
        return tuple(item for item in self.issues if item.severity is IssueSeverity.ERROR)


class ExportQualityValidator:
    """Validate exported Shorts across all 10 Phase 8 technical quality checks."""

    def __init__(
        self,
        ffmpeg_path: str | None = None,
        ffprobe_path: str | None = None,
        audio_inspector: AudioPeakInspector | None = None,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.audio_inspector = audio_inspector or AudioPeakInspector(ffmpeg_path=ffmpeg_path)

    def validate(
        self,
        output_path: Path,
        metadata: MediaMetadata,
        *,
        source: MediaSource,
        composition: ShortComposition,
        config: RenderConfig,
        prepared_edits: PreparedCompositionEdits | None = None,
        audio_diagnostics: AudioDiagnostics | None = None,
        run_media_scans: bool = True,
        cancel_event: threading.Event | None = None,
        output_profile: OutputProfile | None = None,
    ) -> ExportQualityReport:
        issues: list[QualityCheckIssue] = []
        active_profile = output_profile or composition.output_profile_spec
        actual_props: dict[str, Any] = {
            "container": metadata.container_format,
            "video_codec": metadata.video_codec,
            "width": metadata.width,
            "height": metadata.height,
            "frame_rate_num": metadata.frame_rate_numerator,
            "frame_rate_den": metadata.frame_rate_denominator,
            "frame_rate_type": metadata.frame_rate_type.value,
            "audio_stream_count": metadata.audio_stream_count,
            "audio_codec": metadata.audio_codec,
            "duration_ms": metadata.duration_ms,
        }

        # 1. Output file size & successful finalization
        file_size = 0
        if not output_path.is_file():
            issues.append(
                QualityCheckIssue(
                    "finalization",
                    IssueSeverity.ERROR,
                    "Exported file was not found on disk.",
                    "Re-run export and verify disk space and folder permissions.",
                )
            )
            return ExportQualityReport(output_path, False, tuple(issues), file_size_bytes=0)
        file_size = output_path.stat().st_size
        if file_size <= 0:
            issues.append(
                QualityCheckIssue(
                    "finalization",
                    IssueSeverity.ERROR,
                    "Exported file is empty (0 bytes).",
                    "Check FFmpeg logs and available disk space.",
                )
            )
        elif metadata.duration_ms > 0:
            approx_kbps = (file_size * 8.0) / max(1.0, metadata.duration_ms)
            if approx_kbps < 40.0:
                issues.append(
                    QualityCheckIssue(
                        "file_size",
                        IssueSeverity.WARNING,
                        f"Output file size is unusually small ({file_size} bytes, ~{approx_kbps:.0f} kbps).",
                        "Play the exported MP4 to verify video frames are not blank or truncated.",
                    )
                )

        # 2. Container & codec readability (checked against immutable OutputProfile when present)
        expected_container = active_profile.container.lower() if active_profile is not None else "mp4"
        if expected_container not in metadata.container_format.lower() and "mov" not in metadata.container_format.lower():
            issues.append(
                QualityCheckIssue(
                    "container",
                    IssueSeverity.WARNING,
                    f"Unexpected container format '{metadata.container_format}' (profile expects '{expected_container}').",
                    "Use MP4 for broad YouTube Shorts / Reels / TikTok compatibility.",
                )
            )
        expected_vcodec = active_profile.video_codec.lower() if active_profile is not None else "h264"
        allowed_vcodecs = {expected_vcodec, "h264", "avc1"} if expected_vcodec in {"h264", "avc1"} else {expected_vcodec}
        if metadata.video_codec.lower() not in allowed_vcodecs:
            issues.append(
                QualityCheckIssue(
                    "codec",
                    IssueSeverity.WARNING,
                    f"Video codec '{metadata.video_codec}' does not match profile '{expected_vcodec}'.",
                    "Switch encoder preference to CPU (libx264) if playback fails.",
                )
            )
        expected_acodec = (
            active_profile.audio_codec.lower()
            if active_profile is not None and active_profile.audio_codec
            else "aac"
        )
        if metadata.audio_stream_count > 0 and metadata.audio_codec and metadata.audio_codec.lower() != expected_acodec:
            issues.append(
                QualityCheckIssue(
                    "codec",
                    IssueSeverity.WARNING,
                    f"Audio codec '{metadata.audio_codec}' does not match profile '{expected_acodec}'.",
                    "Re-export with default AAC settings for maximum compatibility.",
                )
            )

        # 3. Expected resolution & aspect ratio
        if active_profile is not None and active_profile.width and active_profile.height:
            expected_w, expected_h = active_profile.width, active_profile.height
        else:
            expected_w, expected_h = self._expected_dimensions(source, composition, config)
        if expected_w and expected_h:
            if abs(metadata.width - expected_w) > 2 or abs(metadata.height - expected_h) > 2:
                issues.append(
                    QualityCheckIssue(
                        "resolution",
                        IssueSeverity.ERROR,
                        f"Output resolution {metadata.width}×{metadata.height} does not match expected {expected_w}×{expected_h}.",
                        "Review framing settings and re-export.",
                    )
                )
            expected_ar = expected_w / expected_h
            actual_ar = metadata.width / max(1, metadata.height)
            if abs(expected_ar - actual_ar) > 0.03:
                issues.append(
                    QualityCheckIssue(
                        "aspect_ratio",
                        IssueSeverity.WARNING,
                        f"Output aspect ratio ({actual_ar:.3f}) differs from target ({expected_ar:.3f}).",
                        "Check Composition aspect ratio settings.",
                    )
                )

        # 4. Duration & frame rate
        expected_ms = prepared_edits.final_duration_ms if prepared_edits is not None else composition.duration_ms
        if expected_ms > 0:
            dur_diff = abs(metadata.duration_ms - expected_ms)
            tolerance_ms = max(450, int(expected_ms * 0.08))
            if dur_diff > tolerance_ms:
                issues.append(
                    QualityCheckIssue(
                        "duration",
                        IssueSeverity.WARNING,
                        f"Export duration ({metadata.duration_ms / 1000:.2f}s) differs from planned ({expected_ms / 1000:.2f}s).",
                        "Inspect trims, transitions, or speed curves in preview.",
                    )
                )
        expected_fps = (
            active_profile.frame_rate
            if active_profile is not None and active_profile.frame_rate_mode is FrameRateMode.CONSTANT
            else config.output_frame_rate
        )
        if expected_fps is not None and metadata.frame_rate is not None:
            if abs(metadata.frame_rate - expected_fps) > 1.0:
                issues.append(
                    QualityCheckIssue(
                        "frame_rate",
                        IssueSeverity.WARNING,
                        f"Export frame rate ({metadata.frame_rate:.2f} fps) differs from configured {expected_fps:g} fps.",
                        "Verify source VFR timestamps or re-export with fixed FPS.",
                    )
                )

        # 5. Audio presence & A/V synchronization
        if active_profile is not None:
            expect_audio = active_profile.audio_mode is not AudioMode.NONE
        else:
            expect_audio = self._expect_audio(source, config)
        if expect_audio and metadata.audio_stream_count == 0:
            issues.append(
                QualityCheckIssue(
                    "audio_presence",
                    IssueSeverity.ERROR,
                    "Expected an audio track, but the exported MP4 has no audio stream.",
                    "Check Audio Gain / Music Track settings and re-export.",
                )
            )
        if active_profile is not None and active_profile.fallback_notes:
            for fb in active_profile.fallback_notes:
                issues.append(QualityCheckIssue("profile_fallback", IssueSeverity.INFO, fb))
        av_diff_ms: float | None = None
        if run_media_scans and metadata.audio_stream_count > 0:
            av_diff_ms, sync_issue = self._check_av_sync(output_path)
            if sync_issue is not None:
                issues.append(sync_issue)

        # 6. Black / frozen frames detection
        black_s = 0.0
        freeze_s = 0.0
        if run_media_scans and metadata.duration_ms >= 500:
            has_intentional_freeze = bool(
                prepared_edits is not None
                and any(isinstance(op, FreezeFrameOperation) for op in prepared_edits.effective_plan.enabled_operations())
            )
            black_s, freeze_s = self._scan_black_and_freeze(output_path, cancel_event=cancel_event)
            duration_s = max(0.5, metadata.duration_ms / 1000.0)
            if black_s >= min(1.0, duration_s * 0.4):
                issues.append(
                    QualityCheckIssue(
                        "black_frames",
                        IssueSeverity.WARNING,
                        f"Detected {black_s:.2f}s of near-black frames in output.",
                        "Check source trim boundaries or dark transition frames.",
                    )
                )
            if not has_intentional_freeze and freeze_s >= min(2.0, duration_s * 0.5):
                issues.append(
                    QualityCheckIssue(
                        "frozen_frames",
                        IssueSeverity.WARNING,
                        f"Detected {freeze_s:.2f}s of frozen/duplicate video frames.",
                        "Check source encoding or low-FPS slow-motion settings.",
                    )
                )

        # 7. Clipped audio peaks
        peak_db: float | None = None
        clipped = False
        if metadata.audio_stream_count > 0:
            diag = audio_diagnostics
            if diag is None and run_media_scans:
                diag = self.audio_inspector.inspect(output_path, cancel_event=cancel_event)
            if diag is not None:
                peak_db = diag.peak_db
                clipped = diag.clipped
                if diag.clipped:
                    issues.append(
                        QualityCheckIssue(
                            "audio_clipping",
                            IssueSeverity.WARNING,
                            f"Audio peak reached {diag.peak_db:.2f} dBFS (possible digital clipping).",
                            "Enable loudness normalization (-16 LUFS) or lower audio gain.",
                        )
                    )

        # 8. Missing media / assets
        if not source.local_path or not Path(source.local_path).is_file():
            issues.append(
                QualityCheckIssue(
                    "missing_assets",
                    IssueSeverity.ERROR,
                    "Source video path is missing on disk.",
                    "Relink the source video before re-exporting.",
                )
            )
        for op in config.edit_plan.enabled_operations():
            if isinstance(op, MusicTrackOperation):
                if not op.asset_path or not Path(op.asset_path).is_file():
                    issues.append(
                        QualityCheckIssue(
                            "missing_assets",
                            IssueSeverity.ERROR,
                            f"Background music asset is missing: {op.asset_path or '(empty)'}.",
                            "Select a valid local licensed audio file or disable the music track.",
                        )
                    )

        # 9. Subtitle / title safe areas
        if prepared_edits is not None and prepared_edits.placed_overlays:
            safe = safe_output_rect(metadata.width, metadata.height, config.composition.safe_area_percent)
            out_of_safe = 0
            for ov in prepared_edits.placed_overlays:
                if (
                    ov.x < safe.x - 2
                    or ov.y < safe.y - 2
                    or ov.x + ov.width > safe.right + 2
                    or ov.y + ov.height > safe.bottom + 2
                ):
                    out_of_safe += 1
            if out_of_safe:
                issues.append(
                    QualityCheckIssue(
                        "safe_area",
                        IssueSeverity.WARNING,
                        f"{out_of_safe} title/caption overlay(s) extend outside the {config.composition.safe_area_percent}% safe area.",
                        "Reduce font size or adjust overlay anchor in Effects & Captions.",
                    )
                )

        # 10. Unintended crop loss
        transforms = composition.output_profile.get("segment_transforms", [])
        if isinstance(transforms, list):
            for idx, tr in enumerate(transforms):
                if not isinstance(tr, dict):
                    continue
                if tr.get("used_fallback") and tr.get("fallback_reason"):
                    issues.append(
                        QualityCheckIssue(
                            "crop_fallback",
                            IssueSeverity.INFO,
                            f"Segment {idx + 1} used fallback framing: {tr['fallback_reason']}",
                            "Review framing in Composition Preview or set manual keyframes if desired.",
                        )
                    )
                cw = tr.get("crop_width")
                ch = tr.get("crop_height")
                sw = tr.get("source_width")
                sh = tr.get("source_height")
                if cw and ch and sw and sh:
                    if int(cw) > int(sw) or int(ch) > int(sh):
                        issues.append(
                            QualityCheckIssue(
                                "crop_bounds",
                                IssueSeverity.ERROR,
                                f"Segment {idx + 1} crop ({cw}×{ch}) exceeded source bounds ({sw}×{sh}).",
                                "Re-plan vertical framing before re-exporting.",
                            )
                        )
                    else:
                        area_ratio = (int(cw) * int(ch)) / max(1, int(sw) * int(sh))
                        if area_ratio < 0.22:
                            issues.append(
                                QualityCheckIssue(
                                    "crop_loss",
                                    IssueSeverity.WARNING,
                                    f"Segment {idx + 1} retains only {area_ratio:.0%} of the source frame area.",
                                    "Consider Fit with Background to preserve wide court/pitch context.",
                                )
                            )

        passed = not any(item.severity is IssueSeverity.ERROR for item in issues)
        return ExportQualityReport(
            file_path=output_path,
            passed=passed,
            issues=tuple(issues),
            av_sync_diff_ms=av_diff_ms,
            black_duration_s=round(black_s, 2),
            freeze_duration_s=round(freeze_s, 2),
            audio_peak_db=peak_db,
            audio_clipped=clipped,
            file_size_bytes=file_size,
            output_profile_snapshot=active_profile.to_dict() if active_profile is not None else None,
            actual_properties=actual_props,
        )

    @staticmethod
    def _expected_dimensions(
        source: MediaSource,
        composition: ShortComposition,
        config: RenderConfig,
    ) -> tuple[int, int]:
        transforms = composition.output_profile.get("segment_transforms", [])
        if isinstance(transforms, list) and transforms and isinstance(transforms[0], dict):
            w = transforms[0].get("output_width")
            h = transforms[0].get("output_height")
            if w and h:
                return int(w), int(h)
        if source.metadata is not None:
            return output_dimensions(
                source.metadata.width,
                source.metadata.height,
                config.composition.aspect_ratio,
                output_width=config.composition.output_width,
            )
        return (0, 0)

    @staticmethod
    def _expect_audio(source: MediaSource, config: RenderConfig) -> bool:
        has_src_audio = bool(source.metadata and source.metadata.audio_stream_count > 0)
        keep_comm = True
        has_music = False
        for op in config.edit_plan.enabled_operations():
            if isinstance(op, AudioGainOperation):
                keep_comm = op.keep_commentary
            elif isinstance(op, MusicTrackOperation):
                has_music = True
        return (has_src_audio and keep_comm) or has_music

    def _check_av_sync(self, output_path: Path) -> tuple[float | None, QualityCheckIssue | None]:
        exe = self.ffprobe_path or shutil.which("ffprobe")
        if not exe:
            return None, None
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            proc = subprocess.run(
                [
                    exe,
                    "-v",
                    "error",
                    "-show_streams",
                    "-of",
                    "json",
                    "-i",
                    str(output_path.resolve()),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15.0,
                check=False,
                creationflags=creationflags,
            )
            if proc.returncode != 0:
                return None, None
            payload: dict[str, Any] = json.loads(proc.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None, None

        streams = payload.get("streams", [])
        v_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
        a_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), None)
        if not v_stream or not a_stream:
            return None, None
        try:
            v_dur_ms = float(v_stream["duration"]) * 1000.0
            a_dur_ms = float(a_stream["duration"]) * 1000.0
            v_start_ms = float(v_stream.get("start_time", 0.0)) * 1000.0
            a_start_ms = float(a_stream.get("start_time", 0.0)) * 1000.0
        except (KeyError, TypeError, ValueError):
            return None, None
        diff_ms = max(abs(v_dur_ms - a_dur_ms), abs(v_start_ms - a_start_ms))
        if diff_ms > 1000.0:
            return round(diff_ms, 1), QualityCheckIssue(
                "av_sync",
                IssueSeverity.ERROR,
                f"Severe A/V sync drift detected ({diff_ms:.0f} ms between video and audio).",
                "Re-export with fixed frame rate (30 fps) or disable speed ramps.",
            )
        if diff_ms > 120.0:
            return round(diff_ms, 1), QualityCheckIssue(
                "av_sync",
                IssueSeverity.WARNING,
                f"Noticeable A/V duration/start offset ({diff_ms:.0f} ms).",
                "Play the exported MP4 to confirm commentary alignment.",
            )
        return round(diff_ms, 1), None

    def _scan_black_and_freeze(
        self,
        output_path: Path,
        *,
        cancel_event: threading.Event | None = None,
    ) -> tuple[float, float]:
        exe = self.ffmpeg_path or shutil.which("ffmpeg")
        if not exe:
            return 0.0, 0.0
        if cancel_event is not None and cancel_event.is_set():
            return 0.0, 0.0
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        cmd = [
            exe,
            "-hide_banner",
            "-nostdin",
            "-threads",
            "0",
            "-i",
            str(output_path.resolve()),
            "-vf",
            "scale=270:-2:flags=fast_bilinear,blackdetect=d=0.5:pix_th=0.10,freezedetect=n=-60dB:d=1.5",
            "-an",
            "-f",
            "null",
            "-",
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30.0,
                check=False,
                creationflags=creationflags,
            )
        except (OSError, subprocess.TimeoutExpired):
            return 0.0, 0.0
        stderr = proc.stderr or ""
        black_total = sum(float(m.group(1)) for m in BLACK_DETECT_RE.finditer(stderr))
        freeze_total = sum(float(m.group(1)) for m in FREEZE_DETECT_RE.finditer(stderr))
        return black_total, freeze_total
