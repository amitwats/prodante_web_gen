"""Import RHC classes from their configured locations and build a registry (section 6.4, steps 5-9)."""

from __future__ import annotations

import copy
import hashlib
import importlib
import inspect
import keyword
import sys
from pathlib import Path
from types import ModuleType
from typing import Callable, Mapping

from pydantic import BaseModel

from ..config.models import FrameworkConfig, RHCConfig
from ..errors import ConfigError
from .base import BaseRHC, HtmlRHC
from .registry import RegistryEntry, RHCRegistry

TemplateExists = Callable[[str], bool]

_COROUTINE_METHODS = ("handle", "before", "after", "on_startup", "on_shutdown")


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def package_name_for(config: FrameworkConfig, path: Path) -> str | None:
    """Dotted name of a folder or file relative to the app root, or None if it has no valid one."""
    app_root = config.app_root.resolve()
    resolved = config.resolve_path(path).resolve()
    if not _is_inside(resolved, app_root) or resolved == app_root:
        return None
    parts = list(resolved.relative_to(app_root).with_suffix("").parts) if resolved.suffix == ".py" else list(
        resolved.relative_to(app_root).parts
    )
    if not parts or not all(p.isidentifier() and not keyword.iskeyword(p) for p in parts):
        return None
    return ".".join(parts)


def reloadable_packages(config: FrameworkConfig) -> list[str]:
    """``handler_root`` plus every ``app.reload_also`` package, as dotted names."""
    names = []
    for path in [config.app.handler_root, *config.app.reload_also]:
        name = package_name_for(config, path)
        if name:
            names.append(name)
    return names


def is_reloadable_module(name: str, packages: list[str]) -> bool:
    return any(name == p or name.startswith(p + ".") for p in packages)


def resolve_location(config: FrameworkConfig, rhc: RHCConfig) -> tuple[Path, str]:
    """Return (resolved file, dotted module name) or raise ValueError with a readable reason."""
    app_root = config.app_root.resolve()
    handler_root = config.resolve_path(config.app.handler_root).resolve()
    base = rhc.source_file.parent if rhc.source_file else app_root
    resolved = (base / rhc.location).resolve()
    if resolved.suffix != ".py":
        raise ValueError(f"location {rhc.location} must name a .py file")
    if not _is_inside(resolved, handler_root):
        raise ValueError(f"location {rhc.location} resolves outside handler_root ({handler_root})")
    if not _is_inside(resolved, app_root):
        raise ValueError(f"location {rhc.location} resolves outside the app root")
    parts = resolved.relative_to(app_root).with_suffix("").parts
    bad = [p for p in parts if not p.isidentifier() or keyword.iskeyword(p)]
    if bad:
        raise ValueError(f"location {rhc.location} has path parts that are not Python identifiers: {bad}")
    if not resolved.is_file():
        raise ValueError(f"location {rhc.location} does not exist ({resolved})")
    return resolved, ".".join(parts)


def pick_class(module: ModuleType, class_name: str | None) -> type[BaseRHC]:
    if class_name:
        cls = getattr(module, class_name, None)
        if cls is None:
            raise ValueError(f"class {class_name} not found in module {module.__name__}")
        if not (inspect.isclass(cls) and issubclass(cls, BaseRHC)):
            raise ValueError(f"{class_name} is not a BaseRHC subclass")
        return cls
    found = [
        obj for obj in vars(module).values()
        if inspect.isclass(obj) and issubclass(obj, BaseRHC) and obj.__module__ == module.__name__
    ]
    if not found:
        raise ValueError(f"module {module.__name__} defines no BaseRHC subclass")
    if len(found) > 1:
        names = sorted(c.__name__ for c in found)
        raise ValueError(f"module {module.__name__} defines several BaseRHC subclasses {names}; set 'class'")
    return found[0]


def check_contract(cls: type, template_exists: TemplateExists | None) -> list[str]:
    problems: list[str] = []
    if not (inspect.isclass(cls) and issubclass(cls, BaseRHC)):
        return [f"{getattr(cls, '__name__', cls)} is not a BaseRHC subclass"]
    if inspect.isabstract(cls):
        problems.append(f"{cls.__name__} does not implement handle()")
    for name in _COROUTINE_METHODS:
        if not inspect.iscoroutinefunction(getattr(cls, name, None)):
            problems.append(f"{cls.__name__}.{name} must be an async def method")
    for attr in ("request_model", "response_model", "form_model"):
        value = getattr(cls, attr, None)
        if value is not None and not (inspect.isclass(value) and issubclass(value, BaseModel)):
            problems.append(f"{cls.__name__}.{attr} must be a Pydantic model class or None")
    if issubclass(cls, HtmlRHC):
        template = getattr(cls, "template", None)
        if not isinstance(template, str) or not template:
            problems.append(f"{cls.__name__} must set 'template'")
        elif template_exists is not None and not template_exists(template):
            problems.append(f"{cls.__name__}: template {template!r} not found")
        if cls.handle is not HtmlRHC.handle:
            problems.append(f"{cls.__name__} must not override handle(); override get_context() and post()")
        if cls.post is not HtmlRHC.post and not inspect.iscoroutinefunction(cls.post):
            problems.append(f"{cls.__name__}.post must be an async def method")
        if not inspect.iscoroutinefunction(cls.get_context):
            problems.append(f"{cls.__name__}.get_context must be an async def method")
    return problems


def _fingerprint(rhc: RHCConfig, path: Path) -> str:
    digest = hashlib.sha256(rhc.model_dump_json(by_alias=True).encode())
    try:
        digest.update(path.read_bytes())
    except OSError:
        pass
    return digest.hexdigest()


def build_registry(
    config: FrameworkConfig,
    builtins: Mapping[str, RegistryEntry],
    generation: int,
    template_exists: TemplateExists | None = None,
) -> RHCRegistry:
    """Import, check and instantiate every enabled RHC. Raises ConfigError with all problems."""
    importlib.invalidate_caches()
    errors: list[str] = []
    app_root = config.app_root.resolve()
    handler_root = config.resolve_path(config.app.handler_root).resolve()
    if not _is_inside(handler_root, app_root) or package_name_for(config, config.app.handler_root) is None:
        raise ConfigError([f"{config.config_path}: app.handler_root must be a package folder inside the app root"])
    if str(app_root) not in sys.path:
        sys.path.insert(0, str(app_root))

    entries: dict[str, RegistryEntry] = dict(builtins)
    for rhc in config.rhcs:
        where = f"{rhc.source_file}: id={rhc.id}"
        if not rhc.enabled:
            continue
        try:
            path, dotted = resolve_location(config, rhc)
        except ValueError as exc:
            errors.append(f"{where}: {exc}")
            continue
        try:
            module = importlib.import_module(dotted)
        except BaseException as exc:  # SyntaxError, ImportError, anything raised at import time
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            errors.append(f"{where}: cannot import {dotted}: {type(exc).__name__}: {exc}")
            continue
        try:
            cls = pick_class(module, rhc.class_name)
        except ValueError as exc:
            errors.append(f"{where}: {exc}")
            continue
        problems = check_contract(cls, template_exists)
        if problems:
            errors.extend(f"{where}: {p}" for p in problems)
            continue
        try:
            instance = cls(rhc.id, copy.deepcopy(rhc.settings))
        except Exception as exc:
            errors.append(f"{where}: {cls.__name__}(...) failed: {type(exc).__name__}: {exc}")
            continue
        kind = "page" if issubclass(cls, HtmlRHC) else "api"
        methods = frozenset(rhc.methods) if rhc.methods else frozenset({"GET"} if kind == "page" else {"POST"})
        entries[rhc.id] = RegistryEntry(
            rhc_id=rhc.id,
            rhc=instance,
            kind=kind,
            methods=methods,
            access=rhc.access or config.auth.default_access,
            timeout_seconds=rhc.timeout_seconds,
            builtin=False,
            config=rhc,
            fingerprint=_fingerprint(rhc, path),
        )

    home = entries.get(config.app.home_rhc)
    if home is None:
        errors.append(f"{config.config_path}: app.home_rhc: {config.app.home_rhc!r} is not an enabled RHC")
    elif "GET" not in home.methods:
        errors.append(f"{config.config_path}: app.home_rhc: {config.app.home_rhc!r} does not accept GET")

    if errors:
        raise ConfigError(errors)
    return RHCRegistry(generation, entries, prefix=config.app.dispatch_prefix)
