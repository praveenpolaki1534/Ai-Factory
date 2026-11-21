"""Scheduled integrity checks of a deployed platform (09 SC-43, 11 §11 SM-07; P8 slice 13).

``integrity_checks``: one row per check the worker ran (``audit_chain``: every audit hash chain
verified; ``false_passes``: the false-pass audit over the recent gate results), with its status
(``ok``, ``findings`` or ``error``), a summary and the first findings. Platform data, no tenant:
the worker (``aifp_system``) writes it, the api reads it for platform admins only.

Revision ID: 0033_integrity_checks
Revises: 0032_audit_hash_chain
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0033_integrity_checks"
down_revision: str | None = "0032_audit_hash_chain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE integrity_checks (
          id           uuid PRIMARY KEY,
          kind         text NOT NULL CHECK (kind IN ('audit_chain', 'false_passes')),
          status       text NOT NULL CHECK (status IN ('ok', 'findings', 'error')),
          summary      jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(summary) = 'object'),
          findings     jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(findings) = 'array'),
          started_at   timestamptz NOT NULL,
          finished_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_integrity_checks__kind_time ON integrity_checks (kind, finished_at DESC)"
    )
    op.execute("REVOKE ALL ON integrity_checks FROM PUBLIC")
    op.execute("REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON integrity_checks FROM aifp_app")
    op.execute("GRANT SELECT ON integrity_checks TO aifp_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON integrity_checks TO aifp_system")


def downgrade() -> None:
    op.execute("DROP TABLE integrity_checks")
