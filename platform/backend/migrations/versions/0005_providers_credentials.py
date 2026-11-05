"""Model providers and sealed provider credentials (05 §4.6, §1.1 SEALED; 09 SC-14; §7 rev 0005).

- ``model_providers``: platform rows (``organization_id IS NULL``) are readable by every tenant and
  writable by none; organization rows are tenant-isolated.
- ``provider_credentials``: tenant-isolated. The sealed payload columns (``ciphertext``, ``nonce``,
  ``wrapped_dek``) are not readable by ``aifp_app``/``aifp_readonly`` (column grants); only the
  worker's unseal path (``aifp_system``) reads them. Secret material is hard-deleted (SC-17).
- A credential can only point at a provider its organization can see: the platform's or its own.
  A trigger enforces this, because a foreign-key check ignores RLS.

Additions to 05 §4.6: ``last_latency_ms`` (latency of the last connection test, 13 §2.22) and
length checks on ``name``/``label``/``base_url``.

Revision ID: 0005_providers_credentials
Revises: 0004_platform_core
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import ORG_ID, sealed_column_grants, tenant_rls, updated_at_trigger

revision: str = "0005_providers_credentials"
down_revision: str | None = "0004_platform_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NIL_UUID = "'00000000-0000-0000-0000-000000000000'::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE model_providers (
          id                   uuid PRIMARY KEY,
          organization_id      uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,
          kind                 text NOT NULL
                                 CHECK (kind IN ('anthropic','openai','gemini','openai_compatible')),
          name                 text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
          base_url             text NULL CHECK (base_url IS NULL OR length(base_url) <= 2048),
          is_internal_endpoint boolean NOT NULL DEFAULT false,
          status               text NOT NULL DEFAULT 'active'
                                 CHECK (status IN ('active','disabled','error')),
          config               jsonb NOT NULL DEFAULT '{}',   -- shape: ProviderConfig
          last_check_at        timestamptz NULL,
          last_error           jsonb NULL,
          created_at           timestamptz NOT NULL DEFAULT now(),
          updated_at           timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_model_providers__compat_base_url
            CHECK (kind <> 'openai_compatible' OR base_url IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_model_providers__scope_name ON model_providers "
        f"(COALESCE(organization_id, {NIL_UUID}), name)"
    )
    op.execute(updated_at_trigger("model_providers"))
    op.execute("ALTER TABLE model_providers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE model_providers FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY platform_rows_read ON model_providers FOR SELECT "
        f"USING (organization_id IS NULL OR organization_id = {ORG_ID})"
    )
    op.execute(
        "CREATE POLICY tenant_insert ON model_providers FOR INSERT "
        f"WITH CHECK (organization_id = {ORG_ID})"
    )
    op.execute(
        "CREATE POLICY tenant_update ON model_providers FOR UPDATE "
        f"USING (organization_id = {ORG_ID}) WITH CHECK (organization_id = {ORG_ID})"
    )
    op.execute(
        f"CREATE POLICY tenant_delete ON model_providers FOR DELETE USING (organization_id = {ORG_ID})"
    )

    op.execute(
        """
        CREATE TABLE provider_credentials (
          id              uuid PRIMARY KEY,
          organization_id uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,
          provider_id     uuid NOT NULL REFERENCES model_providers(id) ON DELETE CASCADE,
          label           text NOT NULL CHECK (length(label) BETWEEN 1 AND 120),
          ciphertext      bytea NOT NULL,
          nonce           bytea NOT NULL CHECK (length(nonce) = 12),
          wrapped_dek     bytea NOT NULL,
          kek_id          integer NOT NULL CHECK (kek_id >= 1),
          fingerprint     text NOT NULL,
          status          text NOT NULL DEFAULT 'untested'
                            CHECK (status IN ('untested','valid','invalid')),
          last_tested_at  timestamptz NULL,
          last_error      jsonb NULL,                -- shape: CredentialTestError {outcome, code, message, http_status}
          last_latency_ms integer NULL CHECK (last_latency_ms IS NULL OR last_latency_ms >= 0),
          created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          rotated_at      timestamptz NULL
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_provider_credentials__one_per_scope ON provider_credentials "
        f"(provider_id, COALESCE(organization_id, {NIL_UUID}))"
    )
    op.execute(
        "CREATE INDEX ix_provider_credentials__org ON provider_credentials (organization_id)"
    )
    # The SC-17 re-wrap job selects rows still on an old KEK generation.
    op.execute("CREATE INDEX ix_provider_credentials__kek ON provider_credentials (kek_id)")
    for statement in tenant_rls("provider_credentials"):
        op.execute(statement)
    op.execute(sealed_column_grants("provider_credentials"))
    # Runs as the invoker, so for aifp_app the lookup sees only providers visible under RLS: the
    # platform's and the caller's own. An invisible provider (another tenant's) is rejected too.
    op.execute(
        """
        CREATE FUNCTION provider_credentials_scope() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE provider_org uuid;
        BEGIN
          SELECT organization_id INTO provider_org FROM model_providers WHERE id = NEW.provider_id;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'provider % is not visible to this organization', NEW.provider_id
              USING ERRCODE = 'check_violation';
          END IF;
          IF provider_org IS NOT NULL AND provider_org IS DISTINCT FROM NEW.organization_id THEN
            RAISE EXCEPTION 'a credential must belong to its provider''s organization'
              USING ERRCODE = 'check_violation';
          END IF;
          RETURN NEW;
        END $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_provider_credentials_scope "
        "BEFORE INSERT OR UPDATE OF provider_id, organization_id ON provider_credentials "
        "FOR EACH ROW EXECUTE FUNCTION provider_credentials_scope()"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS provider_credentials")
    op.execute("DROP FUNCTION IF EXISTS provider_credentials_scope()")
    op.execute("DROP TABLE IF EXISTS model_providers")
