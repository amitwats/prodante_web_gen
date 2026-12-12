"""NFR-03, NFR-10, FR-05.5: real server processes (lock file, SIGHUP) and restarts."""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import write
from rhcframe.testing import TestApp

RHC = str(Path(sys.executable).parent / "rhc")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(app_dir: Path, port: int) -> subprocess.Popen:
    env = {**os.environ, "APP_BASE_URL": f"http://127.0.0.1:{port}", "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.Popen([RHC, "run", str(app_dir / "app.yaml"), "--dev", "--port", str(port)],
                            cwd=app_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def wait_healthy(port: int, proc: subprocess.Popen, timeout: float = 15) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"server exited early:\n{proc.stdout.read()}")
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/rhc/rhc.health", timeout=1)
            if response.status_code == 200:
                return response.json()
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise AssertionError("server did not become healthy")


@pytest.fixture
def server(app_dir):
    port = free_port()
    proc = start_server(app_dir, port)
    try:
        wait_healthy(port, proc)
        yield proc, port
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()


@pytest.mark.slow
def test_ac_nfr_03_2_second_process_exits_naming_the_lock_file(server, app_dir):
    proc, port = server
    lock = app_dir / "var" / "rhcframe.lock"
    assert lock.read_text().strip() == str(proc.pid)
    second = start_server(app_dir, free_port())
    output, _ = second.communicate(timeout=20)
    assert second.returncode != 0
    assert str(lock) in output
    assert proc.poll() is None  # the first server is unaffected


@pytest.mark.slow
def test_ac_fr_05_5_sighup_reloads_and_process_keeps_running(server, app_dir):
    proc, port = server
    assert httpx.get(f"http://127.0.0.1:{port}/rhc/rhc.health").json()["generation"] == 1
    path = app_dir / "handlers" / "main" / "version.py"
    write(path, path.read_text().replace('code="code-v1"', 'code="code-v2"'))
    result = subprocess.run([RHC, "reload", str(app_dir / "app.yaml")], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert str(proc.pid) in result.stdout
    deadline = time.monotonic() + 5
    generation = 1
    while time.monotonic() < deadline and generation == 1:
        generation = httpx.get(f"http://127.0.0.1:{port}/rhc/rhc.health").json()["generation"]
        time.sleep(0.05)
    assert generation == 2
    assert proc.poll() is None
    assert (app_dir / "var" / "rhcframe.lock").read_text().strip() == str(proc.pid)
    assert httpx.get(f"http://127.0.0.1:{port}/rhc/version").json()["code"] == "code-v2"


@pytest.mark.slow
def test_server_logs_are_json_and_hold_no_query_strings(server):
    proc, port = server
    httpx.get(f"http://127.0.0.1:{port}/rhc/public.ping?code=SECRET-CODE&state=SECRET-STATE")
    time.sleep(0.2)
    proc.send_signal(signal.SIGTERM)
    output, _ = proc.communicate(timeout=10)
    assert "SECRET-CODE" not in output and "SECRET-STATE" not in output
    assert '"rhc_id": "public.ping"' in output


def test_ac_nfr_10_1_sign_in_and_access_records_survive_a_restart(app_dir, tmp_path):
    data_dir = tmp_path / "var"
    first = TestApp(app_dir / "app.yaml", stores="sqlite", data_dir=data_dir)
    try:
        first.login_as("stays@example.com")
        first.login_as("waits@example.com", approved=False)
        first.login_as("stays@example.com")
        cookies = dict(first.client.cookies)
        records = {k: v.model_dump() for k, v in first.auth.cache.items()}
    finally:
        first.close()
    second = TestApp(app_dir / "app.yaml", stores="sqlite", data_dir=data_dir)
    try:
        for name, value in cookies.items():
            second.client.cookies.set(name, value)
        assert second.get("/rhc/rhc.auth.me").json()["email"] == "stays@example.com"
        assert {k: v.model_dump() for k, v in second.auth.cache.items()} == records
    finally:
        second.close()


def test_database_file_modes(app_dir, tmp_path):
    data_dir = tmp_path / "var"
    app = TestApp(app_dir / "app.yaml", stores="sqlite", data_dir=data_dir)
    try:
        app.login_as("u@example.com")
        assert (data_dir.stat().st_mode & 0o777) == 0o700
        assert ((data_dir / "framework.db").stat().st_mode & 0o777) == 0o600
    finally:
        app.close()


@pytest.mark.slow
def test_ac_nfr_03_1_one_worker_and_no_external_service(server, app_dir):
    proc, port = server
    children = subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split()
    assert children == []  # one process: no worker processes
    assert (app_dir / "var" / "framework.db").is_file()  # sessions and access records in a local file
    assert httpx.get(f"http://127.0.0.1:{port}/rhc/rhc.health").json()["status"] == "ok"


@pytest.mark.slow
def test_ac_nfr_04_1_load_smoke():
    """A 10-second run of tools/loadtest.py (the full criterion is a 300-second run)."""
    tool = Path(__file__).parent.parent / "tools" / "loadtest.py"
    result = subprocess.run([sys.executable, str(tool), "--duration", "10"], capture_output=True, text=True,
                            timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '"result": "PASS"' in result.stdout
