"""Open-redirect protection for ``return_to`` values (section 8.3)."""

from __future__ import annotations

from urllib.parse import urlsplit


def safe_return_to(value: str | None) -> str:
    """Return ``value`` if it is a local path, otherwise ``/``.

    Accepted only if it starts with a single ``/``, its second character is neither ``/`` nor
    ``\\``, it holds no control characters, and parsing it gives an empty scheme and host.
    """
    if not value or not isinstance(value, str):
        return "/"
    if not value.startswith("/"):
        return "/"
    if len(value) > 1 and value[1] in ("/", "\\"):
        return "/"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return "/"
    try:
        parts = urlsplit(value)
    except ValueError:
        return "/"
    if parts.scheme or parts.netloc:
        return "/"
    return value
