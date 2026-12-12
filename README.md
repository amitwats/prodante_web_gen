# RHC Framework (`rhcframe`)

A backend-first framework on FastAPI, built to the specification in [Design.md](Design.md).
Every kind of web request is served by its own **Request Handler Component (RHC)**, declared in
configuration and reached through one dispatcher endpoint, `/rhc/{rhc_id}`. RHCs can be added or
changed while the server runs.

- One class per request type (`BaseRHC` for JSON, `HtmlRHC` for pages and their forms)
- Config-driven registration in per-module `rhcs.yaml` files, included from one `app.yaml`
- Hot reload: file watcher, admin Reload button or `SIGHUP`; a failed reload never replaces the running version
- Server-side Pydantic sessions in SQLite, signed `__Host-` cookie, CSRF, session rotation
- Google sign-in (OIDC, PKCE, state, nonce) and **manual admin approval** of every new account
- Pluggable providers, session stores and access stores; Jinja2 pages with plain JavaScript

## Layout

```text
rhcframe/              the framework package (section 4.1 of the design)
examples/order_portal/ the example application from the design (section 4.2)
tests/                 the test suite; tests/fixture_app is the app it runs against
tools/loadtest.py      the load test for AC-NFR-04.1
deploy/                systemd unit, NGINX site and an example env file (section 10.4)
uv.lock                exact pinned versions of every dependency
```

## Quick start

```bash
uv venv --python 3.12 && uv pip install -e ".[test]"        # or: uv sync --extra test
.venv/bin/rhc new-app myapp                                 # a skeleton app
cd myapp && cp env.example .env && $EDITOR .env             # Google client ID/secret, secret key
set -a && . ./.env && set +a
../.venv/bin/rhc check                                      # validate config and every RHC
../.venv/bin/rhc run --dev                                  # http://localhost:8000
```

To try the example app without Google credentials, run its tests (they sign in with the
fake provider): `.venv/bin/python -m pytest tests/test_example_app.py`. To run it for real,
set `APP_BASE_URL`, `SESSION_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `ADMIN_EMAIL`
(your Google address), then `rhc run examples/order_portal/app.yaml --dev`. In Google Cloud
Console, register `{APP_BASE_URL}/rhc/rhc.auth.google.callback` as the redirect URI.

## Writing an RHC

```yaml
# handlers/orders/rhcs.yaml
defaults:
  access: authenticated
rhcs:
  - id: orders.create
    location: create_order.py
    methods: [POST]
    timeout_seconds: 10
```

```python
# handlers/orders/create_order.py
class CreateOrderHandler(BaseRHC[CreateOrderRequest, CreateOrderResponse]):
    request_model = CreateOrderRequest
    response_model = CreateOrderResponse

    async def handle(self, ctx, payload):
        order = await ctx.services.get("orders").create(ctx.require_user().key, payload)
        return CreateOrderResponse(order_id=order.id, status="created")
```

Save both files and, in `watch` mode, `POST /rhc/orders.create` answers within a second or two.
`rhc new-rhc orders orders.cancel [--page]` writes the file and the entry for you. From page
JavaScript, `import { rhc } from "/static/rhc.js"` and `await rhc.call("orders.create", {...})`.

Access levels are `public`, `optional`, `authenticated` (an approved user) and `admin`. An entry
with no `access` (and no file default) gets `auth.default_access`, which cannot be `public`.

## Signing in and approval

1. Anyone with a Google account can sign in; the first sign-in creates a **pending** request.
2. An admin opens **Access** (`/rhc/rhc.admin.access`) and approves, rejects or revokes.
3. The pending page re-checks on each visit, so an approved user goes straight in.

Admins are the Google-verified emails in `auth.admins` (restart to change). No email is ever sent.

## Testing your app

```python
from rhcframe.testing import TestApp

def test_orders(tmp_path):
    with TestApp("app.yaml") as client:            # memory stores, fake sign-in, no network
        client.login_as("buyer@example.com")       # approved=True, admin=False by default
        response = client.post_rhc("orders.create", json={"product_id": "p-100", "quantity": 1})
        assert response.status_code == 200
        assert client.reload().ok                  # hot reload, in-process
```

For a unit test of one RHC, `rhcframe.testing.make_context(user=..., services={...})` builds the
context; call `await rhc.handle(ctx, payload)` directly.

## Commands

| Command | Does |
| --- | --- |
| `rhc new-app <dir>` | Create an application skeleton |
| `rhc new-rhc <module> <id> [--page]` | Add an RHC file and its entry in that module's `rhcs.yaml` |
| `rhc check [app.yaml]` | Run the whole load algorithm without serving; exit 1 with every error |
| `rhc run [app.yaml] [--dev]` | Start Uvicorn: one worker, no access log |
| `rhc reload [app.yaml]` | Send `SIGHUP` to the running server (PID from `var/rhcframe.lock`) |

## Running the tests

```bash
.venv/bin/python -m pytest              # everything (about half a minute)
.venv/bin/python -m pytest -m "not slow" # skip the tests that start real server processes
.venv/bin/python tools/loadtest.py      # AC-NFR-04.1 in full: 50 sessions, 1 req/s, 5 minutes
```

Every acceptance criterion in section 2.3 of the design has a test named after its ID, for
example `test_ac_fr_05_4_inflight_request_finishes_on_old_code`.

## Deployment

`deploy/order-portal.service` and `deploy/nginx-order-portal.conf` are the systemd unit and
NGINX site from section 10.4; `deploy/env.example` lists the variables for the root-owned env
file. `systemctl reload order-portal` hot-reloads RHCs without a restart. In production NGINX
serves `/static`, so copy `rhc.js` and `rhc.css` into the app's `static/` folder (`rhc new-app`
does this). Use `hot_reload: manual` if deploys copy several files (Appendix B, B-1).

## Notes on the implementation

- **httpx and httpx2.** Authlib 1.9 and Starlette 1.x now prefer `httpx2` (same API) and warn
  that `httpx` support is deprecated. The design names `httpx`, so it is the installed
  dependency; the Google provider uses whichever module Authlib itself uses, so installing
  `httpx2` later needs no code change.
- **Dependency versions** are pinned in `uv.lock` (FastAPI 0.168, Pydantic 2.14, Starlette 1.10,
  Uvicorn 0.56, Authlib 1.9, joserfc 1.8, watchfiles 1.3).
- The dispatcher is a plain Starlette route rather than a FastAPI path operation, so FastAPI does
  no parsing of its own; the framework's own OpenAPI document (`rhc.openapi`, `rhc.docs`) lists
  one path per RHC.
