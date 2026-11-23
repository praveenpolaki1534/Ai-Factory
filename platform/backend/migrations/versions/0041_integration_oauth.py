"""Signing in to project-management tools with OAuth (17 §6, E7).

``integration_connections`` gains:
- ``auth_kind``: ``token`` (a token the person pasted) or ``oauth`` (the tool's sign-in);
- ``api_base_url``: where the API is when it differs from the site (Jira Cloud's
  ``https://api.atlassian.com/ex/jira/<cloud id>``);
- ``token_expires_at`` and a sealed refresh token (columns ``refresh_*``). Only the worker
  unseals and replaces them.

``integration_oauth_states``: one sign-in under way. It holds:
- the hash of the state it was sent out with (the state itself never stored);
- the PKCE verifier, unreadable for ``aifp_app``, which the worker reads;
- the code the tool sent back, sealed by the api (columns ``code_*``);
- what became of it.

It expires after ten minutes.

Revision ID: 0041_integration_oauth
Revises: 0040_integrations
Create Date: 2026-11-21
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import sealed_columns_grants, tenant_rls

revision: str = "0041_integration_oauth"
down_revision: str | None = "0040_integrations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROVIDERS = "'jira','azure_devops','linear','trello','github_projects'"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE integration_connections
          ADD COLUMN auth_kind text NOT NULL DEFAULT 'token'
            CHECK (auth_kind IN ('token', 'oauth')),
          ADD COLUMN api_base_url text NULL CHECK (api_base_url IS NULL OR length(api_base_url) <= 300),
          ADD COLUMN token_expires_at timestamptz NULL,
          ADD COLUMN refresh_ciphertext bytea NULL,
          ADD COLUMN refresh_nonce bytea NULL CHECK (refresh_nonce IS NULL OR length(refresh_nonce) = 12),
          ADD COLUMN refresh_wrapped_dek bytea NULL,
          ADD COLUMN refresh_kek_id integer NULL CHECK (refresh_kek_id IS NULL OR refresh_kek_id >= 1),
          ADD CONSTRAINT ck_integration_connections__refresh
            CHECK ((refresh_ciphertext IS NULL) = (refresh_kek_id IS NULL))
        """
    )
    op.execute(sealed_columns_grants("integration_connections", ("token_", "refresh_")))

    op.execute(
        f"""
        CREATE TABLE integration_oauth_states (
          id                 uuid PRIMARY KEY,
          organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          provider           text NOT NULL CHECK (provider IN ({PROVIDERS})),
          name               text NULL CHECK (name IS NULL OR length(name) <= 100),
          base_url           text NULL CHECK (base_url IS NULL OR length(base_url) <= 300),
          state_hash         bytea NOT NULL UNIQUE,
          code_verifier      text NOT NULL,
          code_ciphertext    bytea NULL,
          code_nonce         bytea NULL CHECK (code_nonce IS NULL OR length(code_nonce) = 12),
          code_wrapped_dek   bytea NULL,
          code_kek_id        integer NULL CHECK (code_kek_id IS NULL OR code_kek_id >= 1),
          status             text NOT NULL CHECK (status IN ('started','exchanging','connected',
                               'failed')),
          error              text NULL CHECK (error IS NULL OR length(error) <= 500),
          connection_id      uuid NULL REFERENCES integration_connections(id) ON DELETE SET NULL,
          created_at         timestamptz NOT NULL DEFAULT now(),
          expires_at         timestamptz NOT NULL,
          CHECK ((code_ciphertext IS NULL) = (code_kek_id IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_integration_oauth_states__org ON integration_oauth_states "
        "(organization_id, created_at DESC)"
    )
    for statement in tenant_rls("integration_oauth_states"):
        op.execute(statement)
    # The sealed code and the verifier go to the tool from the worker only: the api writes them
    # and never reads them back.
    op.execute(
        """
        DO $$
        DECLARE cols text;
        BEGIN
          SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO cols
          FROM pg_attribute
          WHERE attrelid = 'integration_oauth_states'::regclass AND attnum > 0
            AND NOT attisdropped
            AND attname NOT IN ('code_ciphertext', 'code_nonce', 'code_wrapped_dek',
                                'code_verifier');
          EXECUTE 'REVOKE SELECT ON integration_oauth_states FROM aifp_app, aifp_readonly';
          EXECUTE format('GRANT SELECT (%s) ON integration_oauth_states TO aifp_app, '
                         'aifp_readonly', cols);
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE integration_oauth_states")
    op.execute(
        """
        ALTER TABLE integration_connections
          DROP CONSTRAINT ck_integration_connections__refresh,
          DROP COLUMN refresh_kek_id,
          DROP COLUMN refresh_wrapped_dek,
          DROP COLUMN refresh_nonce,
          DROP COLUMN refresh_ciphertext,
          DROP COLUMN token_expires_at,
          DROP COLUMN api_base_url,
          DROP COLUMN auth_kind
        """
    )
