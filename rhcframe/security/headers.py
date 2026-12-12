"""Default response headers, set on every dispatcher response unless the RHC set its own (10.1)."""

from __future__ import annotations

from starlette.responses import Response

DEFAULT_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: https://lh3.googleusercontent.com; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cache-Control": "no-store",
}


def apply_default_headers(response: Response) -> Response:
    for name, value in DEFAULT_HEADERS.items():
        if name not in response.headers:
            response.headers[name] = value
    return response
