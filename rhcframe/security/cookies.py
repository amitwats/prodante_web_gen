"""Signed session cookie helpers (section 7.4)."""

from __future__ import annotations

from itsdangerous import BadSignature, Signer


class CookieSigner:
    def __init__(self, secret_key: str) -> None:
        self._signer = Signer(secret_key, salt="rhcframe.session")

    def sign(self, value: str) -> str:
        return self._signer.sign(value.encode()).decode()

    def unsign(self, signed: str | None) -> str | None:
        if not signed:
            return None
        try:
            return self._signer.unsign(signed.encode()).decode()
        except (BadSignature, UnicodeError, ValueError):
            return None


def cookie_name(base_name: str, secure: bool) -> str:
    """``__Host-`` prefix whenever the cookie is Secure, so a sibling subdomain cannot overwrite it."""
    return f"__Host-{base_name}" if secure else base_name


def set_cookie_header(name: str, value: str, *, max_age: int, secure: bool) -> str:
    parts = [f"{name}={value}", "Path=/", f"Max-Age={max_age}", "HttpOnly", "SameSite=Lax"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_cookie_header(name: str, *, secure: bool) -> str:
    parts = [f'{name}=""', "Path=/", "Max-Age=0", "Expires=Thu, 01 Jan 1970 00:00:00 GMT", "HttpOnly",
             "SameSite=Lax"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)
