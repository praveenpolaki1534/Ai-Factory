"""Organization plugins: custom tools by manifest (FR-PLG-03, E10.7; P10 slice 4).

``org_plugins``: a manifest an organization installed, in versions. The manifest declares tools
(name, description, JSON Schema input, an https endpoint, the roles that may use them). It is
validated and scanned for prompt injection when installed (its descriptions become instructions
to a model): ``blocked`` (a critical finding, never activated), ``scanned``, ``active`` (at most
one version per plugin name) or ``retired``. A version's manifest is fixed: ``aifp_app`` may
update only the status columns.

The endpoint token, when given, is sealed like a provider key (05 §1.1 ``SEALED()``, columns
``token_*``): the api seals it and cannot read it back; the worker unseals it to call a tool.

Revision ID: 0037_org_plugins
Revises: 0036_org_playbooks
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import sealed_column_grants, tenant_rls

revision: str = "0037_org_plugins"
down_revision: str | None = "0036_org_playbooks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE org_plugins (
          id                 uuid PRIMARY KEY,
          organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          name               text NOT NULL CHECK (name ~ '^[a-z][a-z0-9_]{1,30}$'),
          version            integer NOT NULL CHECK (version >= 1),
          manifest           jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object'),
          manifest_sha256    bytea NOT NULL,
          hosts              text[] NOT NULL,
          status             text NOT NULL CHECK (status IN ('scanned', 'blocked', 'active',
                               'retired')),
          scan               jsonb NOT NULL CHECK (jsonb_typeof(scan) = 'object'),
          token_ciphertext   bytea NULL,
          token_nonce        bytea NULL CHECK (token_nonce IS NULL OR length(token_nonce) = 12),
          token_wrapped_dek  bytea NULL,
          token_kek_id       integer NULL CHECK (token_kek_id IS NULL OR token_kek_id >= 1),
          token_fingerprint  text NULL,
          created_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at         timestamptz NOT NULL DEFAULT now(),
          activated_by       uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          activated_at       timestamptz NULL,
          retired_at         timestamptz NULL,
          UNIQUE (organization_id, name, version),
          CHECK (status <> 'active' OR activated_at IS NOT NULL),
          CHECK ((token_ciphertext IS NULL) = (token_kek_id IS NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_org_plugins__active ON org_plugins (organization_id, name) "
        "WHERE status = 'active'"
    )
    for statement in tenant_rls("org_plugins"):
        op.execute(statement)
    op.execute(sealed_column_grants("org_plugins", prefix="token_"))
    op.execute("REVOKE UPDATE ON org_plugins FROM aifp_app")
    op.execute(
        "GRANT UPDATE (status, activated_by, activated_at, retired_at) ON org_plugins TO aifp_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE org_plugins")
