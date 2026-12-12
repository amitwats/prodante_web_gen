"""Session lifecycle: new, load, rotate, destroy and the save rules (sections 7.2, 7.4, 7.5)."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError

from ..config.models import SessionConfig
from ..security import csrf
from ..security.cookies import CookieSigner, clear_cookie_header, cookie_name, set_cookie_header
from .models import FRAMEWORK_FIELDS, Session, utcnow
from .stores.base import SessionStore

logger = logging.getLogger("rhcframe.session")

LAST_SEEN_REFRESH = timedelta(seconds=60)
SIZE_WARNING_BYTES = 16 * 1024


@dataclass
class SessionState:
    """Per-request bookkeeping kept in ``scope["state"]["rhc_session"]``."""

    session: Session
    stored: bool  # a row exists for this session ID (as far as this request knows)
    snapshot: str  # JSON when loaded (or created), to detect changes
    destroyed: bool = False
    must_persist: bool = False  # set by rotation
    rendered: bool = False  # a page was rendered for this session
    scope_state: dict[str, Any] | None = None

    def replace(self, session: Session) -> None:
        self.session = session
        if self.scope_state is not None:
            self.scope_state["session"] = session


def session_key(session_id: str) -> str:
    """The store key: SHA-256 hex of the raw ID, so a database copy holds no usable IDs."""
    return hashlib.sha256(session_id.encode()).hexdigest()


def user_key_of(session: Session) -> str | None:
    if session.user is not None:
        return session.user.key
    if session.pending_identity is not None:
        return session.pending_identity.key
    return None


class SessionManager:
    def __init__(self, config: SessionConfig, store: SessionStore, session_cls: type[Session] = Session, *,
                 secure: bool = True) -> None:
        self.config = config
        self.store = store
        self.session_cls = session_cls
        self.secure = secure
        self.cookie_name = cookie_name(config.cookie_name, secure)
        self.signer = CookieSigner(config.secret_key.get_secret_value())
        self.idle_timeout = timedelta(minutes=config.idle_timeout_minutes)
        self.absolute_timeout = timedelta(hours=config.absolute_timeout_hours)

    # -- creation and loading ---------------------------------------------------------------
    def new(self) -> Session:
        now = utcnow()
        return self.session_cls(
            session_id=secrets.token_urlsafe(32),
            created_at=now,
            last_seen_at=now,
            expires_at=now + self.absolute_timeout,
            csrf_token=csrf.new_token(),
        )

    def fresh_state(self) -> SessionState:
        session = self.new()
        return SessionState(session=session, stored=False, snapshot=session.model_dump_json())

    async def load(self, cookie_value: str | None) -> SessionState:
        session_id = self.signer.unsign(cookie_value)
        if session_id is None:
            return self.fresh_state()
        key = session_key(session_id)
        payload = await self.store.load(key)
        if payload is None:
            return self.fresh_state()
        try:
            raw = json.loads(payload)
            raw["session_id"] = session_id  # the raw ID lives only in the cookie
            session = self.session_cls.model_validate(raw)
        except (ValidationError, ValueError, TypeError):
            # The stored JSON no longer validates against the session class: drop it.
            await self.store.delete(key)
            return self.fresh_state()
        now = utcnow()
        if now > session.expires_at or now - session.last_seen_at > self.idle_timeout:
            await self.store.delete(key)
            return self.fresh_state()
        return SessionState(session=session, stored=True, snapshot=session.model_dump_json())

    # -- lifecycle, used only by the framework's auth handlers ------------------------------------
    async def rotate(self, ctx: Any, keep_data: bool) -> Session:
        """Delete the current row now and give the request a new session (new ID and CSRF token)."""
        state = get_state(ctx.request)
        old = state.session
        if state.stored:
            await self.store.delete(session_key(old.session_id))
        new = self.new()
        new.flash = list(old.flash)
        if keep_data:
            new.data = copy.deepcopy(old.data)
            for field in type(old).model_fields:
                if field not in FRAMEWORK_FIELDS and field in type(new).model_fields:
                    setattr(new, field, copy.deepcopy(getattr(old, field)))
        state.replace(new)
        state.stored = False
        state.must_persist = True
        state.destroyed = False
        ctx.session = new
        return new

    async def destroy(self, ctx: Any) -> None:
        state = get_state(ctx.request)
        if state.stored:
            await self.store.delete(session_key(state.session.session_id))
        state.stored = False
        state.destroyed = True

    # -- the save rules of section 7.4, applied when the response starts -----------------------
    def _store_expiry(self, session: Session) -> datetime:
        return min(session.expires_at, session.last_seen_at + self.idle_timeout)

    def _warn_size(self, payload: str) -> None:
        if len(payload.encode()) > SIZE_WARNING_BYTES:
            logger.warning("session payload exceeds 16 KB", extra={"fields": {"bytes": len(payload.encode())}})

    async def commit(self, state: SessionState, status: int) -> list[str]:
        """Return the Set-Cookie header values to add to the response."""
        if state.destroyed:
            return [clear_cookie_header(self.cookie_name, secure=self.secure)]
        if status >= 500:
            return []
        session = state.session
        key = session_key(session.session_id)
        payload = session.model_dump_json()
        if not state.stored:
            if payload != state.snapshot or state.must_persist or state.rendered:
                session.last_seen_at = utcnow()
                payload = session.model_dump_json()
                self._warn_size(payload)
                await self.store.create(key, payload, user_key_of(session), self._store_expiry(session))
                state.stored = True
                state.snapshot = payload
                max_age = int(self.absolute_timeout.total_seconds())
                return [set_cookie_header(self.cookie_name, self.signer.sign(session.session_id),
                                          max_age=max_age, secure=self.secure)]
            return []
        if payload != state.snapshot or utcnow() - session.last_seen_at > LAST_SEEN_REFRESH:
            session.last_seen_at = utcnow()
            payload = session.model_dump_json()
            self._warn_size(payload)
            updated = await self.store.update(key, payload, user_key_of(session), self._store_expiry(session))
            if not updated:
                # Deleted while this request ran (sign-out, revoke, rotation): never write it back.
                state.stored = False
                return [clear_cookie_header(self.cookie_name, secure=self.secure)]
            state.snapshot = payload
        return []


def get_state(request_or_scope: Any) -> SessionState:
    scope = request_or_scope.scope if hasattr(request_or_scope, "scope") else request_or_scope
    return scope["state"]["rhc_session"]
