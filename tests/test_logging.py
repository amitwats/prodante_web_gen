"""NFR-12: every request traceable by request ID; no secrets or query strings in logs (section 9.6)."""

import io
import json
import logging
import re

import pytest

from rhcframe.logging import JsonFormatter


@pytest.fixture
def log_lines():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    previous = root.level
    root.setLevel(logging.INFO)

    def lines():
        handler.flush()
        return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]

    yield lines
    root.removeHandler(handler)
    root.setLevel(previous)


def test_ac_nfr_12_1_request_lines_carry_request_and_rhc_ids(client, log_lines):
    client.login_as("user@example.com")
    response = client.get("/rhc/optional.whoami")
    request_id = response.headers["x-request-id"]
    lines = [l for l in log_lines() if l.get("request_id") == request_id]
    summary = [l for l in lines if l["msg"] == "request"]
    assert len(summary) == 1
    s = summary[0]
    assert s["rhc_id"] == "optional.whoami" and s["method"] == "GET" and s["path"] == "/rhc/optional.whoami"
    assert s["status"] == 200 and s["generation"] == 1 and s["user_key"] == "google:sub-user@example.com"
    assert isinstance(s["duration_ms"], float)
    handler_line = [l for l in lines if l["msg"] == "whoami called"]
    assert handler_line and handler_line[0]["rhc_id"] == "optional.whoami"


def test_ac_nfr_12_1_no_tokens_cookies_or_bodies_in_logs(client, log_lines):
    client.login_as("user@example.com")
    token = client.csrf_token
    session_id = client.session().session_id
    client.post_rhc("echo", json={"text": "BODY-SECRET-TEXT"})
    client.get("/rhc/rhc.auth.google.callback?code=OAUTH-CODE-123&state=OAUTH-STATE-456")
    text = json.dumps(log_lines())
    for secret in ("BODY-SECRET-TEXT", "OAUTH-CODE-123", "OAUTH-STATE-456", token, session_id,
                   client.cookie_value, client.runtime.config.session.secret_key.get_secret_value()):
        assert secret not in text


def test_ac_nfr_12_2_no_query_strings_in_any_log_line(client, log_lines):
    client.get("/rhc/public.ping?alpha=QUERY-VALUE")
    client.get("/missing/path?beta=QUERY-VALUE")
    assert "QUERY-VALUE" not in json.dumps(log_lines())


def test_ac_nfr_12_2_unhandled_exception_keeps_request_id(make_app, log_lines):
    client = make_app(raise_server_exceptions=False)
    response = client.get("/rhc/boom")
    request_id = response.headers["x-request-id"]
    assert response.json()["error"]["request_id"] == request_id
    error = [l for l in log_lines() if l.get("request_id") == request_id and "exc" in l]
    assert error and "secret internal detail" in error[0]["exc"]  # stack trace in logs only


def test_incoming_request_id_validated(client):
    assert client.get("/rhc/public.ping", headers={"X-Request-ID": "abcd-1234-efgh"}).headers[
        "x-request-id"] == "abcd-1234-efgh"
    replaced = client.get("/rhc/public.ping", headers={"X-Request-ID": "bad id\nforged-line"})
    assert re.fullmatch(r"[0-9a-f-]{36}", replaced.headers["x-request-id"])
