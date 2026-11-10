"""The task total error class for agent executions (08 §A9).

``agent_executions.error_class`` gains ``task_timeout``: the task's total time across all its
attempts (``execution_tasks.timeout_s``, 2 hours by default) ran out during this execution. The
task fails instead of retrying.

Revision ID: 0014_task_timeout_error_class
Revises: 0013_context_error_classes
Create Date: 2026-11-09
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014_task_timeout_error_class"
down_revision: str | None = "0013_context_error_classes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "'provider_transient','provider_refusal','output_invalid','output_truncated','no_report',"
    "'turn_limit','stagnation','tool_error','lease_conflict','sandbox_unavailable',"
    "'budget_denied','worker_lost','cancelled','infra_exhausted','attempt_timeout','repetition',"
    "'no_progress','context_full','context_overflow'"
)
AFTER = f"{BEFORE},'task_timeout'"
CONSTRAINT = "agent_executions_error_class_check"


def _check(values: str) -> None:
    op.execute(f"ALTER TABLE agent_executions DROP CONSTRAINT {CONSTRAINT}")
    op.execute(
        f"ALTER TABLE agent_executions ADD CONSTRAINT {CONSTRAINT} "
        f"CHECK (error_class IN ({values}))"
    )


def upgrade() -> None:
    _check(AFTER)


def downgrade() -> None:
    op.execute("UPDATE agent_executions SET error_class = NULL WHERE error_class = 'task_timeout'")
    _check(BEFORE)
