"""FR-01, FR-04, FR-14, NFR-05: the dispatcher and its fixed steps (section 6.6)."""

import inspect

from rhcframe.rhc.base import BaseRHC
from rhcframe.security.headers import DEFAULT_HEADERS


# -- FR-01 -----------------------------------------------------------------------------------------
def test_ac_fr_01_1_every_rhc_is_a_base_rhc_with_async_handle(client):
    for entry in client.registry.entries.values():
        assert isinstance(entry.rhc, BaseRHC)
        assert inspect.iscoroutinefunction(entry.rhc.handle)


def test_ac_fr_01_2_each_id_has_its_own_instance(client):
    assert type(client.registry.get("echo").rhc) is type(client.registry.get("echo.twin").rhc)
    assert client.registry.get("echo").rhc is not client.registry.get("echo.twin").rhc
    instances = [id(e.rhc) for e in client.registry.entries.values()]
    assert len(instances) == len(set(instances))


# -- FR-04 -----------------------------------------------------------------------------------------
def test_ac_fr_04_1_one_dispatcher_route_serves_every_rhc(client):
    paths = sorted(getattr(r, "path", "") for r in client.app.routes)
    assert paths == ["/", "/rhc/{rhc_id}", "/static"]
    assert client.get("/rhc/public.ping").json()["pong"] is True
    client.login_as("user@example.com")
    assert client.post_rhc("echo", json={"text": "hi"}).json()["text"] == "hi"


def test_ac_fr_04_2_unknown_or_disabled_id_returns_404(client):
    for rhc_id in ("no.such.thing", "disabled.thing"):
        response = client.get(f"/rhc/{rhc_id}")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


def test_ac_fr_04_3_wrong_method_returns_405_with_allow(client):
    response = client.post_rhc("public.ping", json={})
    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
    response = client.get("/rhc/echo")
    assert response.status_code == 405
    assert response.headers["allow"] == "DELETE, PATCH, POST, PUT"


def test_home_redirects_to_home_rhc(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/rhc/home.page"


def test_fallback_404_outside_dispatcher(client):
    response = client.get("/nothing/here")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    response = client.get("/nothing/here", headers={"Accept": "text/html"})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")


# -- body and inputs (steps 5 and 7) ---------------------------------------------------------------
def test_json_body_validated_and_body_wins_over_query(client):
    client.login_as("user@example.com")
    response = client.post_rhc("echo", json={"text": "body"}, params={"text": "query", "n": "3"})
    assert response.status_code == 200
    assert response.json()["text"] == "body" and response.json()["n"] == 3


def test_urlencoded_repeated_keys_become_list(client):
    client.login_as("user@example.com")
    response = client.post_rhc("echo", data={"text": "x", "tags": ["a", "b"]})
    assert response.json()["tags"] == ["a", "b"]
    assert response.json()["form_data"] == {"text": "x", "tags": ["a", "b"]}  # csrf_token never included


def test_malformed_json_and_non_object_json_are_400(client):
    client.login_as("user@example.com")
    headers = {"Content-Type": "application/json", "X-CSRF-Token": client.csrf_token}
    response = client.post("/rhc/echo", content=b"{not json", headers=headers)
    assert response.status_code == 400 and response.json()["error"]["code"] == "bad_request"
    response = client.post("/rhc/echo", content=b"[1, 2]", headers=headers)
    assert response.status_code == 400


def test_oversized_body_is_413_and_unknown_type_is_415(client):
    client.login_as("user@example.com")
    response = client.post_rhc("echo", json={"text": "x" * 5000})
    assert response.status_code == 413 and response.json()["error"]["code"] == "payload_too_large"
    response = client.post("/rhc/echo", content=b"<x/>",
                           headers={"Content-Type": "application/xml", "X-CSRF-Token": client.csrf_token})
    assert response.status_code == 415


def test_validation_error_is_422_with_details(client):
    client.login_as("user@example.com")
    response = client.post_rhc("echo", json={"n": "not a number"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    fields = {d["field"] for d in error["details"]}
    assert fields == {"text", "n"}
    assert all({"field", "issue", "message"} <= set(d) for d in error["details"])


def test_multipart_files_reach_ctx_files(client):
    client.login_as("user@example.com")
    response = client.post_rhc("upload", data={"note": "hello", "csrf_token": client.csrf_token},
                               files={"doc": ("report.txt", b"12345", "text/plain")}, csrf=False)
    assert response.status_code == 200
    assert response.json() == {"fields": {"note": "hello"}, "files": {"doc": {"filename": "report.txt", "size": 5}}}


def test_put_patch_delete_need_csrf_too(client):
    client.login_as("user@example.com")
    for method in ("PUT", "PATCH", "DELETE"):
        assert client.request(method, "/rhc/echo", json={"text": "x"}).status_code == 403
        assert client.post_rhc("echo", method=method, json={"text": "x"}).json()["method"] == method


# -- AC-NFR-05.1 -----------------------------------------------------------------------------------
def test_ac_nfr_05_1_unsafe_methods_without_valid_csrf_are_403(client):
    client.login_as("user@example.com")
    assert client.post("/rhc/echo", json={"text": "x"}).status_code == 403
    response = client.post("/rhc/echo", json={"text": "x"}, headers={"X-CSRF-Token": "wrong"})
    assert response.status_code == 403 and response.json()["error"]["code"] == "csrf_failed"
    assert client.post("/rhc/echo", data={"text": "x", "csrf_token": "wrong"}).status_code == 403
    assert client.post("/rhc/echo", data={"text": "x", "csrf_token": client.csrf_token}).status_code == 200


def test_guard_runs_before_the_body_is_read(client):
    # Anonymous: refused with 401 even though the body is far over the limit and malformed.
    response = client.post("/rhc/echo", content=b"x" * 100_000, headers={"Content-Type": "application/json"})
    assert response.status_code == 401


# -- time limit, errors, after(), results ----------------------------------------------------------
def test_framework_deadline_is_504_and_cancels_handler(client):
    response = client.post_rhc("slow", json={})
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "timeout"
    assert "slow-cancelled" in client.runtime.services.get("probe").events


def test_handlers_own_timeout_error_is_500(client):
    response = client.get("/rhc/own.timeout")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"


def test_unexpected_exception_is_500_without_detail(make_app):
    client = make_app(raise_server_exceptions=False)
    response = client.get("/rhc/boom")
    assert response.status_code == 500
    body = response.json()["error"]
    assert body["code"] == "internal_error"
    assert "secret internal detail" not in response.text
    assert body["request_id"] == response.headers["x-request-id"]


def test_after_failure_is_logged_and_response_unchanged(client):
    response = client.get("/rhc/after.fails")
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_wrong_return_type_is_500(client):
    assert client.get("/rhc/bad.return").status_code == 500


def test_default_headers_on_every_dispatcher_response(client):
    for response in (client.get("/rhc/public.ping"), client.get("/rhc/no.such")):
        for name, value in DEFAULT_HEADERS.items():
            assert response.headers[name] == value
        assert response.headers["x-request-id"]


def test_settings_reach_the_constructor(client):
    assert client.get("/rhc/extra.hello").json() == {"greeting": "hello"}


# -- FR-14 -----------------------------------------------------------------------------------------
def test_ac_fr_14_1_framework_opens_no_application_database(client):
    # RHCs reach data only through registered services; the framework's own DB is sessions + access.
    assert client.runtime.services.names() == ["probe"]
    assert client.runtime.database is None  # TestApp uses memory stores: no database file at all


# -- NFR-01 / NFR-11 -------------------------------------------------------------------------------
def test_ac_nfr_01_1_platform_versions():
    import sys

    import fastapi
    import pydantic
    from packaging.version import Version

    assert sys.version_info >= (3, 12)
    assert Version(fastapi.__version__) >= Version("0.115")
    assert Version(pydantic.VERSION).major == 2


def test_ac_nfr_11_1_test_app_signs_in_any_user_without_network(make_app, monkeypatch):
    import socket

    client = make_app()

    def no_network(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    client.login_as("approved@example.com")
    assert client.get("/rhc/rhc.auth.me").json()["email"] == "approved@example.com"
    client.login_as("waiting@example.com", approved=False)
    assert client.get("/rhc/home.page", follow_redirects=False).headers["location"] == "/rhc/rhc.auth.pending"
    client.login_as("boss@example.com", admin=True)
    assert client.get("/rhc/admin.only").json()["is_admin"] is True
