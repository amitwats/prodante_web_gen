"""Session models (section 7.1). All datetimes are timezone-aware UTC."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject: str  # stable ID from the provider (Google "sub")
    provider: str  # "google"; later "microsoft", "saml", ...
    email: str | None = None  # lower-cased
    email_verified: bool = False
    name: str | None = None
    picture_url: str | None = None
    claims: dict[str, Any] = {}  # small allow-list of extra claims, read-only; never tokens

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.subject}"


class FlashMessage(BaseModel):
    level: Literal["info", "success", "warning", "error"] = "info"
    text: str


class AuthFlowState(BaseModel):
    """One sign-in attempt in progress, keyed by OAuth ``state`` in ``Session.auth_flows``."""

    provider: str
    nonce: str
    code_verifier: str
    return_to: str
    created_at: datetime


class Session(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    session_id: str = Field(exclude=True)  # 256-bit random, URL-safe; never stored in the payload
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime  # absolute limit; idle limit uses last_seen_at
    user: UserIdentity | None = None  # set only for approved accounts
    pending_identity: UserIdentity | None = None  # signed in to the provider, not yet approved
    csrf_token: str  # new on every rotation
    auth_flows: dict[str, AuthFlowState] = {}  # keyed by OAuth `state`; at most 5; 10-minute life
    return_to: str | None = None  # where to send a pending user once approved
    flash: list[FlashMessage] = []  # one-time messages for the next page
    data: dict[str, Any] = {}  # application key/value data (JSON-safe)

    @property
    def is_authenticated(self) -> bool:
        return self.user is not None


#: Fields owned by the framework; every other field of a Session subclass belongs to the app.
FRAMEWORK_FIELDS = frozenset(Session.model_fields)
