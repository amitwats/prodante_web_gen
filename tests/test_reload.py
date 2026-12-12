"""FR-05, NFR-09: hot reload builds a new registry beside the running one (section 6.7)."""

import sys
import threading
import time

from conftest import write
from rhcframe.rhc.loader import is_reloadable_module

NEW_RHC = '''
from pydantic import BaseModel
from rhcframe import BaseRHC


class Out(BaseModel):
    value: str


class Fresh(BaseRHC[BaseModel, Out]):
    response_model = Out

    async def handle(self, ctx, payload):
        return Out(value="{value}")
'''


def add_fresh_module(app_dir, value="fresh-v1"):
    write(app_dir / "handlers" / "fresh" / "fresh.py", NEW_RHC.format(value=value))
    write(app_dir / "handlers" / "fresh" / "rhcs.yaml",
          "rhcs:\n  - {id: fresh.thing, location: fresh.py, methods: [GET], access: public}\n")


def reloadable_snapshot(client):
    packages = client.runtime.reloader.packages
    return {n: m for n, m in sys.modules.items() if is_reloadable_module(n, packages)}


def test_ac_fr_05_1_watch_mode_applies_a_new_rhc_within_5_seconds(make_app, app_dir):
    client = make_app({"app": {"hot_reload": "watch"}})
    assert client.get("/rhc/fresh.thing").status_code == 404
    time.sleep(0.3)  # let the watcher settle
    add_fresh_module(app_dir)
    deadline = time.monotonic() + 5
    status = None
    while time.monotonic() < deadline:
        status = client.get("/rhc/fresh.thing").status_code
        if status == 200:
            break
        time.sleep(0.1)
    assert status == 200
    assert client.get("/rhc/fresh.thing").json() == {"value": "fresh-v1"}


def test_ac_fr_05_2_edited_code_changes_behaviour_after_reload(client, app_dir):
    assert client.get("/rhc/version").json()["code"] == "code-v1"
    path = app_dir / "handlers" / "main" / "version.py"
    write(path, path.read_text().replace('code="code-v1"', 'code="code-v2"'))
    report = client.reload()
    assert report.ok and report.changed == ["version"] and report.generation == 2
    assert client.get("/rhc/version").json()["code"] == "code-v2"


def test_reload_also_packages_are_purged(client, app_dir):
    write(app_dir / "models" / "shared.py", 'VERSION = "models-v2"\n')
    assert client.reload().ok
    assert client.get("/rhc/version").json()["models"] == "models-v2"


def test_ac_fr_05_3_removed_entry_returns_404(client, app_dir):
    assert client.get("/rhc/extra.hello").status_code == 200
    (app_dir / "handlers" / "extra" / "rhcs.yaml").write_text("rhcs: []\n")
    report = client.reload()
    assert report.ok and report.removed == ["extra.hello"]
    assert client.get("/rhc/extra.hello").status_code == 404


def test_new_entry_and_file_added_by_reload(client, app_dir):
    add_fresh_module(app_dir)
    report = client.reload()
    assert report.added == ["fresh.thing"]
    assert client.get("/rhc/fresh.thing").json() == {"value": "fresh-v1"}


def test_ac_fr_05_4_inflight_request_finishes_on_old_code(client, app_dir):
    probe = client.runtime.services.get("probe")
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("r", client.get("/rhc/gate")))
    thread.start()
    deadline = time.monotonic() + 5
    while "gate-entered" not in probe.events and time.monotonic() < deadline:
        time.sleep(0.01)
    path = app_dir / "handlers" / "main" / "gate.py"
    write(path, path.read_text().replace('version="v1"', 'version="v2"'))
    old_generation = client.registry
    assert client.reload().ok
    assert old_generation.in_flight == 1  # generation 1 is still serving its request
    client.run(probe.open_gate, "gate")
    thread.join(5)
    assert result["r"].json() == {"version": "v1"}
    assert client.get("/rhc/gate").json() == {"version": "v2"}  # gate already open


def test_ac_fr_05_6_failed_reload_restores_sys_modules(client, app_dir):
    before = reloadable_snapshot(client)
    assert "handlers.main.echo" in before
    write(app_dir / "handlers" / "main" / "echo.py", "this is not python(\n")
    add_fresh_module(app_dir)
    report = client.reload()
    assert not report.ok
    after = reloadable_snapshot(client)
    assert after.keys() == before.keys()
    assert all(after[name] is before[name] for name in before)


def test_ac_nfr_09_2_syntax_error_keeps_previous_version_and_shows_on_reload_page(client, app_dir):
    client.login_as("admin@example.com")
    path = app_dir / "handlers" / "main" / "version.py"
    write(path, path.read_text() + "\ndef broken(:\n")
    response = client.post_rhc("rhc.admin.reload", data={"csrf_token": client.csrf_token}, csrf=False)
    assert response.status_code == 200
    assert "Reload failed; the previous version is still serving." in response.text
    assert "SyntaxError" in response.text and "version.py" in response.text
    assert client.registry.generation == 1
    assert client.get("/rhc/version").json()["code"] == "code-v1"


def test_admin_reload_button(client, app_dir):
    client.login_as("admin@example.com")
    add_fresh_module(app_dir)
    response = client.post_rhc("rhc.admin.reload", data={"csrf_token": client.csrf_token}, csrf=False)
    assert "Reloaded: generation 2" in response.text
    assert "fresh.thing" in response.text


def test_failing_on_startup_rejects_the_reload(client, app_dir):
    write(app_dir / "handlers" / "fresh" / "fresh.py", NEW_RHC.format(value="x") +
          "\n    async def on_startup(self):\n        raise RuntimeError('cannot start')\n")
    write(app_dir / "handlers" / "fresh" / "rhcs.yaml",
          "rhcs:\n  - {id: fresh.thing, location: fresh.py, methods: [GET], access: public}\n")
    report = client.reload()
    assert not report.ok and "cannot start" in report.errors[0]
    assert client.get("/rhc/fresh.thing").status_code == 404


def test_lifecycle_old_generation_shut_down_after_drain(client, app_dir):
    old_instance = client.registry.get("version").rhc
    calls = []

    async def on_shutdown():
        calls.append("shutdown")

    old_instance.on_shutdown = on_shutdown
    assert client.reload().ok
    deadline = time.monotonic() + 3
    while not calls and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls == ["shutdown"]
    assert client.registry.get("version").rhc is not old_instance  # every user RHC re-instantiated


def test_builtins_are_shared_between_generations(client):
    signin = client.registry.get("rhc.auth.signin").rhc
    client.reload()
    assert client.registry.get("rhc.auth.signin").rhc is signin


def test_restart_required_reported_by_key_name_only(client, app_dir):
    config = app_dir / "app.yaml"
    write(config, config.read_text().replace("max_pending_requests: 3", "max_pending_requests: 9")
          .replace("test-client-secret", "rotated-secret-value"))
    report = client.reload()
    assert report.ok
    assert "auth.max_pending_requests" in report.restart_required
    assert client.auth.max_pending == 3  # the running value is kept
    assert "rotated-secret-value" not in str(report)


def test_hot_reload_off_refuses_triggers(make_app, app_dir):
    client = make_app({"app": {"hot_reload": "off"}})
    client.login_as("admin@example.com")
    client.run(_request_reload, client.runtime.reloader)
    assert client.registry.generation == 1
    response = client.post_rhc("rhc.admin.reload", data={"csrf_token": client.csrf_token}, csrf=False)
    assert "Hot reload is off" in response.text
    assert client.registry.generation == 1


async def _request_reload(reloader):
    reloader.request_reload("sighup")
    await reloader.wait_for_pending()


def test_triggers_during_a_reload_collapse(client):
    async def burst(reloader):
        for _ in range(5):
            reloader.request_reload("sighup")
        await reloader.wait_for_pending()

    client.run(burst, client.runtime.reloader)
    assert client.registry.generation in (2, 3)  # one run plus at most one further run


def test_templates_change_on_next_render(client, app_dir):
    write(app_dir / "templates" / "xss.html", '{% extends "rhc/base.html" %}{% block content %}NEW {{ value }}'
                                               '{% endblock %}')
    assert "NEW hi" in client.get("/rhc/xss.page", params={"value": "hi"}).text


def test_watcher_classification(make_app, app_dir):
    client = make_app()
    reloader = client.runtime.reloader
    root = app_dir.resolve()
    assert reloader.classify(root / "app.yaml") == "reload"
    assert reloader.classify(root / "handlers" / "main" / "rhcs.yaml") == "reload"
    assert reloader.classify(root / "handlers" / "new" / "x.py") == "reload"
    assert reloader.classify(root / "models" / "shared.py") == "reload"
    assert reloader.classify(root / "services.py") == "restart"
    assert reloader.watch_filter(None, str(root / "var" / "framework.db")) is False
    assert reloader.watch_filter(None, str(root / "templates" / "x.py")) is False
    assert reloader.watch_filter(None, str(root / ".venv" / "lib" / "x.py")) is False
    assert reloader.watch_filter(None, str(root / "handlers" / "main" / "echo.py")) is True
