"""FR-07: Google sign-in with OIDC, PKCE, state and nonce. No network: MockTransport and a local key."""

import base64
import hashlib
import json
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from joserfc import jwt
from joserfc.jwk import KeySet, OctKey, RSAKey

from rhcframe.auth.access.models import AccessStatus
from rhcframe.auth.providers import google as google_module
from rhcframe.auth.providers.google import AsyncOAuth2Client
from rhcframe.session.models import utcnow

http = google_module.httpx
CLIENT_ID = "test-client-id"
KEY = RSAKey.generate_key(2048, parameters={"kid": "k1"})
IMPOSTER = RSAKey.generate_key(2048, parameters={"kid": "k1"})
ROTATED = RSAKey.generate_key(2048, parameters={"kid": "k2"})


class FakeGoogle:
    def __init__(self):
        self.calls = []
        self.token_requests = []
        self.published = [KEY]
        self.sign_with = KEY
        self.header = {"alg": "RS256", "kid": "k1"}
        self.nonce = None
        self.claims = {}

    def id_token(self):
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "g-123",
                  "email": "Person@Example.com", "email_verified": True, "name": "Pat Person",
                  "picture": "https://lh3.googleusercontent.com/p.png", "iat": now, "exp": now + 3600,
                  "nonce": self.nonce, "at_hash": "ignored"}
        claims.update(self.claims)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(self.header, claims, self.sign_with, algorithms=[self.header["alg"]])

    def handler(self, request):
        url = str(request.url)
        self.calls.append(url)
        if url == "https://accounts.google.com/.well-known/openid-configuration":
            return http.Response(200, json={
                "issuer": "https://accounts.google.com",
                "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
                "token_endpoint": "https://oauth2.googleapis.com/token",
                "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs"})
        if url == "https://www.googleapis.com/oauth2/v3/certs":
            return http.Response(200, json=KeySet(self.published).as_dict(private=False))
        if url == "https://oauth2.googleapis.com/token":
            form = parse_qs(request.content.decode())
            self.token_requests.append({k: v[0] for k, v in form.items()})
            return http.Response(200, json={"access_token": "ya29.secret-access", "refresh_token": "1//refresh",
                                            "token_type": "Bearer", "expires_in": 3600,
                                            "id_token": self.id_token()})
        return http.Response(404)


@pytest.fixture
def google(make_app):
    client = make_app(fake_auth=False)
    fake = FakeGoogle()
    provider = client.auth.providers["google"]
    provider._client_factory = lambda **kw: AsyncOAuth2Client(transport=http.MockTransport(fake.handler), **kw)
    client.fake = fake
    return client


def begin(client, return_to="/rhc/form.page"):
    response = client.get("/rhc/rhc.auth.google.login", params={"return_to": return_to}, follow_redirects=False)
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    params = {k: v[0] for k, v in parse_qs(location.query).items()}
    client.fake.nonce = params["nonce"]
    return location, params


def callback(client, **query):
    return client.get("/rhc/rhc.auth.google.callback", params=query, follow_redirects=False)


def test_nothing_fetched_at_startup(google):
    assert google.fake.calls == []


def test_ac_fr_07_1_authorization_code_flow_with_pkce_state_and_nonce(google):
    location, params = begin(google)
    assert f"{location.scheme}://{location.netloc}{location.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert params["response_type"] == "code" and params["client_id"] == CLIENT_ID
    assert params["redirect_uri"] == "http://testserver/rhc/rhc.auth.google.callback"
    assert params["scope"] == "openid email profile" and params["prompt"] == "select_account"
    assert params["code_challenge_method"] == "S256"
    assert len(params["state"]) >= 43 and len(params["nonce"]) >= 43
    response = callback(google, code="auth-code", state=params["state"])
    assert response.status_code == 303 and response.headers["location"] == "/rhc/rhc.auth.pending"
    token_request = google.fake.token_requests[0]
    assert token_request["code"] == "auth-code"
    assert token_request["grant_type"] == "authorization_code"
    assert token_request["redirect_uri"] == params["redirect_uri"]
    verifier = token_request["code_verifier"]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == params["code_challenge"]
    record = google.auth.cache["google:g-123"]
    assert record.status == AccessStatus.PENDING and record.email == "person@example.com"
    session = google.session()
    assert session.pending_identity.email == "person@example.com" and session.pending_identity.email_verified
    assert session.return_to == "/rhc/form.page"
    assert "secret-access" not in session.model_dump_json() and "refresh" not in session.model_dump_json()
    assert session.auth_flows == {}  # state is single-use


def test_wrong_state_refused_without_consuming_the_real_flow(google):
    _, params = begin(google)
    assert callback(google, code="c", state="wrong-state").status_code == 401
    assert callback(google, code="c", state=params["state"]).status_code == 303


def test_replayed_state_is_refused(google):
    _, params = begin(google)
    assert callback(google, code="c", state=params["state"]).status_code == 303
    response = callback(google, code="c", state=params["state"])
    assert response.status_code == 401
    assert "Go to the sign-in page" in response.text


@pytest.mark.parametrize("change", [
    {"aud": "someone-else"},
    {"iss": "https://evil.example.com"},
    {"exp": int(time.time()) - 3600},
    {"nonce": "a-different-nonce"},
    {"iat": int(time.time()) + 3600},
    {"sub": None},
])
def test_ac_fr_07_2_bad_claims_are_refused_with_401(google, change):
    _, params = begin(google)
    google.fake.claims = change
    response = callback(google, code="c", state=params["state"])
    assert response.status_code == 401
    assert "google:g-123" not in google.auth.cache


def test_ac_fr_07_2_invalid_signature_refused(google):
    _, params = begin(google)
    google.fake.sign_with = IMPOSTER
    assert callback(google, code="c", state=params["state"]).status_code == 401


def test_only_rs256_is_accepted(google):
    _, params = begin(google)
    google.fake.header = {"alg": "HS256", "kid": "k1"}
    google.fake.sign_with = OctKey.generate_key(256)
    assert callback(google, code="c", state=params["state"]).status_code == 401


def test_bare_issuer_and_exp_leeway_accepted(google):
    _, params = begin(google)
    google.fake.claims = {"iss": "accounts.google.com", "exp": int(time.time()) - 30}
    assert callback(google, code="c", state=params["state"]).status_code == 303


def test_ac_fr_07_3_unverified_email_refused(google):
    _, params = begin(google)
    google.fake.claims = {"email_verified": False}
    assert callback(google, code="c", state=params["state"]).status_code == 401
    assert "google:g-123" not in google.auth.cache


def test_unknown_key_id_refetches_jwks_once(google):
    _, params = begin(google)
    google.fake.published = [KEY]
    callback(google, code="c", state=params["state"])
    google.fake.published = [KEY, ROTATED]
    google.fake.sign_with, google.fake.header = ROTATED, {"alg": "RS256", "kid": "k2"}
    google.logout()
    _, params = begin(google)
    assert callback(google, code="c", state=params["state"]).status_code == 303
    jwks_calls = [c for c in google.fake.calls if c.endswith("/certs")]
    assert len(jwks_calls) == 2


def test_cancelled_sign_in_flashes_and_returns_to_signin(google):
    _, params = begin(google)
    response = callback(google, error="access_denied", state=params["state"])
    assert response.status_code == 303 and response.headers["location"] == "/rhc/rhc.auth.signin"
    assert "Sign-in cancelled" in google.get("/rhc/rhc.auth.signin").text


def test_expired_flow_refused_and_flows_capped(google):
    for _ in range(7):
        begin(google)
    session = google.session()
    assert len(session.auth_flows) == 5
    _, params = begin(google)
    stored = google.session()
    flow = stored.auth_flows[params["state"]]
    stored.auth_flows[params["state"]] = flow.model_copy(update={"created_at": utcnow() - timedelta(minutes=11)})
    from rhcframe.session.manager import session_key

    google.run(google.runtime.session_store.update, session_key(stored.session_id), stored.model_dump_json(),
               None, utcnow() + timedelta(hours=1))
    assert callback(google, code="c", state=params["state"]).status_code == 401


def test_config_admin_via_google(google):
    _, params = begin(google)
    google.fake.claims = {"email": "Admin@Example.com"}
    response = callback(google, code="c", state=params["state"])
    assert response.headers["location"] == "/rhc/form.page"
    assert google.get("/rhc/admin.only").json() == {"email": "admin@example.com", "is_admin": True}


def test_token_exchange_failure_is_401(google):
    _, params = begin(google)
    google.fake.handler_backup = google.fake.handler

    def failing(request):
        if str(request.url).endswith("/token"):
            return http.Response(400, json={"error": "invalid_grant"})
        return google.fake.handler_backup(request)

    provider = google.auth.providers["google"]
    provider._client = AsyncOAuth2Client(transport=http.MockTransport(failing), client_id=CLIENT_ID,
                                         client_secret="s", redirect_uri=provider.redirect_uri)
    assert callback(google, code="c", state=params["state"]).status_code == 401


def test_error_page_never_shows_tokens(google):
    _, params = begin(google)
    google.fake.claims = {"aud": "nope"}
    response = callback(google, code="c", state=params["state"])
    assert "ya29" not in response.text and json.dumps(params["state"]) not in response.text
