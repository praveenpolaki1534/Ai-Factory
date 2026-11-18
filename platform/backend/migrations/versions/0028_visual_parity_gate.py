"""The ``visual_parity`` gate: migrated screens measured against the source's (P6 UI slice 4).

When a migration keeps the source's UI, its final checkpoint opens the migrated pages in a
browser and compares what it measures with the source's pages (``aifp.migration.visual``). Gate
names are CHECK-constrained where they are stored (0021 named the checks); each is dropped and
created again with the new gate.

Revision ID: 0028_visual_parity_gate
Revises: 0027_migration_rewrite_ui
Create Date: 2026-11-18
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0028_visual_parity_gate"
down_revision: str | None = "0027_migration_rewrite_ui"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "'requirements_coverage','install','compile','db_migration','backend_start','frontend_start',"
    "'unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',"
    "'code_review','build','runtime','equivalence','api_contract'"
)
AFTER = f"{BEFORE},'visual_parity'"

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
    op.execute("UPDATE execution_tasks SET gates = array_remove(gates, 'visual_parity')")
    op.execute("UPDATE sandbox_execs SET gate_type = NULL WHERE gate_type = 'visual_parity'")
    op.execute("DELETE FROM quality_gate_results WHERE gate_type = 'visual_parity'")
    for table, column, name, check in CHECKS:
        _drop(table, column, name)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check.format(BEFORE)})")
