"""Explicit no-acquisition adapter used until a permitted provider is configured."""

from __future__ import annotations

from pathlib import Path

from sports_shorts.core.errors import UrlAcquisitionUnavailable
from sports_shorts.media.url_validation import AuthorizedVideoUrl


class UnavailableAuthorizedUrlAdapter:
    """Fail clearly instead of downloading through an unsupported route."""

    def can_handle(self, source: AuthorizedVideoUrl) -> bool:
        return False

    def acquire(self, source: AuthorizedVideoUrl, destination: Path) -> Path:
        raise UrlAcquisitionUnavailable(
            "The link is valid and authorization was confirmed, but this app has no configured "
            "permitted YouTube acquisition provider. Export a local copy you are authorized to "
            "process, then use Import Local Video. No network request was made."
        )
