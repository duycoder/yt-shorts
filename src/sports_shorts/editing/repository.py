"""Atomic project-folder persistence for serializable Phase 5 EditPlans."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from sports_shorts.core.errors import EditingError
from sports_shorts.editing.models import EditPlan
from sports_shorts.projects.repository import ProjectRepository

SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class EditPlanRepository:
    """Persist per-source EditPlans as versioned JSON files under <project>/edits/."""

    def __init__(self, project_repository: ProjectRepository) -> None:
        self.project = project_repository.project
        self.edits_dir = self.project.location / "edits"

    def path_for_source(self, source_id: str) -> Path:
        cleaned = SAFE_ID_RE.sub("_", source_id.strip())
        if not cleaned:
            raise EditingError("A valid source_id is required to store an edit plan.")
        return self.edits_dir / f"{cleaned}.edit_plan.json"

    def save(self, source_id: str, plan: EditPlan) -> Path:
        target = self.path_for_source(source_id)
        payload = json.dumps(plan.to_dict(), ensure_ascii=False, indent=2, sort_keys=True)
        try:
            self.edits_dir.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=".edit_plan_", suffix=".tmp", dir=self.edits_dir)
            temp_path = Path(temp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                os.replace(temp_path, target)
            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)
        except OSError as exc:
            raise EditingError(f"Could not save the project edit plan: {exc}") from exc
        return target

    def load(self, source_id: str) -> EditPlan | None:
        target = self.path_for_source(source_id)
        if not target.is_file():
            return None
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise EditingError("Saved edit plan JSON must be an object.")
            return EditPlan.from_dict(raw)
        except EditingError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise EditingError(f"Saved edit plan is invalid or unreadable: {exc}") from exc
