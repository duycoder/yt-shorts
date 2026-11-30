"""Read-only local file source adapter."""

from __future__ import annotations

from pathlib import Path

from sports_shorts.core.errors import MediaImportError


class LocalFileAdapter:
    def resolve(self, file_path: str | Path) -> Path:
        path = Path(file_path).expanduser()
        try:
            resolved = path.resolve(strict=True)
        except OSError as exc:
            raise MediaImportError("The selected video file could not be found.") from exc
        if not resolved.is_file():
            raise MediaImportError("Select a video file, not a folder or device.")
        return resolved
