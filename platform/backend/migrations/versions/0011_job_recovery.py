"""Job recovery: find jobs whose deliveries ran out (08 §A14).

The orchestrator tick looks up ``dead`` jobs by ``(job_type, dedupe_key)`` for the work it is
waiting on (a running task's ``task_execute``, a running checkpoint's ``gate_run``, a planning
run's ``run_plan``). Dead jobs are rare, so a partial index keeps that lookup cheap without
indexing the whole queue.

Revision ID: 0011_job_recovery
Revises: 0010_execution_quality
Create Date: 2026-11-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0011_job_recovery"
down_revision: str | None = "0010_execution_quality"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_jobs__dead ON jobs (job_type, dedupe_key) "
        "WHERE status = 'dead' AND dedupe_key IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_jobs__dead")
