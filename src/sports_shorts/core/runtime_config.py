"""Configurable runtime resource limits, preview proxy resolution, encoder preference, and privacy opt-in."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any


class EncoderPreference(StrEnum):
    AUTO = "auto"
    CPU_ONLY = "cpu_only"
    NVENC = "h264_nvenc"
    QSV = "h264_qsv"
    AMF = "h264_amf"


RUNTIME_SETTINGS_SCHEMA_VERSION = 1
MAX_RECENT_PROJECTS = 12


@dataclass(frozen=True, slots=True)
class RecentProject:
    """Persisted recent-project shortcut containing display name and full folder path."""

    name: str
    path: str
    last_opened: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "path": self.path,
            "last_opened": self.last_opened,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RecentProject | None:
        raw_path = str(data.get("path", "")).strip()
        if not raw_path:
            return None
        raw_name = str(data.get("name", "")).strip() or Path(raw_path).name or raw_path
        return cls(
            name=raw_name,
            path=raw_path,
            last_opened=str(data.get("last_opened", "")),
        )


def _norm_path_key(path: str | Path) -> str:
    try:
        resolved = str(Path(path).expanduser().resolve())
    except OSError:
        resolved = str(path)
    return os.path.normcase(resolved)


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    """User-configurable local runtime preferences (never stores secrets or API keys)."""

    preview_max_height: int = 720
    max_memory_mb: int = 1024
    max_concurrent_renders: int = 1
    encoder_preference: EncoderPreference = EncoderPreference.AUTO
    external_ai_opt_in: bool = False
    language: str = "en"
    recent_projects: tuple[RecentProject, ...] = ()
    last_project_dir: str = ""
    last_import_dir: str = ""
    schema_version: int = RUNTIME_SETTINGS_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.preview_max_height not in {360, 480, 720, 1080}:
            raise ValueError("Preview proxy height must be 360, 480, 720, or 1080.")
        if not 256 <= self.max_memory_mb <= 16_384:
            raise ValueError("Memory limit must be between 256 MB and 16,384 MB.")
        if not 1 <= self.max_concurrent_renders <= 4:
            raise ValueError("Maximum concurrent renders must be between 1 and 4.")
        if self.language not in {"en", "vi"}:
            raise ValueError("Supported interface languages are 'en' (English) and 'vi' (Tiếng Việt).")

    @property
    def preview_max_dimensions(self) -> tuple[int, int]:
        height = self.preview_max_height
        width = int(round(height * 16 / 9))
        width += width % 2
        return width, height

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "preview_max_height": self.preview_max_height,
            "max_memory_mb": self.max_memory_mb,
            "max_concurrent_renders": self.max_concurrent_renders,
            "encoder_preference": self.encoder_preference.value,
            "external_ai_opt_in": self.external_ai_opt_in,
            "language": self.language,
            "recent_projects": [item.to_dict() for item in self.recent_projects[:MAX_RECENT_PROJECTS]],
            "last_project_dir": self.last_project_dir,
            "last_import_dir": self.last_import_dir,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RuntimeSettings:
        raw_lang = str(data.get("language", "en")).lower()
        lang = raw_lang if raw_lang in {"en", "vi"} else "en"
        parsed_recent: list[RecentProject] = []
        seen_keys: set[str] = set()
        raw_list = data.get("recent_projects", ())
        if isinstance(raw_list, list):
            for entry in raw_list:
                if not isinstance(entry, dict):
                    continue
                item = RecentProject.from_dict(entry)
                if item is None:
                    continue
                key = _norm_path_key(item.path)
                if key not in seen_keys:
                    seen_keys.add(key)
                    parsed_recent.append(item)
                if len(parsed_recent) >= MAX_RECENT_PROJECTS:
                    break
        return cls(
            preview_max_height=int(data.get("preview_max_height", 720)),
            max_memory_mb=int(data.get("max_memory_mb", 1024)),
            max_concurrent_renders=int(data.get("max_concurrent_renders", 1)),
            encoder_preference=EncoderPreference(str(data.get("encoder_preference", "auto"))),
            external_ai_opt_in=bool(data.get("external_ai_opt_in", False)),
            language=lang,
            recent_projects=tuple(parsed_recent),
            last_project_dir=str(data.get("last_project_dir", "") or ""),
            last_import_dir=str(data.get("last_import_dir", "") or ""),
            schema_version=int(data.get("schema_version", RUNTIME_SETTINGS_SCHEMA_VERSION)),
        )


def default_settings_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return root / "AISportsShorts" / "settings.json"


class RuntimeSettingsStore:
    """Atomically load and save local non-secret application settings."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_settings_path()

    def load(self) -> RuntimeSettings:
        if not self.path.is_file():
            return RuntimeSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return RuntimeSettings()
            return RuntimeSettings.from_dict(raw)
        except (OSError, ValueError, TypeError):
            return RuntimeSettings()

    def save(self, settings: RuntimeSettings) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(settings.to_dict(), ensure_ascii=False, indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=self.path.parent)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temp_path, self.path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
        return self.path

    def record_recent_project(self, name: str, location: str | Path) -> RuntimeSettings:
        """Move or insert a project at the top of recent_projects and remember its parent directory."""
        resolved = Path(location).expanduser().resolve()
        key = _norm_path_key(resolved)
        cur = self.load()
        entry = RecentProject(
            name=name.strip() or resolved.name or str(resolved),
            path=str(resolved),
            last_opened=datetime.now(timezone.utc).isoformat(),
        )
        remaining = [item for item in cur.recent_projects if _norm_path_key(item.path) != key]
        updated = replace(
            cur,
            recent_projects=tuple([entry, *remaining][:MAX_RECENT_PROJECTS]),
            last_project_dir=str(resolved.parent),
        )
        self.save(updated)
        return updated

    def remove_recent_project(self, location: str | Path) -> RuntimeSettings:
        key = _norm_path_key(location)
        cur = self.load()
        remaining = tuple(item for item in cur.recent_projects if _norm_path_key(item.path) != key)
        updated = replace(cur, recent_projects=remaining)
        self.save(updated)
        return updated

    def clear_recent_projects(self) -> RuntimeSettings:
        cur = self.load()
        updated = replace(cur, recent_projects=())
        self.save(updated)
        return updated

    def remember_import_dir(self, file_or_dir: str | Path) -> RuntimeSettings:
        p = Path(file_or_dir).expanduser().resolve()
        folder = str(p if p.is_dir() else p.parent)
        cur = self.load()
        if cur.last_import_dir == folder:
            return cur
        updated = replace(cur, last_import_dir=folder)
        self.save(updated)
        return updated
