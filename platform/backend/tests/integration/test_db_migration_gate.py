"""The ``db_migration`` gate (08 §B2): real Alembic migrations are applied to a fresh database,
taken back one step and applied again; a migration that cannot be reversed fails the attempt.
Real git, PostgreSQL and Alembic; a scripted model."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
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
