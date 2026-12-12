"""Load test for AC-NFR-04.1.

50 signed-in sessions each request one trivial HtmlRHC page per second for 5 minutes against one
real server process. Passes when no response is 5xx and the 95th-percentile response time
measured at the app (the ``duration_ms`` of the app's own request log lines) is under 300 ms.

    python tools/loadtest.py                 # the full criterion: 50 sessions, 300 seconds
    python tools/loadtest.py --duration 20   # a shorter run

The script builds a throwaway app in a temporary folder. Its sign-in provider exists only for this
test: it signs in whatever user the query names, so it is never used outside this harness.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

PROVIDER = '''
from starlette.responses import RedirectResponse

from rhcframe.auth.base import AuthProvider
from rhcframe.errors import AuthenticationFailed
from rhcframe.session.models import AuthFlowState, UserIdentity, utcnow


class LoadTestProvider(AuthProvider):
    display_name = "Load test"

    async def begin_login(self, ctx, return_to):
        user = ctx.request.query_params.get("user", "")
        flows = dict(ctx.session.auth_flows)
        flows[user] = AuthFlowState(provider=self.id, nonce="n", code_verifier="v", return_to=return_to,
                                    created_at=utcnow())
        ctx.session.auth_flows = flows
        return RedirectResponse(ctx.url_for(f"rhc.auth.{self.id}.callback", state=user), status_code=302)

    async def complete_login(self, ctx):
        flows = dict(ctx.session.auth_flows)
        user = ctx.request.query_params.get("state", "")
        flow = flows.pop(user, None)
        ctx.session.auth_flows = flows
        if flow is None:
            raise AuthenticationFailed()
        return UserIdentity(provider=self.id, subject=user, email=f"{user}@load.example",
                            email_verified=True), flow.return_to
'''

PAGE = '''
from rhcframe import HtmlRHC


class LoadPage(HtmlRHC):
    template = "page.html"

    async def get_context(self, ctx, payload):
        return {"n": 42}
'''


def build_app(root: Path, sessions: int) -> Path:
    admins = "\n".join(f"    - user{i}@load.example" for i in range(sessions))
    (root / "handlers" / "load").mkdir(parents=True)
    (root / "templates").mkdir()
    (root / "app.yaml").write_text(f"""\
app:
  name: load-test
  environment: dev
  base_url: ${{APP_BASE_URL}}
  home_rhc: load.page
  hot_reload: manual
include: [handlers/**/rhcs.yaml]
session:
  secret_key: load-test-secret-0123456789-abcdefghijklmnopqrstuvwxyz
auth:
  admins:
{admins}
  admin_providers: [load]
  max_pending_requests: 1000
  providers:
    - id: load
      class: loadtest_auth:LoadTestProvider
""")
    (root / "loadtest_auth.py").write_text(PROVIDER)
    (root / "handlers" / "load" / "rhcs.yaml").write_text("rhcs:\n  - {id: load.page, location: page.py}\n")
    (root / "handlers" / "load" / "page.py").write_text(PAGE)
    (root / "templates" / "page.html").write_text(
        '{% extends "rhc/base.html" %}{% block content %}<p>Load test page {{ n }} for {{ user.email }}</p>'
        '{% endblock %}\n')
    return root / "app.yaml"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def session_loop(index: int, base: str, stop_at: float, results: list) -> None:
    async with httpx.AsyncClient(base_url=base, follow_redirects=True, timeout=10) as client:
        response = await client.get(f"/rhc/rhc.auth.load.login?user=user{index}&return_to=/rhc/load.page")
        if response.status_code != 200 or response.url.path != "/rhc/load.page":
            raise RuntimeError(f"session {index} could not sign in: {response.status_code} {response.url}")
        await asyncio.sleep(index / 50)  # spread the sessions across the second
        next_at = time.monotonic()
        while time.monotonic() < stop_at:
            started = time.perf_counter()
            try:
                r = await client.get("/rhc/load.page", follow_redirects=False)
                results.append((r.status_code, (time.perf_counter() - started) * 1000))
            except httpx.HTTPError as exc:
                results.append((599, (time.perf_counter() - started) * 1000))
                print(f"session {index}: {type(exc).__name__}", file=sys.stderr)
            next_at += 1.0
            await asyncio.sleep(max(0.0, next_at - time.monotonic()))


def p95(values: list[float]) -> float:
    return statistics.quantiles(values, n=100, method="inclusive")[94] if len(values) >= 2 else (values or [0])[0]


async def run(sessions: int, duration: float) -> dict:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmp:
        config = build_app(Path(tmp) / "app", sessions)
        log_path = Path(tmp) / "server.log"
        rhc = str(Path(sys.executable).parent / "rhc")
        env = {**os.environ, "APP_BASE_URL": base, "PYTHONDONTWRITEBYTECODE": "1"}
        with open(log_path, "w") as log:
            server = subprocess.Popen([rhc, "run", str(config), "--port", str(port)], cwd=config.parent, env=env,
                                      stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 20
            while True:
                try:
                    if httpx.get(f"{base}/rhc/rhc.health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline or server.poll() is not None:
                    raise RuntimeError("server did not start:\n" + log_path.read_text())
                await asyncio.sleep(0.1)
            results: list = []
            stop_at = time.monotonic() + duration
            await asyncio.gather(*(session_loop(i, base, stop_at, results) for i in range(sessions)))
        finally:
            server.send_signal(signal.SIGTERM)
            try:
                server.wait(15)
            except subprocess.TimeoutExpired:
                server.kill()
        app_times, app_5xx = [], 0
        for line in log_path.read_text().splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("msg") == "request" and entry.get("rhc_id") == "load.page":
                app_times.append(float(entry["duration_ms"]))
                app_5xx += int(entry["status"]) >= 500
    client_times = [t for _, t in results]
    return {
        "sessions": sessions,
        "duration_s": duration,
        "requests": len(results),
        "client_5xx": sum(1 for s, _ in results if s >= 500),
        "app_requests_logged": len(app_times),
        "app_5xx": app_5xx,
        "app_p95_ms": round(p95(app_times), 2),
        "app_p50_ms": round(statistics.median(app_times), 2) if app_times else None,
        "app_max_ms": round(max(app_times), 2) if app_times else None,
        "client_p95_ms": round(p95(client_times), 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sessions", type=int, default=50)
    parser.add_argument("--duration", type=float, default=300.0, help="seconds (default 300)")
    parser.add_argument("--p95-limit-ms", type=float, default=300.0)
    args = parser.parse_args(argv)
    report = asyncio.run(run(args.sessions, args.duration))
    ok = report["client_5xx"] == 0 and report["app_5xx"] == 0 and report["app_p95_ms"] < args.p95_limit_ms
    report["result"] = "PASS" if ok else "FAIL"
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
