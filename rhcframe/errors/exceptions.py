"""Typed exceptions RHCs raise; render_error turns them into responses (section 9.3)."""

from __future__ import annotations

from typing import Any, ClassVar, Iterable

from pydantic import ValidationError


class RHCError(Exception):
    status_code: ClassVar[int] = 500
    code: ClassVar[str] = "internal_error"
    default_message: ClassVar[str] = "Internal server error"

    def __init__(
        self,
        message: str | None = None,
        *,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.details = details or []
        self.headers = dict(headers or {})
        super().__init__(self.message)


class BadRequest(RHCError):
    status_code = 400
    code = "bad_request"
    default_message = "Bad request"


class AuthenticationRequired(RHCError):
    status_code = 401
    code = "auth_required"
    default_message = "Sign-in required"


class AuthenticationFailed(RHCError):
    status_code = 401
    code = "auth_failed"
    default_message = "Sign-in failed"


class LoginCancelled(RHCError):
    """The user cancelled sign-in at the identity provider."""

    status_code = 400
    code = "login_cancelled"
    default_message = "Sign-in cancelled"


class PermissionDenied(RHCError):
    status_code = 403
    code = "forbidden"
    default_message = "You do not have access to this page"


class ApprovalPending(RHCError):
    status_code = 403
    code = "approval_pending"
    default_message = "Your access request is waiting for approval"


class CsrfFailed(RHCError):
    status_code = 403
    code = "csrf_failed"
    default_message = "Missing or invalid CSRF token"


class NotFound(RHCError):
    status_code = 404
    code = "not_found"
    default_message = "Not found"


class MethodNotAllowed(RHCError):
    status_code = 405
    code = "method_not_allowed"
    default_message = "Method not allowed"

    def __init__(self, allowed: Iterable[str], message: str | None = None) -> None:
        self.allowed = sorted(allowed)
        super().__init__(message, headers={"Allow": ", ".join(self.allowed)})


class Conflict(RHCError):
    status_code = 409
    code = "conflict"
    default_message = "Conflict"


class PayloadTooLarge(RHCError):
    status_code = 413
    code = "payload_too_large"
    default_message = "Request body too large"


class UnsupportedMediaType(RHCError):
    status_code = 415
    code = "unsupported_media_type"
    default_message = "Unsupported content type"


class ValidationFailed(RHCError):
    status_code = 422
    code = "validation_error"
    default_message = "Validation failed"

    @classmethod
    def from_pydantic(cls, exc: ValidationError) -> "ValidationFailed":
        details = error_details(exc)
        first = details[0] if details else None
        message = f"{first['field']}: {first['message']}" if first and first["field"] else (
            first["message"] if first else None
        )
        return cls(message, details=details)


class HandlerTimeout(RHCError):
    status_code = 504
    code = "timeout"
    default_message = "The request took too long"

    def __init__(self, seconds: float) -> None:
        super().__init__(f"The request exceeded its time limit of {seconds:g} seconds")


class ConfigError(Exception):
    """One or more configuration or RHC loading errors. Never an HTTP error."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("\n".join(self.errors))


class UnknownRHC(LookupError):
    """url_for() was given an RHC ID that the registry does not hold."""


def error_details(exc: ValidationError) -> list[dict[str, Any]]:
    """Pydantic errors as the details list of section 9.3 (field, issue, message).

    Input values are never included, so secrets typed into a form cannot reach a response or log.
    """
    details = []
    for err in exc.errors(include_input=False, include_url=False):
        field = ".".join(str(part) for part in err.get("loc", ()))
        details.append({"field": field, "issue": err.get("type", "invalid"), "message": err.get("msg", "")})
    return details
