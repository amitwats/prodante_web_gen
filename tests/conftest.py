import os
import shutil
import sys
from pathlib import Path

import pytest

from rhcframe.testing import TestApp

FIXTURE_APP = Path(__file__).parent / "fixture_app"
EXAMPLE_APP = Path(__file__).parent.parent / "examples" / "order_portal"

sys.dont_write_bytecode = True


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("APP_ENV", "APP_BASE_URL", "SESSION_SECRET"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def app_dir(tmp_path) -> Path:
    """A fresh copy of the fixture app, so tests may edit its files."""
    target = tmp_path / "app"
    shutil.copytree(FIXTURE_APP, target, ignore=shutil.ignore_patterns("__pycache__", "var"))
    return target


@pytest.fixture
def make_app(app_dir):
    """Factory for TestApp instances on the fixture app; every one is closed after the test."""
    apps = []

    def factory(overrides=None, **kwargs) -> TestApp:
        app = TestApp(app_dir / "app.yaml", overrides, **kwargs)
        apps.append(app)
        return app

    yield factory
    for app in reversed(apps):
        app.close()


@pytest.fixture
def client(make_app) -> TestApp:
    return make_app()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    # Make sure the new mtime differs, so nothing cached by mtime can mask the edit.
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
