"""Project creation and reopening use cases."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sports_shorts.projects.repository import Project, ProjectRepository


@dataclass(frozen=True, slots=True)
class ProjectSession:
    project: Project
    repository: ProjectRepository


class ProjectService:
    def create(self, name: str, location: str | Path) -> ProjectSession:
        repository = ProjectRepository.create(name, location)
        return ProjectSession(repository.project, repository)

    def open(self, location: str | Path) -> ProjectSession:
        repository = ProjectRepository.open(location)
        return ProjectSession(repository.project, repository)
