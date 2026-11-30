"""Safe, sanitized, collision-resistant export naming templates with path-traversal protection."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from sports_shorts.core.errors import ProductionError

DEFAULT_NAMING_TEMPLATE = "{project}_{sport}_{style}_{sequence}_{date}.mp4"
ALLOWED_PLACEHOLDERS = frozenset({"project", "sport", "style", "sequence", "date"})
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
WINDOWS_RESERVED = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    }
)


def validate_naming_template(template: str) -> str:
    cleaned = template.strip()
    if not cleaned:
        raise ProductionError("Export naming template cannot be empty.")
    if len(cleaned) > 160:
        raise ProductionError("Export naming template cannot exceed 160 characters.")
    if ".." in cleaned or "/" in cleaned or "\\" in cleaned or ":" in cleaned:
        raise ProductionError("Export naming template must be a filename only (no folder separators, drives, or '..').")
    # Reject unmatched braces
    stripped = PLACEHOLDER_RE.sub("", cleaned)
    if "{" in stripped or "}" in stripped:
        raise ProductionError("Export naming template contains malformed placeholder braces.")
    placeholders = set(PLACEHOLDER_RE.findall(cleaned))
    unknown = placeholders - ALLOWED_PLACEHOLDERS
    if unknown:
        allowed = ", ".join(sorted(ALLOWED_PLACEHOLDERS))
        raise ProductionError(
            f"Unknown naming placeholder(s): {', '.join(sorted(unknown))}. Allowed: {allowed}."
        )
    if "." in cleaned and not cleaned.lower().endswith(".mp4"):
        raise ProductionError("Export naming template must end with .mp4 (or omit the extension).")
    return cleaned


def sanitize_token(value: str, fallback: str = "clip", *, max_length: int = 48) -> str:
    cleaned = value.strip().replace("đ", "d").replace("Đ", "D")
    cleaned = unicodedata.normalize("NFKD", cleaned).encode("ascii", "ignore").decode("ascii")
    cleaned = cleaned.replace("..", "_")
    cleaned = UNSAFE_CHARS_RE.sub("_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._-")
    if not cleaned or cleaned.upper() in WINDOWS_RESERVED:
        return fallback
    return cleaned[:max_length].rstrip("._-") or fallback


def render_output_filename(
    template: str,
    *,
    project_name: str,
    sport: str,
    style_id: str | None,
    sequence: int,
    date_str: str | None = None,
) -> str:
    validated = validate_naming_template(template)
    if sequence < 1 or sequence > 99_999:
        raise ProductionError("Export sequence number must be between 1 and 99,999.")
    date_token = sanitize_token(date_str or datetime.now(timezone.utc).strftime("%Y%m%d"), "date")
    replacements = {
        "project": sanitize_token(project_name, "project"),
        "sport": sanitize_token(sport, "general"),
        "style": sanitize_token(style_id or "custom", "custom"),
        "sequence": f"{sequence:03d}",
        "date": date_token,
    }
    raw = PLACEHOLDER_RE.sub(lambda m: replacements[m.group(1)], validated)
    stem = raw[:-4] if raw.lower().endswith(".mp4") else raw
    safe_stem = sanitize_token(stem, f"short_{sequence:03d}", max_length=140)
    if safe_stem.upper() in WINDOWS_RESERVED:
        safe_stem = f"short_{safe_stem}"
    return f"{safe_stem}.mp4"


def resolve_safe_output_path(
    output_directory: str | Path,
    filename: str,
    *,
    reserved_paths: set[Path] | None = None,
    avoid_collisions: bool = True,
) -> Path:
    """Resolve a sanitized .mp4 path strictly inside output_directory, preventing traversal and overwrites."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename or ":" in filename:
        raise ProductionError("Unsafe export filename rejected (path traversal or separator detected).")
    if not filename.lower().endswith(".mp4"):
        filename = f"{filename}.mp4"
    stem = sanitize_token(filename[:-4], "short_001", max_length=140)
    safe_name = f"{stem}.mp4"

    base_dir = Path(output_directory).expanduser().resolve()
    reserved = {p.expanduser().resolve() for p in (reserved_paths or ())}

    candidate = (base_dir / safe_name).resolve()
    if candidate.parent != base_dir:
        raise ProductionError("Resolved export path escapes the selected output directory.")

    if not candidate.exists() and candidate not in reserved:
        return candidate
    if not avoid_collisions:
        raise ProductionError(f"Output file already exists and will not be overwritten: {candidate.name}")

    for suffix in range(2, 10_000):
        numbered = (base_dir / f"{stem}_{suffix:03d}.mp4").resolve()
        if numbered.parent != base_dir:
            raise ProductionError("Resolved export path escapes the selected output directory.")
        if not numbered.exists() and numbered not in reserved:
            return numbered
    raise ProductionError("Could not allocate a unique non-colliding filename in the export directory.")
