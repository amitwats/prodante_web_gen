"""FR-13: server-rendered pages, forms, rhc.js and the built-in pages (sections 5.2 and 9.4)."""

import re

import pytest
from pydantic import BaseModel

from rhcframe import HtmlRHC
from rhcframe.errors import AuthenticationRequired
from rhcframe.testing import make_context


def test_ac_fr_13_1_template_receives_standard_variables(client):
    client.login_as("user@example.com")
    text = client.get("/rhc/vars.page").text
    assert "user=" in text and "user@example.com" in text
    assert "is_admin=False" in text
    assert f"csrf={client.csrf_token}" in text
    assert "url=/rhc/vars.page?a=1" in text
    assert "session=Session" not in text and "session=AppSession" in text
    assert re.search(r"rid=[0-9a-f-]{36}", text)


def test_ac_fr_13_2_plain_form_post_works_without_javascript(client):
    client.login_as("user@example.com")
    page = client.get("/rhc/form.page").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    response = client.post("/rhc/form.page", data={"csrf_token": token, "name": "Ada", "age": "36"},
                           follow_redirects=False)
    assert response.status_code == 303  # redirect after POST: a refresh never resubmits
    assert response.headers["location"] == "/rhc/form.page"
    follow = client.get("/rhc/form.page")
    assert "Saved Ada" in follow.text  # flash shown once...
    assert "Saved Ada" not in client.get("/rhc/form.page").text  # ...and removed after rendering
    assert client.session().data["person"] == {"name": "Ada", "age": 36}


def test_form_validation_error_rerenders_with_422(client):
    client.login_as("user@example.com")
    response = client.post("/rhc/form.page", data={"csrf_token": client.csrf_token, "name": "", "age": "x"})
    assert response.status_code == 422
    assert 'data-field="name"' in response.text and 'data-field="age"' in response.text
    assert 'value="x"' in response.text  # form_values re-filled


def test_ac_fr_13_3_url_for_unknown_id_fails_when_page_renders(client):
    response = client.get("/rhc/badlink.page")
    assert response.status_code == 500


def test_ac_fr_13_4_values_are_escaped(client):
    response = client.get("/rhc/xss.page", params={"value": "<script>alert(1)</script>"})
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text


def test_page_errors_are_html_and_api_errors_are_json(client):
    client.login_as("user@example.com")
    page = client.get("/rhc/xss.page", params={"value": ["a", "b"]})
    assert page.status_code == 422 and page.headers["content-type"].startswith("text/html")
    api = client.post_rhc("echo", json={})
    assert api.headers["content-type"].startswith("application/json")
    form = client.post("/rhc/echo", data={"csrf_token": client.csrf_token})  # a form post gets HTML
    assert form.status_code == 422 and form.headers["content-type"].startswith("text/html")


def test_anonymous_page_redirects_to_signin_with_return_to(client):
    response = client.get("/rhc/form.page?x=1", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/rhc/rhc.auth.signin?return_to=%2Frhc%2Fform.page%3Fx%3D1"


def test_base_template_meta_tags_and_no_inline_script(client):
    text = client.get("/rhc/rhc.auth.signin").text
    assert '<meta name="rhc-prefix" content="/rhc">' in text
    assert '<meta name="rhc-signin" content="/rhc/rhc.auth.signin">' in text
    assert re.search(r'<meta name="rhc-csrf" content="[^"]+">', text)
    assert "<script>" not in text and "style=" not in text


def test_rhc_js_and_css_served_in_test_mode(client):
    response = client.get("/static/rhc.js")
    assert response.status_code == 200
    assert "export const rhc" in response.text and "X-CSRF-Token" in response.text
    assert client.get("/static/rhc.css").status_code == 200


def test_signin_page_lists_providers_and_sends_signed_in_users_home(client):
    page = client.get("/rhc/rhc.auth.signin", params={"return_to": "//evil.example.com"})
    assert "/rhc/rhc.auth.google.login?return_to=%2F" in page.text  # unsafe return_to replaced by /
    client.login_as("user@example.com")
    response = client.get("/rhc/rhc.auth.signin", follow_redirects=False)
    assert response.headers["location"] == "/rhc/home.page"


def test_me_and_logout(client):
    assert client.get("/rhc/rhc.auth.me").json() is None
    client.login_as("user@example.com", name="User")
    assert client.get("/rhc/rhc.auth.me").json() == {"email": "user@example.com", "name": "User",
                                                    "picture_url": None, "is_admin": False}
    assert client.post("/rhc/rhc.auth.logout").status_code == 403  # CSRF required
    response = client.post_rhc("rhc.auth.logout", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/rhc/rhc.auth.signin"
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert client.get("/rhc/rhc.auth.me").json() is None


def test_docs_public_in_test_and_admin_in_production(client):
    response = client.get("/rhc/rhc.openapi")
    doc = response.json()
    assert "/rhc/echo" in doc["paths"] and "post" in doc["paths"]["/rhc/echo"]
    assert "EchoRequest" in str(doc["paths"]["/rhc/echo"]["post"]["requestBody"])
    assert client.get("/rhc/rhc.docs").status_code == 200
    assert client.registry.get("rhc.docs").access == "public"


# -- unit tests with make_context (section 10.2) ----------------------------------------------------
class Query(BaseModel):
    name: str


class Greeting(HtmlRHC[Query]):
    template = "greet.html"
    request_model = Query

    async def get_context(self, ctx, payload):
        return {"name": payload.name, "services": ctx.services.get("names")}


async def _unit_test_page(tmp_path):
    (tmp_path / "greet.html").write_text("Hello {{ name }} from {{ services }} as {{ user.email }}")
    ctx = make_context(user="unit@example.com", services={"names": "svc"}, templates_dir=tmp_path)
    response = await Greeting("greet.page", {}).handle(ctx, Query(name="<b>"))
    return response.body.decode()


@pytest.mark.anyio
async def test_unit_test_an_rhc_with_make_context(tmp_path):
    body = await _unit_test_page(tmp_path)
    assert body == "Hello &lt;b&gt; from svc as unit@example.com"


@pytest.mark.anyio
async def test_make_context_require_user():
    ctx = make_context()
    with pytest.raises(AuthenticationRequired):
        ctx.require_user()


@pytest.fixture
def anyio_backend():
    return "asyncio"
