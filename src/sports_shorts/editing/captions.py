"""Parse, format, and edit local SRT/VTT caption files without external uploads."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from sports_shorts.core.errors import EditingError
from sports_shorts.editing.models import CaptionCue

TIMESTAMP_RE = re.compile(
    r"(?:(?P<h>\d{1,2}):)?(?P<m>\d{2}):(?P<s>\d{2})[,.](?P<ms>\d{1,3})"
)
ARROW_RE = re.compile(r"\s*-->\s*")
HTML_TAG_RE = re.compile(r"<[^>]+>")


def parse_subtitle_text(content: str) -> tuple[CaptionCue, ...]:
    """Parse SRT or WebVTT text into validated non-overlapping CaptionCue entries."""
    normalized = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return ()

    blocks = re.split(r"\n\s*\n", normalized)
    raw_cues: list[CaptionCue] = []
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if lines[0].upper().startswith("WEBVTT") or lines[0].upper().startswith("NOTE"):
            continue
        timing_index = next((idx for idx, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        parts = ARROW_RE.split(lines[timing_index], maxsplit=1)
        if len(parts) != 2:
            raise EditingError(f"Malformed subtitle timestamp line: {lines[timing_index]!r}")
        start_ms = _parse_timestamp_ms(parts[0].split()[0])
        end_ms = _parse_timestamp_ms(parts[1].split()[0])
        if end_ms <= start_ms:
            raise EditingError("Subtitle cue end timestamp must be after its start timestamp.")
        text_lines = lines[timing_index + 1 :]
        cleaned_text = " ".join(HTML_TAG_RE.sub("", line).strip() for line in text_lines if line.strip()).strip()
        if not cleaned_text:
            continue
        if len(cleaned_text) > 160:
            cleaned_text = cleaned_text[:157] + "…"
        raw_cues.append(
            CaptionCue(
                cue_id=uuid.uuid4().hex[:10],
                start_ms=start_ms,
                end_ms=end_ms,
                text=cleaned_text,
            )
        )

    raw_cues.sort(key=lambda cue: (cue.start_ms, cue.end_ms))
    resolved: list[CaptionCue] = []
    for cue in raw_cues:
        if resolved and cue.start_ms < resolved[-1].end_ms:
            # Trim overlap cleanly so imported transcripts remain valid in CaptionTrackOperation.
            adjusted_start = resolved[-1].end_ms
            if cue.end_ms - adjusted_start < 100:
                continue
            cue = CaptionCue(
                cue_id=cue.cue_id,
                start_ms=adjusted_start,
                end_ms=cue.end_ms,
                text=cue.text,
                speaker=cue.speaker,
            )
        resolved.append(cue)
    return tuple(resolved)


def load_subtitle_file(path: str | Path) -> tuple[CaptionCue, ...]:
    file_path = Path(path).expanduser().resolve()
    if not file_path.is_file():
        raise EditingError("The selected subtitle file could not be found.")
    if file_path.suffix.lower() not in {".srt", ".vtt", ".txt"}:
        raise EditingError("Choose a .srt or .vtt subtitle transcript file.")
    try:
        text = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = file_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise EditingError(f"The subtitle file could not be read: {exc}") from exc
    return parse_subtitle_file_cues(text)


def parse_subtitle_file_cues(text: str) -> tuple[CaptionCue, ...]:
    cues = parse_subtitle_text(text)
    if not cues:
        raise EditingError("No timed subtitle cues were found in the selected file.")
    return cues


def format_srt(cues: tuple[CaptionCue, ...] | list[CaptionCue]) -> str:
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        blocks.append(f"{index}\n{_format_srt_ts(cue.start_ms)} --> {_format_srt_ts(cue.end_ms)}\n{cue.text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def clip_cues_to_duration(cues: tuple[CaptionCue, ...], duration_ms: int) -> tuple[CaptionCue, ...]:
    """Clamp or filter caption cues so they fit cleanly within [0, duration_ms]."""
    clipped: list[CaptionCue] = []
    for cue in cues:
        if cue.start_ms >= duration_ms:
            continue
        end_ms = min(duration_ms, cue.end_ms)
        if end_ms - cue.start_ms < 80:
            continue
        clipped.append(
            CaptionCue(
                cue_id=cue.cue_id,
                start_ms=cue.start_ms,
                end_ms=end_ms,
                text=cue.text,
                speaker=cue.speaker,
            )
        )
    return tuple(clipped)


def _parse_timestamp_ms(token: str) -> int:
    match = TIMESTAMP_RE.fullmatch(token.strip())
    if not match:
        raise EditingError(f"Invalid subtitle timestamp: {token!r}")
    hours = int(match.group("h") or 0)
    minutes = int(match.group("m"))
    seconds = int(match.group("s"))
    millis = int(match.group("ms").ljust(3, "0"))
    return ((hours * 3600 + minutes * 60 + seconds) * 1000) + millis


def _format_srt_ts(milliseconds: int) -> str:
    total_seconds, millis = divmod(max(0, milliseconds), 1000)
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
