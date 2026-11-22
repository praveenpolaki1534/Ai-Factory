"""Gate results bound to the tree they ran on (G-18).

``quality_gate_results.commit_sha`` binds a result to a commit. Two commits can hold exactly the
same files (a merge commit that changes nothing, a commit recreated with another message): their
trees are equal and so is everything a gate reads. ``tree_sha`` is that tree's hash
(``git rev-parse <commit>^{tree}``), filled when the result is recorded by a caller that has the
repository; null for results stored before this revision and for callers without it. Gate reuse
(:func:`aifp.gates.runner.reusable`) matches on the commit or on the tree.

Revision ID: 0039_release_gate_tree_hash
Revises: 0038_audit_anchors
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0039_release_gate_tree_hash"
down_revision: str | None = "0038_audit_anchors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE quality_gate_results ADD COLUMN tree_sha char(40) NULL "
        "CHECK (tree_sha ~ '^[0-9a-f]{40}$')"
    )
    op.execute(
        "CREATE INDEX ix_quality_gate_results__tree ON quality_gate_results "
        "(run_id, tree_sha, gate_type) WHERE tree_sha IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_quality_gate_results__tree")
    op.execute("ALTER TABLE quality_gate_results DROP COLUMN tree_sha")
