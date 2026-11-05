"""Personal API tokens: complete ``api_tokens`` for 09 SC-03 and 13 §2.3 (05 §4.1, §7 rev 0006).

0002 created the table. This revision:

- adds ``last_used_ip`` (SC-03 records when and from where a token was last used);
- requires ``expires_at``, at most 90 days after ``created_at``; requires at least one scope;
  bounds ``name`` and checks the display prefix format;
- column grants: ``token_hash`` is not readable by ``aifp_app``/``aifp_readonly``, and ``aifp_app``
  may update only ``revoked_at``, ``last_used_at`` and ``last_used_ip`` and may not delete. An
  issued token's organization, user, scopes and expiry cannot be changed, and revoked tokens stay
  for the audit trail;
- ``own_api_tokens_read``/``own_api_tokens_revoke`` policies: a user lists and revokes their own
  tokens across organizations (``app.user_id``), as account settings need;
- ``aifp_api_token_lookup(bytea)``: bearer authentication must find a token before the
  organization is known, and RLS hides it until then. This SECURITY DEFINER function, owned by
  the BYPASSRLS role ``aifp_system``, takes the SHA-256 of a presented token and returns it only
  if it is valid: not revoked, not expired, user and organization not deleted, and the user still a
  member. Knowing the hash requires knowing the token.

No row can exist yet (nothing issued tokens before this revision), so ``SET NOT NULL`` is safe.

Revision ID: 0006_api_tokens
Revises: 0005_providers_credentials
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import USER_ID

revision: str = "0006_api_tokens"
down_revision: str | None = "0005_providers_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

READABLE = (
    "id, organization_id, user_id, name, token_prefix, scopes, expires_at, "
    "last_used_at, last_used_ip, revoked_at, created_at"
)
WRITABLE = "revoked_at, last_used_at, last_used_ip"


def upgrade() -> None:
    op.execute("ALTER TABLE api_tokens ADD COLUMN last_used_ip inet NULL")
    op.execute("ALTER TABLE api_tokens ALTER COLUMN expires_at SET NOT NULL")
    op.execute(
        """
        ALTER TABLE api_tokens
          ADD CONSTRAINT ck_api_tokens__expiry
            CHECK (expires_at > created_at AND expires_at <= created_at + interval '90 days'),
          ADD CONSTRAINT ck_api_tokens__scopes CHECK (cardinality(scopes) BETWEEN 1 AND 3),
          ADD CONSTRAINT ck_api_tokens__name CHECK (length(name) BETWEEN 1 AND 120),
          ADD CONSTRAINT ck_api_tokens__prefix CHECK (token_prefix ~ '^aifp_pat_[A-Za-z0-9_-]{6}$')
        """
    )

    op.execute("REVOKE SELECT, UPDATE, DELETE ON api_tokens FROM aifp_app")
    op.execute("REVOKE SELECT ON api_tokens FROM aifp_readonly")
    op.execute(f"GRANT SELECT ({READABLE}) ON api_tokens TO aifp_app, aifp_readonly")
    op.execute(f"GRANT UPDATE ({WRITABLE}) ON api_tokens TO aifp_app")

    op.execute(
        f"CREATE POLICY own_api_tokens_read ON api_tokens FOR SELECT USING (user_id = {USER_ID})"
    )
    op.execute(
        f"CREATE POLICY own_api_tokens_revoke ON api_tokens FOR UPDATE "
        f"USING (user_id = {USER_ID}) WITH CHECK (user_id = {USER_ID})"
    )

    op.execute(
        """
        CREATE FUNCTION aifp_api_token_lookup(p_token_hash bytea)
        RETURNS TABLE (
          id uuid, organization_id uuid, user_id uuid, scopes text[],
          last_used_at timestamptz, last_used_ip inet
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT t.id, t.organization_id, t.user_id, t.scopes, t.last_used_at, t.last_used_ip
          FROM api_tokens t
          JOIN users u ON u.id = t.user_id AND u.deleted_at IS NULL
          JOIN organizations o ON o.id = t.organization_id AND o.deleted_at IS NULL
          JOIN organization_members m
            ON m.organization_id = t.organization_id AND m.user_id = t.user_id
          WHERE t.token_hash = p_token_hash
            AND t.revoked_at IS NULL
            AND t.expires_at > now()
        $$;
        """
    )
    op.execute("ALTER FUNCTION aifp_api_token_lookup(bytea) OWNER TO aifp_system")
    op.execute("REVOKE ALL ON FUNCTION aifp_api_token_lookup(bytea) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION aifp_api_token_lookup(bytea) TO aifp_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS aifp_api_token_lookup(bytea)")
    op.execute("DROP POLICY IF EXISTS own_api_tokens_revoke ON api_tokens")
    op.execute("DROP POLICY IF EXISTS own_api_tokens_read ON api_tokens")
    op.execute("REVOKE SELECT, UPDATE ON api_tokens FROM aifp_app, aifp_readonly")
    op.execute("GRANT SELECT, UPDATE, DELETE ON api_tokens TO aifp_app")
    op.execute("GRANT SELECT ON api_tokens TO aifp_readonly")
    op.execute(
        """
        ALTER TABLE api_tokens
          DROP CONSTRAINT IF EXISTS ck_api_tokens__prefix,
          DROP CONSTRAINT IF EXISTS ck_api_tokens__name,
          DROP CONSTRAINT IF EXISTS ck_api_tokens__scopes,
          DROP CONSTRAINT IF EXISTS ck_api_tokens__expiry
        """
    )
    op.execute("ALTER TABLE api_tokens ALTER COLUMN expires_at DROP NOT NULL")
    op.execute("ALTER TABLE api_tokens DROP COLUMN IF EXISTS last_used_ip")
