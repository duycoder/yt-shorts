"""Versioned built-in and custom StyleProfile registry with atomic JSON persistence."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from sports_shorts.core.errors import StyleError
from sports_shorts.highlights.models import Sport
from sports_shorts.styles.models import StyleCategory, StyleProfile, slugify_style_id

BUILTIN_PRESETS_DIR = Path(__file__).resolve().parent / "presets"


class StyleRegistry:
    """Load built-in JSON style profiles and manage custom project styles safely."""

    def __init__(
        self,
        custom_styles_dir: str | Path | None = None,
        builtin_dir: Path | None = None,
    ) -> None:
        self.builtin_dir = builtin_dir or BUILTIN_PRESETS_DIR
        self.custom_styles_dir = Path(custom_styles_dir).expanduser().resolve() if custom_styles_dir else None
        self._builtins: dict[str, StyleProfile] = {}
        self._customs: dict[str, StyleProfile] = {}
        self.reload()

    def reload(self) -> None:
        self._builtins = self._load_directory(self.builtin_dir, force_builtin=True)
        self._customs = {}
        if self.custom_styles_dir and self.custom_styles_dir.is_dir():
            self._customs = self._load_directory(self.custom_styles_dir, force_builtin=False)

    def _load_directory(self, directory: Path, *, force_builtin: bool) -> dict[str, StyleProfile]:
        loaded: dict[str, StyleProfile] = {}
        if not directory.is_dir():
            return loaded
        for path in sorted(directory.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                profile = StyleProfile.from_dict(raw, force_builtin=force_builtin)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise StyleError(f"Could not load style profile {path.name}: {exc}") from exc
            loaded[profile.style_id] = profile
        return loaded

    def list_styles(
        self,
        *,
        sport: Sport | None = None,
        category: StyleCategory | None = None,
    ) -> tuple[StyleProfile, ...]:
        merged: dict[str, StyleProfile] = {**self._builtins, **self._customs}
        result: list[StyleProfile] = []
        for profile in merged.values():
            if sport is not None and sport not in profile.supported_sports and Sport.GENERAL not in profile.supported_sports:
                continue
            if category is not None and profile.category is not category:
                continue
            result.append(profile)
        result.sort(key=lambda item: (0 if item.is_builtin else 1, item.category.value, item.name.lower()))
        return tuple(result)

    def get(self, style_id: str) -> StyleProfile:
        if style_id in self._customs:
            return self._customs[style_id]
        if style_id in self._builtins:
            return self._builtins[style_id]
        raise StyleError(f"Style profile {style_id!r} was not found.")

    def has_builtin_default(self, style_id: str) -> bool:
        return style_id in self._builtins

    def save_custom(self, profile: StyleProfile) -> Path:
        if self.custom_styles_dir is None:
            raise StyleError("No project folder is configured for saving custom styles.")
        cleaned = replace(profile, is_builtin=False)
        target = self.custom_styles_dir / f"{cleaned.style_id}.style.json"
        _atomic_write_json(target, cleaned.to_dict())
        self._customs[cleaned.style_id] = cleaned
        return target

    def duplicate(self, source_style_id: str, new_name: str) -> StyleProfile:
        original = self.get(source_style_id)
        cleaned_name = new_name.strip()
        if not cleaned_name:
            raise StyleError("Enter a name for the duplicated style.")
        base_id = slugify_style_id(cleaned_name)
        candidate_id = base_id
        suffix = 2
        while candidate_id in self._builtins or candidate_id in self._customs:
            candidate_id = f"{base_id[:54]}_{suffix}"
            suffix += 1
        duplicated = replace(
            original,
            style_id=candidate_id,
            name=cleaned_name,
            category=StyleCategory.CUSTOM,
            is_builtin=False,
            source_note=f"Duplicated from {original.name} (v{original.version}).",
        )
        self.save_custom(duplicated)
        return duplicated

    def rename(self, style_id: str, new_name: str) -> StyleProfile:
        existing = self.get(style_id)
        if existing.is_builtin and style_id not in self._customs:
            raise StyleError("Built-in styles cannot be renamed directly. Duplicate the style first.")
        cleaned_name = new_name.strip()
        if not cleaned_name:
            raise StyleError("Style name cannot be empty.")
        updated = replace(existing, name=cleaned_name, is_builtin=False)
        self.save_custom(updated)
        return updated

    def reset_to_default(self, style_id: str) -> StyleProfile:
        if style_id not in self._builtins:
            raise StyleError("Only built-in styles (or overrides of built-in styles) have a factory default.")
        if style_id in self._customs and self.custom_styles_dir is not None:
            override_path = self.custom_styles_dir / f"{style_id}.style.json"
            override_path.unlink(missing_ok=True)
            del self._customs[style_id]
        return self._builtins[style_id]

    def delete_custom(self, style_id: str) -> None:
        if style_id not in self._customs:
            raise StyleError("Only custom style profiles can be deleted.")
        if self.custom_styles_dir is not None:
            (self.custom_styles_dir / f"{style_id}.style.json").unlink(missing_ok=True)
        del self._customs[style_id]

    def export_style(self, style_id: str, target_path: str | Path) -> Path:
        profile = self.get(style_id)
        dest = Path(target_path).expanduser().resolve()
        if dest.suffix.lower() != ".json":
            dest = dest.with_suffix(".json")
        _atomic_write_json(dest, profile.to_dict())
        return dest

    def import_style(self, source_path: str | Path) -> StyleProfile:
        src = Path(source_path).expanduser().resolve()
        if not src.is_file():
            raise StyleError("The selected style file could not be found.")
        try:
            raw = json.loads(src.read_text(encoding="utf-8"))
            profile = StyleProfile.from_dict(raw, force_builtin=False)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise StyleError(f"Style file could not be imported: {exc}") from exc
        if profile.style_id in self._builtins:
            profile = replace(profile, style_id=f"{profile.style_id[:52]}_imported", category=StyleCategory.CUSTOM)
        self.save_custom(profile)
        return profile


def _atomic_write_json(target: Path, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".style_", suffix=".tmp", dir=target.parent)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temp_path, target)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
    except OSError as exc:
        raise StyleError(f"Could not write style file: {exc}") from exc
