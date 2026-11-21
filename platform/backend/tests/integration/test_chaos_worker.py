"""Recovery and chaos with a real worker process (E8.4, P8 slice 7).

The worker runs as its own process (``python -m aifp.main_worker``) against the test database and
is killed outright (``Popen.kill``: SIGKILL, or TerminateProcess on Windows) at chosen moments.
Database locks pin those moments down: holding the project row stops the worker inside a version
job, and holding the job's queue row stops it after the job's work committed but before the job
is marked done. Then:

1. killed inside a checkpoint: the next worker delivers it again and it is done once;
2. killed after a restore committed: the next worker does not restore again (no second commit,
   no second version);
3. the database goes away (closed to new connections, every connection cut) while a checkpoint
   runs, for longer than a lease: the same worker process survives and finishes it once.

At the end every job has succeeded and the project has exactly the versions, tags, commits and
events those three jobs should leave. Real PostgreSQL, git and processes; no model calls.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from aifp.events.broker import asyncpg_dsn
from aifp.orchestrator import versions
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_run_views import base, owner
from tests.integration.test_version_restore import commit

BACKEND = Path(__file__).resolve().parents[2]
LEASE_S = 5
# Generous: a worker starts and the reaper runs every 60 s; a loaded machine is slower (P10 slice 1
# saw a busy one time out at 90 s). The test ends as soon as each condition holds.
WAIT_S = 300.0


class WorkerProcess:
    """One ``aifp.main_worker`` process on the test database."""

    def __init__(self, env: dict[str, str], log: Path) -> None:
        self.env = env
        self.log = log
        self.proc: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        with self.log.open("ab") as out:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "aifp.main_worker"],
                cwd=BACKEND,
                env=self.env,
                stdout=out,
                stderr=subprocess.STDOUT,
            )

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=30)

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


@contextmanager
def workers(env: dict[str, str], log: Path) -> Iterator[Callable[[], WorkerProcess]]:
    started: list[WorkerProcess] = []

    def new() -> WorkerProcess:
        worker = WorkerProcess(env, log)
        worker.start()
        started.append(worker)
        return worker

    try:
        yield new
    finally:
        for worker in started:
            worker.kill()


async def until(check: Callable[[], Awaitable[Any]], what: str, within: float = WAIT_S) -> Any:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        found = await check()
        if found:
            return found
        await asyncio.sleep(0.25)
    raise AssertionError(f"timed out waiting for {what}")


@asynccontextmanager
async def holding(dsn: str, sql: str, *args: Any) -> AsyncIterator[asyncpg.Connection]:
    """Hold the row locks ``sql`` takes until the block ends (then roll back)."""
    conn = await asyncpg.connect(dsn)
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute(sql, *args)
        yield conn
    finally:
        await tx.rollback()
        await conn.close()


async def test_a_killed_worker_and_a_lost_database_leave_no_duplicates(
    world: World,  # noqa: F811
    system_url: str,
    tmp_path: Path,
) -> None:
    w = world
    [role] = await owner_sql(
        w.owner_url, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user", {}
    )
    if not role.rolsuper:
        pytest.skip("cutting the worker's connections needs a superuser owner (local test cluster)")
    ws = w.executor.workspace
    repo = await ws.ensure_repo(w.org, w.project)
    first = await commit(ws, w, {"app/main.py": "print('v1')\n"}, "First delivery")
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() WHERE id = :r",
        {"r": w.run_id},
    )
    url = f"{base(w)}/versions"
    owner_dsn = asyncpg_dsn(w.owner_url)
    database = owner_dsn.rsplit("/", 1)[1].split("?", 1)[0]
    admin_dsn = owner_dsn.rsplit("/", 1)[0] + "/postgres"
    temp = tmp_path / "tmp"
    temp.mkdir()
    env = {
        **os.environ,
        "AIFP_DATABASE_URL": os.environ["AIFP_TEST_DATABASE_URL"],
        "AIFP_DATABASE_SYSTEM_URL": system_url,
        "AIFP_WORKSPACE_ROOT": str(ws.root),
        "AIFP_OBJECT_STORE_LOCAL_ROOT": str(tmp_path / "objects"),
        "AIFP_SANDBOX_BACKEND": "none",
        "AIFP_JOB_LEASE_S": str(LEASE_S),
        "AIFP_HEARTBEAT_S": "1",
        "AIFP_WORKER_CONCURRENCY": "2",
        # Its own heartbeat file, not a live worker's on this machine.
        "TMP": str(temp),
        "TEMP": str(temp),
        "TMPDIR": str(temp),
    }
    log = tmp_path / "worker.log"

    async def job_of(job_type: str) -> Any:
        rows = await owner_sql(
            w.owner_url,
            "SELECT id, status, attempts, lost_count, lease_expires_at < now() AS expired "
            "FROM jobs WHERE job_type = :t ORDER BY id DESC LIMIT 1",
            {"t": job_type},
        )
        return rows[0] if rows else None

    async def blocked_on_lock() -> bool:
        rows = await owner_sql(
            w.owner_url,
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND usename = 'aifp_app' AND wait_event_type = 'Lock'",
            {},
        )
        return bool(rows[0][0])

    async def versions_now() -> list[Any]:
        return await owner_sql(
            w.owner_url,
            "SELECT version_no, kind, label, commit_sha, stats FROM project_versions "
            "WHERE project_id = :p ORDER BY version_no",
            {"p": w.project},
        )

    lock_project = "SELECT 1 FROM projects WHERE id = $1 FOR UPDATE"
    try:
        with workers(env, log) as new_worker:
            # 1. Killed inside a checkpoint (waiting for the project row it needs).
            async with holding(owner_dsn, lock_project, w.project):
                assert (await owner(w).post(url, json={"label": "One"})).status_code == 202
                killed = new_worker()
                await until(blocked_on_lock, "the worker to wait inside the checkpoint")
                killed.kill()
            await until(
                lambda: _expired(job_of(versions.CHECKPOINT_JOB)), "the dead worker's lease"
            )
            survivor = new_worker()
            one = await until(lambda: _succeeded(job_of(versions.CHECKPOINT_JOB)), "the checkpoint")
            assert one.lost_count == 1  # delivered again after the kill
            [v1] = await versions_now()
            assert (v1.version_no, v1.label, v1.commit_sha.strip()) == (1, "One", first)

            # 2. Killed after a restore committed, before its job was marked done.
            second = await commit(ws, w, {"app/main.py": "print('v2')\n"}, "Second delivery")
            version_id = (await owner(w).get(url)).json()["items"][0]["id"]
            project_lock = await asyncpg.connect(owner_dsn)
            tx = project_lock.transaction()
            await tx.start()
            await project_lock.execute(lock_project, w.project)
            restoring = await owner(w).post(f"{url}/{version_id}/restore")
            assert restoring.status_code == 202, restoring.text
            await until(blocked_on_lock, "the worker to wait inside the restore")
            job = await job_of(versions.RESTORE_JOB)
            lock_job = "SELECT 1 FROM jobs WHERE id = $1 FOR UPDATE"
            async with holding(owner_dsn, lock_job, job.id):
                await tx.rollback()  # the restore goes on and commits ...
                await project_lock.close()
                await until(lambda: _restored(versions_now()), "the restore to commit")
                await asyncio.sleep(1.0)  # ... and waits on its queue row to be marked done
                survivor.kill()
            await until(lambda: _expired(job_of(versions.RESTORE_JOB)), "the dead worker's lease")
            survivor = new_worker()
            done = await until(lambda: _succeeded(job_of(versions.RESTORE_JOB)), "the restore")
            assert done.lost_count == 1
            restored_head = await ws.rev_parse(repo, "main")
            _, count, _ = await ws.git(repo, "rev-list", "--count", "main")
            assert count.strip() == "4"  # initial, two deliveries, one restore commit
            assert [(v.version_no, v.kind) for v in await versions_now()] == [
                (1, "manual"), (2, "pre_restore"), (3, "manual")
            ]  # fmt: skip

            # 3. The database goes away while a checkpoint runs, for longer than a lease.
            async with holding(owner_dsn, lock_project, w.project):
                assert (await owner(w).post(url, json={"label": "Three"})).status_code == 202
                await until(blocked_on_lock, "the worker to wait inside the checkpoint")
                admin = await asyncpg.connect(admin_dsn)
                try:
                    await admin.execute(f'ALTER DATABASE "{database}" ALLOW_CONNECTIONS false')
                    await admin.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = $1 AND usename IN ('aifp_app', 'aifp_system')",
                        database,
                    )
                finally:
                    await admin.close()
            await asyncio.sleep(LEASE_S + 3)  # down: nobody can connect
            await _reopen(admin_dsn, database)
            three = await until(
                lambda: _succeeded(job_of(versions.CHECKPOINT_JOB)), "the checkpoint", 2 * WAIT_S
            )
            assert survivor.alive, log.read_text(encoding="utf-8", errors="replace")[-3000:]
            assert three.attempts >= 2  # the first try lost its connection

        # Exactly what the three jobs should leave, nothing twice.
        found = await versions_now()
        assert [(v.version_no, v.kind, v.label) for v in found] == [
            (1, "manual", "One"),
            (2, "pre_restore", "before restoring v1"),
            (3, "manual", "restored from v1"),
            (4, "manual", "Three"),
        ]
        assert found[1].commit_sha.strip() == second
        assert found[2].commit_sha.strip() == found[3].commit_sha.strip() == restored_head
        _, tags, _ = await ws.git(repo, "tag", "--list", "aif/cp/*")
        assert sorted(tags.split()) == [
            "aif/cp/manual/1", "aif/cp/manual/3", "aif/cp/manual/4", "aif/cp/pre-restore/2"
        ]  # fmt: skip
        _, refs, _ = await ws.git(repo, "for-each-ref", "refs/aif/jobs")
        assert refs.strip() == ""
        events = await owner_sql(
            w.owner_url,
            "SELECT count(*) FROM run_events WHERE project_id = :p "
            "AND type = 'project.checkpoint_created'",
            {"p": w.project},
        )
        assert events[0][0] == 4
        statuses = await owner_sql(
            w.owner_url,
            "SELECT job_type, status FROM jobs WHERE job_type LIKE 'version_%' ORDER BY id",
            {},
        )
        assert [(r.job_type, r.status) for r in statuses] == [
            (versions.CHECKPOINT_JOB, "succeeded"),
            (versions.RESTORE_JOB, "succeeded"),
            (versions.CHECKPOINT_JOB, "succeeded"),
        ]
    finally:
        await _reopen(admin_dsn, database)


async def _reopen(admin_dsn: str, database: str) -> None:
    admin = await asyncpg.connect(admin_dsn)
    try:
        await admin.execute(f'ALTER DATABASE "{database}" ALLOW_CONNECTIONS true')
    finally:
        await admin.close()


async def _expired(job: Awaitable[Any]) -> bool:
    found = await job
    return bool(found is not None and found.status == "running" and found.expired)


async def _succeeded(job: Awaitable[Any]) -> Any:
    found = await job
    if found is not None and found.status in {"failed", "dead"}:
        pytest.fail(f"job {found.id} ended {found.status}")
    return found if found is not None and found.status == "succeeded" else None


async def _restored(rows: Awaitable[list[Any]]) -> bool:
    return any(r.kind == "pre_restore" for r in await rows)
