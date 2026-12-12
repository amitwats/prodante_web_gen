"""RHC Framework: every request type is a configured Request Handler Component (RHC)."""

from .app_factory import create_app
from .errors import (
    ApprovalPending,
    AuthenticationFailed,
    AuthenticationRequired,
    BadRequest,
    ConfigError,
    Conflict,
    CsrfFailed,
    HandlerTimeout,
    LoginCancelled,
    MethodNotAllowed,
    NotFound,
    PayloadTooLarge,
    PermissionDenied,
    RHCError,
    UnsupportedMediaType,
    ValidationFailed,
)
from .rhc.base import BaseRHC, HtmlRHC
from .rhc.context import RequestContext
from .services import ServiceContainer
from .session.models import FlashMessage, Session, UserIdentity

__version__ = "1.0.0"

__all__ = [
    "ApprovalPending",
    "AuthenticationFailed",
    "AuthenticationRequired",
    "BadRequest",
    "BaseRHC",
    "ConfigError",
    "Conflict",
    "CsrfFailed",
    "FlashMessage",
    "HandlerTimeout",
    "HtmlRHC",
    "LoginCancelled",
    "MethodNotAllowed",
    "NotFound",
    "PayloadTooLarge",
    "PermissionDenied",
    "RHCError",
    "RequestContext",
    "ServiceContainer",
    "Session",
    "UnsupportedMediaType",
    "UserIdentity",
    "ValidationFailed",
    "create_app",
]
