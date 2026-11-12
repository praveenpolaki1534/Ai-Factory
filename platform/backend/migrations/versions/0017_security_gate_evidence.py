"""The ``security`` gate may record a result without a sandbox command (08 §B2, 09 SC-38).

``quality_gate_results`` requires at least one sandbox exec as evidence, except for gates whose
evidence is something else (``requirements_coverage``: links and test rows; ``code_review``: the
reviewer's findings). The basic ``security`` gate always scans the commit's files with the
platform's credential rules, and adds a dependency audit only where the sandbox can reach the
advisory database; its evidence is the scanned commit, so it joins that list.

Revision ID: 0017_security_gate_evidence
Revises: 0016_export_jobs
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0017_security_gate_evidence"
down_revision: str | None = "0016_export_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_quality_gate_results__evidence"
BEFORE = "'requirements_coverage','code_review'"
AFTER = "'requirements_coverage','code_review','security'"


def _check(gates: str) -> str:
    return (
        f"ALTER TABLE quality_gate_results ADD CONSTRAINT {NAME} CHECK ("
        f"status IN ('not_run','error') OR gate_type IN ({gates}) "
        "OR cardinality(evidence_exec_ids) >= 1)"
    )


def upgrade() -> None:
    # The original check was created unnamed (0010): find it by what it checks.
    op.execute(
        """
        DO $$
        DECLARE found text;
        BEGIN
          SELECT conname INTO found FROM pg_constraint
          WHERE conrelid = 'quality_gate_results'::regclass AND contype = 'c'
            AND pg_get_constraintdef(oid) LIKE '%cardinality(evidence_exec_ids)%';
          IF found IS NULL THEN
            RAISE EXCEPTION 'the evidence check on quality_gate_results was not found';
          END IF;
          EXECUTE format('ALTER TABLE quality_gate_results DROP CONSTRAINT %I', found);
        END $$;
        """
    )
    op.execute(_check(AFTER))


def downgrade() -> None:
    # Results that only the wider rule allows cannot stay under the narrower one.
    op.execute(
        "DELETE FROM quality_gate_results WHERE gate_type = 'security' "
        "AND status NOT IN ('not_run','error') AND cardinality(evidence_exec_ids) = 0"
    )
    op.execute(f"ALTER TABLE quality_gate_results DROP CONSTRAINT {NAME}")
    op.execute(_check(BEFORE))
