"""The ``security_review`` gate: the security reviewer's verdict under its own name (G-08).

The security reviewer's findings were recorded as a ``code_review`` gate result, so a run's
gates could not say which reviewer had failed it. They are now recorded as
``security_review`` (``aifp.gates.review.GATE_TYPES``). It is a result's gate type only: no
task lists it and no sandbox command runs for it, so only the two checks on
``quality_gate_results`` change: the gate names (named by 0021) and the gates that may record
a result without a sandbox command (0017), whose evidence here is the reviewer's findings.

Revision ID: 0041_review_security_review_gate
Revises: 0040_reqplan_questions
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0041_review_security_review_gate"
down_revision: str | None = "0040_reqplan_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GATE_CHECK = "ck_quality_gate_results__gate_type"
GATES_BEFORE = (
    "'requirements_coverage','install','compile','db_migration','backend_start','frontend_start',"
    "'unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',"
    "'code_review','build','runtime','equivalence','api_contract','visual_parity','extend_rules'"
)
GATES_AFTER = f"{GATES_BEFORE},'security_review'"

EVIDENCE_CHECK = "ck_quality_gate_results__evidence"
JUDGED_BEFORE = "'requirements_coverage','code_review','security','extend_rules'"
JUDGED_AFTER = f"{JUDGED_BEFORE},'security_review'"


def _checks(gates: str, judged: str) -> None:
    op.execute(f"ALTER TABLE quality_gate_results DROP CONSTRAINT {GATE_CHECK}")
    op.execute(
        f"ALTER TABLE quality_gate_results ADD CONSTRAINT {GATE_CHECK} "
        f"CHECK (gate_type IN ({gates}))"
    )
    op.execute(f"ALTER TABLE quality_gate_results DROP CONSTRAINT {EVIDENCE_CHECK}")
    op.execute(
        f"ALTER TABLE quality_gate_results ADD CONSTRAINT {EVIDENCE_CHECK} CHECK ("
        f"status IN ('not_run','error') OR gate_type IN ({judged}) "
        "OR cardinality(evidence_exec_ids) >= 1)"
    )


def upgrade() -> None:
    _checks(GATES_AFTER, JUDGED_AFTER)


def downgrade() -> None:
    # Before this revision a security review was recorded as a code review: put them back there.
    op.execute(
        "UPDATE quality_gate_results SET gate_type = 'code_review', "
        "result = jsonb_set(result, '{gate_type}', '\"code_review\"') "
        "WHERE gate_type = 'security_review'"
    )
    _checks(GATES_BEFORE, JUDGED_BEFORE)
