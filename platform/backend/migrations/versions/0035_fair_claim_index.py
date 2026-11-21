"""An index for claiming jobs fairly across organizations (E10.1, P10 slice 1).

``ix_jobs__queued_org``: the queued jobs of each organization (NULL as the nil UUID) in claim
order, so a claim reads only the first few ready jobs of each organization instead of ranking the
whole queue (:data:`aifp.jobs.queue._CLAIM`).

Revision ID: 0035_fair_claim_index
Revises: 0034_audit_retention
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0035_fair_claim_index"
down_revision: str | None = "0034_audit_retention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_jobs__queued_org ON jobs ("
        "COALESCE(organization_id, '00000000-0000-0000-0000-000000000000'::uuid), "
        "priority DESC, run_after, id) WHERE status = 'queued'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_jobs__queued_org")
