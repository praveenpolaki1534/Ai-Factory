"""Gates through a live sandbox-runner on a real Docker engine (08 Parts B and C): the worker's
client, the runner, a hardened container and its PostgreSQL sidecar, end to end.

The runner is started from its own virtualenv (``platform/sandbox-runner/.venv``) on a free port,
with the test's workspace as its workspace root. Skipped without Docker, the sandbox image, the
PostgreSQL image or that virtualenv::

    docker build -t aifp/sbx-python312:latest platform/sandbox-images/python312
    (cd platform/sandbox-runner && uv sync)
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.runtime import Outcome
from aifp.gates.runner import GateRunner
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxService
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_db_migration_gate import ENV, INI, MAKO

pytestmark = pytest.mark.docker
RUNNER_DIR = Path(__file__).resolve().parents[3] / "sandbox-runner"
RUNNER_PYTHON = RUNNER_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
IMAGES = ("aifp/sbx-python312:latest", "postgres:16-alpine")
SECRET = "r" * 40

APP = """import os

from fastapi import FastAPI
from sqlalchemy import create_engine, text

app = FastAPI()
engine = create_engine(os.environ["DATABASE_URL"])


@app.get("/health")
def health() -> dict[str, object]:
    with engine.connect() as connection:
        count = connection.execute(text("select count(*) from items")).scalar_one()
    return {"status": "ok", "items": count}
"""
ITEMS = '''"""items"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "items",
        sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tags", postgresql.JSONB, nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_table("items")
'''
TESTS = """import os

from sqlalchemy import create_engine, text


def test_runs_on_its_own_empty_postgres() -> None:
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as connection:
        assert connection.dialect.name == "postgresql"
        name = connection.execute(text("select current_database()")).scalar_one()
        tables = connection.execute(
            text("select count(*) from information_schema.tables where table_schema = 'public'")
        ).scalar_one()
    assert name.startswith("d_")
    assert tables == 0
"""

API_TEST = """import os

import httpx


def test_health_over_http() -> None:
    answer = httpx.get(os.environ["APP_BASE_URL"] + "/health", timeout=10)
    assert answer.json() == {"status": "ok", "items": 0}
"""


def _ready() -> str | None:
    binary = shutil.which("docker")
    if binary is None or not RUNNER_PYTHON.is_file():
        return None
    try:
        for image in IMAGES:
            done = subprocess.run(
                [binary, "image", "inspect", image], capture_output=True, timeout=20, check=False
            )
            if done.returncode != 0:
                return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    return binary


@pytest.fixture
def runner(workspace: WorkspaceService) -> Iterator[str]:  # noqa: F811
    if _ready() is None:
        pytest.skip("needs Docker, the sandbox and PostgreSQL images, and the runner's virtualenv")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("AIFP_")},
        "AIFP_ENV": "local",
        "AIFP_SANDBOX_RUNTIME": "runc",
        "AIFP_WORKSPACE_ROOT": str(workspace.root),
        "AIFP_SANDBOX_RUNNER_KEYS": f"worker:{SECRET}",
    }
    process = subprocess.Popen(
        [
            str(RUNNER_PYTHON),
            "-m",
            "uvicorn",
            "sandbox_runner.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=RUNNER_DIR,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(f"{url}/healthz", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                if process.poll() is not None or time.monotonic() > deadline:
                    pytest.fail("the sandbox-runner did not start")
                time.sleep(0.3)
        yield url
    finally:
        process.terminate()
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(15)


def report(files: list[str]) -> list[tuple[str, dict[str, Any]]]:
    return [("task.report", {"status": "completed", "summary": "Done.", "changed_files": files})]


async def test_gates_run_in_a_container_with_postgres(world: World, runner: str) -> None:  # noqa: F811
    w = world
    root = w.executor.workspace.root
    client = RunnerSandbox(runner, key_id="worker", secret=SECRET, workspace_root=root)
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, client), probe_timeout_s=90
    )
    await plan(
        w,
        task(
            "service",
            owned_paths=["app/**", "tests/**", "migrations/**", "alembic.ini"],
            gates=["compile", "db_migration", "unit_tests", "backend_start", "api_tests"],
        ),
    )
    files = {
        "app/__init__.py": "",
        "app/main.py": APP,
        "tests/test_db.py": TESTS,
        "tests/api/test_health.py": API_TEST,
        "alembic.ini": INI,
        "migrations/env.py": ENV,
        "migrations/script.py.mako": MAKO,
        "migrations/versions/0001_items.py": ITEMS,
    }
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    try:
        outcome = await w.execute("service")
    finally:
        await client.aclose()
    service = await w.task("service")
    assert outcome is Outcome.REPORTED, service.last_error
    assert (service.status, service.merged_commit is not None) == ("completed", True)
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result -> 'metrics' ->> 'database', "
        "cardinality(evidence_exec_ids) FROM quality_gate_results ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("compile", "pass", None, 1),
        ("db_migration", "pass", "postgres", 3),  # PostgreSQL-only DDL, up, down and up again
        ("unit_tests", "pass", "postgres", 1),
        ("backend_start", "pass", "postgres", 2),  # the migration, then a healthy server
        ("api_tests", "pass", "postgres", 3),  # migration, server, the suite over HTTP
    ]
    sandboxes = await owner_sql(w.owner_url, "SELECT runner_host, status FROM sandbox_environments")
    assert [tuple(s) for s in sandboxes] == [("127.0.0.1", "destroyed")]
    # Nothing is left on the engine, and nothing the gates wrote reached the repository.
    names = subprocess.run(  # noqa: ASYNC221
        [shutil.which("docker") or "docker", "ps", "--all", "--format", "{{.Names}}"],
        capture_output=True,
        check=True,
    ).stdout.decode()
    assert "aifp-sbx-" not in names
    assert "aifp-db-" not in names
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert not list(tree.glob(".aifp-*"))
