"""Project memory gets a ``learning`` kind (gap analysis G-09).

One entry per failure fingerprint: what failed in which files and what fixed it, written by the
platform when a debugging checkpoint passes or a task's retry lands
(:mod:`aifp.context.learnings`). Only the CHECK on ``project_memory.kind`` widens; the table,
its indexes, grants and row-level security stay as they are.

Revision ID: 0039_memory_learning_kind
Revises: 0047_plugin_oauth (re-chained after main's migrations when the branches merged)
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0039_memory_learning_kind"
down_revision: str | None = "0047_plugin_oauth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'project_summary','architecture_summary','module_summary','convention','decision',"
    "'known_issue','execution_summary','task_status','agent_note','glossary','unified_spec'"
)


def _constrain(kinds: str) -> None:
    op.execute("ALTER TABLE project_memory DROP CONSTRAINT project_memory_kind_check")
    op.execute(
        f"ALTER TABLE project_memory ADD CONSTRAINT project_memory_kind_check "
        f"CHECK (kind IN ({kinds}))"
    )


def upgrade() -> None:
    _constrain(f"{KINDS},'learning'")


def downgrade() -> None:
    # Checkpoints name memory entries by id in a JSON snapshot, not by foreign key, and a restore
    # skips an id it no longer finds, so the learnings can go.
    op.execute("DELETE FROM project_memory WHERE kind = 'learning'")
    _constrain(KINDS)
