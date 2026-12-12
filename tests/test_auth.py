"""FR-08 to FR-12: approval, admin page, rejection, config admins, extensible providers (section 8)."""

from pathlib import Path

import pytest

from conftest import write
from rhcframe.auth.access.models import AccessStatus
from rhcframe.testing import make_identity

KEY = "google:sub-{}"


def record(client, email):
    return client.auth.cache.get(KEY.format(email))


def decide(client, email, action, note=None):
    return client.post_rhc("rhc.admin.access.decide", data={
        "user_key": KEY.format(email), "action": action, "note": note or ""}, follow_redirects=False)


# -- FR-08 -----------------------------------------------------------------------------------------
def test_ac_fr_08_1_first_sign_in_creates_pending_request(client):
    response = client.login_as("new@example.com", approved=False)
    assert response.url.path == "/rhc/rhc.auth.pending"
    assert "Request sent" in response.text
    assert record(client, "new@example.com").status == AccessStatus.PENDING
    page = client.get("/rhc/home.page", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/rhc/rhc.auth.pending"
    api = client.post_rhc("echo", json={"text": "x"})
    assert api.status_code == 403 and api.json()["error"]["code"] == "approval_pending"
    assert client.get("/rhc/rhc.auth.me").json() is None


def test_ac_fr_08_2_after_approval_no_second_sign_in(client):
    client.login_as("new@example.com", approved=False, return_to="/rhc/form.page")
    client.run(client.auth.decide, KEY.format("new@example.com"), "approve", "admin@example.com", None)
    response = client.get("/rhc/home.page")  # guard -> pending page -> promoted -> return_to
    assert response.status_code == 200
    assert response.url.path == "/rhc/form.page"
    assert client.get("/rhc/rhc.auth.me").json()["email"] == "new@example.com"


def test_ac_fr_08_3_records_keyed_by_provider_and_subject(client):
    client.login_as("old@example.com", subject="stable-sub")
    client.logout()
    client.login_as("renamed@example.com", subject="stable-sub", name="Renamed")
    records = [r for r in client.auth.cache.values() if r.subject == "stable-sub"]
    assert len(records) == 1
    assert records[0].user_key == "google:stable-sub"
    assert records[0].email == "renamed@example.com" and records[0].name == "Renamed"
    stored = client.run(client.auth.store.get, "google:stable-sub")
    assert stored.email == "renamed@example.com"


def test_ac_fr_08_4_pending_cap_closes_requests(client):
    for i in range(3):  # fixture: max_pending_requests = 3
        client.login_as(f"p{i}@example.com", approved=False)
        client.logout()
    response = client.login_as("one-too-many@example.com", approved=False)
    assert response.url.path == "/rhc/rhc.auth.denied" and response.url.query == b"reason=closed"
    assert "Requests closed" in response.text
    assert record(client, "one-too-many@example.com") is None
    assert client.session().pending_identity is None and client.session().user is None


# -- FR-09 -----------------------------------------------------------------------------------------
def test_ac_fr_09_1_admin_page_lists_by_status_and_is_admin_only(client):
    assert client.get("/rhc/rhc.admin.access", follow_redirects=False).headers["location"].startswith(
        "/rhc/rhc.auth.signin")
    client.login_as("approved@example.com")
    assert client.get("/rhc/rhc.admin.access").status_code == 403
    client.logout()
    client.login_as("waiting@example.com", approved=False)
    client.logout()
    client.login_as("admin@example.com")
    page = client.get("/rhc/rhc.admin.access").text
    order = [page.index(f'id="status-{s}"') for s in ("pending", "approved", "rejected", "revoked")]
    assert order == sorted(order)
    assert page.index("waiting@example.com") < page.index('id="status-approved"')


def test_ac_fr_09_2_decisions_change_status_time_and_admin(client):
    client.login_as("u1@example.com", approved=False)
    client.logout()
    client.login_as("admin@example.com")
    response = decide(client, "u1@example.com", "approve", note="welcome")
    assert response.status_code == 303 and response.headers["location"] == "/rhc/rhc.admin.access"
    r = record(client, "u1@example.com")
    assert r.status == AccessStatus.APPROVED and r.decided_by == "admin@example.com" and r.decided_at
    assert r.note == "welcome"
    assert decide(client, "u1@example.com", "revoke").status_code == 303
    assert record(client, "u1@example.com").status == AccessStatus.REVOKED
    assert "u1@example.com revoked" in client.get("/rhc/rhc.admin.access").text


def test_ac_fr_09_3_reject_and_revoke_delete_sessions(make_app):
    user = make_app()
    user.login_as("victim@example.com")
    assert user.get("/rhc/rhc.auth.me").json()["email"] == "victim@example.com"
    user.run(user.auth.decide, KEY.format("victim@example.com"), "revoke", "admin@example.com", None)
    assert user.session() is None
    assert user.get("/rhc/rhc.auth.me").json() is None
    response = user.get("/rhc/home.page", follow_redirects=False)
    assert response.headers["location"].startswith("/rhc/rhc.auth.signin")
    # Reject removes a pending user's session too.
    user.login_as("pending@example.com", approved=False)
    user.run(user.auth.decide, KEY.format("pending@example.com"), "reject", "admin@example.com", None)
    assert user.session() is None


def test_ac_fr_09_4_no_email_is_ever_sent():
    source = Path(__file__).parent.parent / "rhcframe"
    for path in source.rglob("*.py"):
        text = path.read_text()
        assert "smtplib" not in text and "sendmail" not in text and "email.mime" not in text, path


def test_ac_fr_09_5_invalid_transitions_and_config_admins_refused(client):
    client.login_as("admin@example.com")
    client.login_as("u2@example.com", approved=False)
    client.login_as("admin@example.com")
    assert decide(client, "u2@example.com", "revoke").status_code == 409  # pending cannot be revoked
    assert decide(client, "u2@example.com", "reject").status_code == 303
    assert decide(client, "u2@example.com", "reject").status_code == 409  # already rejected
    events_before = len(client.run(client.auth.store.events, KEY.format("u2@example.com")))
    response = decide(client, "admin@example.com", "revoke")
    assert response.status_code == 409 and "managed in configuration" in response.text
    assert record(client, "admin@example.com").status == AccessStatus.APPROVED
    assert len(client.run(client.auth.store.events, KEY.format("u2@example.com"))) == events_before
    response = client.post_rhc("rhc.admin.access.decide", json={"user_key": "google:nobody", "action": "approve"})
    assert response.status_code == 404
    response = client.post_rhc("rhc.admin.access.decide", json={"user_key": KEY.format("u2@example.com"),
                                                                "action": "approve", "note": "x" * 501})
    assert response.status_code == 422


def test_ac_fr_09_6_every_status_change_appends_an_event(client):
    client.login_as("u3@example.com", approved=False)
    client.login_as("admin@example.com")
    decide(client, "u3@example.com", "approve", note="ok")
    decide(client, "u3@example.com", "revoke")
    decide(client, "u3@example.com", "approve")
    events = client.run(client.auth.store.events, KEY.format("u3@example.com"))
    assert [(e.action, e.from_status, e.to_status, e.actor) for e in events] == [
        ("request", None, "pending", KEY.format("u3@example.com")),
        ("approve", "pending", "approved", "admin@example.com"),
        ("revoke", "approved", "revoked", "admin@example.com"),
        ("approve", "revoked", "approved", "admin@example.com"),
    ]
    assert events[1].note == "ok" and all(e.at for e in events)


# -- FR-10 -----------------------------------------------------------------------------------------
def test_ac_fr_10_1_rejected_account_stays_rejected(client):
    client.login_as("nope@example.com", approved=False)
    client.run(client.auth.decide, KEY.format("nope@example.com"), "reject", "admin@example.com", "no")
    response = client.login_as("nope@example.com", approved=False)
    assert response.url.path == "/rhc/rhc.auth.denied"
    assert "Access denied" in response.text
    assert record(client, "nope@example.com").status == AccessStatus.REJECTED
    assert client.auth.pending_count() == 0


def test_ac_fr_10_2_admin_can_reapprove_rejected(client):
    client.login_as("again@example.com", approved=False)
    client.run(client.auth.decide, KEY.format("again@example.com"), "reject", "admin@example.com", None)
    client.login_as("admin@example.com")
    assert decide(client, "again@example.com", "approve").status_code == 303
    client.logout()
    client.login_as("again@example.com", approved=False)
    assert client.get("/rhc/rhc.auth.me").json()["email"] == "again@example.com"


# -- FR-11 -----------------------------------------------------------------------------------------
def test_ac_fr_11_1_config_admin_approved_at_first_sign_in(client):
    response = client.login_as("admin@example.com", approved=False)
    assert response.url.path == "/rhc/home.page"
    r = record(client, "admin@example.com")
    assert r.status == AccessStatus.APPROVED and r.decided_by == "config"
    assert client.get("/rhc/admin.only").json() == {"email": "admin@example.com", "is_admin": True}
    events = client.run(client.auth.store.events, r.user_key)
    assert [e.action for e in events] == ["config_approve"]


def test_ac_fr_11_2_unverified_email_gets_no_admin(client):
    unverified = make_identity("admin@example.com", verified=False)
    assert client.auth.is_config_admin(unverified) is False
    response = client.login_as("admin@example.com", verified=False)
    assert response.status_code == 401
    assert record(client, "admin@example.com") is None


def test_ac_fr_11_3_only_admin_providers_grant_admin_and_case_is_ignored(make_app):
    client = make_app({"auth": {"providers": [
        {"id": "google", "class": "x:Y"}, {"id": "other", "class": "x:Y"}]}})
    response = client.login_as("admin@example.com", provider="other", approved=False)
    assert response.url.path == "/rhc/rhc.auth.pending"  # not approved as a config admin
    client.run(client.auth.decide, "other:sub-admin@example.com", "approve", "admin@example.com", None)
    client.get("/rhc/rhc.auth.pending")
    assert client.get("/rhc/admin.only").status_code == 403
    client.logout()
    client.login_as("ADMIN@Example.com", provider="google")
    assert client.get("/rhc/admin.only").json()["is_admin"] is True


def test_former_config_admin_flagged(make_app):
    first = make_app()
    first.login_as("admin@example.com")
    first.auth.admins.clear()  # as if the email were removed from auth.admins before a restart
    rec = first.auth.cache["google:sub-admin@example.com"]
    assert first.auth.is_former_config_admin(rec)
    first.auth.admins.add("boss@example.com")
    first.login_as("boss@example.com")
    assert "former config admin" in first.get("/rhc/rhc.admin.access").text


# -- FR-12 -----------------------------------------------------------------------------------------
DEMO_PROVIDER = '''
from starlette.responses import RedirectResponse

from rhcframe.auth.base import AuthProvider
from rhcframe.errors import AuthenticationFailed
from rhcframe.session.models import UserIdentity


class DemoProvider(AuthProvider):
    """A toy provider that lives in the application, not the framework."""

    display_name = "Demo directory"

    async def begin_login(self, ctx, return_to):
        flows = dict(ctx.session.auth_flows)
        from rhcframe.session.models import AuthFlowState, utcnow
        flows["demo-state"] = AuthFlowState(provider=self.id, nonce="n", code_verifier="v", return_to=return_to,
                                            created_at=utcnow())
        ctx.session.auth_flows = flows
        return RedirectResponse(ctx.url_for(f"rhc.auth.{self.id}.callback", state="demo-state",
                                            user=self.settings["user"]), status_code=302)

    async def complete_login(self, ctx):
        flows = dict(ctx.session.auth_flows)
        flow = flows.pop(ctx.request.query_params.get("state", ""), None)
        ctx.session.auth_flows = flows
        if flow is None:
            raise AuthenticationFailed()
        user = ctx.request.query_params["user"]
        return UserIdentity(provider=self.id, subject=user, email=f"{user}@demo.example", email_verified=True), \\
            flow.return_to
'''


@pytest.fixture
def demo(app_dir, make_app):
    """The fixture app with an application-defined provider added to auth.providers."""
    write(app_dir / "demo_auth.py", DEMO_PROVIDER)
    return make_app({"auth": {"providers": [
        {"id": "demo", "class": "demo_auth:DemoProvider", "settings": {"user": "dana"}},
        {"id": "google", "class": "rhcframe.testing:FakeAuthProvider"}]}}, fake_auth=False)


def test_ac_fr_12_1_new_provider_works_without_framework_changes(demo):
    framework = Path(__file__).parent.parent / "rhcframe"
    assert not any("DemoProvider" in p.read_text() for p in framework.rglob("*.py"))
    response = demo.get("/rhc/rhc.auth.demo.login")
    assert response.status_code == 200
    assert "demo:dana" in demo.auth.cache


def test_ac_fr_12_2_provider_gets_its_rhcs_and_appears_on_signin(demo):
    assert demo.registry.get("rhc.auth.demo.login").access == "public"
    assert demo.registry.get("rhc.auth.demo.callback").access == "public"
    page = demo.get("/rhc/rhc.auth.signin").text
    assert "Sign in with Demo directory" in page and "Sign in with Test sign-in" in page


def test_ac_fr_12_3_approval_flow_applies_unchanged(demo):
    response = demo.get("/rhc/rhc.auth.demo.login")
    assert response.url.path == "/rhc/rhc.auth.pending"
    assert demo.auth.cache["demo:dana"].status == AccessStatus.PENDING
    demo.run(demo.auth.decide, "demo:dana", "approve", "admin@example.com", None)
    demo.get("/rhc/rhc.auth.pending")
    assert demo.get("/rhc/rhc.auth.me").json()["email"] == "dana@demo.example"
    # Not listed in auth.admin_providers: it can never grant admin rights.
    assert demo.get("/rhc/admin.only").status_code == 403
