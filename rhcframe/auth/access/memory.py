"""In-memory access store for tests."""

from __future__ import annotations

from ...session.models import UserIdentity, utcnow
from .models import ACTION_FOR_STATUS, AccessEvent, AccessRecord, AccessStatus
from .store import AccessStore


class MemoryAccessStore(AccessStore):
    def __init__(self, settings: dict | None = None) -> None:
        self.records: dict[str, AccessRecord] = {}
        self.event_log: list[AccessEvent] = []

    async def get(self, user_key: str) -> AccessRecord | None:
        record = self.records.get(user_key)
        return record.model_copy() if record else None

    async def create_request(self, identity: UserIdentity) -> AccessRecord:
        now = utcnow()
        record = AccessRecord(user_key=identity.key, provider=identity.provider, subject=identity.subject,
                              email=identity.email, name=identity.name, status=AccessStatus.PENDING,
                              requested_at=now)
        self.records[record.user_key] = record
        self.event_log.append(AccessEvent(user_key=record.user_key, action="request", from_status=None,
                                          to_status=AccessStatus.PENDING, actor=record.user_key, note=None, at=now))
        return record.model_copy()

    async def approve_from_config(self, identity: UserIdentity) -> AccessRecord:
        now = utcnow()
        existing = self.records.get(identity.key)
        if existing is not None and existing.status == AccessStatus.APPROVED:
            return existing.model_copy()
        record = AccessRecord(
            user_key=identity.key, provider=identity.provider, subject=identity.subject, email=identity.email,
            name=identity.name, status=AccessStatus.APPROVED,
            requested_at=existing.requested_at if existing else now, decided_at=now, decided_by="config",
            note=None, last_login_at=existing.last_login_at if existing else None,
        )
        self.records[record.user_key] = record
        self.event_log.append(AccessEvent(user_key=record.user_key, action="config_approve",
                                          from_status=existing.status if existing else None,
                                          to_status=AccessStatus.APPROVED, actor="config", note=None, at=now))
        return record.model_copy()

    async def set_status(self, user_key, status, actor, note) -> AccessRecord:
        record = self.records[user_key]
        now = utcnow()
        updated = record.model_copy(update={"status": status, "decided_at": now, "decided_by": actor, "note": note})
        self.records[user_key] = updated
        self.event_log.append(AccessEvent(user_key=user_key, action=ACTION_FOR_STATUS[status],
                                          from_status=record.status, to_status=status, actor=actor, note=note,
                                          at=now))
        return updated.model_copy()

    async def update_profile(self, user_key, email, name) -> None:
        if user_key in self.records:
            self.records[user_key] = self.records[user_key].model_copy(update={"email": email, "name": name})

    async def touch_login(self, user_key) -> None:
        if user_key in self.records:
            self.records[user_key] = self.records[user_key].model_copy(update={"last_login_at": utcnow()})

    async def list(self, status=None) -> list[AccessRecord]:
        return [r.model_copy() for r in self.records.values() if status is None or r.status == status]

    async def count(self, status) -> int:
        return sum(1 for r in self.records.values() if r.status == status)

    async def events(self, user_key) -> list[AccessEvent]:
        return [e for e in self.event_log if e.user_key == user_key]
