"""Organization playbooks (FR-PLG-05, E10.7; P10 slice 3).

``org_playbooks``: an organization's own instructions for one agent role, in versions. Each
version is scanned for prompt injection when it is written (09 SC-38) and keeps the result in
``scan``:

- ``blocked``: the scan found something critical; it can never be activated;
- ``scanned``: ready to activate (a version with warnings needs them acknowledged);
- ``active``: what that role's agents in the organization are given, at most one per
  ``(role, name)``;
- ``retired``: replaced by a newer version, or switched off.

A version's content is fixed once scanned: ``aifp_app`` may update only the status columns.

Revision ID: 0036_org_playbooks
Revises: 0035_fair_claim_index
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_rls

revision: str = "0036_org_playbooks"
down_revision: str | None = "0035_fair_claim_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE org_playbooks (
          id              uuid PRIMARY KEY,
          organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          role            text NOT NULL CHECK (role ~ '^[a-z][a-z0-9_]{1,62}$'),
          name            text NOT NULL CHECK (name ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
          version         integer NOT NULL CHECK (version >= 1),
          content         text NOT NULL CHECK (length(content) BETWEEN 1 AND 8000),
          content_sha256  bytea NOT NULL,
          status          text NOT NULL CHECK (status IN ('scanned', 'blocked', 'active',
                            'retired')),
          scan            jsonb NOT NULL CHECK (jsonb_typeof(scan) = 'object'),
          created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          activated_by    uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          activated_at    timestamptz NULL,
          retired_at      timestamptz NULL,
          UNIQUE (organization_id, role, name, version),
          CHECK (status <> 'active' OR activated_at IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_org_playbooks__active ON org_playbooks "
        "(organization_id, role, name) WHERE status = 'active'"
    )
    for statement in tenant_rls("org_playbooks"):
        op.execute(statement)
    op.execute("REVOKE UPDATE ON org_playbooks FROM aifp_app")
    op.execute(
        "GRANT UPDATE (status, activated_by, activated_at, retired_at) ON org_playbooks TO aifp_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE org_playbooks")
