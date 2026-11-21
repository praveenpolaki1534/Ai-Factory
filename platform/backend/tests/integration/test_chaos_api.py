"""Recovery with a real api process killed in the middle of a request (E8.4; P10 slice 17).

The api runs as its own process (``uvicorn aifp.main_api:create_app``) on the test database. A
person's ``POST /versions`` carries an ``Idempotency-Key``, as the browser sends it:

1. **killed inside the request**: the database owner holds a lock the request's insert needs
   (``LOCK TABLE jobs IN SHARE MODE``), so the request waits inside its transaction, holding its
   claimed key; the api is killed outright. Nothing of the request stays: no checkpoint job, no
   idempotency key, no audit entry;
2. **asked again after the restart** with the same key: one checkpoint is queued; asked once
   more, the stored answer is replayed (``Idempotent-Replayed``) and nothing new is queued;
3. **an answer lost with the process**: a request that committed before the api died (the
   person never saw the answer) is replayed after the restart, not done twice.

Real PostgreSQL and processes; no worker runs, so the jobs stay queued to be counted.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from aifp.events.broker import asyncpg_dsn
from tests.integration.conftest import ORIGIN, SESSION_SECRET, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_chaos_worker import holding, until
from tests.integration.test_run_views import base, owner
from tests.integration.test_version_restore import commit

BACKEND = Path(__file__).resolve().parents[2]
CHECKPOINT_JOB = "version_checkpoint"


@contextmanager
def api_process(env: dict[str, str], log: Path) -> Iterator[tuple[str, Any]]:
    """Start api processes on one port; yields the URL and a ``start``/``kill`` pair."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    url = f"http://127.0.0.1:{port}"
    procs: list[subprocess.Popen[bytes]] = []

    def start() -> None:
        with log.open("ab") as out:
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "aifp.main_api:create_app", "--factory",
                 "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                cwd=BACKEND, env=env, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT,
            )  # fmt: skip
        procs.append(proc)
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{url}/healthz", timeout=2).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail(f"the api did not start: {log.read_text(errors='replace')[-2000:]}")
            time.sleep(0.3)

    def kill() -> None:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()  # SIGKILL, or TerminateProcess on Windows: no shutdown at all
                proc.wait(30)

    try:
        yield url, (start, kill)
    finally:
        kill()


async def test_a_killed_api_leaves_nothing_and_the_retry_happens_once(
    world: World,  # noqa: F811
    system_url: str,
    tmp_path: Path,
) -> None:
    w = world
    ws = w.executor.workspace
    await ws.ensure_repo(w.org, w.project)
    await commit(ws, w, {"app/main.py": "print('v1')\n"}, "First delivery")
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() WHERE id = :r",
        {"r": w.run_id},
    )
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("AIFP_")},
        "AIFP_DATABASE_URL": os.environ["AIFP_TEST_DATABASE_URL"],
        "AIFP_DATABASE_SYSTEM_URL": system_url,
        "AIFP_SESSION_SECRET": SESSION_SECRET,
        "AIFP_ALLOW_SIGNUP": "true",
        "AIFP_COOKIE_SECURE": "false",
        "AIFP_APP_BASE_URL": ORIGIN,
        "AIFP_WORKSPACE_ROOT": str(ws.root),
        "AIFP_OBJECT_STORE_LOCAL_ROOT": str(tmp_path / "objects"),
        "AIFP_LOG_LEVEL": "WARNING",
    }
    person = owner(w)
    path = f"{base(w)}/versions"
    owner_dsn = asyncpg_dsn(w.owner_url)

    async def jobs() -> int:
        rows = await owner_sql(
            w.owner_url, "SELECT count(*) FROM jobs WHERE job_type = :t", {"t": CHECKPOINT_JOB}
        )
        return int(rows[0][0])

    async def keys() -> list[str]:
        rows = await owner_sql(w.owner_url, "SELECT key FROM idempotency_keys ORDER BY key")
        return [r.key for r in rows]

    async def waiting_on_lock() -> bool:
        rows = await owner_sql(
            w.owner_url,
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND usename = 'aifp_app' AND wait_event_type = 'Lock'",
        )
        return bool(rows[0][0])

    async def app_idle() -> bool:  # the killed api's backend has rolled back and gone
        rows = await owner_sql(
            w.owner_url,
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND usename = 'aifp_app' AND state IN ('active', 'idle in transaction')",
        )
        return not rows[0][0]

    with api_process(env, tmp_path / "api.log") as (url, (start, kill)):
        live = httpx.AsyncClient(base_url=url, headers={"Origin": ORIGIN}, timeout=60)
        for cookie in person.client.cookies.jar:  # the session, without the test client's host
            live.cookies.set(cookie.name, cookie.value or "")
        csrf = {"X-CSRF-Token": person.csrf}
        try:
            start()
            signed_in = await live.get(path)
            assert signed_in.status_code == 200, signed_in.text
            before_jobs = await jobs()

            # 1. Killed while the request waits inside its transaction.
            async with holding(owner_dsn, "LOCK TABLE jobs IN SHARE MODE"):
                pending = asyncio.create_task(
                    live.post(path, json={"label": "One"},
                              headers={**csrf, "Idempotency-Key": "chaos-key-one"})
                )  # fmt: skip
                await until(waiting_on_lock, "the request to wait inside its transaction", 60)
                kill()
                with pytest.raises(httpx.HTTPError):
                    await asyncio.wait_for(pending, 30)
            await until(app_idle, "the killed request to roll back", 60)
            assert await jobs() == before_jobs
            assert await keys() == []
            assert not await owner_sql(
                w.owner_url, "SELECT 1 FROM audit_logs WHERE action = 'project.checkpoint_request'"
            )

            # 2. Asked again after the restart: done once, then replayed.
            start()
            headers = {**csrf, "Idempotency-Key": "chaos-key-one"}
            first = await live.post(path, json={"label": "One"}, headers=headers)
            assert first.status_code == 202, first.text
            assert "Idempotent-Replayed" not in first.headers
            again = await live.post(path, json={"label": "One"}, headers=headers)
            assert (again.status_code, again.headers.get("Idempotent-Replayed")) == (202, "true")
            assert again.json() == first.json()
            assert await jobs() == before_jobs + 1

            # 3. Committed, then the process died with the answer: replayed after the restart.
            lost = {**csrf, "Idempotency-Key": "chaos-key-two"}
            assert (await live.post(path, json={"label": "Two"}, headers=lost)).status_code == 202
            kill()
            start()
            retried = await live.post(path, json={"label": "Two"}, headers=lost)
            assert (retried.status_code, retried.headers.get("Idempotent-Replayed")) == (
                202, "true"
            )  # fmt: skip
            assert await jobs() == before_jobs + 2
            assert await keys() == ["chaos-key-one", "chaos-key-two"]
        finally:
            await live.aclose()
