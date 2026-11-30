"""Provider boundary for future explicitly authorized URL acquisition."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from sports_shorts.media.url_validation import AuthorizedVideoUrl


class AuthorizedUrlAdapter(Protocol):
    """Contract for a provider that can acquire a permitted URL source."""

    def can_handle(self, source: AuthorizedVideoUrl) -> bool: ...

    def acquire(self, source: AuthorizedVideoUrl, destination: Path) -> Path: ...
