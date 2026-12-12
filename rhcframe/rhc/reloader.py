"""Hot reload: build a complete new registry beside the running one, then swap (section 6.7)."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Mapping

from ..config.loader import RawTransform, changed_sections, load_config
from ..config.models import FrameworkConfig
from ..errors import ConfigError
from ..session.models import utcnow
from .loader import TemplateExists, build_registry, is_reloadable_module, reloadable_packages
from .registry import RegistryEntry, RHCRegistry

logger = logging.getLogger("rhcframe.reload")

IGNORED_DIR_NAMES = {"__pycache__", "venv", ".venv", "env", "node_modules", "tests"}


@dataclass
class ReloadReport:
    ok: bool
    trigger: str
    generation: int
    started_at: datetime
    duration_ms: float = 0.0
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    restart_required: list[str] = field(default_factory=list)


def purge_modules(packages: list[str]) -> dict[str, ModuleType]:
    """Remove every module of the given packages from sys.modules and return them."""
    removed = {n: m for n, m in list(sys.modules.items()) if is_reloadable_module(n, packages)}
    for name in removed:
        del sys.modules[name]
    importlib.invalidate_caches()
    return removed


def restore_modules(packages: list[str], snapshot: Mapping[str, ModuleType]) -> None:
    for name in [n for n in sys.modules if is_reloadable_module(n, packages)]:
        del sys.modules[name]
    sys.modules.update(snapshot)


class Reloader:
    def __init__(
        self,
        config: FrameworkConfig,
        *,
        builtins: Mapping[str, RegistryEntry],
        overrides: Mapping[str, Any] | None = None,
        transform: RawTransform | None = None,
        template_exists: TemplateExists | None = None,
        on_restart_required: Callable[[list[str]], None] | None = None,
    ) -> None:
        self.config = config  # the running config; app/session/auth/middleware never change here
        self.builtins = dict(builtins)
        self.overrides = overrides
        self.transform = transform
        self.template_exists = template_exists
        self.packages = reloadable_packages(config)
        self.current: RHCRegistry | None = None  # type: ignore[assignment]
        self.last_report: ReloadReport | None = None
        self.restart_required: list[str] = []
        self._lock: asyncio.Lock | None = None
        self._task: asyncio.Task | None = None
        self._again = False
        self._background: set[asyncio.Task] = set()
        self._stop_event: asyncio.Event | None = None
        self._watch_task: asyncio.Task | None = None

    @property
    def mode(self) -> str:
        return self.config.app.hot_reload

    # -- cold start ----------------------------------------------------------------------------------
    def build_initial(self) -> RHCRegistry:
        """Import and check everything (no lifecycle hooks). Errors stop startup."""
        purge_modules(self.packages)  # never reuse modules another app (or an earlier build) left behind
        self.current = build_registry(self.config, self.builtins, 1, self.template_exists)
        return self.current

    # -- triggers ------------------------------------------------------------------------------------
    def request_reload(self, trigger: str = "signal") -> None:
        """Schedule a reload (file watcher, SIGHUP). Triggers during a reload collapse into one more run."""
        if self.mode == "off":
            logger.warning("reload refused: app.hot_reload is off", extra={"fields": {"trigger": trigger}})
            return
        if self._task is not None and not self._task.done():
            self._again = True
            return
        self._task = asyncio.get_running_loop().create_task(self._run_triggered(trigger))

    async def _run_triggered(self, trigger: str) -> None:
        while True:
            self._again = False
            try:
                await self.reload_now(trigger)
            except Exception:
                logger.exception("reload crashed")
            if not self._again:
                return

    async def wait_for_pending(self) -> None:
        """Wait for a triggered reload (used by tests)."""
        while self._task is not None and not self._task.done():
            await asyncio.sleep(0.01)

    # -- the algorithm -------------------------------------------------------------------------------
    async def reload_now(self, trigger: str = "manual") -> ReloadReport:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:  # 1. one reload at a time
            return await self._reload(trigger)

    async def _reload(self, trigger: str) -> ReloadReport:
        started = time.perf_counter()
        old = self.current
        assert old is not None
        report = ReloadReport(ok=False, trigger=trigger, generation=old.generation, started_at=utcnow())

        # 2. Read config.
        try:
            fresh = load_config(self.config.config_path, self.overrides, transform=self.transform)
        except ConfigError as exc:
            return self._fail(report, exc.errors, started)
        restart = changed_sections(self.config, fresh)
        if restart:
            logger.warning("restart required", extra={"fields": {"changed_keys": restart}})
        self.restart_required = sorted(set(restart) | {r for r in self.restart_required if r.startswith("file:")})
        report.restart_required = list(self.restart_required)
        effective = self.config.model_copy(update={"include": fresh.include, "rhcs": fresh.rhcs})
        effective._config_path = fresh._config_path
        effective._module_files = fresh._module_files

        # 3. Snapshot and purge. Steps 3 and 4 run without awaiting: sys.modules stays single-threaded.
        snapshot = purge_modules(self.packages)
        build_started = time.perf_counter()
        # 4. Build generation n+1; generation n keeps serving.
        try:
            new = build_registry(effective, self.builtins, old.generation + 1, self.template_exists)
        except ConfigError as exc:
            restore_modules(self.packages, snapshot)
            return self._fail(report, exc.errors, started)
        except Exception as exc:  # defensive: anything unexpected also leaves generation n untouched
            restore_modules(self.packages, snapshot)
            return self._fail(report, [f"{type(exc).__name__}: {exc}"], started)
        build_seconds = time.perf_counter() - build_started
        if build_seconds > 1.0:
            logger.warning("reload build was slow", extra={"fields": {"seconds": round(build_seconds, 3)}})

        # 5. Start the new user instances. 6. On failure, shut down what started and restore.
        started_entries: list[RegistryEntry] = []
        try:
            for entry in new.user_entries():
                await entry.rhc.on_startup()
                started_entries.append(entry)
        except Exception as exc:
            for entry in started_entries:
                try:
                    await entry.rhc.on_shutdown()
                except Exception:
                    logger.exception("on_shutdown failed after a failed reload")
            restore_modules(self.packages, snapshot)
            return self._fail(report, [f"on_startup failed: {type(exc).__name__}: {exc}"], started)

        # 7. Swap: one assignment on one event loop.
        self.current = new
        self.config = self.config.model_copy(update={"include": fresh.include, "rhcs": fresh.rhcs})
        self.config._config_path = fresh._config_path
        self.config._module_files = fresh._module_files

        # 8. Drain generation n in the background; the caller does not wait for it.
        task = asyncio.get_running_loop().create_task(self._drain(old))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

        # 9. Report.
        old_ids = {e.rhc_id: e.fingerprint for e in old.user_entries()}
        new_ids = {e.rhc_id: e.fingerprint for e in new.user_entries()}
        report.ok = True
        report.generation = new.generation
        report.added = sorted(set(new_ids) - set(old_ids))
        report.removed = sorted(set(old_ids) - set(new_ids))
        report.changed = sorted(i for i in set(new_ids) & set(old_ids) if new_ids[i] != old_ids[i])
        report.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        self.last_report = report
        logger.info("reload complete", extra={"fields": {
            "trigger": trigger, "generation": new.generation, "added": report.added, "removed": report.removed,
            "changed": report.changed, "duration_ms": report.duration_ms}})
        return report

    def _fail(self, report: ReloadReport, errors: list[str], started: float) -> ReloadReport:
        report.ok = False
        report.errors = list(errors)
        report.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        self.last_report = report
        logger.error("reload failed; the running version keeps serving",
                     extra={"fields": {"trigger": report.trigger, "errors": report.errors}})
        return report

    async def _drain(self, old: RHCRegistry) -> None:
        user_entries = old.user_entries()
        longest = max((e.timeout_seconds for e in user_entries), default=0)
        timeout = max(30.0, longest + 5)
        if not await old.wait_idle(timeout):
            logger.warning("generation still busy after drain timeout; shutting it down anyway",
                           extra={"fields": {"generation": old.generation, "in_flight": old.in_flight}})
        for entry in user_entries:
            try:
                await entry.rhc.on_shutdown()
            except Exception:
                logger.exception("on_shutdown failed", extra={"fields": {"rhc": entry.rhc_id}})

    async def drain_all(self) -> None:
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)

    # -- file watcher --------------------------------------------------------------------------------
    def _ignored_roots(self) -> list[Path]:
        app = self.config.app
        return [self.config.resolve_path(p).resolve() for p in (app.data_dir, app.static_dir, app.templates_dir)]

    def watch_filter(self, change: Any, path: str) -> bool:
        p = Path(path)
        root = self.config.app_root.resolve()
        try:
            rel = p.resolve().relative_to(root) if p.exists() else p.relative_to(root)
        except ValueError:
            return False
        if any(part.startswith(".") or part in IGNORED_DIR_NAMES for part in rel.parts[:-1]):
            return False
        if rel.parts and rel.parts[0] in IGNORED_DIR_NAMES:
            return False
        full = root / rel
        if any(full == r or r in full.parents for r in self._ignored_roots()):
            return False
        return full.suffix in (".py", ".yaml", ".yml")

    def classify(self, path: Path) -> str:
        """'reload', 'restart' or 'ignore' for one changed file."""
        root = self.config.app_root.resolve()
        path = Path(path)
        if path == self.config.config_path:
            return "reload"
        if path.suffix in (".yaml", ".yml"):
            if path in self.config.module_files:
                return "reload"
            for pattern in self.config.include:
                try:
                    if path in {m.resolve() for m in root.glob(pattern)}:
                        return "reload"
                except (ValueError, NotImplementedError):
                    continue
            return "ignore"
        if path.suffix == ".py":
            try:
                rel = path.relative_to(root).with_suffix("")
            except ValueError:
                return "ignore"
            dotted = ".".join(rel.parts)
            if is_reloadable_module(dotted, self.packages) or (
                rel.name == "__init__" and is_reloadable_module(".".join(rel.parts[:-1]), self.packages)
            ):
                return "reload"
            return "restart"
        return "ignore"

    async def _watch(self) -> None:
        from watchfiles import awatch

        assert self._stop_event is not None
        root = self.config.app_root
        try:
            async for changes in awatch(root, debounce=500, step=50, stop_event=self._stop_event,
                                        watch_filter=self.watch_filter, recursive=True):
                do_reload = False
                for _change, raw_path in changes:
                    path = Path(raw_path)
                    path = path.resolve() if path.exists() else path
                    kind = self.classify(path)
                    if kind == "reload":
                        do_reload = True
                    elif kind == "restart":
                        rel = path.relative_to(self.config.app_root.resolve())
                        note = f"file:{rel}"
                        if note not in self.restart_required:
                            self.restart_required.append(note)
                        logger.warning("restart required", extra={"fields": {"file": str(rel)}})
                if do_reload:
                    self.request_reload("watch")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("file watcher stopped")

    def start_watcher(self) -> None:
        if self.mode != "watch":
            return
        self._stop_event = asyncio.Event()
        self._watch_task = asyncio.get_running_loop().create_task(self._watch())

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._watch_task is not None:
            try:
                async with asyncio.timeout(5):
                    await self._watch_task
            except (TimeoutError, asyncio.CancelledError):
                self._watch_task.cancel()
            self._watch_task = None
        if self._task is not None and not self._task.done():
            try:
                await self._task
            except Exception:
                pass
