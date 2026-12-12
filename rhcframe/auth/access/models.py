"""Access approval records and their audit trail (section 8.5)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel


class AccessStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"


class AccessRecord(BaseModel):
    user_key: str  # "google:104387..."
    provider: str
    subject: str
    email: str | None
    name: str | None
    status: AccessStatus
    requested_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None  # admin email, or "config" for listed admins
    note: str | None = None  # admin's reason, shown on the admin page only
    last_login_at: datetime | None = None


EventAction = Literal["request", "approve", "reject", "revoke", "config_approve"]


class AccessEvent(BaseModel):
    """Append-only audit trail."""

    user_key: str
    action: EventAction
    from_status: AccessStatus | None
    to_status: AccessStatus
    actor: str  # admin email, "config", or the user's own key for "request"
    note: str | None
    at: datetime


#: Allowed admin actions: action -> (allowed from-statuses, to-status)
TRANSITIONS: dict[str, tuple[frozenset[AccessStatus], AccessStatus]] = {
    "approve": (frozenset({AccessStatus.PENDING, AccessStatus.REJECTED, AccessStatus.REVOKED}),
                AccessStatus.APPROVED),
    "reject": (frozenset({AccessStatus.PENDING}), AccessStatus.REJECTED),
    "revoke": (frozenset({AccessStatus.APPROVED}), AccessStatus.REVOKED),
}

ACTION_FOR_STATUS: dict[AccessStatus, EventAction] = {
    AccessStatus.APPROVED: "approve",
    AccessStatus.REJECTED: "reject",
    AccessStatus.REVOKED: "revoke",
}
