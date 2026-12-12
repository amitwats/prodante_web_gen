"""Command line (section 10.3): new-app, new-rhc, check, reload."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rhcframe.cli import main

ENV = {"APP_BASE_URL": "https://app.example.com", "SESSION_SECRET": "s" * 40, "GOOGLE_CLIENT_ID": "id",
       "GOOGLE_CLIENT_SECRET": "secret"}


@pytest.fixture
def env(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)


def test_new_app_creates_a_skeleton_that_passes_check(tmp_path, env, capsys):
    target = tmp_path / "shop"
    assert main(["new-app", str(target)]) == 0
    for rel in ("app.yaml", "main.py", "session.py", "services.py", "handlers/pages/rhcs.yaml",
                "handlers/pages/home.py", "templates/home.html", "static/rhc.js", "static/rhc.css", "var"):
        assert (target / rel).exists(), rel
    assert main(["check", str(target / "app.yaml")]) == 0
    assert main(["new-app", str(target)]) == 1  # refuses a non-empty folder


def test_new_rhc_adds_file_and_entry(tmp_path, env):
    target = tmp_path / "shop"
    main(["new-app", str(target)])
    app_yaml = str(target / "app.yaml")
    assert main(["new-rhc", "orders", "orders.cancel", "--app", app_yaml]) == 0
    assert main(["new-rhc", "orders", "orders.summary.page", "--page", "--app", app_yaml]) == 0
    assert (target / "handlers/orders/cancel.py").exists()
    assert (target / "handlers/orders/summary_page.py").exists()
    assert (target / "templates/orders/summary_page.html").exists()
    text = (target / "handlers/orders/rhcs.yaml").read_text()
    assert "id: orders.cancel" in text and "id: orders.summary.page" in text
    assert main(["check", app_yaml]) == 0
    assert main(["new-rhc", "orders", "orders.cancel", "--app", app_yaml]) == 1  # file exists


def test_generated_app_tests_pass(tmp_path, env):
    target = tmp_path / "shop"
    main(["new-app", str(target)])
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(target / "tests")],
                            cwd=target, capture_output=True, text=True, env={**os.environ, **ENV})
    assert result.returncode == 0, result.stdout + result.stderr


def test_check_reports_errors_with_exit_code_1(tmp_path, env, capsys):
    target = tmp_path / "shop"
    main(["new-app", str(target)])
    (target / "handlers/pages/rhcs.yaml").write_text("rhcs:\n  - {id: home.page, location: ../../x.py}\n")
    assert main(["check", str(target / "app.yaml")]) == 1
    err = capsys.readouterr().err
    assert "outside handler_root" in err


def test_check_reports_missing_environment_variables(tmp_path, env, monkeypatch, capsys):
    target = tmp_path / "shop"
    main(["new-app", str(target)])
    monkeypatch.delenv("SESSION_SECRET")
    assert main(["check", str(target / "app.yaml")]) == 1
    assert "SESSION_SECRET" in capsys.readouterr().err


def test_reload_without_a_running_server_fails(tmp_path, env, capsys):
    target = tmp_path / "shop"
    main(["new-app", str(target)])
    assert main(["reload", str(target / "app.yaml")]) == 1
    assert "is the server running" in capsys.readouterr().err


def test_ac_nfr_02_1_deploy_files_for_nginx_and_systemd():
    """Static checks; serving over HTTPS needs root, NGINX and a certificate (see README)."""
    unit = (Path(__file__).parent.parent / "deploy" / "order-portal.service").read_text()
    for line in unit.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            assert " #" not in line, line
    assert "ExecReload=/bin/kill -HUP $MAINPID" in unit and "--no-access-log" in unit
    nginx = (Path(__file__).parent.parent / "deploy" / "nginx-order-portal.conf").read_text()
    assert "$request_uri" not in nginx.split("log_format", 1)[1].split(";", 1)[0]
    assert "limit_req zone=rhc_auth" in nginx and "location /static/" in nginx
