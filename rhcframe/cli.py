"""Command line (section 10.3): rhc new-app | new-rhc | check | run | reload."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import sys
from pathlib import Path

import yaml

from .config.loader import load_config, substitute_env
from .errors import ConfigError
from .web.templates import FRAMEWORK_STATIC

DEFAULT_CONFIG = "app.yaml"


# -- new-app ---------------------------------------------------------------------------------------
APP_YAML = """\
app:
  name: {name}
  environment: ${{APP_ENV:production}}   # production | dev | test
  base_url: ${{APP_BASE_URL}}            # e.g. https://{name}.example.com
  handler_root: handlers               # all RHC code lives here; this tree is hot-reloaded
  reload_also: [models]                # more packages purged on each reload
  home_rhc: home.page                  # GET / redirects to this RHC
  dispatch_prefix: /rhc
  templates_dir: templates
  static_dir: static
  data_dir: var                        # SQLite file and lock file
  hot_reload: watch                    # watch | manual | off
  services: services:register
  max_body_bytes: 1048576

include:
  - handlers/**/rhcs.yaml

middleware: []

session:
  model: session:AppSession
  store: {{ type: sqlite }}
  cookie_name: rhc_sid
  secret_key: ${{SESSION_SECRET}}        # at least 32 characters
  idle_timeout_minutes: 30
  absolute_timeout_hours: 12

auth:
  default_access: authenticated        # authenticated | admin
  admins: []                           # Google-verified admin emails
  admin_providers: [google]
  max_pending_requests: 200
  access_store: {{ type: sqlite }}
  providers:
    - id: google
      class: rhcframe.auth.providers.google:GoogleOIDCProvider
      settings:
        client_id: ${{GOOGLE_CLIENT_ID}}
        client_secret: ${{GOOGLE_CLIENT_SECRET}}
"""

MAIN_PY = """\
from pathlib import Path

from rhcframe import create_app

app = create_app(Path(__file__).parent / "app.yaml")
"""

SESSION_PY = """\
from rhcframe import Session


class AppSession(Session):
    \"\"\"Typed application fields; saved and restored with the session.\"\"\"

    preferred_locale: str = "en"
"""

SERVICES_PY = """\
from rhcframe import ServiceContainer
from rhcframe.config import FrameworkConfig


def register(container: ServiceContainer, config: FrameworkConfig) -> None:
    \"\"\"Register application services (database, API clients). RHCs use ctx.services.get(name).\"\"\"
"""

HOME_RHCS_YAML = """\
defaults:
  access: authenticated

rhcs:
  - id: home.page
    location: home.py
    description: The home page
"""

HOME_PY = """\
from rhcframe import HtmlRHC


class HomePage(HtmlRHC):
    template = "home.html"

    async def get_context(self, ctx, payload):
        return {}
"""

HOME_HTML = """\
{% extends "rhc/base.html" %}
{% block content %}
<h1>Welcome to {{ app_name }}</h1>
<p>Signed in as {{ user.email }}.</p>
{% endblock %}
"""

TEST_HOME = """\
from pathlib import Path

from rhcframe.testing import TestApp

CONFIG = Path(__file__).parent.parent / "app.yaml"


def test_home_requires_sign_in():
    with TestApp(CONFIG) as client:
        response = client.get("/rhc/home.page", follow_redirects=False)
        assert response.status_code == 303
        client.login_as("someone@example.com")
        assert client.get("/rhc/home.page").status_code == 200
"""

ENV_EXAMPLE = """\
APP_ENV=dev
APP_BASE_URL=http://localhost:8000
SESSION_SECRET=change-me-to-a-long-random-string-of-48-chars
GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=your-client-secret
"""


def cmd_new_app(args: argparse.Namespace) -> int:
    target = Path(args.dir)
    if target.exists() and any(target.iterdir()):
        print(f"error: {target} exists and is not empty", file=sys.stderr)
        return 1
    name = re.sub(r"[^a-z0-9-]+", "-", target.resolve().name.lower()).strip("-") or "app"
    files = {
        "app.yaml": APP_YAML.format(name=name),
        "main.py": MAIN_PY,
        "session.py": SESSION_PY,
        "services.py": SERVICES_PY,
        "handlers/pages/rhcs.yaml": HOME_RHCS_YAML,
        "handlers/pages/home.py": HOME_PY,
        "templates/home.html": HOME_HTML,
        "tests/test_home.py": TEST_HOME,
        "models/__init__.py": "",
        "env.example": ENV_EXAMPLE,
        ".gitignore": "var/\n__pycache__/\n.env\n",
    }
    for rel, content in files.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (target / "static").mkdir(exist_ok=True)
    for asset in ("rhc.js", "rhc.css"):
        shutil.copy(FRAMEWORK_STATIC / asset, target / "static" / asset)
    (target / "var").mkdir(mode=0o700, exist_ok=True)
    print(f"Created {target}. Next: set the variables in env.example, then `rhc run {target / 'app.yaml'} --dev`.")
    return 0


# -- new-rhc ---------------------------------------------------------------------------------------
API_TEMPLATE = '''\
from pydantic import BaseModel

from rhcframe import BaseRHC


class {cls}Request(BaseModel):
    pass


class {cls}Response(BaseModel):
    ok: bool


class {cls}(BaseRHC[{cls}Request, {cls}Response]):
    request_model = {cls}Request
    response_model = {cls}Response

    async def handle(self, ctx, payload):
        return {cls}Response(ok=True)
'''

PAGE_TEMPLATE = '''\
from rhcframe import HtmlRHC


class {cls}(HtmlRHC):
    template = "{template}"

    async def get_context(self, ctx, payload):
        return {{}}
'''

PAGE_HTML = """\
{{% extends "rhc/base.html" %}}
{{% block content %}}
<h1>{title}</h1>
{{% endblock %}}
"""


def _raw_app(config_path: Path) -> dict:
    raw = yaml.safe_load(config_path.read_text()) or {}
    errors: list[str] = []
    return substitute_env(raw, {**os.environ}, errors, str(config_path)) if raw else {}


def cmd_new_rhc(args: argparse.Namespace) -> int:
    config_path = Path(args.app).resolve()
    if not config_path.is_file():
        print(f"error: {config_path} not found", file=sys.stderr)
        return 1
    if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,99}", args.id) or args.id.startswith("rhc."):
        print(f"error: invalid RHC id {args.id!r}", file=sys.stderr)
        return 1
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(/[A-Za-z_][A-Za-z0-9_]*)*", args.module):
        print(f"error: module must be a folder path of Python identifiers, e.g. orders", file=sys.stderr)
        return 1
    app = (_raw_app(config_path).get("app") or {})
    app_root = config_path.parent
    module_dir = app_root / str(app.get("handler_root", "handlers")) / args.module
    stem = re.sub(r"[^a-z0-9_]", "_", args.id.split(".", 1)[-1] if "." in args.id else args.id)
    stem = re.sub(r"_+", "_", stem).strip("_") or "handler"
    if stem[0].isdigit():
        stem = f"h_{stem}"
    py_file = module_dir / f"{stem}.py"
    if py_file.exists():
        print(f"error: {py_file} already exists", file=sys.stderr)
        return 1
    cls = "".join(part.capitalize() for part in re.split(r"[^a-z0-9]+", args.id) if part) or "Handler"
    if args.page:
        cls += "" if cls.endswith("Page") else "Page"
    module_dir.mkdir(parents=True, exist_ok=True)
    if args.page:
        template = f"{args.module}/{stem}.html"
        py_file.write_text(PAGE_TEMPLATE.format(cls=cls, template=template))
        html = app_root / str(app.get("templates_dir", "templates")) / template
        if not html.exists():
            html.parent.mkdir(parents=True, exist_ok=True)
            html.write_text(PAGE_HTML.format(title=args.id))
    else:
        py_file.write_text(API_TEMPLATE.format(cls=cls))
    rhcs_yaml = module_dir / "rhcs.yaml"
    entry = f"\n  - id: {args.id}\n    location: {py_file.name}\n"
    entry += "    methods: [GET]\n" if args.page else "    methods: [POST]\n"
    if rhcs_yaml.exists():
        text = rhcs_yaml.read_text()
        if not text.endswith("\n"):
            text += "\n"
        if not re.search(r"^rhcs:", text, re.M):
            text += "rhcs:\n"
        rhcs_yaml.write_text(text + entry.lstrip("\n"))
    else:
        rhcs_yaml.write_text("defaults:\n  access: authenticated\n\nrhcs:\n" + entry.lstrip("\n"))
    print(f"Created {py_file.relative_to(app_root)} and its entry in {rhcs_yaml.relative_to(app_root)}")
    return 0


# -- check -----------------------------------------------------------------------------------------
def cmd_check(args: argparse.Namespace) -> int:
    from .app_factory import builtin_entries  # noqa: F401  (import check only)

    config_path = Path(args.app).resolve()
    sys.dont_write_bytecode = True
    try:
        _check(config_path)
    except ConfigError as exc:
        print(f"{len(exc.errors)} error(s) in {config_path}:", file=sys.stderr)
        for error in exc.errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print(f"OK: {config_path}")
    return 0


def _check(config_path: Path) -> None:
    """Steps 1 to 9 of the load algorithm, without on_startup() and without serving."""
    from .app_factory import create_app

    try:
        create_app(config_path)
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError([f"{type(exc).__name__}: {exc}"]) from exc


# -- run -------------------------------------------------------------------------------------------
def cmd_run(args: argparse.Namespace) -> int:
    import uvicorn

    from .app_factory import create_app

    if args.dev:
        os.environ["APP_ENV"] = "dev"
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.dont_write_bytecode = True
    config_path = Path(args.app).resolve()
    try:
        app = create_app(config_path)
    except ConfigError as exc:
        print(f"{len(exc.errors)} error(s) in {config_path}:", file=sys.stderr)
        for error in exc.errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    uvicorn.run(app, host=args.host, port=args.port, workers=1, access_log=False, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1", log_config=None)
    return 0


# -- reload ----------------------------------------------------------------------------------------
def cmd_reload(args: argparse.Namespace) -> int:
    from .process import read_pid

    config_path = Path(args.app).resolve()
    try:
        app = _raw_app(config_path).get("app") or {}
    except Exception as exc:
        print(f"error: cannot read {config_path}: {exc}", file=sys.stderr)
        return 1
    data_dir = Path(str(app.get("data_dir", "var")))
    if not data_dir.is_absolute():
        data_dir = config_path.parent / data_dir
    try:
        pid = read_pid(data_dir)
        os.kill(pid, signal.SIGHUP)
    except (RuntimeError, ProcessLookupError, PermissionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Sent SIGHUP to process {pid}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rhc", description="RHC Framework command line")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("new-app", help="create an application skeleton")
    p.add_argument("dir")
    p.set_defaults(func=cmd_new_app)

    p = sub.add_parser("new-rhc", help="add an RHC file and its entry in the module's rhcs.yaml")
    p.add_argument("module", help="module folder under handler_root, e.g. orders")
    p.add_argument("id", help="the RHC id, e.g. orders.cancel")
    p.add_argument("--page", action="store_true", help="create an HtmlRHC page with a template")
    p.add_argument("--app", default=DEFAULT_CONFIG, help="path to app.yaml (default ./app.yaml)")
    p.set_defaults(func=cmd_new_rhc)

    p = sub.add_parser("check", help="run the load algorithm without serving")
    p.add_argument("app", nargs="?", default=DEFAULT_CONFIG)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("run", help="start Uvicorn with one worker and no access log")
    p.add_argument("app", nargs="?", default=DEFAULT_CONFIG)
    p.add_argument("--dev", action="store_true", help="set APP_ENV=dev")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("reload", help="send SIGHUP to the running server (PID from the lock file)")
    p.add_argument("app", nargs="?", default=DEFAULT_CONFIG)
    p.set_defaults(func=cmd_reload)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
