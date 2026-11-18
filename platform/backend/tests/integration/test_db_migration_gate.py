"""The ``db_migration`` gate (08 §B2): real Alembic migrations are applied to a fresh database,
taken back one step and applied again; a migration that cannot be reversed fails the attempt.
Real git, PostgreSQL and Alembic; a scripted model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.gates.runner import GateRunner
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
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
from tests.integration.test_gates_runtime import APP, gates_on

INI = "[alembic]\nscript_location = migrations\n"
ENV = """import os

from alembic import context
from sqlalchemy import create_engine

engine = create_engine(os.environ["DATABASE_URL"])
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()
"""
MAKO = '''"""${message}"""
revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
'''
ITEMS = '''"""items"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table("items", sa.Column("id", sa.Integer, primary_key=True))


def downgrade() -> None:
    op.drop_table("items")
'''
ORDERS = '''"""orders"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_table("orders", sa.Column("id", sa.Integer, primary_key=True))


def downgrade() -> None:
    raise NotImplementedError("orders cannot be removed")
'''
OWNED = ["app/**", "migrations/**", "alembic.ini"]


def report(files: list[str]) -> list[tuple[str, dict[str, Any]]]:
    return [("task.report", {"status": "completed", "summary": "Schema.", "changed_files": files})]


async def test_migrations_are_applied_reversed_and_reapplied(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(
        w,
        task("schema", owned_paths=OWNED, gates=["compile", "db_migration"]),
        task(
            "orders",
            owned_paths=["migrations/**"],
            gates=["db_migration"],
            depends_on=["schema"],
        ),
    )
    files = {
        "app/__init__.py": "",
        "app/main.py": APP,
        "alembic.ini": INI,
        "migrations/env.py": ENV,
        "migrations/script.py.mako": MAKO,
        "migrations/versions/0001_items.py": ITEMS,
    }
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    assert await w.execute("schema") is Outcome.REPORTED
    schema = await w.task("schema")
    assert (schema.status, schema.merged_commit is not None) == ("completed", True)
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, cardinality(evidence_exec_ids), result -> 'metrics' "
        "FROM quality_gate_results ORDER BY created_at",
    )
    assert [tuple(g[:3]) for g in gates] == [("compile", "pass", 1), ("db_migration", "pass", 3)]
    assert gates[1][3] == {
        "tool": "alembic",
        "database": "sqlite",
        "upgrade": "ok",
        "downgrade": "ok",
        "reapply": "ok",
    }
    execs = await owner_sql(
        w.owner_url,
        "SELECT argv, exit_code FROM sandbox_execs WHERE gate_type = 'db_migration' "
        "ORDER BY started_at",
    )
    assert [(e[0][-2:], e[1]) for e in execs] == [
        (["upgrade", "head"], 0),
        (["downgrade", "-1"], 0),
        (["upgrade", "head"], 0),
    ]
    # The throwaway database never reaches the repository.
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert not list(tree.glob(".aifp-db-*"))

    # A migration whose downgrade fails is refused, with the evidence.
    await w.tick()
    w.provider.turns = [
        [("fs.write_new", {"path": "migrations/versions/0002_orders.py", "content": ORDERS})],
        report(["migrations/versions/0002_orders.py"]),
    ]
    assert await w.execute("orders") is Outcome.FAILED
    orders = await w.task("orders")
    assert (orders.status, orders.merged_commit) == ("retrying", None)
    assert orders.last_error is not None
    [gate] = orders.last_error["gates"]
    assert (gate["gate_type"], gate["status"]) == ("db_migration", "fail")
    [blocker] = gate["blockers"]
    assert blocker["id"] == "db_migration-downgrade"
    assert "orders cannot be removed" in blocker["excerpt"]


class WithDatabase(LocalProcessSandbox):
    """The local backend, answering database requests the way the container runner does. The
    host `db` does not exist here: the tests check what the commands are given."""

    def __init__(self) -> None:
        self.asked = 0

    async def database(self, workdir: Path, image: str | None = None) -> str | None:
        self.asked += 1
        return f"postgresql://app:pw@db:5432/d_{self.asked}"


APP_DB = """import os

from fastapi import FastAPI

app = FastAPI()
URL = os.environ.get("DATABASE_URL", "")


@app.get("/health")
def health() -> dict[str, str]:
    if not URL.startswith("postgresql+psycopg://app:pw@db:5432/d_"):
        raise RuntimeError("no database")
    return {"status": "ok"}
"""
TEST_DB = """import os


def test_database_url() -> None:
    assert os.environ["DATABASE_URL"].startswith("postgresql+psycopg://app:pw@db:5432/d_")
"""


async def test_test_and_start_gates_get_their_own_database(world: World) -> None:  # noqa: F811
    w = world
    client = WithDatabase()
    w.executor.gates = GateRunner(
        w.sessions, SandboxService(w.sessions, client), probe_timeout_s=60
    )
    await plan(
        w,
        task(
            "service",
            owned_paths=["app/**", "tests/**"],
            gates=["compile", "unit_tests", "backend_start"],
        ),
        task(
            "schema",
            owned_paths=["migrations/**", "alembic.ini"],
            gates=["backend_start"],
            depends_on=["service"],
        ),
    )
    files = {"app/__init__.py": "", "app/main.py": APP_DB, "tests/test_db.py": TEST_DB}
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    assert await w.execute("service") is Outcome.REPORTED
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, result -> 'metrics' ->> 'database' "
        "FROM quality_gate_results ORDER BY created_at",
    )
    assert [tuple(g) for g in gates] == [
        ("compile", "pass", None),
        ("unit_tests", "pass", "postgres"),
        ("backend_start", "pass", "postgres"),
    ]
    assert client.asked == 2  # one empty database per gate

    # With migrations, the schema is applied before the server starts; here the database host
    # does not exist, so the migration fails and the gate says so instead of starting.
    await w.tick()
    files = {
        "alembic.ini": INI,
        "migrations/env.py": ENV,
        "migrations/script.py.mako": MAKO,
        "migrations/versions/0001_items.py": ITEMS,
    }
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    assert await w.execute("schema") is Outcome.FAILED
    schema = await w.task("schema")
    assert schema.last_error is not None
    [gate] = schema.last_error["gates"]
    assert (gate["gate_type"], gate["status"]) == ("backend_start", "fail")
    assert gate["blockers"][0]["id"] == "start-migrate"
    execs = await owner_sql(
        w.owner_url,
        "SELECT argv FROM sandbox_execs WHERE gate_type = 'backend_start' ORDER BY started_at",
    )
    assert execs[-1][0][-2:] == ["upgrade", "head"]  # the server was not started


APP_SQLITE = """import os

from fastapi import FastAPI
from sqlalchemy import create_engine, text

app = FastAPI()
engine = create_engine(os.environ["DATABASE_URL"])


@app.get("/health")
def health() -> dict[str, int]:
    with engine.connect() as connection:
        return {"items": connection.execute(text("SELECT count(*) FROM items")).scalar_one()}
"""


async def test_without_a_database_service_the_start_gates_migrate_a_sqlite_file(
    world: World,  # noqa: F811
) -> None:
    w = world
    gates_on(w)
    await plan(w, task("service", owned_paths=OWNED, gates=["backend_start", "runtime"]))
    files = {
        "app/__init__.py": "",
        "app/main.py": APP_SQLITE,
        "alembic.ini": INI,
        "migrations/env.py": ENV,
        "migrations/script.py.mako": MAKO,
        "migrations/versions/0001_items.py": ITEMS,
    }
    w.provider.turns = [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        report(sorted(files)),
    ]
    assert await w.execute("service") is Outcome.REPORTED, (await w.task("service")).last_error
    gates = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status, cardinality(evidence_exec_ids), "
        "result -> 'metrics' ->> 'database' FROM quality_gate_results ORDER BY created_at",
    )
    # Each gate applied the migrations to its own file, then started the server on it.
    assert [tuple(g) for g in gates] == [
        ("backend_start", "pass", 2, "sqlite"),
        ("runtime", "pass", 2, "sqlite"),
    ]
    tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    assert not list(tree.glob(".aifp-db-*"))
    assert (await w.task("service")).merged_commit is not None
