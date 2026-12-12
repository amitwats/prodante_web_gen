"""Load ``app.yaml`` and its module files (section 6.4, steps 1 to 4).

* YAML is read with ``yaml.safe_load`` only.
* ``${VAR}`` / ``${VAR:default}`` are substituted in parsed string values, never in raw text,
  so an environment value cannot add keys or change structure. ``$$`` is a literal ``$``.
* Every error is collected and reported together, each naming its file (and RHC ID).
"""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml
from pydantic import ValidationError

from ..errors import ConfigError
from .models import FrameworkConfig, ModuleConfig, ModuleDefaults, RHCConfig

_VAR = re.compile(r"\$(\$|\{([A-Za-z_][A-Za-z0-9_]*)(?::([^}]*))?\})")
_DEFAULTABLE = ("access", "methods", "timeout_seconds", "enabled")
RESERVED_PREFIX = "rhc."

RawTransform = Callable[[dict[str, Any]], None]


def deep_merge(base: dict[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    """Merge ``overrides`` into a copy of ``base``; nested dicts merge, anything else replaces."""
    result = copy.deepcopy(base)
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def substitute_env(tree: Any, env: Mapping[str, str], errors: list[str], where: str, path: str = "") -> Any:
    if isinstance(tree, dict):
        return {k: substitute_env(v, env, errors, where, f"{path}.{k}" if path else str(k)) for k, v in tree.items()}
    if isinstance(tree, list):
        return [substitute_env(v, env, errors, where, f"{path}[{i}]") for i, v in enumerate(tree)]
    if isinstance(tree, str):
        def replace(match: re.Match[str]) -> str:
            if match.group(1) == "$":
                return "$"
            name, default = match.group(2), match.group(3)
            if name in env:
                return env[name]
            if default is not None:
                return default
            errors.append(f"{where}: {path}: environment variable {name} is not set and has no default")
            return ""

        return _VAR.sub(replace, tree)
    return tree


def _read_yaml(path: Path, errors: list[str]) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"{path}: cannot read file: {exc.strerror or exc}")
        return None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        errors.append(f"{path}: invalid YAML: {exc}")
        return None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        errors.append(f"{path}: top level must be a mapping")
        return None
    return data


def _format_validation(where: str, exc: ValidationError, prefix: str = "") -> list[str]:
    out = []
    for err in exc.errors(include_input=False, include_url=False):
        loc = ".".join(str(p) for p in err.get("loc", ()))
        loc = f"{prefix}{'.' if prefix and loc else ''}{loc}" if prefix or loc else ""
        out.append(f"{where}: {loc or '(top level)'}: {err.get('msg')}")
    return out


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _load_module_file(path: Path, env: Mapping[str, str], errors: list[str]) -> list[RHCConfig]:
    raw = _read_yaml(path, errors)
    if raw is None:
        return []
    sub_errors: list[str] = []
    raw = substitute_env(raw, env, sub_errors, str(path))
    if sub_errors:
        errors.extend(sub_errors)
        return []
    defaults_raw = raw.get("defaults") or {}
    try:
        defaults = ModuleDefaults.model_validate(defaults_raw)
    except ValidationError as exc:
        errors.extend(_format_validation(str(path), exc, "defaults"))
        return []
    entries = raw.get("rhcs")
    if not isinstance(entries, list):
        errors.append(f"{path}: rhcs: must be a list of RHC entries")
        return []
    extra_keys = set(raw) - {"defaults", "rhcs"}
    if extra_keys:
        errors.append(f"{path}: unknown top-level keys: {sorted(extra_keys)}")
    result: list[RHCConfig] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(f"{path}: rhcs[{index}]: must be a mapping")
            continue
        entry = dict(entry)
        if "source_file" in entry:
            errors.append(f"{path}: rhcs[{index}]: source_file: extra inputs are not permitted")
            continue
        for key in _DEFAULTABLE:
            value = getattr(defaults, key)
            if key not in entry and value is not None:
                entry[key] = list(value) if isinstance(value, tuple) else value
        rhc_label = entry.get("id", "<no id>")
        try:
            module = ModuleConfig.model_validate({"rhcs": [entry]})
        except ValidationError as exc:
            for err in exc.errors(include_input=False, include_url=False):
                loc = [str(p) for p in err.get("loc", ())][2:]  # drop "rhcs", index
                field = ".".join(loc) or "(entry)"
                errors.append(f"{path}: rhcs[{index}] (id={rhc_label}): {field}: {err.get('msg')}")
            continue
        result.append(module.rhcs[0].model_copy(update={"source_file": path}))
    return result


def load_config(
    config_path: str | Path,
    overrides: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    transform: RawTransform | None = None,
) -> FrameworkConfig:
    """Steps 1 to 4 of the load algorithm. Raises ConfigError listing every problem found."""
    config_path = Path(config_path).resolve()
    app_root = config_path.parent
    env = os.environ if env is None else env
    errors: list[str] = []

    raw = _read_yaml(config_path, errors)
    if raw is None:
        raise ConfigError(errors)
    if overrides:
        raw = deep_merge(raw, overrides)
    if transform is not None:
        transform(raw)
    raw = substitute_env(raw, env, errors, str(config_path))
    if "rhcs" in raw:
        errors.append(f"{config_path}: rhcs: RHC entries belong in module files listed under 'include'")
        raw.pop("rhcs")

    # Step 2: includes, relative to app.yaml, inside the app root, sorted.
    includes = raw.get("include") or []
    module_files: list[Path] = []
    if not isinstance(includes, list) or not all(isinstance(i, str) for i in includes):
        errors.append(f"{config_path}: include: must be a list of glob patterns")
        includes = []
    seen: set[Path] = set()
    for pattern in includes:
        if Path(pattern).is_absolute():
            errors.append(f"{config_path}: include: pattern {pattern!r} must be relative to app.yaml")
            continue
        try:
            matches = sorted(app_root.glob(pattern))
        except (ValueError, NotImplementedError) as exc:
            errors.append(f"{config_path}: include: bad pattern {pattern!r}: {exc}")
            continue
        for match in matches:
            resolved = match.resolve()
            if not _is_inside(resolved, app_root) or not resolved.is_file() or resolved in seen:
                continue
            seen.add(resolved)
            module_files.append(resolved)
    module_files.sort()

    rhcs: list[RHCConfig] = []
    for module_file in module_files:
        rhcs.extend(_load_module_file(module_file, env, errors))

    # Step 3: validate the main file.
    config: FrameworkConfig | None = None
    try:
        config = FrameworkConfig.model_validate(raw)
    except ValidationError as exc:
        errors.extend(_format_validation(str(config_path), exc))

    # Step 4: IDs.
    first_seen: dict[str, Path | None] = {}
    for rhc in rhcs:
        if rhc.id.startswith(RESERVED_PREFIX):
            errors.append(f"{rhc.source_file}: id={rhc.id}: the 'rhc.' prefix is reserved for the framework")
        if rhc.id in first_seen:
            errors.append(
                f"{rhc.source_file}: id={rhc.id}: duplicate RHC id (first declared in {first_seen[rhc.id]})"
            )
        else:
            first_seen[rhc.id] = rhc.source_file

    if errors or config is None:
        raise ConfigError(errors)
    config = config.model_copy(update={"rhcs": rhcs})
    config._config_path = config_path
    config._module_files = tuple(module_files)
    return config


def changed_sections(old: FrameworkConfig, new: FrameworkConfig) -> list[str]:
    """Names (never values) of restart-only keys that differ between two configs."""
    changed: list[str] = []
    for section in ("app", "session", "auth"):
        old_section, new_section = getattr(old, section), getattr(new, section)
        for field in type(old_section).model_fields:
            if getattr(old_section, field) != getattr(new_section, field):
                changed.append(f"{section}.{field}")
    if old.middleware != new.middleware:
        changed.append("middleware")
    return changed
