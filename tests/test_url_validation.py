from __future__ import annotations

import unittest
from pathlib import Path

from sports_shorts.core.errors import UrlAcquisitionUnavailable, UrlValidationError
from sports_shorts.media.source_adapters.authorized_url import UnavailableAuthorizedUrlAdapter
from sports_shorts.media.url_validation import validate_youtube_url


class UrlValidationTests(unittest.TestCase):
    def test_accepts_authorized_youtube_watch_and_short_links(self) -> None:
        for raw in (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&feature=share",
            "https://youtu.be/dQw4w9WgXcQ?t=20",
            "https://m.youtube.com/shorts/dQw4w9WgXcQ",
        ):
            with self.subTest(raw=raw):
                result = validate_youtube_url(raw, authorization_confirmed=True)
                self.assertEqual(result.video_id, "dQw4w9WgXcQ")
                self.assertEqual(result.canonical_uri, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def test_requires_user_authorization_attestation(self) -> None:
        with self.assertRaisesRegex(UrlValidationError, "Confirm that you own"):
            validate_youtube_url("https://youtu.be/dQw4w9WgXcQ", authorization_confirmed=False)

    def test_rejects_malformed_and_unsupported_urls(self) -> None:
        for raw in (
            "",
            "javascript:alert(1)",
            "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=short",
            "https://user:password@youtu.be/dQw4w9WgXcQ",
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(UrlValidationError):
                    validate_youtube_url(raw, authorization_confirmed=True)

    def test_no_provider_does_not_make_a_network_request(self) -> None:
        source = validate_youtube_url("https://youtu.be/dQw4w9WgXcQ", authorization_confirmed=True)
        with self.assertRaises(UrlAcquisitionUnavailable):
            UnavailableAuthorizedUrlAdapter().acquire(source, destination=Path("."))


if __name__ == "__main__":
    unittest.main()
