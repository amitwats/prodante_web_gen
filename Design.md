# RHC Framework – Architecture and Detailed Design

Version date: 2026-12-10 · Revision 2 (review fixes applied; the review log is Appendix A)

## 0. How to use this document

This is the build specification for the RHC Framework. It is written for the engineer or coding agent who implements it.

- **Normative words.** "Shall" and "must" are requirements. Code blocks marked *sketch* show shape and names; signatures and behaviour described in prose and tables are binding, bodies are not.
- **Build order.** Follow the phases in section 11. Each phase lists the acceptance criteria (section 2.3) that must pass before the next phase starts.
- **Names are fixed.** Package, module, class, config-key and RHC-ID names in this document are the contract between framework, applications and tests. Do not rename them.
- **Dependencies.** Pin exact versions in a lock file when the project is created, using the newest releases that satisfy the minimums in section 3.3. Where this document names a library call, confirm it against the installed version; if the call has changed, keep the behaviour specified here and adapt the call.
- **Open decisions.** Appendix B lists defaults chosen by this design that the product owner may change. Build to the stated default.
- **Do not add scope.** Section 1 lists non-goals. Anything not required by section 2 stays out of version 1.

## 1. Purpose and scope

The RHC Framework (working name; Python package `rhcframe`) is a backend-first framework on FastAPI. Every kind of web request is served by its own Request Handler Component (RHC), reached through one dispatcher endpoint, `/rhc/{rhc_id}`. RHCs are declared in configuration files and can be added or changed while the server runs.

Sections 3 and 4 give the high-level design: layers, components and folder structure. Sections 5 to 10 give the low-level design: class contracts, config schema, algorithms and code sketches. Section 11 gives the delivery phases.

### Goals

- One RHC per request type, isolated, testable and replaceable without touching other RHCs.
- Configuration-driven registration: an RHC exists only once a config entry names its unique ID and location.
- One dispatcher endpoint that finds the RHC by ID, so adding an RHC never adds a route.
- Hot reload: new or changed RHCs and config entries take effect without restarting the server.
- A framework-defined session object, modelled in Pydantic, that applications can extend.
- Pluggable authentication. Google sign-in ships first, gated by admin approval of each account. New sign-in mechanisms plug in without changing the core.
- A FastAPI, Python and HTML/JavaScript stack: server-rendered Jinja2 pages with plain JavaScript.
- Fail safe: a bad config stops a cold start, a bad hot reload is rejected while the running version keeps serving, and unset options resolve to the restrictive choice.

### Non-goals (for version 1)

- An application data layer or ORM. The framework is storage-neutral; applications bring their own database access as a service.
- Roles or permissions beyond signed-in versus admin.
- Non-browser clients (mobile apps, service-to-service calls, webhooks) and token authentication for them.
- Single-page app frameworks; JSON RHCs exist for the page JavaScript.
- More than one server process or machine.

## 2. Requirements

This section is the reference for reviewing and testing the build: 14 functional and 12 non-functional requirements, each with a source, the sections that meet it, and testable acceptance criteria.

**Source** says where a requirement comes from. **Owner** = stated by the product owner. **Design** = added by this design to meet an owner requirement safely; a reviewer may challenge these.

### 2.1 Functional requirements

| ID | Requirement | Source | Met in |
| --- | --- | --- | --- |
| FR-01 | Each type of web request shall be handled by its own Request Handler Component (RHC) | Owner | 5 |
| FR-02 | Every RHC shall be configured with a unique identifier and the location of its code in the folder structure | Owner | 6 |
| FR-03 | RHC configuration shall be split into per-module files, included by one main configuration file | Owner | 6 |
| FR-04 | All RHCs shall be reached through one dispatcher endpoint that selects the RHC by its identifier | Owner | 6, 9 |
| FR-05 | Adding, removing or changing RHC configuration or RHC code shall take effect without restarting the server | Owner | 6 |
| FR-06 | The framework shall define a session object as a Pydantic model that applications can extend | Owner | 7 |
| FR-07 | Users shall sign in with a Google account | Owner | 8 |
| FR-08 | Any Google account may request access; access shall be granted only after an admin approves it manually | Owner | 8 |
| FR-09 | Admins shall see access requests, and approve, reject or revoke accounts, on an admin page; no email notification | Owner | 8 |
| FR-10 | A rejected account shall stay rejected until an admin re-approves it | Owner | 8 |
| FR-11 | Admins shall be defined by Google-verified email address in the main configuration file | Owner | 6, 8 |
| FR-12 | New authentication mechanisms shall be addable without changing the framework core | Owner | 8, 10 |
| FR-13 | Pages shall be server-rendered with Jinja2 templates and plain JavaScript | Owner | 5, 9 |
| FR-14 | The framework shall not impose an application data layer (storage-neutral) | Owner | 1, 9 |

### 2.2 Non-functional requirements

| ID | Requirement | Source | Met in |
| --- | --- | --- | --- |
| NFR-01 | Stack: Python, FastAPI, HTML and JavaScript (Python 3.12+, FastAPI 0.115+, Pydantic v2) | Owner (versions: Design) | 3 |
| NFR-02 | Run on a single machine behind NGINX | Owner | 10 |
| NFR-03 | Run as a single server process | Owner | 2.4, 10 |
| NFR-04 | Serve up to 50 users | Owner | 2.4, 7, 10 |
| NFR-05 | Support browser clients only | Owner | 8, 9 |
| NFR-06 | No roles or permissions in version 1 beyond signed-in user and admin | Owner | 8 |
| NFR-07 | Sessions shall be server-side, with session cookies protected against theft, fixation and CSRF | Design | 6, 7, 10 |
| NFR-08 | Access shall fail closed: an RHC without an access setting requires an approved user | Design | 6, 8 |
| NFR-09 | A configuration error shall stop a cold start; a failed hot reload shall never replace the running version | Design | 6 |
| NFR-10 | Sessions and access records shall survive a server restart | Design | 7, 8 |
| NFR-11 | RHCs shall be testable without network access or a real Google account | Design | 10 |
| NFR-12 | Every request shall be traceable in logs by a request ID, without logging secrets | Design | 9 |

### 2.3 Acceptance criteria

Each criterion is a check a reviewer or test suite can run. IDs follow the requirement (AC-FR-01.1 belongs to FR-01). Criteria marked *(new)* were added by the review.

**FR-01** One RHC per request type

- AC-FR-01.1: Every RHC is a class deriving from `BaseRHC` (or `HtmlRHC`) that implements an async `handle()`.
- AC-FR-01.2: Two RHC IDs never share one class instance; each configured ID has its own instance.

**FR-02** Unique ID and location

- AC-FR-02.1: A config entry without `id` or `location` is rejected with an error naming the file and field.
- AC-FR-02.2: Two entries with the same `id`, in the same or different files, are rejected.
- AC-FR-02.3: A `location` outside `handler_root` (for example `../x.py`, or a symlink that resolves outside) is rejected.
- AC-FR-02.4: A Python file with no config entry is never imported by the loader.

**FR-03** Per-module config files

- AC-FR-03.1: `app.yaml` includes module files by glob; entries from every matched file are loaded.
- AC-FR-03.2: A `location` resolves relative to the module file that declares it.
- AC-FR-03.3: Error messages name the module file where the problem is.

**FR-04** Dispatcher endpoint

- AC-FR-04.1: `GET` or `POST /rhc/<id>` runs the RHC with that ID; the app registers no other per-RHC route.
- AC-FR-04.2: An unknown or disabled ID returns 404.
- AC-FR-04.3: A method not listed in the entry's `methods` returns 405 with an `Allow` header.

**FR-05** Hot reload

- AC-FR-05.1: In `watch` mode, adding an entry and its file makes `/rhc/<new id>` answer without a restart, within 5 seconds of saving.
- AC-FR-05.2: Editing an RHC's code changes its behaviour on the next request after the reload completes.
- AC-FR-05.3: Removing an entry makes its ID return 404 after the reload.
- AC-FR-05.4: A request already running during a reload finishes on the code it started with.
- AC-FR-05.5 *(new)*: Sending `SIGHUP` to the server process triggers a reload and the process keeps running with the same PID.
- AC-FR-05.6 *(new)*: After a failed reload, `sys.modules` holds the same module objects for the reloadable packages as before the attempt.

**FR-06** Pydantic session

- AC-FR-06.1: `Session` is a Pydantic v2 model; the session an RHC receives validates against it.
- AC-FR-06.2: An application subclass named in `session.model` is the type RHCs receive, with its extra fields saved and restored.
- AC-FR-06.3: Changes an RHC makes to the session are saved after the request; an unchanged session causes no write, except the `last_seen_at` refresh.

**FR-07** Google sign-in

- AC-FR-07.1: Sign-in uses the OpenID Connect authorization code flow with PKCE, `state` and `nonce`.
- AC-FR-07.2: A callback with a wrong `state`, an invalid ID-token signature, or a wrong `aud`, `iss`, `exp` or `nonce` is refused with 401.
- AC-FR-07.3: An account whose email is not verified by Google is refused.

**FR-08** Approval before access

- AC-FR-08.1: A first sign-in creates a pending access record and shows the "request sent" page; no protected RHC is reachable.
- AC-FR-08.2: After an admin approves, the user reaches protected RHCs without signing in again.
- AC-FR-08.3: Records are keyed by `provider:subject`; changing the Google email does not create a second record.
- AC-FR-08.4 *(new)*: When the number of pending records equals `auth.max_pending_requests`, a new account's sign-in creates no record and shows the "requests closed" message.

**FR-09** Admin page

- AC-FR-09.1: `rhc.admin.access` lists accounts by status, pending first, and is reachable by admins only (approved non-admins get 403; anonymous users are sent to sign-in).
- AC-FR-09.2: Approve, reject and revoke each change the record's status, decision time and deciding admin.
- AC-FR-09.3: Rejecting or revoking deletes every session of that account; its next request is treated as signed out.
- AC-FR-09.4: No email is sent at any point.
- AC-FR-09.5 *(new)*: A transition not in the table of section 8.5, or a reject or revoke aimed at an account listed in `auth.admins`, is refused with 409 and changes nothing.
- AC-FR-09.6 *(new)*: Every status change appends one row to `access_events` with the actor, the old and new status and the time.

**FR-10** Rejection stands

- AC-FR-10.1: Signing in again with a rejected account shows the access-denied page and creates no new request.
- AC-FR-10.2: An admin can move a rejected account to approved.

**FR-11** Admins in config

- AC-FR-11.1: A user whose Google-verified email is in `auth.admins` is approved at first sign-in and gets admin access.
- AC-FR-11.2: An unverified email matching `auth.admins` gets no admin access.
- AC-FR-11.3 *(new)*: An identity from a provider not listed in `auth.admin_providers` gets no admin access even when its verified email is in `auth.admins`. Matching ignores letter case.

**FR-12** Extensible authentication

- AC-FR-12.1: A new provider class implementing `AuthProvider`, added to `auth.providers`, works after a restart with no change to framework files.
- AC-FR-12.2: The new provider gets its own sign-in and callback RHCs and appears on the sign-in page.
- AC-FR-12.3: The approval flow of FR-08 applies to the new provider unchanged.

**FR-13** Server-rendered pages

- AC-FR-13.1: An `HtmlRHC` renders its Jinja2 template with `user`, `is_admin`, `csrf_token`, `flash`, `url_for`, `session` and `request_id`.
- AC-FR-13.2: A plain HTML form posting to `/rhc/<id>` with its `csrf_token` field works with JavaScript disabled.
- AC-FR-13.3: `url_for` with an unknown ID raises an error when the page renders.
- AC-FR-13.4 *(new)*: A value containing `<script>` passed to a template is rendered escaped.

**FR-14** Storage-neutral

- AC-FR-14.1: The framework opens no application database; RHCs reach data only through services the app registers.

**NFR-01 to NFR-06** Platform and scope

- AC-NFR-01.1: The framework installs and its tests pass on Python 3.12 with FastAPI 0.115+ and Pydantic v2.
- AC-NFR-02.1: The provided systemd and NGINX configuration serves the app over HTTPS, with NGINX serving `/static`.
- AC-NFR-03.1: The app runs correctly with one Uvicorn worker and needs no external service (no Redis, no separate database server).
- AC-NFR-03.2 *(new)*: A second server process started against the same `data_dir` exits at startup with an error naming the lock file.
- AC-NFR-04.1: With 50 signed-in sessions each requesting one page per second for 5 minutes against a trivial `HtmlRHC`, no response is 5xx and the 95th-percentile response time measured at the app is under 300 ms. (Figures proposed by the design; see Appendix B.)
- AC-NFR-05.1: Unsafe methods without a valid CSRF token are refused with 403; there is no token-based sign-in.
- AC-NFR-06.1: Config entries accept only the access levels `public`, `optional`, `authenticated` and `admin`; a `roles` key is rejected as unknown.

**NFR-07 to NFR-12** Quality

- AC-NFR-07.1: The session cookie is signed, `HttpOnly`, `SameSite=Lax`, and `Secure` whenever `base_url` is HTTPS; it holds only the session ID.
- AC-NFR-07.2: The session ID changes at sign-in, and the pre-sign-in ID no longer works.
- AC-NFR-07.3 *(new)*: A request that was in flight when its session was deleted (sign-out, revoke or rotation) does not re-create the session row when it finishes.
- AC-NFR-07.4 *(new)*: Anonymous requests to `rhc.health`, to a JSON RHC, or to an unknown ID create no session row and set no cookie.
- AC-NFR-08.1: An entry with no `access` value, and no file default, rejects an anonymous request.
- AC-NFR-08.2 *(new)*: `auth.default_access: public` is rejected at config load. With `APP_ENV` unset the app runs in `production` mode.
- AC-NFR-09.1: Starting with an invalid config exits with errors and serves nothing.
- AC-NFR-09.2: Saving an RHC file with a syntax error leaves the previous version serving, and the error shows on the admin reload page.
- AC-NFR-10.1: After a restart, a signed-in user is still signed in, and access records are unchanged.
- AC-NFR-11.1: `TestApp` with `FakeAuthProvider` signs in as any user, approved or not, with no network calls.
- AC-NFR-12.1: Every log line for a request carries its request ID and RHC ID; logs never contain tokens, cookies or request bodies.
- AC-NFR-12.2 *(new)*: No log line written by the app contains a query string. The response to an unhandled exception still carries the request ID in its header and body.

### 2.4 Design decisions

These are choices made by the design rather than stated by the owner. Each names the requirements it serves.

| Decision | Serves | Rationale |
| --- | --- | --- |
| Dispatcher URL is `/rhc/{rhc_id}`; allowed methods listed per entry | FR-04 | One route for all RHCs; method checks stay per RHC |
| No path parameters; input comes from the query string and body | FR-04 | Follows from a single dispatcher route |
| Only request ID and session load/save are ASGI middleware; user resolution, access guard, CSRF check and error mapping are dispatcher steps | FR-04, NFR-07, NFR-12 | One place parses the body and maps errors; the guard runs before any body is read |
| SQLite file for sessions and access records, behind store interfaces | NFR-03, NFR-10 | Persists across restarts with no external service; replaceable later |
| Anonymous sessions are saved only when changed or when a page is rendered | NFR-04, NFR-07 | Probes and crawlers cannot fill the session table |
| Hot reload has three modes, `watch`, `manual` and `off`; default `watch` | FR-05 | Saving a file applies it; `manual` suits multi-file deploys |
| Reload builds a complete new registry and swaps one reference | FR-05, NFR-09 | A request never sees a half-loaded state |
| App, session and auth settings, including the admin list, need a restart | FR-05, FR-11 | Limits hot reload to RHCs, where a swap is safe |
| The process holds an exclusive lock file in `data_dir` | NFR-03 | Turns the single-process assumption into a startup check |
| Access records keyed by `provider:subject` | FR-08, FR-12 | Email addresses can change; works for any provider |
| Admin rights come only from providers in `auth.admin_providers` (default `google`) | FR-11, FR-12 | A later, weaker provider cannot assert an admin's email |
| The pending page re-checks approval on each visit | FR-08 | An approved user continues without signing in again |
| Authlib's HTTPX OAuth client for the code exchange, `joserfc` for ID-token checks, flow state in the framework session | FR-07 | Maintained libraries; no dependence on Starlette's cookie session |
| `environment` defaults to `production` | NFR-07, NFR-08 | A missing variable cannot switch off production protections |
| Framework shipped as a pip package, separate from apps | FR-12 | Apps extend through interfaces, never by editing the framework |

## 3. High-level architecture

The framework has two phases. At **startup** (and again on every **hot reload**), it reads the config files, loads every RHC and publishes them in a registry. At **request time**, every request passes through the same pipeline: two middleware layers, then the dispatcher, which runs the access guard, the CSRF check and the RHC.

**Diagram: RHC Framework architecture, startup wiring and request pipeline**

```mermaid
flowchart TB
  subgraph Startup["Startup and hot reload"]
    CF[Config files] --> CL[Config loader] --> REG[RHC registry]
  end
  subgraph Request["Request time, every request"]
    B[Browser or JS client] --> RID[Request ID middleware] --> SM[Session middleware] --> D["Dispatcher /rhc/{rhc_id}"]
    D --> U[Resolve user and approval] --> G[Access guard] --> P[Read body, CSRF check, validate] --> RHC["RHC: before, handle, after"] --> RESP[JSON or HTML response]
  end
  subgraph Shared["Shared services"]
    SS[(Session store: memory or SQLite)]
    AR[Auth registry: providers, access store]
    SC[Service container: database, API clients]
  end
  REG -- lookup --> D
  REG -- one instance per ID --> RHC
  SM <--> SS
  U --> AR
  RHC --> SC
```

The dispatcher looks up each request's RHC ID in the current registry. A hot reload swaps in a new registry without touching routes or middleware.

### 3.1 Components

| Component | Responsibility | Key types |
| --- | --- | --- |
| App factory | Builds the FastAPI app from the main config path; wires everything below | `create_app()` |
| Config loader | Reads `app.yaml` and its included module files, substitutes env vars, validates | `FrameworkConfig`, `RHCConfig` |
| RHC registry and loader | Imports each RHC from its location, checks the contract, holds one instance per ID | `RHCRegistry`, `RegistryEntry`, `RHCLoader` |
| Dispatcher | The single `/rhc/{rhc_id}` endpoint: lookup, method check, user resolution, guard, body, CSRF, validation, RHC call, error mapping | `Dispatcher` |
| Reloader | Watches config and RHC files; builds and validates a new registry, then swaps it in | `Reloader` |
| Middleware | Request ID and logging context; session load and save | `RequestIdMiddleware`, `SessionMiddleware` |
| Session subsystem | Pydantic session model, session lifecycle and pluggable storage (SQLite by default) | `Session`, `SessionManager`, `SessionStore` |
| Auth subsystem | Pluggable sign-in providers, access approval records, access guard | `AuthProvider`, `AuthRegistry`, `AccessStore`, `AuthGuard` |
| Admin pages | Built-in RHCs to approve, reject and revoke accounts, and to see reload status | `rhc.admin.*` |
| Request context | The per-request object handed to every RHC | `RequestContext` |
| Service container | Application services (database, API clients) injected into RHCs | `ServiceContainer` |
| Error handling | Maps framework exceptions to JSON or HTML error responses | `RHCError` hierarchy, `render_error()` |
| Web layer | Jinja2 templates, static files, `rhc.js` helper | `HtmlRHC`, `TemplateRenderer` |

### 3.2 Design principles

- **RHCs hold no per-request state.** One instance per ID serves all requests; request data lives in `RequestContext`.
- **The core depends on interfaces.** Session stores, access stores and sign-in providers are chosen in config, so new ones need no core change.
- **Config is the single source of truth** for what runs: an RHC file without a config entry is never loaded.
- **A registry is immutable once published.** A reload builds a complete new one and swaps a single reference, so a request never sees a half-loaded state.
- **Unset means restrictive.** A missing access level, environment or cookie flag resolves to the safer value.

### 3.3 Dependencies

| Package | Minimum | Used for |
| --- | --- | --- |
| Python | 3.12 | `asyncio.timeout`, typing syntax |
| fastapi | 0.115 | App object and routing |
| pydantic | 2.7 | Config, session, request and response models |
| uvicorn | 0.30 | ASGI server, one worker |
| jinja2 | 3.1 | Templates |
| pyyaml | 6.0 | Config files (`yaml.safe_load` only) |
| itsdangerous | 2.2 | Cookie signing |
| watchfiles | 0.21 | File watcher |
| python-multipart | current | Form bodies |
| httpx | current | Outbound calls to Google; test client |
| authlib | 1.7 | `AsyncOAuth2Client` for the authorization-code exchange with PKCE |
| joserfc | 1.6 | ID-token signature and claim checks |
| pytest, anyio | current | Tests |

Do not use the `authlib.jose` module (deprecated since Authlib 1.7) or Authlib's Starlette integration (it stores flow state in Starlette's cookie session, which this framework does not install).

## 4. Folder structure

The framework and each application live in separate trees. Applications depend on the framework package and never edit it.

### 4.1 Framework package

```text
rhcframe/
  __init__.py            # exports create_app, BaseRHC, HtmlRHC, RequestContext, Session, errors
  app_factory.py         # create_app(config_path) -> FastAPI; lifespan
  process.py             # lock/PID file, SIGHUP handler
  config/
    models.py            # FrameworkConfig, AppConfig, SessionConfig, AuthConfig, RHCConfig, ModuleConfig
    loader.py            # YAML read, includes, ${ENV} substitution, validation
  rhc/
    base.py              # BaseRHC, HtmlRHC
    context.py           # RequestContext
    loader.py            # import an RHC class from its location, contract check
    registry.py          # RHCRegistry, RegistryEntry (immutable)
    payload.py           # body reading, query/body merge, validation
    dispatcher.py        # the /rhc/{rhc_id} endpoint
    reloader.py          # file watcher, rebuild, validate, atomic swap, drain
    openapi.py           # per-generation OpenAPI document
  session/
    models.py            # Session, UserIdentity, AuthFlowState, FlashMessage
    manager.py           # SessionManager: new, load, rotate, destroy, save rules
    middleware.py        # SessionMiddleware (pure ASGI)
    stores/
      base.py            # SessionStore interface
      memory.py          # dev and tests
      sqlite.py          # default
  auth/
    base.py              # AuthProvider interface
    registry.py          # AuthRegistry: providers, access cache, resolve(), is_admin()
    guard.py             # AuthGuard: public / optional / authenticated / admin
    handlers.py          # built-in sign-in, login, callback, pending, denied, logout, me RHCs
    access/
      models.py          # AccessRecord, AccessStatus, AccessEvent
      store.py           # AccessStore interface
      memory.py          # tests
      sqlite.py          # default
    providers/
      google.py          # GoogleOIDCProvider
  storage/
    sqlite.py            # SQLiteDatabase: one connection, one worker thread, migrations
  admin/
    handlers.py          # built-in access, decide, reload, docs, health RHCs
    templates/rhc/       # built-in pages (overridable by the app)
  security/
    csrf.py              # token issue and constant-time check
    cookies.py           # signed cookie helpers
    headers.py           # default response headers
    redirects.py         # safe_return_to()
  errors/
    exceptions.py        # RHCError hierarchy
    render.py            # render_error(): exception -> JSON or HTML response
  web/
    templates.py         # Jinja2 environment, TemplateRenderer, url_for
    static/rhc.js        # call(), CSRF header, sign-in redirect, JSON errors
  logging.py             # JSON log formatter, request-scoped context
  services.py            # ServiceContainer
  testing/               # TestApp, FakeAuthProvider, make_context, fixtures
  cli.py                 # rhc new-app | new-rhc | check | run | reload
```

### 4.2 Application built on the framework

```text
my_app/
  app.yaml               # main config: app, session, auth, includes
  main.py                # app = create_app(Path(__file__).parent / "app.yaml")
  session.py             # optional AppSession(Session) subclass
  services.py            # register(container, config): database, API clients
  var/                   # runtime data: framework.db, rhcframe.lock (only writable folder)
  handlers/              # handler_root: hot-reloaded
    pages/
      rhcs.yaml          # RHC entries for this module
      home.py
    orders/
      rhcs.yaml
      create_order.py
      get_order.py
      new_page.py
      view_page.py
      list_page.py
  models/                # shared Pydantic models (hot-reloaded when listed in app.reload_also)
  templates/             # Jinja2 HTML
  static/                # JS, CSS, images (served by NGINX)
  tests/
```

The folder that holds `app.yaml` is the **app root**. `create_app` puts it first on `sys.path`, so `handlers`, `models`, `session` and `services` import by their plain names. All relative paths in config resolve against the app root.

## 5. LLD: the RHC contract

An RHC is a Python class that subclasses `BaseRHC`, declares its request and response models, and implements one `handle()` method. The framework creates one instance per configured ID and calls it for every matching request.

### 5.1 Base class

```python
# rhcframe/rhc/base.py  (sketch)
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Generic, TypeVar
from pydantic import BaseModel
from starlette.responses import Response

ReqT = TypeVar("ReqT", bound=BaseModel)
RespT = TypeVar("RespT", bound=BaseModel)

class BaseRHC(ABC, Generic[ReqT, RespT]):
    request_model: ClassVar[type[BaseModel] | None] = None   # None = no input
    response_model: ClassVar[type[BaseModel] | None] = None  # None = handle() returns a Response

    def __init__(self, rhc_id: str, settings: dict[str, Any]) -> None:
        self.rhc_id = rhc_id          # from config, never hard-coded
        self.settings = settings      # a deep copy of the entry's `settings:` block

    async def on_startup(self) -> None: ...    # open clients, warm caches
    async def on_shutdown(self) -> None: ...   # release resources

    async def before(self, ctx: "RequestContext", payload: ReqT | None) -> None:
        """Extra checks after model validation (business rules, ownership)."""

    @abstractmethod
    async def handle(self, ctx: "RequestContext", payload: ReqT | None) -> RespT | Response:
        """The request logic. Return a response model or any Starlette Response."""

    async def after(self, ctx: "RequestContext", result: RespT | Response) -> None:
        """Audit, metrics. Must not change the result."""
```

Call rules:

- `before()` and `handle()` run inside the entry's time limit. `after()` runs outside it.
- `after()` is called only when `handle()` returned. An exception in `after()` is logged and does not change the response.
- A subclass that overrides `__init__` shall keep the `(rhc_id, settings)` signature and call `super().__init__`.

### 5.2 Page RHCs

`HtmlRHC` is the subclass for pages. It renders one template on GET and can accept that page's own form on POST.

```python
# rhcframe/rhc/base.py  (sketch, continued)
from pydantic import ValidationError

class HtmlRHC(BaseRHC[ReqT, BaseModel]):
    template: ClassVar[str]                                   # e.g. "orders/new.html"
    form_model: ClassVar[type[BaseModel] | None] = None       # validates the POSTed form

    async def get_context(self, ctx: "RequestContext", payload: ReqT | None) -> dict[str, Any]:
        """Template variables for this page."""
        return {}

    async def post(self, ctx: "RequestContext", payload: ReqT | None,
                   form: BaseModel | None) -> Response:
        """Handle the page's form. Return ctx.redirect(...) on success."""
        raise MethodNotAllowed(["GET"])

    async def handle(self, ctx: "RequestContext", payload: ReqT | None) -> Response:
        # Final: page classes override get_context() and post(), never handle().
        if ctx.request.method == "GET":
            return ctx.render(self.template, await self.get_context(ctx, payload))
        try:
            form = self.form_model.model_validate(ctx.form_data) if self.form_model else None
        except ValidationError as exc:
            context = await self.get_context(ctx, payload)
            context |= {"form_errors": error_details(exc), "form_values": ctx.form_data}
            return ctx.render(self.template, context, status_code=422)
        return await self.post(ctx, payload, form)
```

- On GET and on POST, `request_model` validates the **query string only**. On POST, `form_model` validates the form body.
- A form that fails validation re-renders the same template with status 422 and two extra variables: `form_errors` (the list from section 9.3) and `form_values` (the submitted strings).
- A successful `post()` returns `ctx.redirect(...)` (303), so a browser refresh never resubmits the form.
- Every template receives `user`, `is_admin`, `csrf_token`, `flash`, `url_for`, `session` and `request_id`, plus the dict from `get_context()`. Rendering removes the flash messages it shows from the session.
- To use a page's form, list both methods on its entry: `methods: [GET, POST]`.

### 5.3 Request context

```python
# rhcframe/rhc/context.py  (sketch)
@dataclass(slots=True)
class RequestContext:
    request_id: str                 # also in logs, response header and error bodies
    rhc_id: str
    request: Request                # raw Starlette request (headers, client IP)
    session: Session                # loaded by SessionMiddleware; mutations are saved
    user: UserIdentity | None       # approved user, or None
    is_admin: bool                  # see section 8.4
    services: ServiceContainer      # application services (database, API clients)
    registry: RHCRegistry           # the generation serving this request
    logger: logging.LoggerAdapter   # pre-tagged with request_id and rhc_id
    form_data: dict[str, Any]       # parsed form fields, without csrf_token ({} if none)
    files: dict[str, UploadFile]    # multipart file parts ({} if none)
    is_form_post: bool              # body was urlencoded or multipart

    def require_user(self) -> UserIdentity: ...                  # raises AuthenticationRequired
    def url_for(self, rhc_id: str, **query: Any) -> str: ...     # raises if rhc_id is unknown
    def redirect(self, rhc_id: str, **query: Any) -> Response: ...   # 303 to url_for(...)
    def flash(self, message: str, level: str = "info") -> None: ...
    def render(self, template: str, context: dict[str, Any],
               status_code: int = 200) -> Response: ...
    async def run_blocking(self, fn, *args): ...                 # runs fn in a worker thread
```

`url_for`, in code and in templates, resolves against `ctx.registry`, never against the reloader's current registry, so a page is consistent with the generation that rendered it.

### 5.4 Example RHCs

```python
# my_app/handlers/orders/create_order.py
class CreateOrderRequest(BaseModel):
    product_id: str
    quantity: int = Field(gt=0)

class CreateOrderResponse(BaseModel):
    order_id: str
    status: str

class CreateOrderHandler(BaseRHC[CreateOrderRequest, CreateOrderResponse]):
    request_model = CreateOrderRequest
    response_model = CreateOrderResponse

    async def handle(self, ctx, payload):
        user = ctx.require_user()
        order = await ctx.services.get("orders").create(user.key, payload)
        ctx.session.data["last_order_id"] = order.id
        return CreateOrderResponse(order_id=order.id, status="created")
```

```python
# my_app/handlers/orders/new_page.py
class NewOrderForm(BaseModel):
    product_id: str
    quantity: int = Field(gt=0)

class NewOrderPage(HtmlRHC):
    template = "orders/new.html"
    form_model = NewOrderForm

    async def get_context(self, ctx, payload):
        return {"products": await ctx.services.get("catalog").list()}

    async def post(self, ctx, payload, form):
        order = await ctx.services.get("orders").create(ctx.require_user().key, form)
        ctx.flash("Order placed")
        return ctx.redirect("orders.view.page", order_id=order.id)
```

### 5.5 Rules

1. One RHC handles one request type. Related RHCs may share a module, but each has its own class and config entry. A page and its own form count as one request type.
2. RHCs keep no per-request data on `self`. Concurrent requests share the instance.
3. Input arrives only through `payload`, `ctx.form_data`, `ctx.files` and `ctx`. There are no path parameters.
4. RHCs signal failure by raising `RHCError` subclasses, never by building error responses by hand.
5. RHCs reach databases and APIs through `ctx.services`, so tests can swap in fakes.
6. `handle()` must not block the event loop: the server runs one process. Blocking or CPU-heavy work goes through `await ctx.run_blocking(fn, *args)`. A thread started this way cannot be cancelled; after a timeout it runs to completion in the background.
7. RHCs must be reload-safe. Anything opened in `on_startup()` is closed in `on_shutdown()`, and no state is kept at module level, because a hot reload re-imports the module. During a reload the old and the new instance of an ID are both alive for a short time, so `on_startup()` shall not claim a resource exclusively (a fixed port, an exclusive file lock).
8. An RHC that accepts GET shall not change state. The CSRF check covers only POST, PUT, PATCH and DELETE.
9. Handlers must tolerate cancellation: on timeout the framework cancels the `handle()` task.

## 6. LLD: configuration, registry, dispatcher and hot reload

Configuration is split in two levels. The main `app.yaml` holds app, session and auth settings and includes the per-module RHC files. One dispatcher endpoint serves every RHC, and a reloader applies config and code changes while the server runs.

### 6.1 Main config: `app.yaml`

```yaml
app:
  name: order-portal
  environment: ${APP_ENV:production}   # production | dev | test
  base_url: ${APP_BASE_URL}            # e.g. https://orders.example.com
  handler_root: handlers               # all RHC code lives here; this tree is hot-reloaded
  reload_also: [models]                # optional: more packages purged on each reload
  home_rhc: home.page                  # GET / redirects to this RHC
  dispatch_prefix: /rhc
  templates_dir: templates
  static_dir: static
  data_dir: var                        # SQLite file and lock file
  hot_reload: watch                    # watch | manual | off
  services: services:register          # optional: function that registers app services
  max_body_bytes: 1048576              # limit for JSON and urlencoded bodies

include:
  - handlers/**/rhcs.yaml              # glob, relative to this file; sorted for a stable order

middleware: []                         # optional: module:Class entries, see section 9.1

session:
  model: session:AppSession            # optional subclass of rhcframe Session
  store: { type: sqlite }              # memory | sqlite, or { class: pkg.mod:Class, settings: {} }
  cookie_name: rhc_sid
  secret_key: ${SESSION_SECRET}        # at least 32 characters
  idle_timeout_minutes: 30
  absolute_timeout_hours: 12

auth:
  default_access: authenticated        # authenticated | admin; used when an entry omits `access`
  admins: [owner@example.com]          # verified emails; always approved
  admin_providers: [google]            # providers whose verified email can grant admin
  max_pending_requests: 200
  access_store: { type: sqlite }       # memory | sqlite, or { class: pkg.mod:Class, settings: {} }
  providers:
    - id: google
      class: rhcframe.auth.providers.google:GoogleOIDCProvider
      settings:
        client_id: ${GOOGLE_CLIENT_ID}
        client_secret: ${GOOGLE_CLIENT_SECRET}
```

Rules checked at load:

- `environment` defaults to `production`. In `production`, `base_url` shall start with `https://`; otherwise startup fails.
- `dev` changes exactly four things: the framework serves `/static` itself, `rhc.docs` is public, templates always auto-reload, and `http://` is accepted as `base_url`. `test` behaves like `dev` and is set by `TestApp`.
- `auth.default_access` accepts only `authenticated` or `admin`.
- `auth.admins` entries are lower-cased at load. `auth.admin_providers` shall name configured providers.
- `session.secret_key` shorter than 32 characters is an error. Secret fields are `SecretStr`, so they never appear in logs or error messages.
- `home_rhc` shall name an enabled RHC that accepts GET. This is checked on cold start and on every reload.

### 6.2 Module config: `handlers/orders/rhcs.yaml`

```yaml
defaults:                              # applied to every entry in this file
  access: authenticated

rhcs:
  - id: orders.create
    location: create_order.py          # relative to this file's folder
    class: CreateOrderHandler
    methods: [POST]
    timeout_seconds: 10

  - id: orders.get
    location: get_order.py
    methods: [GET]
    settings: { cache_seconds: 30 }

  - id: orders.new.page
    location: new_page.py
    methods: [GET, POST]

  - id: orders.view.page
    location: view_page.py

  - id: orders.list.page
    location: list_page.py
```

`defaults` accepts only `access`, `methods`, `timeout_seconds` and `enabled`.

### 6.3 RHC entry fields and schema

| Field | Required | Default | Meaning |
| --- | --- | --- | --- |
| `id` | Yes | none | Unique across all files. Pattern `^[a-z][a-z0-9_.-]{0,99}$`; the `rhc.` prefix is reserved for the framework |
| `location` | Yes | none | RHC module file (`.py`), relative to the module config file; its resolved path must sit inside `handler_root` |
| `class` | No | the only `BaseRHC` subclass defined in the file | Class name inside the module |
| `methods` | No | `[GET]` for `HtmlRHC`, `[POST]` otherwise | HTTP methods the dispatcher accepts for this ID; others get 405 |
| `access` | No | file `defaults`, then `auth.default_access` | `public`, `optional`, `authenticated` (approved user) or `admin` |
| `enabled` | No | `true` | `false` skips loading without deleting the entry |
| `timeout_seconds` | No | `30` | Time limit for `before()` plus `handle()`; from 0.1 to 55; exceeding it returns 504 |
| `description` | No | none | Shown in the generated API docs |
| `settings` | No | `{}` | Free-form values passed to the RHC constructor |

The upper limit of 55 seconds keeps every handler inside NGINX's 60-second `proxy_read_timeout`.

```python
# rhcframe/config/models.py  (sketch)
Access = Literal["public", "optional", "authenticated", "admin"]
Method = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]

class RHCConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)   # unknown keys are errors
    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,99}$")
    location: Path
    class_name: str | None = Field(None, alias="class")
    methods: tuple[Method, ...] | None = None
    access: Access | None = None
    enabled: bool = True
    timeout_seconds: float = Field(30, ge=0.1, le=55)
    description: str | None = None
    settings: dict[str, Any] = {}
    source_file: Path | None = None     # set by the loader, used in error messages

class ModuleDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access: Access | None = None
    methods: tuple[Method, ...] | None = None
    timeout_seconds: float | None = Field(None, ge=0.1, le=55)
    enabled: bool | None = None

class ModuleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    defaults: ModuleDefaults = ModuleDefaults()
    rhcs: list[RHCConfig]

class StoreConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["memory", "sqlite"] | None = None
    class_path: str | None = Field(None, alias="class")     # "pkg.mod:Class"; exactly one of type/class
    settings: dict[str, Any] = {}

class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    environment: Literal["production", "dev", "test"] = "production"
    base_url: str
    handler_root: Path = Path("handlers")
    reload_also: list[Path] = []
    home_rhc: str
    dispatch_prefix: str = "/rhc"
    templates_dir: Path = Path("templates")
    static_dir: Path = Path("static")
    data_dir: Path = Path("var")
    hot_reload: Literal["watch", "manual", "off"] = "watch"
    services: str | None = None
    max_body_bytes: int = 1_048_576

class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str | None = None
    store: StoreConfig = StoreConfig(type="sqlite")
    cookie_name: str = "rhc_sid"
    secret_key: SecretStr
    idle_timeout_minutes: int = Field(30, ge=1)
    absolute_timeout_hours: int = Field(12, ge=1)

class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")
    class_path: str = Field(alias="class")
    settings: dict[str, Any] = {}

class AuthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_access: Literal["authenticated", "admin"] = "authenticated"
    admins: list[str] = []
    admin_providers: list[str] = ["google"]
    max_pending_requests: int = Field(200, ge=1)
    access_store: StoreConfig = StoreConfig(type="sqlite")
    providers: list[ProviderConfig]

class FrameworkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app: AppConfig
    include: list[str] = []
    middleware: list[str] = []
    session: SessionConfig
    auth: AuthConfig
    rhcs: list[RHCConfig] = []          # filled from the included files
```

### 6.4 Load algorithm (cold start and every reload)

1. **Read** `app.yaml` with `yaml.safe_load`. Then walk the parsed tree and substitute `${VAR}` and `${VAR:default}` inside string values only. Substitution never runs on raw file text, so a variable's content cannot add keys or change structure. `$$` gives a literal `$`. A missing variable with no default is an error.
2. **Expand includes**: resolve each glob relative to `app.yaml`, drop matches outside the app root, sort, read each module file the same way, and apply its `defaults` to entries that omit the field.
3. **Validate** into `FrameworkConfig`. All errors are collected and reported together, each with its file and RHC ID.
4. **Check IDs**: duplicates across files, or user IDs starting with `rhc.`, are errors.
5. **Resolve each location** against its module file with `Path.resolve()`. A path that is not inside the resolved `handler_root`, does not end in `.py`, or has a part that is not a Python identifier is rejected.
6. **Import** the module by its dotted name relative to the app root (`handlers.orders.create_order`), after `importlib.invalidate_caches()`, so normal imports work and newly created files are found. Namespace packages are allowed; `__init__.py` is optional.
7. **Pick the class**: the named `class`, or the single `BaseRHC` subclass *defined in* that module (imported base classes do not count). Zero or several is an error.
8. **Check the contract**: subclass of `BaseRHC`; `handle`, `before`, `after`, `on_startup` and `on_shutdown` are coroutine functions; `request_model`, `response_model` and `form_model` are Pydantic classes or `None`; an `HtmlRHC` has a `template` that exists and does not override `handle`.
9. **Build** an immutable `RHCRegistry`: one new instance per user ID, plus the framework's built-in entries, stamped with a generation number. Check `home_rhc`.

Steps 1 to 4 are `load_config()`. Steps 5 to 9 are `build_registry()`. `rhc check` runs steps 1 to 9 without calling `on_startup()` and without serving.

### 6.5 Registry

```python
# rhcframe/rhc/registry.py  (sketch)
@dataclass(frozen=True, slots=True)
class RegistryEntry:
    rhc_id: str
    rhc: BaseRHC
    kind: Literal["api", "page"]        # "page" when the class derives from HtmlRHC
    methods: frozenset[str]             # resolved: entry, file default, or default by kind
    access: Access                      # resolved: entry, file default, or auth.default_access
    timeout_seconds: float
    builtin: bool
    config: RHCConfig | None            # None for built-ins

class RHCRegistry:
    generation: int
    entries: Mapping[str, RegistryEntry]        # MappingProxyType; never mutated

    def get(self, rhc_id: str) -> RegistryEntry: ...    # raises NotFound
    def track_request(self) -> ContextManager[None]: ...   # counts in-flight requests
    async def wait_idle(self, timeout: float) -> bool: ...
```

The dispatcher reads only the resolved fields of `RegistryEntry` (`methods`, `access`, `timeout_seconds`), never the optional fields of `RHCConfig`.

Built-in RHC instances are created once at startup and shared by every generation. A reload neither re-creates them nor calls their lifecycle hooks.

### 6.6 Dispatcher

Every RHC is reached at `{dispatch_prefix}/{rhc_id}`, for example `GET /rhc/orders.get?order_id=42` or `POST /rhc/orders.create`. `GET /` redirects (302) to `app.home_rhc`. The dispatcher is one FastAPI route accepting GET, POST, PUT, PATCH and DELETE. FastAPI's own `/docs`, `/redoc` and `/openapi.json` are switched off.

```python
# rhcframe/rhc/dispatcher.py  (sketch)
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

async def dispatch(request: Request, rhc_id: str) -> Response:
    registry = reloader.current                    # read once; fixed for this request
    entry = None
    with registry.track_request():                 # lets a reload wait for in-flight work
        try:
            entry = registry.get(rhc_id)                              # 1. NotFound
            if request.method not in entry.methods:                   # 2. 405 with Allow
                raise MethodNotAllowed(sorted(entry.methods))
            ctx = build_context(request, entry, registry)             # 3. user + approval
            guard.check(entry, ctx)                                   # 4. access level
            body = await read_body(request, max_body_bytes)           # 5. 400 / 413 / 415
            if request.method in UNSAFE_METHODS:                      # 6. CSRF
                csrf.check(ctx.session, request.headers, body)
            payload = validate_inputs(entry, request, body, ctx)      # 7. 422
            limit = asyncio.timeout(entry.timeout_seconds)
            try:
                async with limit:                                     # 8. before + handle
                    await entry.rhc.before(ctx, payload)
                    result = await entry.rhc.handle(ctx, payload)
            except TimeoutError:
                if limit.expired():
                    raise HandlerTimeout(entry.timeout_seconds) from None
                raise                                                 # the handler's own error
            await run_after(entry, ctx, result)                       # 9. errors logged only
            return render_result(result, entry)                       # 10. model -> JSON
        except Exception as exc:                                      # 11. one error path
            return render_error(exc, request, entry)
```

Step details:

1. **Lookup.** Unknown and disabled IDs raise `NotFound`.
2. **Method.** 405 with an `Allow` header listing the entry's methods.
3. **User.** `auth.resolve(session)` (section 8.7) sets `ctx.user` and `ctx.is_admin`.
4. **Guard.** Runs before any body is read, so an anonymous client cannot make the server parse a large body for a protected RHC.
5. **Body.**
   - `application/json`: must decode to a JSON object, else 400 `bad_request`.
   - `application/x-www-form-urlencoded` and `multipart/form-data`: text fields become form fields; file parts go to `ctx.files`.
   - Empty body: no fields.
   - Any other content type with a non-empty body: 415.
   - JSON and urlencoded bodies larger than `app.max_body_bytes` return 413. Multipart size is limited by NGINX (`client_max_body_size`).
6. **CSRF.** The token comes from the `X-CSRF-Token` header or, failing that, the `csrf_token` form field. It is compared with `session.csrf_token` using `hmac.compare_digest`. A missing or wrong token raises `CsrfFailed` (403). The `csrf_token` field is then removed from the form fields.
7. **Inputs.**
   - Query parameters and form fields with a repeated key become a list.
   - **API RHC**: `merged = {**query, **body_fields}` (the body wins on a clash), then `request_model.model_validate(merged)`. With `request_model = None` the payload is `None` and inputs are ignored.
   - **Page RHC**: the query alone is validated into `request_model`; form fields are placed in `ctx.form_data` and validated by `HtmlRHC.handle()` (section 5.2).
   - Validation errors raise `ValidationFailed` (422) with the details list of section 9.3.
8. **Time limit.** Only the framework's own deadline becomes 504. A `TimeoutError` raised by the handler's own code takes the normal 500 path.
9. **After.** See section 5.1.
10. **Result.** A `Response` is returned as is. An instance of `response_model` becomes a 200 JSON response (`model_dump(mode="json")`). Anything else is a contract violation: logged, 500. Every dispatcher response gets the headers of section 10.1, and `Cache-Control: no-store` unless the RHC set its own.
11. **Errors.** Every exception, including unexpected ones, is turned into a response here, inside both middleware layers, so the response keeps its request ID and the session middleware still runs. `render_error` (section 9.3) picks JSON or HTML.

`url_for(rhc_id, **query)` builds `{prefix}/{id}?…` with URL-encoded values and raises if the ID is unknown, so broken links fail when a page renders.

API docs: FastAPI alone would show only the dispatcher. The framework builds its own OpenAPI document with one path per RHC and its models, once per registry generation, and serves it through the built-in RHCs `rhc.docs` and `rhc.openapi` (section 8.6).

### 6.7 Hot reload

A reload builds a complete new registry beside the running one. It swaps in only if every step succeeds; otherwise the running version keeps serving and the errors are reported.

| Change | Applied by |
| --- | --- |
| RHC entries added, removed or edited in module files | Hot reload |
| `include` list in `app.yaml` | Hot reload |
| Python code under `handler_root` and under each `app.reload_also` package | Hot reload |
| Templates | Next render (Jinja2 `auto_reload` is on unless `hot_reload: off`) |
| `app`, `session`, `auth` or `middleware` sections; `services.py`; `session.py`; other code outside the reloadable packages; framework upgrade | Restart |

On each reload, the freshly read `app`, `session`, `auth` and `middleware` sections are compared with the running ones. If they differ, the reloader logs `restart required` with the names of the changed keys (never their values), shows it on the reload page, and keeps using the running values.

**Modes** (`app.hot_reload`):

| Mode | Triggers |
| --- | --- |
| `watch` | File watcher, admin Reload button, `SIGHUP` |
| `manual` | Admin Reload button, `SIGHUP` |
| `off` | None; the Reload button and `SIGHUP` log a refusal |

**Triggers:**

- **File watcher** (`watchfiles.awatch`, 500 ms debounce) on the app root, recursive, ignoring `data_dir`, `static_dir`, `templates_dir`, `tests`, hidden folders and virtual environments. A reload is requested for `app.yaml`, any YAML file matched by `include`, and any `*.py` under a reloadable package. A change to any other `*.py` under the app root logs `restart required` and triggers nothing.
- **Admin Reload button**: `POST /rhc/rhc.admin.reload`.
- **`SIGHUP`**: the framework installs its own handler in the lifespan startup with `loop.add_signal_handler(signal.SIGHUP, reloader.request_reload)`. This is mandatory: a single Uvicorn process installs no `SIGHUP` handler, so without this one the signal ends the process. `rhc reload` reads the PID from `var/rhcframe.lock` and sends `SIGHUP`; `systemctl reload` does the same through `ExecReload`.

**Algorithm:**

1. **Lock**: one reload at a time (`asyncio.Lock`). Triggers that arrive during a reload collapse into one further run.
2. **Read config**: `load_config()`. On error, record it and stop.
3. **Snapshot and purge**: save, then remove from `sys.modules`, every module that belongs to `handler_root` or a `reload_also` package. Call `importlib.invalidate_caches()`.
4. **Build**: `build_registry()` into generation n+1. Generation n keeps serving meanwhile.
5. **Start**: call `on_startup()` on the new user instances.
6. **On any failure in steps 4 or 5**: call `on_shutdown()` on instances already started, remove the newly imported reloadable modules from `sys.modules`, put the snapshot back, record the errors, and stop. Generation n is untouched.
7. **Swap**: one assignment, `reloader.current = new_registry`. The server has one process and one event loop, so this is atomic.
8. **Drain, in a background task**: wait until generation n has no request in flight, for at most `max(30, longest timeout_seconds in generation n + 5)` seconds, then call `on_shutdown()` on its user instances. Errors are logged. The reload call itself returns after step 7, so the request that pressed Reload never waits for its own completion.
9. **Report**: log added, removed and changed IDs with the new generation number and the reload duration, and show them on the admin reload page.

Notes:

- Steps 2 to 4 run on the event-loop thread, which keeps every change to `sys.modules` single-threaded. Requests wait during the build; a duration over 1 second is logged as a warning.
- Every user RHC is re-instantiated on every reload, changed or not. At this scale that is simpler and safer than tracking dependencies.
- The service runs with `PYTHONDONTWRITEBYTECODE=1`, so a stale `.pyc` can never mask an edit.
- In `watch` mode a deploy that copies several files over more than half a second can publish an intermediate state that happens to validate. Deploys that touch more than one file should use `manual` mode and reload once at the end (Appendix B).

## 7. LLD: session object and store

The session is a Pydantic model kept on the server in a SQLite file; the browser holds only a signed, random session ID. Every request gets a session object, anonymous or signed in, so RHCs never check whether one exists. An anonymous session is written to the store only when it has something worth keeping.

### 7.1 Session models

```python
# rhcframe/session/models.py  (sketch)
class UserIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)
    subject: str                    # stable ID from the provider (Google "sub")
    provider: str                   # "google"; later "microsoft", "saml", ...
    email: str | None = None        # lower-cased
    email_verified: bool = False
    name: str | None = None
    picture_url: str | None = None
    claims: dict[str, Any] = {}     # small allow-list of extra claims, read-only; never tokens

    @property
    def key(self) -> str:           # identifies the account across the framework
        return f"{self.provider}:{self.subject}"

class FlashMessage(BaseModel):
    level: Literal["info", "success", "warning", "error"] = "info"
    text: str

class AuthFlowState(BaseModel):     # one sign-in attempt in progress
    provider: str
    nonce: str
    code_verifier: str
    return_to: str
    created_at: datetime

class Session(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)
    session_id: str = Field(exclude=True)       # 256-bit random, URL-safe; never stored in the payload
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime            # absolute limit; idle limit uses last_seen_at
    user: UserIdentity | None = None            # set only for approved accounts
    pending_identity: UserIdentity | None = None  # signed in to the provider, not yet approved
    csrf_token: str                 # new on every rotation
    auth_flows: dict[str, AuthFlowState] = {}   # keyed by OAuth `state`; at most 5; 10-minute life
    return_to: str | None = None    # where to send a pending user once approved
    flash: list[FlashMessage] = []  # one-time messages for the next page
    data: dict[str, Any] = {}       # application key/value data (JSON-safe)

    @property
    def is_authenticated(self) -> bool:
        return self.user is not None
```

All datetimes are timezone-aware UTC.

Applications that want typed fields subclass `Session` and name the class in `session.model`:

```python
# my_app/session.py
class AppSession(Session):
    cart_id: str | None = None
    preferred_locale: str = "en-AU"
```

### 7.2 Session manager

`SessionManager` owns the lifecycle. RHCs change session *content* directly; only the framework's auth handlers call these methods.

| Method | Effect |
| --- | --- |
| `new()` | Fresh anonymous session in memory: new ID, new CSRF token, `expires_at = now + absolute timeout`. Not stored yet |
| `load(cookie)` | Steps 1 and 2 of section 7.4 |
| `rotate(ctx, keep_data)` | Deletes the current row at once, then replaces `ctx.session` with a new session (new ID, new CSRF token) marked "must persist". `data` is copied only when `keep_data` is true |
| `destroy(ctx)` | Deletes the current row at once and marks the session destroyed, so the cookie is cleared and nothing is saved |

### 7.3 Session store

```python
# rhcframe/session/stores/base.py  (sketch)
class SessionStore(ABC):
    @abstractmethod
    async def load(self, key: str) -> str | None: ...        # JSON or None
    @abstractmethod
    async def create(self, key: str, payload: str,
                     user_key: str | None, expires_at: datetime) -> None: ...
    @abstractmethod
    async def update(self, key: str, payload: str,
                     user_key: str | None, expires_at: datetime) -> bool: ...
        # False when no such row exists; an update never creates a row
    @abstractmethod
    async def delete(self, key: str) -> None: ...
    @abstractmethod
    async def delete_for_user(self, user_key: str) -> int: ...   # used on reject and revoke
    @abstractmethod
    async def purge_expired(self, now: datetime) -> int: ...
```

- `key` is the SHA-256 hex digest of the session ID. The raw ID exists only in the cookie, so a copy of the database or of a backup holds no usable session IDs.
- `user_key` is the key of `session.user` or, failing that, of `session.pending_identity`, so rejecting or revoking an account removes its pending sessions too.
- The `expires_at` passed to the store is `min(session.expires_at, last_seen_at + idle timeout)`.
- The store sees only JSON strings. The manager serialises with `model_dump_json()` and parses with `model_validate_json()` into the configured session class.

| Store | Use | Notes |
| --- | --- | --- |
| `SQLiteSessionStore` | Default | Table `sessions` in `var/framework.db`; survives restarts |
| `MemorySessionStore` | Tests and quick local runs | Lost on restart |
| Custom (Redis, PostgreSQL) | Later, if the app ever runs more than one process | Implement the six methods; set `session.store.class` to `pkg.mod:Class` |

**SQLite database** (`rhcframe/storage/sqlite.py`), shared by the session store and the access store:

- One `sqlite3` connection opened with `check_same_thread=False`, used only from one dedicated worker thread (`ThreadPoolExecutor(max_workers=1)`), so calls never block the event loop and never overlap.
- Pragmas at open: `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=5000`, `foreign_keys=ON`.
- Schema version in `PRAGMA user_version`; an ordered list of migration scripts in code is applied at startup inside one transaction each.
- `data_dir` is created with mode `0700` and the database file with mode `0600`.
- Timestamps are stored as integer epoch seconds (UTC).

```sql
-- schema version 1
CREATE TABLE sessions (
  id_hash    TEXT PRIMARY KEY,
  user_key   TEXT,
  payload    TEXT NOT NULL,
  expires_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX sessions_user_key ON sessions(user_key);
CREATE INDEX sessions_expires_at ON sessions(expires_at);

CREATE TABLE access_records (
  user_key      TEXT PRIMARY KEY,
  provider      TEXT NOT NULL,
  subject       TEXT NOT NULL,
  email         TEXT,
  name          TEXT,
  status        TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','revoked')),
  requested_at  INTEGER NOT NULL,
  decided_at    INTEGER,
  decided_by    TEXT,
  note          TEXT,
  last_login_at INTEGER
) WITHOUT ROWID;
CREATE INDEX access_records_status ON access_records(status);

CREATE TABLE access_events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_key    TEXT NOT NULL,
  action      TEXT NOT NULL,
  from_status TEXT,
  to_status   TEXT NOT NULL,
  actor       TEXT NOT NULL,
  note        TEXT,
  at          INTEGER NOT NULL
);
CREATE INDEX access_events_user_key ON access_events(user_key);
```

A background task runs `purge_expired()` every 10 minutes.

### 7.4 Session middleware, per request

`SessionMiddleware` is a pure ASGI middleware (not `BaseHTTPMiddleware`). It decides what to save at the moment the response starts, because that is the last point at which a `Set-Cookie` header can be added.

**Before the app runs:**

1. Read the session cookie and verify its signature (`itsdangerous`). A bad or missing cookie gives `SessionManager.new()`.
2. Load the JSON by key and parse it into the session class. The result is `SessionManager.new()`, and any stored row is deleted, when the row is missing, the JSON no longer validates against the session class, `now > expires_at`, or `now - last_seen_at > idle timeout`.
3. Keep the loaded JSON as a snapshot (for a new session, its initial JSON) and attach the session to `request.state.session`.

**When the response starts**, apply the first rule that matches:

| Situation | Action |
| --- | --- |
| Session was destroyed (sign-out) | No save. Clear the cookie |
| Response status is 500 or higher | No save. Cookie unchanged |
| New session (nothing stored yet) | `create()` and set the cookie **only if** its JSON differs from the snapshot, it is marked "must persist" (after a rotation), or a page was rendered for it. Otherwise nothing is stored and no cookie is set |
| Stored session whose JSON changed, or whose `last_seen_at` is over 60 seconds old | Set `last_seen_at = now` and `update()`. If `update()` returns false the row was deleted while this request ran: do not create it again; clear the cookie |
| Stored session, unchanged and recently seen | Nothing |

Consequences:

- Sign-out, revoke and rotation win over any request that was in flight: a deleted session is never written back.
- Health checks, crawlers and JSON calls without a cookie leave no rows behind.
- Two concurrent requests in one session both rewrite the whole JSON, so the last to finish wins. Handlers should store IDs and small values in `data`, not counters that depend on read-modify-write.
- The idle timeout is accurate to within 60 seconds.

**Cookie:** name from `session.cookie_name`; value is the signed session ID; `HttpOnly`; `SameSite=Lax`; `Path=/`; no `Domain`; `Max-Age` equal to the absolute timeout; `Secure` whenever `base_url` is HTTPS. When `Secure` is set, the name is prefixed with `__Host-` (so `__Host-rhc_sid`), which stops a sibling subdomain from overwriting it.

### 7.5 Lifecycle rules

- **Sign-in rotates the session.** The old row is deleted and a new ID and CSRF token issued, which prevents session fixation. `data` is kept only when the old session was anonymous (no `user`, no `pending_identity`); when one account replaces another, `data` starts empty.
- **Sign-out destroys** the stored session and clears the cookie.
- **Rejecting or revoking** an account deletes every session of that account through `delete_for_user`, so the user is signed out at once.
- **Timeouts**: idle limit from `idle_timeout_minutes`, hard limit from `absolute_timeout_hours`.
- **Size**: `data` should hold IDs and small values only. A warning is logged when a session's JSON exceeds 16 KB.
- **No provider tokens in the session**: Google access, refresh and ID tokens are discarded after sign-in.
- **Schema changes**: stored sessions that no longer validate after a deploy are dropped and their users sign in again. Unknown stored fields are ignored.

## 8. LLD: authentication and access approval

Signing in proves who a user is; approval decides whether they get in. Google sign-in is the first `AuthProvider`. Every new account starts as an access request that an admin approves by hand, and this approval step works the same for any future provider.

### 8.1 Provider interface

```python
# rhcframe/auth/base.py  (sketch)
class AuthProvider(ABC):
    id: str                       # from config, e.g. "google"
    display_name: str             # shown on the sign-in page

    def __init__(self, provider_id: str, settings: dict[str, Any], redirect_uri: str) -> None: ...

    @abstractmethod
    async def begin_login(self, ctx: RequestContext, return_to: str) -> Response:
        """Store flow state in ctx.session.auth_flows and redirect to the identity provider."""

    @abstractmethod
    async def complete_login(self, ctx: RequestContext) -> tuple[UserIdentity, str]:
        """Validate the callback. Return the verified identity and the flow's return_to,
        or raise AuthenticationFailed / LoginCancelled."""

    async def logout(self, ctx: RequestContext) -> Response | None:
        """Optional provider-side sign-out; None = local sign-out only."""
```

`AuthRegistry` loads providers from `auth.providers` at startup: `module:Class`, contract check, one instance each. For each provider it creates two built-in RHCs, `rhc.auth.<id>.login` and `rhc.auth.<id>.callback`.

The redirect URI is always built from config, never from the request's `Host` header: `{app.base_url}{dispatch_prefix}/rhc.auth.<id>.callback`. For Google, register `https://<host>/rhc/rhc.auth.google.callback` in Google Cloud Console.

### 8.2 Google provider

`GoogleOIDCProvider` implements the OpenID Connect authorization-code flow with PKCE. Flow state lives in the framework session, not in a separate cookie session.

Settings: `client_id`, `client_secret`, optional `issuer` (default `https://accounts.google.com`), optional `scopes` (default `openid email profile`).

Outbound HTTP goes through one `httpx.AsyncClient` created by a factory the provider accepts as an optional constructor argument, so tests inject `httpx.MockTransport`. Timeout is 10 seconds per call. The discovery document is fetched on first use and cached for 24 hours; the JWKS is cached for 1 hour and re-fetched once when a token names an unknown key ID. Nothing is fetched at startup, so the server starts without network access.

**`begin_login`:**

1. Create `state` and `nonce` (`secrets.token_urlsafe(32)`) and a PKCE `code_verifier` (`secrets.token_urlsafe(64)`), with the `S256` challenge.
2. Drop entries of `session.auth_flows` older than 10 minutes, keep at most the 4 newest, then add `auth_flows[state]`. Several tabs can therefore sign in at once.
3. Redirect (302) to the authorization endpoint with `response_type=code`, `client_id`, `redirect_uri`, `scope`, `state`, `nonce`, `code_challenge`, `code_challenge_method=S256` and `prompt=select_account`.

**`complete_login`:**

1. If the callback carries `error` (for example `access_denied`), raise `LoginCancelled`.
2. Pop `auth_flows[state]`. A missing or expired entry raises `AuthenticationFailed`. State is single-use.
3. Exchange `code` plus `code_verifier` at the token endpoint (Authlib `AsyncOAuth2Client`).
4. Verify the ID token with `joserfc`: signature against the JWKS; algorithm `RS256` only; `iss` equal to `https://accounts.google.com` or `accounts.google.com`; `aud` equal to `client_id`; `exp` and `iat` with 60 seconds of leeway; `nonce` equal to the stored nonce. Any failure raises `AuthenticationFailed`.
5. Require `email_verified` to be true; otherwise raise `AuthenticationFailed`.
6. Return `UserIdentity(provider=self.id, subject=sub, email=email.lower(), email_verified=True, name=…, picture_url=…)` and the flow's `return_to`. Discard all tokens.

### 8.3 Sign-in and approval flow

1. An anonymous browser asks for a protected page. The guard redirects to the sign-in page, `/rhc/rhc.auth.signin?return_to=<path and query>`. `return_to` is added only for GET requests.
2. The user picks Google. `rhc.auth.google.login` validates `return_to` and calls `begin_login`.
3. Google redirects back to `/rhc/rhc.auth.google.callback?code=…&state=…`.
4. The callback RHC calls `complete_login`.
   - `LoginCancelled`: flash "Sign-in cancelled" and redirect to the sign-in page.
   - `AuthenticationFailed`: a 401 error page with a link to the sign-in page.
5. On success the callback rotates the session (section 7.5), refreshes `email` and `name` on an existing access record, then applies the first matching rule:

   | Condition | Result |
   | --- | --- |
   | Identity is a config admin (section 8.4) | Record created or set to approved, decided by `config`. `session.user` set. Go to `return_to` |
   | Record is approved | `session.user` set, `last_login_at` updated. Go to `return_to` |
   | No record, and the pending count is below `auth.max_pending_requests` | Pending record created, `session.pending_identity` and `session.return_to` set. Go to `rhc.auth.pending` |
   | No record, and the pending count is at the limit | No record, no identity in the session. Go to `rhc.auth.denied?reason=closed` |
   | Record is pending | `session.pending_identity` and `session.return_to` set. Go to `rhc.auth.pending` |
   | Record is rejected or revoked | No identity in the session. Go to `rhc.auth.denied` |

6. An admin opens the access page, `rhc.admin.access`, and approves or rejects the request, with an optional note.
7. The pending page re-checks the record on each visit:
   - **approved**: rotate the session, move `pending_identity` to `user`, and go to `session.return_to` (or home);
   - **rejected or revoked**: clear `pending_identity` and go to `rhc.auth.denied`;
   - **still pending**: show the "request sent" page;
   - **no `pending_identity`**: go to home if signed in, otherwise to the sign-in page.

**`return_to` validation** (`security/redirects.py`, `safe_return_to(value) -> str`): accept the value only if it starts with a single `/`, its second character is neither `/` nor `\`, it contains no control characters, and parsing it gives an empty scheme and host. Anything else is replaced by `/`. This prevents open redirects.

### 8.4 Admins

An identity is a **config admin** when all of these hold:

- its `provider` is listed in `auth.admin_providers`;
- `email_verified` is true;
- its lower-cased `email` is in `auth.admins`.

`ctx.is_admin` is this test applied to `session.user` on every request. Consequences:

- Admins skip Pending and are approved at their first sign-in.
- Because `auth.admins` is read at startup, adding or removing an admin needs a restart.
- An account whose email leaves `auth.admins` loses admin rights at the restart but **stays an approved user** until an admin revokes it. At startup the framework logs a warning listing every record decided by `config` whose email is no longer in `auth.admins`, and the admin page marks those accounts "former config admin".

### 8.5 Access records

The framework keeps one access record per account in the `AccessStore` (SQLite by default, in `var/framework.db`). Records are keyed by `provider:subject`, not email, because an email address can change.

```python
# rhcframe/auth/access/models.py  (sketch)
class AccessStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"

class AccessRecord(BaseModel):
    user_key: str                   # "google:104387..."
    provider: str
    subject: str
    email: str | None
    name: str | None
    status: AccessStatus
    requested_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None   # admin email, or "config" for listed admins
    note: str | None = None         # admin's reason, shown on the admin page only
    last_login_at: datetime | None = None

class AccessEvent(BaseModel):       # append-only audit trail
    user_key: str
    action: Literal["request", "approve", "reject", "revoke", "config_approve"]
    from_status: AccessStatus | None
    to_status: AccessStatus
    actor: str                      # admin email, "config", or the user's own key for "request"
    note: str | None
    at: datetime

# rhcframe/auth/access/store.py  (sketch)
class AccessStore(ABC):
    async def get(self, user_key: str) -> AccessRecord | None: ...
    async def create_request(self, identity: UserIdentity) -> AccessRecord: ...
    async def approve_from_config(self, identity: UserIdentity) -> AccessRecord: ...
    async def set_status(self, user_key: str, status: AccessStatus,
                         actor: str, note: str | None) -> AccessRecord: ...
    async def update_profile(self, user_key: str, email: str | None, name: str | None) -> None: ...
    async def touch_login(self, user_key: str) -> None: ...
    async def list(self, status: AccessStatus | None = None) -> list[AccessRecord]: ...
    async def count(self, status: AccessStatus) -> int: ...
    async def events(self, user_key: str) -> list[AccessEvent]: ...
```

Every method that changes `status` writes the record and its `access_events` row in one transaction.

**Diagram: account access states and the admin actions between them**

```mermaid
stateDiagram-v2
  [*] --> Pending: first sign-in (identity verified), request created
  Pending --> Approved: admin approves
  Pending --> Rejected: admin rejects
  Approved --> Revoked: admin revokes (all sessions deleted)
  Revoked --> Approved: admin re-approves
  Rejected --> Approved: admin re-approves
  note right of Approved: only state that can use the app
```

**Allowed admin actions** (`rhc.admin.access.decide`):

| Action | From | To | Side effect |
| --- | --- | --- | --- |
| `approve` | pending, rejected, revoked | approved | none |
| `reject` | pending | rejected | delete the account's sessions |
| `revoke` | approved | revoked | delete the account's sessions |

Any other combination returns 409 `conflict`. A reject or revoke aimed at a current config admin returns 409 with the message "managed in configuration", because the next sign-in would re-approve it; remove the email from `auth.admins` first. An unknown `user_key` returns 404.

### 8.6 Built-in RHCs

Applications can restyle these pages by placing a template with the same name (under `rhc/`) in their own `templates/` folder.

| RHC ID | Method | Access | Kind | Does |
| --- | --- | --- | --- | --- |
| `rhc.auth.signin` | GET | public | page | Sign-in page listing enabled providers; a signed-in user is sent home |
| `rhc.auth.<id>.login` | GET | public | api | Starts sign-in with that provider |
| `rhc.auth.<id>.callback` | GET | public | api | Completes sign-in and applies the rules of section 8.3 |
| `rhc.auth.pending` | GET | public | page | "Request sent" page; re-checks approval on each visit |
| `rhc.auth.denied` | GET | public | page | Access-denied page; `reason=closed` shows "requests closed" |
| `rhc.auth.logout` | POST | optional | api | Destroys the session; redirects to the sign-in page |
| `rhc.auth.me` | GET | optional | api | Returns `{email, name, picture_url, is_admin}` or `null` |
| `rhc.admin.access` | GET | admin | page | Lists accounts by status, pending first, with each account's events |
| `rhc.admin.access.decide` | POST | admin | api | Applies `approve`, `reject` or `revoke` to one `user_key`, with an optional note (500 characters at most); flashes the result and redirects to `rhc.admin.access` |
| `rhc.admin.reload` | GET, POST | admin | page | Shows the registry generation, last reload result and any "restart required" notice; POST starts a reload |
| `rhc.docs` | GET | admin (public in dev) | page | API documentation page for the current generation |
| `rhc.openapi` | GET | admin (public in dev) | api | The OpenAPI document as JSON |
| `rhc.health` | GET | public | api | Runs `SELECT 1` on the database and returns `{status, generation}` |

The callback is a GET that changes state; this is inherent in the OAuth redirect and is protected by `state`, `nonce` and PKCE instead of the CSRF token.

### 8.7 User resolution and guard

**`AuthRegistry.resolve(session)`**, called by the dispatcher for every request:

1. If `session.user` is set, look up its record in the access cache. If the record is missing or not approved, clear `session.user` (the request continues as anonymous).
2. `ctx.user = session.user`; `ctx.is_admin` per section 8.4.

The access cache holds every access record in memory. It is loaded at startup and written through on every change. With one process (enforced by the lock file, section 10.4) the cache is always current.

**`AuthGuard.check(entry, ctx)`** applies the entry's access level:

| Access | Anonymous | Pending | Approved user | Admin |
| --- | --- | --- | --- | --- |
| `public` | allowed | allowed | allowed | allowed |
| `optional` | allowed; `ctx.user` is `None` | allowed; `ctx.user` is `None` | allowed | allowed |
| `authenticated` | Page: redirect to sign-in. API: 401 `auth_required` | Page: redirect to `rhc.auth.pending`. API: 403 `approval_pending` | allowed | allowed |
| `admin` | as `authenticated` | as `authenticated` | 403 `forbidden` | allowed |

"Pending" means `session.pending_identity` is set and `session.user` is not. "Page" and "API" follow the entry's `kind`.

### 8.8 Adding a new sign-in mechanism later

1. Write a class implementing `AuthProvider` in any importable module.
2. Add it to `auth.providers` in `app.yaml` with its settings, and restart.
3. The framework registers `rhc.auth.<id>.login` and `rhc.auth.<id>.callback`, and the sign-in page lists the provider. Approval applies unchanged, because records are keyed by `provider:subject`.
4. The new provider's users cannot become admins unless its ID is added to `auth.admin_providers`. Do that only for a provider whose email verification is trusted as much as Google's.

## 9. LLD: app assembly, errors, frontend, services and logging

Every request takes the same path, so logging, security and error format are identical across RHCs.

### 9.1 Middleware and pipeline order

ASGI middleware, outermost first. All are pure ASGI classes.

1. **RequestIdMiddleware**: takes `X-Request-ID` if it matches `^[A-Za-z0-9-]{8,64}$`, otherwise creates a UUID4; binds it to the logging context; echoes it in the response header; writes one log line per request when the response completes.
2. **SessionMiddleware**: loads the session before the app and saves it when the response starts (section 7.4).
3. **Application middleware**: classes listed under `middleware:` in `app.yaml`, in order. They run inside the session layer, so they can read `request.state.session`. They must not read the request body.

Then the router calls the **Dispatcher**, whose steps are fixed (section 6.6): lookup, method, user, guard, body, CSRF, validation, `before`, `handle`, `after`, result, with one error path around all of them.

Exceptions raised inside ASGI middleware never reach FastAPI's exception handlers. For that reason the framework's middleware raises nothing: every check that can fail lives in the dispatcher.

### 9.2 App factory and lifespan

```python
# rhcframe/app_factory.py  (sketch)
def create_app(config_path: str | Path) -> FastAPI:
    config_path = Path(config_path).resolve()
    app_root = config_path.parent
    add_to_sys_path(app_root)
    config = load_config(config_path)                  # section 6.4, steps 1-4; errors stop startup
    services = ServiceContainer()
    call_services_hook(config.app.services, services, config)   # e.g. services:register
    stores = open_stores(config, app_root)             # no I/O yet; opened in lifespan
    sessions = SessionManager(config.session, stores.session)
    auth = AuthRegistry.from_config(config, stores.access, sessions)
    reloader = Reloader(config_path, config, builtins=builtin_entries(config, auth, stores))
    reloader.build_initial()                           # steps 5-9; imports only; errors stop startup

    app = FastAPI(title=config.app.name, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=make_lifespan(config, reloader, services, stores, auth))
    install_middleware(app, config, sessions)          # order of section 9.1
    install_fallback_handlers(app)                     # 404/405 for paths outside the dispatcher
    app.add_api_route(config.app.dispatch_prefix + "/{rhc_id}",
                      Dispatcher(config, reloader, auth, sessions, services),
                      methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    app.add_api_route("/", redirect_to_home(config), methods=["GET"])
    if config.app.environment != "production":
        mount_static(app, config.app)                  # NGINX serves /static in production
    return app
```

`create_app` is synchronous and does no network or database I/O. It imports and validates everything, so a broken config or RHC stops the process before it listens.

**Lifespan startup**, in order: take the lock file (section 10.4); open the stores and run migrations; load the access cache and log the "former config admin" warning; start services (`startup` hooks); call `on_startup()` on built-in and user RHCs; install the `SIGHUP` handler; start the session purge task; start the file watcher when `hot_reload` is `watch`. Any failure aborts startup.

**Lifespan shutdown**, in reverse: stop the watcher and purge task; wait up to 30 seconds for in-flight requests; `on_shutdown()` on RHCs; stop services; close the stores; release the lock.

### 9.3 Error model

RHCs raise typed exceptions; `render_error` turns them into responses.

```python
# rhcframe/errors/exceptions.py  (sketch)
class RHCError(Exception):
    status_code: ClassVar[int] = 500
    code: ClassVar[str] = "internal_error"

    def __init__(self, message: str | None = None, *,
                 details: list[dict[str, Any]] | None = None,
                 headers: dict[str, str] | None = None) -> None: ...
```

| Exception | HTTP status | Code |
| --- | --- | --- |
| `BadRequest` (malformed JSON, JSON that is not an object) | 400 | `bad_request` |
| `AuthenticationRequired` | 401, or redirect to sign-in for pages | `auth_required` |
| `AuthenticationFailed` | 401 | `auth_failed` |
| `PermissionDenied` | 403 | `forbidden` |
| `ApprovalPending` | 403, or redirect to the pending page for pages | `approval_pending` |
| `CsrfFailed` | 403 | `csrf_failed` |
| `NotFound` (also an unknown or disabled RHC ID) | 404 | `not_found` |
| `MethodNotAllowed` | 405, with an `Allow` header | `method_not_allowed` |
| `Conflict` | 409 | `conflict` |
| `PayloadTooLarge` | 413 | `payload_too_large` |
| `UnsupportedMediaType` | 415 | `unsupported_media_type` |
| `ValidationFailed` (also Pydantic errors) | 422 | `validation_error` |
| `HandlerTimeout` (the framework's time limit) | 504 | `timeout` |
| Any other exception | 500, details only in logs | `internal_error` |

**Format.** The response is HTML when the entry is a page, or the request was a form post (`ctx.is_form_post`), or no entry was found and the `Accept` header includes `text/html`. Otherwise it is the JSON envelope:

```json
{
  "error": {
    "code": "validation_error",
    "message": "quantity must be greater than 0",
    "request_id": "6f1c2b9e-0d4f-4b55-9a39-0c3d7d2a1e11",
    "details": [{"field": "quantity", "issue": "greater_than", "message": "Input should be greater than 0"}]
  }
}
```

HTML errors render `rhc/error.html` with `status`, `code`, `message` and `request_id`. A 500 never shows exception text to the client.

### 9.4 Frontend (Jinja2 and plain JavaScript)

- **Template environment**: `autoescape` on for `.html`; `StrictUndefined`; a `ChoiceLoader` that looks in the app's `templates/` first and the framework's built-in templates second, which is how apps restyle built-in pages.
- **Base template** `rhc/base.html` puts three tags in `<head>`, which `rhc.js` reads: `<meta name="rhc-csrf" content="{{ csrf_token }}">`, `<meta name="rhc-prefix" content="/rhc">` (the configured prefix) and `<meta name="rhc-signin" content="{{ url_for('rhc.auth.signin') }}">`.
- **No inline scripts or styles.** The default Content-Security-Policy (section 10.1) allows scripts only from the site itself. Page data reaches scripts through `data-` attributes.
- **Plain forms** post to their own page RHC, for example `action="{{ url_for('orders.new.page') }}"`, with a hidden `csrf_token` field. No JavaScript is needed.
- **`rhc.js`** exports `rhc.call(rhcId, data, {method = "POST"})`. It sends JSON to `{prefix}/{rhcId}` with the `X-CSRF-Token` header and `credentials: "same-origin"`, and returns the parsed JSON. On an error envelope it throws `RhcError` with `code`, `message`, `details`, `requestId` and `status`. Before throwing it navigates to the sign-in page (with `return_to` set to the current path and query) on `auth_required`, and to the pending page on `approval_pending`.
- **Static files** live in `static/` and are served by NGINX at `/static`. In dev, the framework serves them itself.

```html
<!-- templates/orders/new.html -->
{% extends "rhc/base.html" %}
{% block content %}
<form id="order-form" method="post" action="{{ url_for('orders.new.page') }}"
      data-view-url="{{ url_for('orders.view.page') }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
  <input name="product_id" required value="{{ form_values.product_id if form_values else '' }}">
  <input name="quantity" type="number" min="1" required>
  {% for e in form_errors or [] %}<p class="error">{{ e.field }}: {{ e.message }}</p>{% endfor %}
  <button>Place order</button>
</form>
<script type="module" src="/static/orders_new.js"></script>
{% endblock %}
```

```javascript
// static/orders_new.js — optional enhancement; the form works without it
import { rhc } from "/static/rhc.js";

const form = document.getElementById("order-form");
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = Object.fromEntries(new FormData(form));
  delete body.csrf_token;
  body.quantity = Number(body.quantity);
  const result = await rhc.call("orders.create", body);
  window.location = form.dataset.viewUrl + "?order_id=" + encodeURIComponent(result.order_id);
});
```

### 9.5 Services

```python
# rhcframe/services.py  (sketch)
class ServiceContainer:
    def register(self, name: str, service: Any, *,
                 startup: Callable[[], Awaitable[None]] | None = None,
                 shutdown: Callable[[], Awaitable[None]] | None = None) -> None: ...
    def get(self, name: str) -> Any: ...      # unknown name raises LookupError (a 500, logged)
```

```python
# my_app/services.py
def register(container: ServiceContainer, config: FrameworkConfig) -> None:
    orders = OrderService(dsn=os.environ["ORDERS_DSN"])
    container.register("orders", orders, startup=orders.connect, shutdown=orders.close)
```

`app.services` names this function as `module:function`. RHCs call `ctx.services.get("orders")`; tests register fakes under the same name. Being storage-neutral, the framework never opens the application's database itself.

### 9.6 Logging

- Logs are structured JSON, one object per line, written to standard output (journald in production).
- Every request produces one summary line with `request_id`, `rhc_id`, `method`, `path` (without the query string), `status`, `duration_ms`, `user_key` and `generation`. Lines written through `ctx.logger` carry `request_id` and `rhc_id`.
- Never logged: query strings (the OAuth callback carries `code` and `state` there), request and response bodies, cookies, tokens, session IDs, CSRF tokens, secret config values.
- Uvicorn's access log is switched off (`--no-access-log`), because it prints the full request line including the query string. NGINX logs `$uri`, not `$request_uri` (section 10.4).
- Unhandled exceptions are logged with a stack trace and the request ID.

## 10. Security, testing, deployment and extension

### 10.1 Security controls

| Threat | Control |
| --- | --- |
| Unknown Google accounts getting in | Manual approval of every account; approval re-checked on every request |
| Access-request flooding | `auth.max_pending_requests` cap; NGINX `limit_req` on `/rhc/rhc.auth.` |
| A removed user keeping access | Rejecting or revoking deletes all of that account's sessions at once; deleted sessions cannot be written back |
| Admin takeover | Admins only from `auth.admins` in config, matched on a verified email from a provider in `auth.admin_providers` |
| Session theft or tampering | Opaque 256-bit IDs, stored hashed; signed `__Host-` cookie, `HttpOnly`, `Secure`, `SameSite=Lax`; server-side data |
| Session fixation | ID and CSRF token rotated at sign-in; old session deleted; `data` not carried between accounts |
| Session-table flooding | Anonymous sessions stored only when changed or when a page is rendered; purge every 10 minutes |
| CSRF | Per-session token required on every unsafe method, compared in constant time; GET handlers must not change state |
| OAuth interception or replay | Single-use `state` with a 10-minute life, `nonce` and PKCE; full ID-token validation; redirect URI built from config |
| Open redirect after sign-in | `safe_return_to()` (section 8.3) |
| Cross-site scripting and clickjacking | Jinja2 autoescape; default headers on every dispatcher response (below) |
| Loading arbitrary code | Only config-listed RHCs load; resolved locations must stay inside `handler_root`; YAML via `safe_load`; the service user can write only to `var/` |
| Config injection | `${VAR}` substituted after YAML parsing, in string values only |
| Secret leakage | Secrets only in a root-readable environment file; `SecretStr` in config; query strings, cookies and tokens never logged |
| Forgotten access setting | `auth.default_access` is `authenticated` or `admin`, never `public`; `environment` defaults to `production` |
| Second process corrupting state | Exclusive lock file in `data_dir` |

**Default response headers**, set by the dispatcher on every response unless the RHC set the same header:

```text
Content-Security-Policy: default-src 'self'; img-src 'self' data: https://lh3.googleusercontent.com; frame-ancestors 'none'; base-uri 'self'; form-action 'self'
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
Cache-Control: no-store
```

`Strict-Transport-Security` is added by NGINX.

### 10.2 Testing

- **Unit tests per RHC**: build a `RequestContext` with `rhcframe.testing.make_context(user=…, services=…, method=…, form_data=…)` and call `handle()` directly.
- **Integration tests**: `rhcframe.testing.TestApp(config_path, overrides={…})` wraps FastAPI's `TestClient`. It forces `environment: test`, memory stores for sessions and access records, no lock file, and `hot_reload: manual`. It replaces every configured provider with `FakeAuthProvider`, so `client.login_as(email, approved=True, admin=False)` needs no network. `admin=True` adds the email to `auth.admins` for that test app.
- **CSRF in tests**: `client.csrf_token` returns the current session's token; `client.post_rhc(rhc_id, json=…)` adds the header.
- **Approval tests**: built-in fixtures cover the pending, approved, rejected and revoked paths, the pending cap, and the refused transitions.
- **Google provider tests**: a local RSA key signs test ID tokens; `httpx.MockTransport` serves discovery, JWKS and token responses. Each failing claim of AC-FR-07.2 has its own test.
- **Reload tests**: `TestApp.reload()` runs a reload in-process and returns its report, so tests can check that a broken RHC file leaves the previous version serving and that `sys.modules` is restored.
- **Session tests**: the in-flight delete case (AC-NFR-07.3) and the no-row case (AC-NFR-07.4) each have a test against both stores.
- **Config tests**: `rhc check` in CI catches duplicate IDs, bad locations and missing environment variables.

Each acceptance criterion in section 2.3 maps to at least one test named after its ID, for example `test_ac_fr_05_4_inflight_request_finishes_on_old_code`.

### 10.3 Command line

| Command | Does |
| --- | --- |
| `rhc new-app <dir>` | Creates the application skeleton of section 4.2 |
| `rhc new-rhc <module> <id> [--page]` | Adds an RHC file and its entry in that module's `rhcs.yaml` |
| `rhc check [app.yaml]` | Runs the load algorithm without serving; exit code 1 and a list of errors on failure |
| `rhc run [app.yaml] [--dev]` | Starts Uvicorn with one worker and no access log; `--dev` sets `APP_ENV=dev` |
| `rhc reload [app.yaml]` | Reads the PID from the lock file and sends `SIGHUP` |

### 10.4 Deployment on one machine

NGINX terminates TLS, serves static files and forwards everything else to one Uvicorn process on localhost. systemd keeps the process running.

**Single-process lock.** At startup the process opens `var/rhcframe.lock`, takes `fcntl.flock(LOCK_EX | LOCK_NB)`, writes its PID, and holds the lock until exit. If the lock is taken, startup fails with an error naming the file. This also gives `rhc reload` the PID.

**File ownership.** Application files are owned by a deploy user and readable by the service user. The service user can write only to `var/`.

systemd reads `#` as a comment only at the start of a line, so the unit file below has no trailing comments.

```ini
# /etc/systemd/system/order-portal.service
[Unit]
Description=Order portal (RHC Framework)
After=network.target

[Service]
User=orderportal
Group=orderportal
WorkingDirectory=/srv/order-portal
# The env file sets APP_ENV, APP_BASE_URL, SESSION_SECRET, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET.
# It is owned by root with mode 0600.
EnvironmentFile=/etc/order-portal/env
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/srv/order-portal/.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 \
          --workers 1 --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-access-log
# SIGHUP is handled by the framework: hot reload, no restart.
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/srv/order-portal/var

[Install]
WantedBy=multi-user.target
```

```nginx
# /etc/nginx/sites-available/order-portal   (included inside the http block)
limit_req_zone $binary_remote_addr zone=rhc_auth:10m rate=5r/s;

# $uri carries no query string, so OAuth codes never reach the access log.
log_format rhc_noargs '$remote_addr [$time_local] "$request_method $uri" '
                      '$status $body_bytes_sent $request_time $request_id';

server {
    listen 443 ssl;
    http2 on;
    server_name orders.example.com;
    ssl_certificate     /etc/letsencrypt/live/orders.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/orders.example.com/privkey.pem;
    client_max_body_size 10m;
    access_log /var/log/nginx/order-portal.access.log rhc_noargs;

    add_header Strict-Transport-Security "max-age=31536000" always;

    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Request-ID $request_id;
    proxy_read_timeout 60s;

    location /static/ {
        alias /srv/order-portal/static/;
        expires 7d;
    }

    location /rhc/rhc.auth. {
        limit_req zone=rhc_auth burst=10 nodelay;
        proxy_pass http://127.0.0.1:8000;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
    }
}

server {
    listen 80;
    server_name orders.example.com;
    return 301 https://$host$request_uri;
}
```

- `http2 on;` needs NGINX 1.25.1 or later; on older versions write `listen 443 ssl http2;` instead.
- If `app.dispatch_prefix` is changed from `/rhc`, change the `location /rhc/rhc.auth.` line to match.
- Uvicorn's own `--reload` stays off in production; the framework's reloader handles RHC changes, and `systemctl reload order-portal` triggers it.
- `var/framework.db` holds sessions and access records. Back it up nightly with SQLite's online `.backup` command. Backups hold names and email addresses; store them accordingly.
- Monitoring polls `/rhc/rhc.health`.
- Logs go to journald.

### 10.5 Extension points

| To add | Implement | Register in `app.yaml` |
| --- | --- | --- |
| A request type | `BaseRHC` or `HtmlRHC` subclass | entry in a module `rhcs.yaml` (hot reload) |
| A sign-in mechanism | `AuthProvider` | `auth.providers` |
| Access record storage | `AccessStore` | `auth.access_store.class` |
| Session storage | `SessionStore` | `session.store.class` |
| Session fields | `Session` subclass | `session.model` |
| Application services | a `register(container, config)` function | `app.services` |
| Cross-cutting behaviour | pure ASGI middleware | `middleware:` |
| Roles (future) | a `roles` field on entries and a role check in `AuthGuard` | per-entry `roles:` |

## 11. Delivery phases

Each phase ends when its listed acceptance criteria pass in the test suite. The access guard and the testing kit exist from phase 1, so no phase ever serves a protected RHC unguarded.

| Phase | Build | Exit criteria |
| --- | --- | --- |
| 1. Core | Config models and loader with includes; RHC loader, registry and dispatcher (all steps of section 6.6); `RequestContext`; error model; `SessionMiddleware` and `SessionManager` with the memory store; CSRF; `AuthGuard` and `AuthRegistry` with `FakeAuthProvider` and the memory access store; `testing` kit; `rhc check`; JSON logging | FR-01, FR-02, FR-03, FR-04, FR-06, FR-14; NFR-01, NFR-05, NFR-06, NFR-08, NFR-11, NFR-12; AC-NFR-07.1, AC-NFR-07.4, AC-NFR-09.1 |
| 2. Hot reload | `Reloader`: snapshot and restore of modules, build, swap, background drain; file watcher; `SIGHUP` handler and lock file; `rhc.admin.reload`; `rhc reload` | FR-05; NFR-09; AC-NFR-03.2 |
| 3. Persistence and auth | `SQLiteDatabase` with migrations; SQLite session and access stores; `GoogleOIDCProvider`; sign-in, callback, pending, denied, logout and me RHCs; admin access page and decide RHC; audit events; pending cap | FR-07, FR-08, FR-09, FR-10, FR-11, FR-12; NFR-07, NFR-10 |
| 4. Web and operations | `HtmlRHC` form handling, template environment and base template, `rhc.js`; default headers; `rhc.docs`, `rhc.openapi`, `rhc.health`; systemd and NGINX templates; CLI scaffolding (`new-app`, `new-rhc`, `run`); load test | FR-13; NFR-02, NFR-03, NFR-04 |

Minimal page rendering (`ctx.render` and the built-in error and sign-in templates) is needed from phase 1; phase 4 completes the web layer.

## Appendix A. Review log

Findings from the review of revision 1 (2026-12-10) and where each is fixed. Severity: **High** = security hole, outage or data loss as written; **Medium** = wrong or missing behaviour an implementer would hit; **Low** = hardening or clarity.

| ID | Sev. | Finding in revision 1 | Fix | Section |
| --- | --- | --- | --- | --- |
| R-01 | High | `rhc reload` and `ExecReload` send `SIGHUP`, but a single Uvicorn process installs no handler for it, so the signal ends the server. systemd counts `SIGHUP` as a clean exit, so `Restart=on-failure` would not bring it back | Framework installs its own `SIGHUP` handler in the lifespan; PID comes from a lock file | 6.7, 9.2, 10.4 |
| R-02 | High | The systemd unit had trailing comments on `EnvironmentFile=` and `ExecReload=`. systemd treats them as part of the value, so the service would not start and reload would fail | Comments moved to their own lines | 10.4 |
| R-03 | High | `environment: ${APP_ENV:dev}` made dev mode the default. A missing variable would drop the `Secure` cookie flag and open the docs | Default is `production`; HTTPS `base_url` required in production; `Secure` follows the `base_url` scheme | 6.1 |
| R-04 | High | The store's `save` was an upsert. A request in flight during sign-out, revoke or rotation would write the deleted session back | Store split into `create` and `update`; `update` never creates; middleware clears the cookie | 7.3, 7.4 |
| R-05 | High | Every request, including health checks and crawlers, created and stored a session | Anonymous sessions stored only when changed, rotated or used to render a page | 7.4 |
| R-06 | High | Authlib's Starlette client keeps flow state in `request.session`, which this framework does not provide; and `authlib.jose` is deprecated | Flow state in `Session.auth_flows`; Authlib's HTTPX client for the exchange; `joserfc` for token checks | 8.2, 3.3 |
| R-07 | High | Admin rights matched a verified email from any provider. A later provider with weaker email checks could mint an admin. Matching was case-sensitive | `auth.admin_providers` (default `google`); lower-cased comparison | 8.4 |
| R-08 | High | Reload purged `sys.modules` before building. A failed build left the running generation with a purged or mixed module table. New files could be missed without `invalidate_caches()` | Snapshot, build, restore on failure; caches invalidated | 6.4, 6.7 |
| R-09 | High | The reload call waited for old requests to drain. The admin's own Reload request is one of them, so it waited on itself for 30 seconds | Reload returns after the swap; drain runs in a background task | 6.7 |
| R-10 | High | CSRF and authentication were middleware. Errors raised there bypass FastAPI's exception handlers; unhandled 500s were produced outside the request-ID and session layers; the body was parsed for anonymous callers before the guard ran | User resolution, guard, CSRF and error mapping are dispatcher steps; one error path inside both middleware layers; guard before body | 3, 6.6, 9.1 |
| R-11 | High | The OAuth callback's `code` and `state` sit in the query string, which Uvicorn's and NGINX's access logs print | Uvicorn access log off; app logs path only; NGINX logs `$uri` | 9.6, 10.4 |
| R-12 | High | `${VAR}` substitution on raw YAML text let an environment value change the config structure | Substitution after parsing, string values only | 6.4 |
| R-13 | Medium | The dispatcher sketch read `entry.config.methods`, which is `None` when defaulted; same for `access` | `RegistryEntry` holds resolved `methods`, `access`, `timeout_seconds` and `kind` | 6.5, 6.6 |
| R-14 | Medium | `HtmlRHC` had no defined way to receive a form POST or show form errors. Three places listed three different sets of template variables | `form_model`, `post()`, 422 re-render; one variable list | 5.2, 2.3 |
| R-15 | Medium | The `csrf_token` form field was merged into the payload, so a strict request model would reject every plain form | Field removed after the check | 6.6 |
| R-16 | Medium | Any `TimeoutError` became 504 (on Python 3.11+ it is the same class as `asyncio.TimeoutError`); `before` was outside the limit; a failing `after` turned a completed action into a 500; limits above NGINX's 60 s were allowed | `asyncio.timeout` with `expired()` check; `before` inside; `after` errors logged; limit capped at 55 s | 5.1, 6.3, 6.6 |
| R-17 | Medium | `create_app` is synchronous but had to call async `on_startup`; `services.py` was never wired in; FastAPI's own docs were left on; the config path was relative to the working directory | Imports in `create_app`, hooks in lifespan; `app.services` hook; FastAPI docs off; path resolved from `main.py` | 9.2, 6.1 |
| R-18 | Medium | The access-denied page and `rhc.health` were used but not listed as built-ins; `/docs` was a second route outside the dispatcher | `rhc.auth.denied`, `rhc.health`, `rhc.docs`, `rhc.openapi` added to the table | 8.6 |
| R-19 | Medium | The template example linked to `orders.view.page`, which the config example did not define, so by the design's own rule the page would fail to render. It also used an inline script and an unencoded query value | Config and examples aligned; script moved to a static file; value encoded | 6.2, 9.4 |
| R-20 | Medium | Admin lifecycle gaps: revoking a config admin was undone at the next sign-in; an email removed from `auth.admins` stayed approved with no notice; invalid transitions were undefined; decisions overwrote history | Transition table with 409s; startup warning and admin-page marker; `access_events` audit table | 8.4, 8.5 |
| R-21 | Medium | Anyone with a Google account could create unlimited pending records | `auth.max_pending_requests` and a "requests closed" page | 8.3 |
| R-22 | Medium | Sign-in rotation always kept `data`, so one account's session data passed to the next account on the same browser | `data` kept only from an anonymous session | 7.5 |
| R-23 | Medium | One OAuth state per session broke sign-in from two tabs; state had no expiry; a pending user's `return_to` was lost | `auth_flows` keyed by state with a 10-minute life; `Session.return_to` | 7.1, 8.2, 8.3 |
| R-24 | Medium | `return_to` was "a relative path" with no test; `//host` and `/\host` pass a naive check | `safe_return_to()` specified | 8.3 |
| R-25 | Medium | The in-memory access cache and the atomic swap both assume one process, but nothing stopped a second | Exclusive lock file | 10.4 |
| R-26 | Medium | Hot-reload gaps: no way to avoid a half-copied deploy; shared `models/` went stale; new files and templates were not covered; "restart required" had no detection rule; built-ins and generation overlap were undefined | Modes `watch`/`manual`/`off`; `reload_also`; watcher scope; section diff; built-ins shared; coexistence rule | 6.7, 5.5 |
| R-27 | Medium | SQLite use was underspecified (threads, migrations, pragmas, file modes); custom stores were to be named in `type`, which also held `memory`/`sqlite`; tests had no access store without a file | `SQLiteDatabase` spec and schema; `type` or `class`; memory access store | 7.3, 6.3, 4.1 |
| R-28 | Medium | A pending user's JSON call got 401, which sends `rhc.js` round the sign-in loop. Error table lacked 400, 403 CSRF, 413 and 415 | `approval_pending`; table completed | 8.7, 9.3 |
| R-29 | Medium | `auth.default_access` could be set to `public`, defeating NFR-08 | Limited to `authenticated` or `admin` | 6.1 |
| R-30 | Medium | `limit_req` was listed as a control but absent from the NGINX config; no HSTS or content-security headers; Jinja2 autoescape unstated; authenticated pages cacheable | NGINX config completed; default headers; autoescape and `no-store` | 9.4, 10.1, 10.4 |
| R-31 | Medium | Phases 1 and 2 had no guard or CSRF, and the testing kit came last | Guard, CSRF and testing kit in phase 1; exit criteria per phase | 11 |
| R-32 | Medium | "Read-only app files" conflicted with a writable `var/` and with `.pyc` writing | Only `var/` writable; `PYTHONDONTWRITEBYTECODE=1`; systemd sandboxing | 10.4 |
| R-33 | Low | Session IDs were stored in clear, so database backups held them; cookie had no host lock; secret length unchecked | Hashed keys; `__Host-` prefix; 32-character minimum | 7.3, 7.4, 6.1 |
| R-34 | Low | AC-NFR-04.1 was not measurable | Concrete load and latency figures | 2.3 |
| R-35 | Low | `FlashMessage`, `AppConfig`, `SessionConfig`, `AuthConfig`, `ServiceContainer` and `RHCError` were named but not defined; `defaults` was an untyped dict | All defined; `ModuleDefaults` typed | 6.3, 7.1, 9.3, 9.5 |
| R-36 | Low | Query/body precedence, content types, body size and file uploads were undefined | Rules in dispatcher steps 5 and 7 | 6.6 |
| R-37 | Low | App middleware ran before the session layer and could not see the session | Runs inside it | 9.1 |
| R-38 | Low | `X-Request-ID` was accepted without validation (log injection) | Pattern check | 9.1 |
| R-39 | Low | Templates resolved `url_for` against the live registry; `rhc.auth.me` returned raw claims; `rhc.js` and NGINX hard-coded `/rhc` | `ctx.registry`; trimmed response; prefix meta tag and note | 5.3, 8.6, 9.4, 10.4 |
| R-40 | Low | No rule for stored sessions that fail validation after a deploy | Dropped; unknown fields ignored | 7.4, 7.5 |
| R-41 | Low | Nothing said GET handlers must not change state, though CSRF covers only unsafe methods | Rule 8 | 5.5 |

## Appendix B. Decisions for the product owner

These defaults were chosen by the design. Build to them unless the owner says otherwise.

| # | Decision | Default in this document | Alternative |
| --- | --- | --- | --- |
| B-1 | Hot-reload mode in production | `watch` (meets AC-FR-05.1 as written) | `manual`: reload once per deploy with `systemctl reload`; safer for multi-file deploys |
| B-2 | Account whose email is removed from `auth.admins` | Loses admin rights, stays an approved user, flagged on the admin page | Revoke automatically at startup |
| B-3 | Cap on pending access requests | 200 | Another number, or a domain allow-list for who may request |
| B-4 | Load target for NFR-04 | 50 sessions at 1 request per second, p95 under 300 ms | Owner's own figures |
| B-5 | Longest handler time limit | 55 seconds | Higher, with `proxy_read_timeout` raised to match |
| B-6 | Changing admins | Needs a restart, because the `auth` section is not hot-reloaded | Hot-reload `auth.admins` only |