"""Context error classes for agent executions (07 §5.6, §5.7).

``agent_executions.error_class`` gains two values:

- ``context_full``: the execution's conversation outgrew 85% of its context budget after old tool
  results were cleared; it ends ``interrupted`` and a continuation carries on (07 §5.7 step 4).
- ``context_overflow``: the provider refused the context as too large even after one rebuild, or
  an attempt filled its context too many times (07 §5.6). A counted failure.

Revision ID: 0013_context_error_classes
Revises: 0012_code_index
Create Date: 2026-11-09
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0013_context_error_classes"
down_revision: str | None = "0012_code_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "'provider_transient','provider_refusal','output_invalid','output_truncated','no_report',"
    "'turn_limit','stagnation','tool_error','lease_conflict','sandbox_unavailable',"
    "'budget_denied','worker_lost','cancelled','infra_exhausted','attempt_timeout','repetition',"
    "'no_progress'"
)
AFTER = f"{BEFORE},'context_full','context_overflow'"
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
    op.execute(
        "UPDATE agent_executions SET error_class = NULL "
        "WHERE error_class IN ('context_full', 'context_overflow')"
    )
    _check(BEFORE)
