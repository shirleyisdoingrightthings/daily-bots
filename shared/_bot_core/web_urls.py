"""URL validation shared by report links and outbound article retrieval."""

from __future__ import annotations

from urllib.parse import SplitResult, urlsplit


def http_url_parts(url: str) -> SplitResult:
    """Parse an absolute web URL without userinfo or ambiguous delimiters."""
    if not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in '\\<>"' for c in url):
        raise ValueError("Invalid web URL")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("Expected an absolute HTTP(S) URL without userinfo")
    if parts.port == 0 or "%" in parts.hostname:
        raise ValueError("Invalid web URL authority")
    return parts
