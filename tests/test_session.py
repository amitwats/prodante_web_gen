"""FR-06, NFR-07, NFR-10: sessions (section 7). Store-dependent tests run against both stores."""

import threading
import time
from datetime import timedelta

import pytest

from rhcframe.session.manager import session_key
from rhcframe.session.models import Session, utcnow

STORES = ["memory", "sqlite"]


@pytest.fixture(params=STORES)
def store_client(request, make_app, tmp_path):
    if request.param == "sqlite":
        return make_app(stores="sqlite", data_dir=tmp_path / "var")
    return make_app()


def row_count(client) -> int:
    store = client.runtime.session_store
    if hasattr(store, "rows"):
        return len(store.rows)
    return client.run(store.db.call, lambda conn: conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])


# -- FR-06 -----------------------------------------------------------------------------------------
def test_ac_fr_06_1_session_is_a_pydantic_v2_model(client):
    from pydantic import BaseModel

    client.login_as("user@example.com")
    session = client.session()
    assert isinstance(session, BaseModel) and isinstance(session, Session)
    assert "session_id" not in session.model_dump_json()  # the raw ID is never stored


def test_ac_fr_06_2_app_subclass_fields_saved_and_restored(store_client):
    response = store_client.post_rhc("session.write", json={"cart_id": "cart-42", "key": "k", "value": "v"})
    assert response.json() == {"data": {"k": "v"}, "cart_id": "cart-42"}
    session = store_client.session()
    assert type(session).__name__ == "AppSession"
    assert session.cart_id == "cart-42" and session.data == {"k": "v"}
    assert store_client.post_rhc("session.write", json={}).json()["cart_id"] == "cart-42"


def test_ac_fr_06_3_changes_saved_and_unchanged_session_not_written(store_client):
    store_client.login_as("user@example.com")
    store = store_client.runtime.session_store
    calls = []
    original_update, original_create = store.update, store.create

    async def spy_update(*args):
        calls.append("update")
        return await original_update(*args)

    async def spy_create(*args):
        calls.append("create")
        return await original_create(*args)

    store.update, store.create = spy_update, spy_create
    try:
        store_client.get("/rhc/public.ping")
        store_client.get("/rhc/optional.whoami")
        assert calls == []  # unchanged and recently seen: no write
        store_client.post_rhc("session.write", json={"key": "a", "value": "1"})
        assert calls == ["update"]
        assert store_client.session().data == {"a": "1"}
        # last_seen_at refresh: an unchanged session seen over 60 seconds ago is written once.
        calls.clear()
        sessions = store_client.runtime.sessions
        old = store_client.session()
        old.last_seen_at = utcnow() - timedelta(seconds=120)
        store_client.run(original_update, session_key(old.session_id), old.model_dump_json(), None,
                         utcnow() + timedelta(hours=1))
        store_client.get("/rhc/public.ping")
        assert calls == ["update"]
        assert utcnow() - store_client.session().last_seen_at < timedelta(seconds=5)
        assert sessions  # keep the manager referenced for clarity
    finally:
        store.update, store.create = original_update, original_create


# -- NFR-07 ----------------------------------------------------------------------------------------
def test_ac_nfr_07_1_cookie_flags(make_app):
    client = make_app({"app": {"base_url": "https://app.example.com"}})
    response = client.get("/rhc/rhc.auth.signin")
    cookie = response.headers["set-cookie"]
    name, _, rest = cookie.partition("=")
    assert name == "__Host-rhc_sid"
    for flag in ("HttpOnly", "SameSite=Lax", "Secure", "Path=/", "Max-Age=43200"):
        assert flag in cookie
    assert "Domain" not in cookie
    value = rest.split(";", 1)[0]
    assert "." in value and "{" not in value  # a signed opaque ID, nothing else


def test_cookie_not_secure_over_http(client):
    cookie = client.get("/rhc/rhc.auth.signin").headers["set-cookie"]
    assert cookie.startswith("rhc_sid=") and "Secure" not in cookie


def test_tampered_cookie_gives_fresh_session(client):
    client.get("/rhc/rhc.auth.signin")
    original = client.cookie_value
    client.client.cookies.clear()
    client.client.cookies.set("rhc_sid", original[:-2] + "xx")
    assert client.session() is None


def test_ac_nfr_07_2_session_id_rotates_at_sign_in(store_client):
    store_client.get("/rhc/rhc.auth.signin")  # an anonymous, stored session
    before = store_client.session()
    store_client.post_rhc("session.write", json={"key": "basket", "value": "kept"})
    store_client.login_as("user@example.com")
    after = store_client.session()
    assert after.session_id != before.session_id
    assert after.csrf_token != before.csrf_token
    assert store_client.run(store_client.runtime.session_store.load, session_key(before.session_id)) is None
    assert after.data == {"basket": "kept"}  # data kept when the old session was anonymous


def test_data_not_carried_between_accounts(client):
    client.login_as("first@example.com")
    client.post_rhc("session.write", json={"key": "secret", "value": "first's"})
    client.login_as("second@example.com")
    assert client.session().data == {}


def test_ac_nfr_07_3_inflight_request_does_not_recreate_deleted_session(store_client):
    store_client.login_as("user@example.com")
    key = "google:sub-user@example.com"
    probe = store_client.runtime.services.get("probe")
    result = {}

    def call_gate():
        result["response"] = store_client.get("/rhc/gate")

    thread = threading.Thread(target=call_gate)
    thread.start()
    deadline = time.monotonic() + 5
    while "gate-entered" not in probe.events and time.monotonic() < deadline:
        time.sleep(0.01)
    assert "gate-entered" in probe.events
    store_client.run(store_client.runtime.auth.decide, key, "revoke", "admin@example.com", None)
    assert row_count(store_client) == 0
    store_client.run(probe.open_gate, "gate")
    thread.join(5)
    response = result["response"]
    assert response.status_code == 200
    assert row_count(store_client) == 0  # the deleted session was not written back
    assert "Max-Age=0" in response.headers.get("set-cookie", "")
    assert store_client.get("/rhc/rhc.auth.me").json() is None


@pytest.mark.parametrize("path", ["/rhc/rhc.health", "/rhc/public.ping", "/rhc/no.such.id"])
def test_ac_nfr_07_4_anonymous_probes_leave_no_rows_and_no_cookie(store_client, path):
    response = store_client.get(path)
    assert "set-cookie" not in response.headers
    assert row_count(store_client) == 0


def test_rendering_a_page_stores_an_anonymous_session(store_client):
    response = store_client.get("/rhc/rhc.auth.signin")
    assert "set-cookie" in response.headers
    assert row_count(store_client) == 1


def test_idle_and_absolute_timeouts(store_client):
    store_client.login_as("user@example.com")
    session = store_client.session()
    store = store_client.runtime.session_store
    session.last_seen_at = utcnow() - timedelta(minutes=31)
    store_client.run(store.update, session_key(session.session_id), session.model_dump_json(), None,
                     utcnow() + timedelta(hours=1))
    assert store_client.get("/rhc/rhc.auth.me").json() is None  # idle limit passed: signed out
    store_client.login_as("user@example.com")
    session = store_client.session()
    session.expires_at = utcnow() - timedelta(seconds=1)
    store_client.run(store.update, session_key(session.session_id), session.model_dump_json(), None,
                     utcnow() + timedelta(hours=1))
    assert store_client.get("/rhc/rhc.auth.me").json() is None  # absolute limit passed


def test_stored_session_that_no_longer_validates_is_dropped(store_client):
    store_client.login_as("user@example.com")
    session = store_client.session()
    store_client.run(store_client.runtime.session_store.update, session_key(session.session_id),
                     '{"created_at": "not a date"}', None, utcnow() + timedelta(hours=1))
    assert store_client.get("/rhc/rhc.auth.me").json() is None
    assert row_count(store_client) == 0


def test_purge_expired(store_client):
    store_client.login_as("user@example.com")
    removed = store_client.run(store_client.runtime.session_store.purge_expired, utcnow() + timedelta(days=1))
    assert removed == 1 and row_count(store_client) == 0


def test_store_key_is_a_hash_of_the_session_id(store_client):
    store_client.login_as("user@example.com")
    session = store_client.session()
    store = store_client.runtime.session_store
    if hasattr(store, "rows"):
        keys = list(store.rows)
    else:
        keys = store_client.run(store.db.call, lambda c: [r[0] for r in c.execute("SELECT id_hash FROM sessions")])
    assert keys == [session_key(session.session_id)]
    assert session.session_id not in keys[0]
