"""Small shared helpers."""

from __future__ import annotations

import importlib
from typing import Any


def import_string(ref: str) -> Any:
    """Import ``"pkg.module:Name"`` (or ``"pkg.module.Name"``) and return the attribute."""
    if ":" in ref:
        module_name, _, attr = ref.partition(":")
    else:
        module_name, _, attr = ref.rpartition(".")
    if not module_name or not attr:
        raise ImportError(f"{ref!r} is not a 'module:Name' reference")
    module = importlib.import_module(module_name)
    obj: Any = module
    for part in attr.split("."):
        try:
            obj = getattr(obj, part)
        except AttributeError:
            raise ImportError(f"{module_name} has no attribute {attr!r}") from None
    return obj
