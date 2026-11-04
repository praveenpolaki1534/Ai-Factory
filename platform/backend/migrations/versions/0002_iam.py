"""Identity and tenancy (05 §4.1, §7 rev 0002).

users, organizations, organization_members, user_sessions, user_tokens, api_tokens.
``users``, ``user_sessions`` and ``user_tokens`` are platform tables (no ``organization_id``, 05 §2);
``organizations`` is the tenant root and is scoped in the application layer (SC-08).

Revision ID: 0002_iam
Revises: 0001_extensions_helpers
Create Date: 2026-11-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, USER_ID, tenant_rls, updated_at_trigger

revision: str = "0002_iam"
down_revision: str | None = "0001_extensions_helpers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE users (
          id                 uuid PRIMARY KEY,
          email              citext NOT NULL,
          display_name       text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
          password_hash      text NULL,
          email_verified_at  timestamptz NULL,
          is_platform_admin  boolean NOT NULL DEFAULT false,
          failed_login_count integer NOT NULL DEFAULT 0,
          locked_until       timestamptz NULL,
          last_login_at      timestamptz NULL,
          default_organization_id uuid NULL,
          settings           jsonb NOT NULL DEFAULT '{{}}',
          deleted_at         timestamptz NULL,
          {TIMESTAMPS}
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_users__email ON users (email) WHERE deleted_at IS NULL")
    op.execute(updated_at_trigger("users"))

    op.execute(
        f"""
        CREATE TABLE organizations (
          id          uuid PRIMARY KEY,
          name        text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
          slug        text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{{1,62}}$'),
          settings    jsonb NOT NULL DEFAULT '{{}}',
          created_by  uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          deleted_at  timestamptz NULL,
          {TIMESTAMPS}
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_organizations__slug ON organizations (slug) WHERE deleted_at IS NULL"
    )
    op.execute(updated_at_trigger("organizations"))
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT fk_users__default_org FOREIGN KEY (default_organization_id) "
        "REFERENCES organizations(id) ON DELETE SET NULL"
    )

    op.execute(
        """
        CREATE TABLE organization_members (
          organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          role            text NOT NULL CHECK (role IN ('owner','admin','member','viewer')),
          invited_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          joined_at       timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (organization_id, user_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_organization_members__user ON organization_members (user_id)")
    for statement in tenant_rls("organization_members"):
        op.execute(statement)
    # A user may always read their own memberships (needed before any org is selected: /auth/me,
    # /orgs). Writes stay org-scoped through tenant_isolation.
    op.execute(
        f"CREATE POLICY own_memberships_read ON organization_members FOR SELECT "
        f"USING (user_id = {USER_ID})"
    )
    # "At least one owner per organization" (05 §4.1), checked at commit.
    op.execute(
        """
        CREATE FUNCTION organization_members_keep_owner() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF EXISTS (SELECT 1 FROM organizations o
                     WHERE o.id = OLD.organization_id AND o.deleted_at IS NULL)
             AND NOT EXISTS (SELECT 1 FROM organization_members m
                             WHERE m.organization_id = OLD.organization_id AND m.role = 'owner')
          THEN
            RAISE EXCEPTION 'organization % must keep at least one owner', OLD.organization_id
              USING ERRCODE = 'check_violation';
          END IF;
          RETURN NULL;
        END
        $$;
        """
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_organization_members_keep_owner "
        "AFTER UPDATE OR DELETE ON organization_members DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION organization_members_keep_owner()"
    )

    op.execute(
        """
        CREATE TABLE user_sessions (
          id                  uuid PRIMARY KEY,
          user_id             uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          token_hash          bytea NOT NULL,
          ip                  inet NULL,
          user_agent          text NULL,
          created_at          timestamptz NOT NULL DEFAULT now(),
          last_seen_at        timestamptz NOT NULL DEFAULT now(),
          idle_expires_at     timestamptz NOT NULL,
          absolute_expires_at timestamptz NOT NULL,
          revoked_at          timestamptz NULL
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_user_sessions__token ON user_sessions (token_hash)")
    op.execute(
        "CREATE INDEX ix_user_sessions__user ON user_sessions (user_id) WHERE revoked_at IS NULL"
    )

    op.execute(
        """
        CREATE TABLE user_tokens (
          id          uuid PRIMARY KEY,
          user_id     uuid NULL REFERENCES users(id) ON DELETE CASCADE,
          purpose     text NOT NULL CHECK (purpose IN ('email_verify','password_reset','org_invite')),
          token_hash  bytea NOT NULL,
          payload     jsonb NOT NULL DEFAULT '{}',
          expires_at  timestamptz NOT NULL,
          used_at     timestamptz NULL,
          created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_user_tokens__hash ON user_tokens (token_hash)")

    op.execute(
        """
        CREATE TABLE api_tokens (
          id              uuid PRIMARY KEY,
          organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          name            text NOT NULL,
          token_prefix    text NOT NULL,
          token_hash      bytea NOT NULL,
          scopes          text[] NOT NULL DEFAULT '{read}'
                          CHECK (scopes <@ ARRAY['read','write','admin']),
          expires_at      timestamptz NULL,
          last_used_at    timestamptz NULL,
          revoked_at      timestamptz NULL,
          created_at      timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_api_tokens__hash ON api_tokens (token_hash)")
    op.execute("CREATE INDEX ix_api_tokens__user ON api_tokens (user_id) WHERE revoked_at IS NULL")
    for statement in tenant_rls("api_tokens"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS api_tokens")
    op.execute("DROP TABLE IF EXISTS user_tokens")
    op.execute("DROP TABLE IF EXISTS user_sessions")
    op.execute("DROP TABLE IF EXISTS organization_members")
    op.execute("DROP FUNCTION IF EXISTS organization_members_keep_owner()")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS fk_users__default_org")
    op.execute("DROP TABLE IF EXISTS organizations")
    op.execute("DROP TABLE IF EXISTS users")
