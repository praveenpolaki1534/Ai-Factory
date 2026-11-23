"""Signing in to a plugin's MCP server with OAuth (FR-PLG-04; P10 slice 27).

``plugin_oauth_grants``: one sign-in to a remote MCP server, from its start to the tokens it
yields. ``started`` (the person was sent to the authorization server, with ``state_hash`` and
the PKCE ``code_verifier``), ``exchanging`` (the code came back, sealed, for the worker),
``connected`` (the worker exchanged it, keeps the tokens sealed and recorded what the server
offers in ``discovery``) or ``failed``. The api seals and cannot read back: the client secret a
registration or a person gave (``client_secret_*``), the returned code (``code_*``) and the
tokens (``token_*``, a JSON object with the access and refresh tokens); only the worker unseals
them, to exchange the code, call the server and refresh the tokens.

``org_plugins.oauth_grant_id``: the sign-in a plugin version calls its server with, instead of
a pasted token.

Revision ID: 0047_plugin_oauth
Revises: 0046_github_app
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import sealed_column_grants, sealed_columns_grants, tenant_rls

revision: str = "0047_plugin_oauth"
down_revision: str | None = "0046_github_app"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _sealed(prefix: str) -> str:
    return f"""
          {prefix}ciphertext   bytea NULL,
          {prefix}nonce        bytea NULL CHECK ({prefix}nonce IS NULL OR length({prefix}nonce) = 12),
          {prefix}wrapped_dek  bytea NULL,
          {prefix}kek_id       integer NULL CHECK ({prefix}kek_id IS NULL OR {prefix}kek_id >= 1),
          {prefix}fingerprint  text NULL,
          CHECK (({prefix}ciphertext IS NULL) = ({prefix}kek_id IS NULL)),"""


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE plugin_oauth_grants (
          id                      uuid PRIMARY KEY,
          organization_id         uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          user_id                 uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          server_url              text NOT NULL,
          resource                text NOT NULL,
          issuer                  text NOT NULL,
          authorization_endpoint  text NOT NULL,
          token_endpoint          text NOT NULL,
          client_id               text NOT NULL,
          registered              boolean NOT NULL,
          client_auth             text NOT NULL CHECK (client_auth IN ('none', 'post', 'basic')),
          scope                   text NULL,
          redirect_uri            text NOT NULL,
          state_hash              bytea NOT NULL,
          code_verifier           text NOT NULL,
          status                  text NOT NULL CHECK (status IN ('started', 'exchanging',
                                    'connected', 'failed')),
          error                   text NULL,{_sealed("client_secret_")}{_sealed("code_")}{_sealed("token_")}
          token_expires_at        timestamptz NULL,
          discovery               jsonb NULL CHECK (discovery IS NULL
                                    OR jsonb_typeof(discovery) = 'object'),
          discovered_at           timestamptz NULL,
          expires_at              timestamptz NOT NULL,
          created_at              timestamptz NOT NULL DEFAULT now(),
          updated_at              timestamptz NOT NULL DEFAULT now(),
          CHECK (status <> 'connected' OR token_kek_id IS NOT NULL)
        )
        """
    )
    for statement in tenant_rls("plugin_oauth_grants"):
        op.execute(statement)
    op.execute(sealed_columns_grants("plugin_oauth_grants", ("client_secret_", "code_", "token_")))
    # The api records a sign-in's progress and seals the returned code; the tokens and the
    # discovery are written by the worker (aifp_system).
    op.execute("REVOKE UPDATE ON plugin_oauth_grants FROM aifp_app")
    op.execute(
        "GRANT UPDATE (status, error, code_ciphertext, code_nonce, code_wrapped_dek, "
        "code_kek_id, code_fingerprint, updated_at) ON plugin_oauth_grants TO aifp_app"
    )
    op.execute(
        "ALTER TABLE org_plugins ADD COLUMN oauth_grant_id uuid NULL "
        "REFERENCES plugin_oauth_grants(id) ON DELETE SET NULL"
    )
    # A new column: the sealed-column grants are read from the catalog again (migrations.sql).
    op.execute(sealed_column_grants("org_plugins", prefix="token_"))


def downgrade() -> None:
    op.execute("ALTER TABLE org_plugins DROP COLUMN oauth_grant_id")
    op.execute(sealed_column_grants("org_plugins", prefix="token_"))
    op.execute("DROP TABLE plugin_oauth_grants")
