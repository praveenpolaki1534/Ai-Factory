"""Audit chain anchors outside the database (09 SC-43; P10 slice 9).

The worker writes the audit chains' heads to the object store once a day and checks the chains
against the anchors of the last days (:mod:`aifp.iam.audit_anchors`). Those runs are recorded in
``integrity_checks`` as a third kind, ``audit_anchors``; nothing else changes.

Revision ID: 0038_audit_anchors
Revises: 0037_org_plugins
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0038_audit_anchors"
down_revision: str | None = "0037_org_plugins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE integrity_checks DROP CONSTRAINT integrity_checks_kind_check")
    op.execute(
        "ALTER TABLE integrity_checks ADD CONSTRAINT integrity_checks_kind_check "
        "CHECK (kind IN ('audit_chain', 'false_passes', 'audit_anchors'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM integrity_checks WHERE kind = 'audit_anchors'")
    op.execute("ALTER TABLE integrity_checks DROP CONSTRAINT integrity_checks_kind_check")
    op.execute(
        "ALTER TABLE integrity_checks ADD CONSTRAINT integrity_checks_kind_check "
        "CHECK (kind IN ('audit_chain', 'false_passes'))"
    )
