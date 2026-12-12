"""Build the FastAPI app from the main config path (section 9.2).

``create_app`` is synchronous and does no network or database I/O: it imports and validates
everything, so a broken config or RHC stops the process before it listens. Lifecycle hooks and
store I/O happen in the lifespan.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Mapping

from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.staticfiles import StaticFiles

from .admin import handlers as admin_handlers
from .auth import handlers as auth_handlers
from .auth.access.memory import MemoryAccessStore
from .auth.access.sqlite import SQLiteAccessStore
from .auth.access.store import AccessStore
from .auth.guard import AuthGuard
from .auth.registry import AuthRegistry
from .config.loader import RawTransform, load_config
from .config.models import Access, FrameworkConfig, StoreConfig
from .errors import ConfigError, MethodNotAllowed, NotFound, RHCError
from .errors.render import render_error
from .logging import configure_logging
from .middleware import RequestIdMiddleware
from .process import ProcessLock, install_sighup, remove_sighup
from .rhc.dispatcher import Dispatcher
from .rhc.registry import RegistryEntry
from .rhc.reloader import Reloader
from .security.headers import apply_default_headers
from .services import ServiceContainer
from .session.manager import SessionManager
from .session.middleware import SessionMiddleware
from .session.models import Session, utcnow
from .session.stores.base import SessionStore
from .session.stores.memory import MemorySessionStore
from .session.stores.sqlite import SQLiteSessionStore
from .storage.sqlite import DB_FILENAME, SQLiteDatabase
from .utils import import_string
from .web.templates import TemplateRenderer

logger = logging.getLogger("rhcframe")

PURGE_INTERVAL_SECONDS = 600
SHUTDOWN_WAIT_SECONDS = 30


@dataclass
class Runtime:
    """Everything the dispatcher and built-ins need; stored on ``app.state.rhc``."""

    config: FrameworkConfig
    app_root: Path
    services: ServiceContainer
    sessions: SessionManager
    auth: AuthRegistry
    guard: AuthGuard
    renderer: TemplateRenderer
    session_store: SessionStore
    access_store: AccessStore
    database: SQLiteDatabase | None
    testing: bool = False
    reloader: Reloader = field(default=None)  # type: ignore[assignment]
    sighup_installed: bool = False


def add_to_sys_path(app_root: Path) -> None:
    root = str(app_root)
    if root in sys.path:
        sys.path.remove(root)
    sys.path.insert(0, root)


def _build_store(store_config: StoreConfig, kind: str, database: SQLiteDatabase | None) -> Any:
    if store_config.class_path:
        cls = import_string(store_config.class_path)
        return cls(settings=dict(store_config.settings))
    if store_config.type == "memory":
        return MemorySessionStore() if kind == "session" else MemoryAccessStore()
    assert database is not None
    return SQLiteSessionStore(database) if kind == "session" else SQLiteAccessStore(database)


def open_stores(config: FrameworkConfig) -> tuple[SQLiteDatabase | None, SessionStore, AccessStore]:
    """Create store objects; no I/O happens until the lifespan opens them."""
    errors: list[str] = []
    needs_db = config.session.store.type == "sqlite" or config.auth.access_store.type == "sqlite"
    database = SQLiteDatabase(config.resolve_path(config.app.data_dir) / DB_FILENAME) if needs_db else None
    stores: dict[str, Any] = {}
    for kind, sc, base in (("session", config.session.store, SessionStore),
                           ("access", config.auth.access_store, AccessStore)):
        try:
            store = _build_store(sc, kind, database)
        except Exception as exc:
            errors.append(f"{config.config_path}: {kind} store: {type(exc).__name__}: {exc}")
            continue
        if not isinstance(store, base):
            errors.append(f"{config.config_path}: {kind} store {type(store).__name__} is not a {base.__name__}")
            continue
        stores[kind] = store
    if errors:
        raise ConfigError(errors)
    return database, stores["session"], stores["access"]


def load_session_class(config: FrameworkConfig) -> type[Session]:
    if not config.session.model:
        return Session
    try:
        cls = import_string(config.session.model)
    except Exception as exc:
        raise ConfigError([f"{config.config_path}: session.model: cannot import {config.session.model}: {exc}"])
    if not (inspect.isclass(cls) and issubclass(cls, Session)):
        raise ConfigError([f"{config.config_path}: session.model: {config.session.model} is not a Session subclass"])
    return cls


def call_services_hook(config: FrameworkConfig, services: ServiceContainer) -> None:
    if not config.app.services:
        return
    try:
        hook = import_string(config.app.services)
    except Exception as exc:
        raise ConfigError([f"{config.config_path}: app.services: cannot import {config.app.services}: {exc}"])
    hook(services, config)


def builtin_entries(config: FrameworkConfig, runtime: Runtime) -> dict[str, RegistryEntry]:
    """Built-in RHCs, created once and shared by every generation."""
    docs_access: Access = "public" if config.app.is_dev_like else "admin"
    specs: list[tuple[str, type, set[str], Access, dict[str, Any]]] = [
        ("rhc.auth.signin", auth_handlers.SignInPage, {"GET"}, "public", {}),
        ("rhc.auth.pending", auth_handlers.PendingPage, {"GET"}, "public", {}),
        ("rhc.auth.denied", auth_handlers.DeniedPage, {"GET"}, "public", {}),
        ("rhc.auth.logout", auth_handlers.Logout, {"POST"}, "optional", {}),
        ("rhc.auth.me", auth_handlers.Me, {"GET"}, "optional", {}),
        ("rhc.admin.access", admin_handlers.AccessPage, {"GET"}, "admin", {}),
        ("rhc.admin.access.decide", admin_handlers.DecideAccess, {"POST"}, "admin", {}),
        ("rhc.admin.reload", admin_handlers.ReloadPage, {"GET", "POST"}, "admin", {}),
        ("rhc.docs", admin_handlers.DocsPage, {"GET"}, docs_access, {}),
        ("rhc.openapi", admin_handlers.OpenAPIDoc, {"GET"}, docs_access, {}),
        ("rhc.health", admin_handlers.Health, {"GET"}, "public", {}),
    ]
    for provider in runtime.auth.providers.values():
        specs.append((f"rhc.auth.{provider.id}.login", auth_handlers.ProviderLogin, {"GET"}, "public",
                      {"provider": provider}))
        specs.append((f"rhc.auth.{provider.id}.callback", auth_handlers.ProviderCallback, {"GET"}, "public",
                      {"provider": provider}))
    entries: dict[str, RegistryEntry] = {}
    for rhc_id, cls, methods, access, kwargs in specs:
        instance = cls(rhc_id, {}, runtime=runtime, **kwargs)
        entries[rhc_id] = RegistryEntry(
            rhc_id=rhc_id, rhc=instance, kind="page" if isinstance(instance, auth_handlers.HtmlRHC) else "api",
            methods=frozenset(methods), access=access, timeout_seconds=30.0, builtin=True, config=None,
        )
    return entries


def _fallback_error(status: int, headers: Mapping[str, str] | None) -> RHCError:
    if status == 404:
        return NotFound()
    if status == 405:
        allow = (headers or {}).get("Allow", "")
        return MethodNotAllowed([m.strip() for m in allow.split(",") if m.strip()])
    err = RHCError()
    err.status_code = status  # type: ignore[misc]
    err.code = "bad_request" if 400 <= status < 500 else "internal_error"  # type: ignore[misc]
    err.message = "Bad request" if 400 <= status < 500 else "Internal server error"
    return err


def install_fallback_handlers(app: FastAPI) -> None:
    """404/405 for paths outside the dispatcher, in the framework's error format."""

    async def http_exception(request: Request, exc: StarletteHTTPException) -> Response:
        err = _fallback_error(exc.status_code, exc.headers)
        return apply_default_headers(render_error(err, request, None))

    app.add_exception_handler(StarletteHTTPException, http_exception)  # type: ignore[arg-type]


def install_middleware(app: FastAPI, config: FrameworkConfig, sessions: SessionManager) -> None:
    """Outermost first: request ID, session, then the app's own middleware in listed order."""
    errors = []
    app_middleware = []
    for ref in config.middleware:
        try:
            app_middleware.append(import_string(ref))
        except Exception as exc:
            errors.append(f"{config.config_path}: middleware: cannot import {ref}: {exc}")
    if errors:
        raise ConfigError(errors)
    for cls in reversed(app_middleware):
        app.add_middleware(cls)
    app.add_middleware(SessionMiddleware, manager=sessions)
    app.add_middleware(RequestIdMiddleware)


def make_lifespan(runtime: Runtime):
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = runtime.config
        reloader = runtime.reloader
        async with AsyncExitStack() as stack:
            if not runtime.testing:
                lock = ProcessLock(config.resolve_path(config.app.data_dir))
                lock.acquire()
                stack.callback(lock.release)
            await runtime.session_store.open()
            stack.push_async_callback(runtime.session_store.close)
            await runtime.access_store.open()
            stack.push_async_callback(runtime.access_store.close)
            await runtime.auth.load_cache()
            await runtime.services.startup()
            stack.push_async_callback(runtime.services.shutdown)
            for provider in runtime.auth.providers.values():
                await provider.on_startup()
                stack.push_async_callback(provider.on_shutdown)
            for entry in reloader.builtins.values():
                await entry.rhc.on_startup()
            stack.push_async_callback(_shutdown_rhcs, runtime)
            for entry in reloader.current.user_entries():
                await entry.rhc.on_startup()
            runtime.sighup_installed = install_sighup(lambda: reloader.request_reload("sighup"))
            if runtime.sighup_installed:
                stack.callback(remove_sighup)
            purge = asyncio.get_running_loop().create_task(_purge_loop(runtime.session_store))
            stack.push_async_callback(_cancel, purge)
            reloader.start_watcher()
            stack.push_async_callback(reloader.stop)
            logger.info("started", extra={"fields": {
                "app": config.app.name, "environment": config.app.environment,
                "generation": reloader.current.generation, "hot_reload": config.app.hot_reload}})
            yield
            logger.info("stopping")

    return lifespan


async def _shutdown_rhcs(runtime: Runtime) -> None:
    reloader = runtime.reloader
    if not await reloader.current.wait_idle(SHUTDOWN_WAIT_SECONDS):
        logger.warning("requests still in flight at shutdown")
    await reloader.drain_all()
    for entry in [*reloader.current.user_entries(), *reloader.builtins.values()]:
        try:
            await entry.rhc.on_shutdown()
        except Exception:
            logger.exception("on_shutdown failed", extra={"fields": {"rhc": entry.rhc_id}})


async def _purge_loop(store: SessionStore) -> None:
    while True:
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)
        try:
            removed = await store.purge_expired(utcnow())
            if removed:
                logger.info("expired sessions purged", extra={"fields": {"count": removed}})
        except Exception:
            logger.exception("session purge failed")


async def _cancel(task: asyncio.Task) -> None:
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


def create_app(
    config_path: str | Path,
    *,
    overrides: Mapping[str, Any] | None = None,
    transform: RawTransform | None = None,
    testing: bool = False,
) -> FastAPI:
    """Build the app. ``overrides``, ``transform`` and ``testing`` are used by ``rhcframe.testing``."""
    configure_logging()
    config_path = Path(config_path).resolve()
    app_root = config_path.parent
    add_to_sys_path(app_root)
    config = load_config(config_path, overrides, transform=transform)  # steps 1-4; errors stop startup
    if config.app.hot_reload != "off":
        sys.dont_write_bytecode = True  # a stale .pyc can never mask an edit

    services = ServiceContainer()
    call_services_hook(config, services)
    session_cls = load_session_class(config)
    database, session_store, access_store = open_stores(config)
    sessions = SessionManager(config.session, session_store, session_cls, secure=config.app.secure_cookies)
    auth = AuthRegistry.from_config(config, access_store, sessions)
    renderer = TemplateRenderer(
        config.resolve_path(config.app.templates_dir),
        auto_reload=config.app.hot_reload != "off" or config.app.is_dev_like,
        app_name=config.app.name,
        prefix=config.app.dispatch_prefix,
    )
    runtime = Runtime(config=config, app_root=app_root, services=services, sessions=sessions, auth=auth,
                      guard=AuthGuard(), renderer=renderer, session_store=session_store,
                      access_store=access_store, database=database, testing=testing)
    runtime.reloader = Reloader(config, builtins=builtin_entries(config, runtime), overrides=overrides,
                                transform=transform, template_exists=renderer.exists)
    runtime.reloader.build_initial()  # steps 5-9; imports only; errors stop startup

    app = FastAPI(title=config.app.name, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=make_lifespan(runtime))
    app.state.rhc = runtime
    install_middleware(app, config, sessions)
    install_fallback_handlers(app)

    dispatcher = Dispatcher(runtime)

    async def dispatch(request: Request) -> Response:
        return await dispatcher(request)

    async def home(request: Request) -> Response:
        return RedirectResponse(f"{config.app.dispatch_prefix}/{config.app.home_rhc}", status_code=302)

    app.router.add_route(config.app.dispatch_prefix + "/{rhc_id}", dispatch,
                         methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    app.router.add_route("/", home, methods=["GET"], include_in_schema=False)
    if config.app.environment != "production":  # NGINX serves /static in production
        static_dir = config.resolve_path(config.app.static_dir)
        app.mount("/static", StaticFiles(directory=static_dir if static_dir.is_dir() else None,
                                         packages=[("rhcframe.web", "static")]), name="static")
    return app
