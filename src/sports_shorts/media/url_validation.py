"""Strict, offline validation for YouTube video links."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit

from sports_shorts.core.errors import UrlValidationError

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


@dataclass(frozen=True, slots=True)
class AuthorizedVideoUrl:
    canonical_uri: str
    video_id: str
    authorization_confirmed: bool


def validate_youtube_url(raw_url: str, authorization_confirmed: bool) -> AuthorizedVideoUrl:
    """Validate a YouTube video URL without making any network request.

    URL validation is not proof of ownership or permission. The caller must get
    an explicit user attestation before accepting the link.
    """
    value = raw_url.strip()
    if not value:
        raise UrlValidationError("Enter a YouTube video URL.")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname.lower().rstrip(".") if parsed.hostname else ""
        port = parsed.port
    except ValueError as exc:
        raise UrlValidationError("The URL is malformed. Check its address and port.") from exc
    if parsed.scheme.lower() not in {"http", "https"}:
        raise UrlValidationError("Only HTTP or HTTPS video links are supported.")
    if parsed.username or parsed.password:
        raise UrlValidationError("URLs containing embedded credentials are not supported.")
    if port not in {None, 80, 443}:
        raise UrlValidationError("A custom port is not supported for video links.")
    if host not in _YOUTUBE_HOSTS:
        raise UrlValidationError(
            "Only YouTube watch, Shorts, and youtu.be links can be validated in this version."
        )

    video_id: str | None = None
    path_parts = [part for part in parsed.path.split("/") if part]
    if host == "youtu.be":
        if len(path_parts) == 1:
            video_id = path_parts[0]
    elif parsed.path.rstrip("/") == "/watch":
        values = parse_qs(parsed.query, keep_blank_values=True).get("v", [])
        if len(values) == 1:
            video_id = values[0]
    elif len(path_parts) == 2 and path_parts[0] in {"shorts", "embed", "live"}:
        video_id = path_parts[1]

    if video_id is None or not _VIDEO_ID.fullmatch(video_id):
        raise UrlValidationError("The URL does not contain a valid YouTube video ID.")
    if not authorization_confirmed:
        raise UrlValidationError(
            "Confirm that you own or are authorized to process this video before continuing."
        )
    canonical_uri = "https://www.youtube.com/watch?" + urlencode({"v": video_id})
    return AuthorizedVideoUrl(canonical_uri, video_id, True)
