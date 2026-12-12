"""CSRF tokens: one per session, required on every unsafe method (section 6.6, step 6)."""

from __future__ import annotations

import hmac
import secrets
from typing import Any, Mapping

from ..errors import CsrfFailed

HEADER_NAME = "X-CSRF-Token"
FORM_FIELD = "csrf_token"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def check(session: Any, headers: Mapping[str, str], form_fields: dict[str, Any] | None) -> None:
    """Compare the request's token with ``session.csrf_token`` in constant time.

    The token comes from the ``X-CSRF-Token`` header or, failing that, the ``csrf_token``
    form field. Raises CsrfFailed when it is missing or wrong.
    """
    token = headers.get(HEADER_NAME)
    if not token and form_fields is not None:
        value = form_fields.get(FORM_FIELD)
        token = value if isinstance(value, str) else None
    expected = getattr(session, "csrf_token", None)
    if not token or not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        raise CsrfFailed()
