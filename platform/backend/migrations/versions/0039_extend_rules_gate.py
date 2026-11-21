"""The ``extend_rules`` gate: an extend project's change held to the extend rules (17 §5.3, E4).

At the final checkpoint of an extend project's feature run, the change from the untouched code is
checked without running anything: no existing migration edited, no UI or styling library added
that the request did not ask for, no API endpoint removed, and (as warnings) no major dependency
upgrade and no hard-coded colour where the application has colour tokens.

Gate names are CHECK-constrained where they are stored (0021 named the checks); each is dropped
and created again with the new gate. Its evidence is the compared commits (metrics), not a
sandbox command, so it joins the gates exempt from the exec-evidence check (0017).

Revision ID: 0039_extend_rules_gate
Revises: 0038_extend_mode
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0039_extend_rules_gate"
down_revision: str | None = "0038_extend_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "'requirements_coverage','install','compile','db_migration','backend_start','frontend_start',"
    "'unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',"
    "'code_review','build','runtime','equivalence','api_contract','visual_parity'"
)
AFTER = f"{BEFORE},'extend_rules'"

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
EVIDENCE = "ck_quality_gate_results__evidence"
EXEMPT_BEFORE = "'requirements_coverage','code_review','security'"
EXEMPT_AFTER = f"{EXEMPT_BEFORE},'extend_rules'"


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


def _evidence(exempt: str) -> None:
    op.execute(f"ALTER TABLE quality_gate_results DROP CONSTRAINT {EVIDENCE}")
    op.execute(
        f"ALTER TABLE quality_gate_results ADD CONSTRAINT {EVIDENCE} CHECK ("
        f"status IN ('not_run','error') OR gate_type IN ({exempt}) "
        "OR cardinality(evidence_exec_ids) >= 1)"
    )


def upgrade() -> None:
    for table, column, name, check in CHECKS:
        _drop(table, column, name)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check.format(AFTER)})")
    _evidence(EXEMPT_AFTER)


def downgrade() -> None:
    # Rows that only the wider rules allow cannot stay under the narrower ones.
    op.execute("UPDATE execution_tasks SET gates = array_remove(gates, 'extend_rules')")
    op.execute("UPDATE sandbox_execs SET gate_type = NULL WHERE gate_type = 'extend_rules'")
    op.execute("DELETE FROM quality_gate_results WHERE gate_type = 'extend_rules'")
    _evidence(EXEMPT_BEFORE)
    for table, column, name, check in CHECKS:
        _drop(table, column, name)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check.format(BEFORE)})")
