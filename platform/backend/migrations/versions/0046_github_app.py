"""The GitHub App's installations as connections (17 §6, E14).

A connection's ``auth_kind`` may be ``github_app``: an installation of the platform's GitHub
App, reached with installation tokens the worker mints (an hour each). ``installation_id``,
``installation_owner`` and ``installation_owner_kind`` say which installation, and whose (an
organization or a user). A sign-in state's ``kind`` says whether it is an OAuth sign-in or an
installation, and ``installation_id`` holds what GitHub sent back.

Revision ID: 0046_github_app
Revises: 0045_webhook_registration
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0046_github_app"
down_revision: str | None = "0045_webhook_registration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE integration_connections DROP CONSTRAINT integration_connections_auth_kind_check"
    )
    op.execute(
        """
        ALTER TABLE integration_connections
          ADD CONSTRAINT integration_connections_auth_kind_check
            CHECK (auth_kind IN ('token', 'oauth', 'github_app')),
          ADD COLUMN installation_id bigint NULL,
          ADD COLUMN installation_owner text NULL
            CHECK (installation_owner IS NULL OR length(installation_owner) <= 100),
          ADD COLUMN installation_owner_kind text NULL
            CHECK (installation_owner_kind IS NULL
                   OR installation_owner_kind IN ('Organization', 'User')),
          ADD CONSTRAINT ck_integration_connections__installation
            CHECK ((auth_kind = 'github_app') = (installation_id IS NOT NULL))
        """
    )
    op.execute(
        """
        ALTER TABLE integration_oauth_states
          ADD COLUMN kind text NOT NULL DEFAULT 'oauth' CHECK (kind IN ('oauth', 'github_app')),
          ADD COLUMN installation_id bigint NULL
        """
    )
    # The column list readable by aifp_app is set again for the new columns (sealed ones hidden).
    op.execute(
        """
        DO $$
        DECLARE cols text;
        BEGIN
          SELECT string_agg(quote_ident(attname), ', ' ORDER BY attnum) INTO cols
          FROM pg_attribute
          WHERE attrelid = 'integration_connections'::regclass AND attnum > 0
            AND NOT attisdropped
            AND attname NOT IN ('token_ciphertext', 'token_nonce', 'token_wrapped_dek',
                                'refresh_ciphertext', 'refresh_nonce', 'refresh_wrapped_dek');
          EXECUTE 'REVOKE SELECT ON integration_connections FROM aifp_app, aifp_readonly';
          EXECUTE format('GRANT SELECT (%s) ON integration_connections TO aifp_app, '
                         'aifp_readonly', cols);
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
    op.execute("DELETE FROM integration_connections WHERE auth_kind = 'github_app'")
    op.execute("DELETE FROM integration_oauth_states WHERE kind = 'github_app'")
    op.execute(
        """
        ALTER TABLE integration_oauth_states
          DROP COLUMN installation_id,
          DROP COLUMN kind
        """
    )
    op.execute(
        """
        ALTER TABLE integration_connections
          DROP CONSTRAINT ck_integration_connections__installation,
          DROP CONSTRAINT integration_connections_auth_kind_check,
          DROP COLUMN installation_owner_kind,
          DROP COLUMN installation_owner,
          DROP COLUMN installation_id,
          ADD CONSTRAINT integration_connections_auth_kind_check
            CHECK (auth_kind IN ('token', 'oauth'))
        """
    )
