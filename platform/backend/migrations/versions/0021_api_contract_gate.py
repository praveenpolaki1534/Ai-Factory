"""The ``api_contract`` gate: the frontend's API calls against the backend's routes (08 §B2).

Gate names are CHECK-constrained where they are stored: a task's ``gates`` (0009), the
sandbox exec that ran for a gate and the gate result (0010). The checks were created unnamed;
each is found by what it checks, dropped and created again, named, with the new gate.

Revision ID: 0021_api_contract_gate
Revises: 0020_preview_route_lookup
Create Date: 2026-11-17
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0021_api_contract_gate"
down_revision: str | None = "0020_preview_route_lookup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "'requirements_coverage','install','compile','db_migration','backend_start','frontend_start',"
    "'unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',"
    "'code_review','build','runtime','equivalence'"
)
AFTER = f"{BEFORE},'api_contract'"

# table, column, named constraint, the check for a list of gate names
CHECKS = (
    ("execution_tasks", "gates", "ck_execution_tasks__gates", "gates <@ ARRAY[{}]::text[]"),
    ("sandbox_execs", "gate_type", "ck_sandbox_execs__gate_type", "gate_type IN ({})"),
    (
        "quality_gate_results",
        "gate_type",
        "ck_quality_gate_results__gate_type",
        "gate_type IN ({})",
    ),
)


def _drop(table: str, column: str, name: str) -> None:
    """Drop the check on ``column`` that lists the gate names, named or not."""
    op.execute(
        f"""
        DO $$
        DECLARE found text;
        BEGIN
          SELECT conname INTO found FROM pg_constraint
          WHERE conrelid = '{table}'::regclass AND contype = 'c'
            AND (conname = '{name}' OR (pg_get_constraintdef(oid) LIKE '%{column}%'
                 AND pg_get_constraintdef(oid) LIKE '%requirements_coverage%'
                 AND pg_get_constraintdef(oid) NOT LIKE '%cardinality%'));
          IF found IS NULL THEN
            RAISE EXCEPTION 'the gate check on {table}.{column} was not found';
          END IF;
          EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', found);
        END $$;
        """  # noqa: S608 - table, column and name are the constants in CHECKS
    )


def upgrade() -> None:
    for table, column, name, check in CHECKS:
        _drop(table, column, name)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check.format(AFTER)})")


def downgrade() -> None:
    # Rows that only the wider rule allows cannot stay under the narrower one.
    op.execute("UPDATE execution_tasks SET gates = array_remove(gates, 'api_contract')")
    op.execute("UPDATE sandbox_execs SET gate_type = NULL WHERE gate_type = 'api_contract'")
    op.execute("DELETE FROM quality_gate_results WHERE gate_type = 'api_contract'")
    for table, column, name, check in CHECKS:
        _drop(table, column, name)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check.format(BEFORE)})")
