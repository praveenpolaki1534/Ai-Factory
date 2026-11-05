"""Model registry, routing policies and the usage/cost ledger (05 §4.6, §7 rev 0007; 06 §5, §9; 07 §7).

- ``model_configurations``: the registry. Platform rows (``organization_id IS NULL``) are readable by
  every tenant; tenants write only their own rows. Platform rows are written by the seed (as
  ``aifp_system``) or by a platform admin through the api (``platform_admin_write`` policies, keyed on
  ``app.platform_admin``, which the api sets only after checking ``users.is_platform_admin``).
  A trigger keeps a configuration on a provider its scope can see (an FK check ignores RLS).
- ``routing_policies``: versioned, one active row per (organization, project) scope; same RLS shape.
- ``model_usage``: one row per transport call (06 §7.1). ``aifp_app`` may not delete rows.
- ``token_usage``: rollups written by the system rollup job; read-only for ``aifp_app``.
- ``budgets``: hierarchical budgets with reservation counters (07 §7). No deletes by ``aifp_app``.
- ``cost_records``: append-only money movements; ``aifp_app`` may only INSERT and SELECT.

``model_usage`` and ``token_usage`` rows may only reference models visible to their organization
(trigger ``model_config_visible``). The foreign keys from ``agent_executions``, ``execution_runs`` and
``execution_tasks`` (05 §4.6) are added by the orchestration revision that creates those tables.

Additions to 05 §4.6: length/range checks, ``jsonb`` shape checks, ``ix_model_configurations__org``,
a unique (scope, version) index on ``routing_policies``, and the visibility triggers.

Revision ID: 0007_llm_registry_ledger
Revises: 0006_api_tokens
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import ORG_ID, PLATFORM_ADMIN, TIMESTAMPS, tenant_rls, updated_at_trigger

revision: str = "0007_llm_registry_ledger"
down_revision: str | None = "0006_api_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NIL_UUID = "'00000000-0000-0000-0000-000000000000'::uuid"
TIERS = "ARRAY['t1_light','t2_balanced','t3_reasoning']"
EFFORTS = "('low','medium','high','xhigh','max')"
PRICE = "numeric(12,6) NULL CHECK ({col} IS NULL OR {col} >= 0)"


def _price(column: str) -> str:
    return f"{column} " + PRICE.format(col=column)


def _platform_scoped_rls(table: str) -> list[str]:
    """Platform rows readable by all tenants; tenants write their own; platform admins the rest."""
    return [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY platform_rows_read ON {table} FOR SELECT "
        f"USING (organization_id IS NULL OR organization_id = {ORG_ID})",
        f"CREATE POLICY tenant_insert ON {table} FOR INSERT WITH CHECK (organization_id = {ORG_ID})",
        f"CREATE POLICY tenant_update ON {table} FOR UPDATE "
        f"USING (organization_id = {ORG_ID}) WITH CHECK (organization_id = {ORG_ID})",
        f"CREATE POLICY tenant_delete ON {table} FOR DELETE USING (organization_id = {ORG_ID})",
        f"CREATE POLICY platform_admin_insert ON {table} FOR INSERT "
        f"WITH CHECK (organization_id IS NULL AND {PLATFORM_ADMIN})",
        f"CREATE POLICY platform_admin_update ON {table} FOR UPDATE "
        f"USING (organization_id IS NULL AND {PLATFORM_ADMIN}) "
        f"WITH CHECK (organization_id IS NULL AND {PLATFORM_ADMIN})",
    ]


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE model_configurations (
          id                            uuid PRIMARY KEY,
          organization_id               uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,
          provider_id                   uuid NOT NULL REFERENCES model_providers(id) ON DELETE CASCADE,
          model_id                      text NOT NULL CHECK (length(model_id) BETWEEN 1 AND 200),
          display_name                  text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
          tier_eligibility              text[] NOT NULL CHECK (cardinality(tier_eligibility) >= 1
                                          AND tier_eligibility <@ {TIERS}),
          max_input_tokens              integer NOT NULL CHECK (max_input_tokens > 0),
          max_output_tokens             integer NOT NULL CHECK (max_output_tokens > 0),
          pricing_kind                  text NOT NULL DEFAULT 'api'
                                          CHECK (pricing_kind IN ('api','self_hosted')),
          pricing_status                text NOT NULL DEFAULT 'unverified'
                                          CHECK (pricing_status IN ('verified','unverified','stale')),
          {_price("price_input_per_mtok")},
          {_price("price_output_per_mtok")},
          {_price("price_cache_read_per_mtok")},
          {_price("price_cache_write_5m_per_mtok")},
          {_price("price_cache_write_1h_per_mtok")},
          price_derived                 text[] NOT NULL DEFAULT '{{}}',
          price_tiers                   jsonb NOT NULL DEFAULT '[]'
                                          CHECK (jsonb_typeof(price_tiers) = 'array'),
          batch_discount                numeric(4,3) NULL CHECK (batch_discount BETWEEN 0 AND 1),
          {_price("infra_cost_per_hour")},
          {_price("infra_cost_per_mtok")},
          pricing_source_url            text NULL CHECK (length(pricing_source_url) <= 2048),
          pricing_verified_at           timestamptz NULL,
          pricing_verified_by           uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          capabilities                  jsonb NOT NULL DEFAULT '{{}}'
                                          CHECK (jsonb_typeof(capabilities) = 'object'),
          effort_levels_allowed         text[] NOT NULL DEFAULT '{{low,medium,high,xhigh,max}}'
                                          CHECK (effort_levels_allowed
                                                 <@ ARRAY['low','medium','high','xhigh','max']),
          requires_retention_days       integer NULL CHECK (requires_retention_days > 0),
          availability_status           text NOT NULL DEFAULT 'available'
                                          CHECK (availability_status IN
                                                 ('available','degraded','unavailable','disabled')),
          priority                      integer NOT NULL DEFAULT 100
                                          CHECK (priority BETWEEN 0 AND 10000),
          enabled                       boolean NOT NULL DEFAULT false,
          {TIMESTAMPS},
          UNIQUE (provider_id, model_id),
          CONSTRAINT ck_model_configurations__verified CHECK (
            pricing_status = 'unverified'
            OR (pricing_verified_at IS NOT NULL AND pricing_source_url IS NOT NULL
                AND (pricing_kind = 'self_hosted'
                     OR (price_input_per_mtok IS NOT NULL AND price_output_per_mtok IS NOT NULL))))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_model_configurations__enabled ON model_configurations "
        "USING gin (tier_eligibility) WHERE enabled"
    )
    op.execute(
        "CREATE INDEX ix_model_configurations__org ON model_configurations (organization_id)"
    )
    op.execute(updated_at_trigger("model_configurations"))
    for statement in _platform_scoped_rls("model_configurations"):
        op.execute(statement)
    op.execute(
        """
        CREATE FUNCTION model_configurations_scope() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE provider_org uuid;
        BEGIN
          SELECT organization_id INTO provider_org FROM model_providers WHERE id = NEW.provider_id;
          IF NOT FOUND
             OR (provider_org IS NOT NULL AND provider_org IS DISTINCT FROM NEW.organization_id) THEN
            RAISE EXCEPTION 'provider % is not visible to this model configuration', NEW.provider_id
              USING ERRCODE = 'foreign_key_violation';
          END IF;
          RETURN NEW;
        END
        $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_model_configurations_scope BEFORE INSERT OR UPDATE OF provider_id, "
        "organization_id ON model_configurations "
        "FOR EACH ROW EXECUTE FUNCTION model_configurations_scope()"
    )

    op.execute(
        """
        CREATE TABLE routing_policies (
          id              uuid PRIMARY KEY,
          organization_id uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,
          project_id      uuid NULL,
          name            text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
          version         integer NOT NULL CHECK (version >= 1),
          rules           jsonb NOT NULL CHECK (jsonb_typeof(rules) = 'object'),
          is_active       boolean NOT NULL DEFAULT false,
          created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          CHECK (project_id IS NULL OR organization_id IS NOT NULL),
          FOREIGN KEY (organization_id, project_id)
            REFERENCES projects (organization_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_routing_policies__active_scope ON routing_policies "
        f"(COALESCE(organization_id, {NIL_UUID}), COALESCE(project_id, {NIL_UUID})) "
        "WHERE is_active"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_routing_policies__version ON routing_policies "
        f"(COALESCE(organization_id, {NIL_UUID}), COALESCE(project_id, {NIL_UUID}), version)"
    )
    for statement in _platform_scoped_rls("routing_policies"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE model_usage (
          id                          uuid PRIMARY KEY,
          organization_id             uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          project_id                  uuid NULL,
          run_id                      uuid NULL,
          task_id                     uuid NULL,
          agent_execution_id          uuid NULL,
          model_config_id             uuid NOT NULL REFERENCES model_configurations(id),
          provider                    text NOT NULL,
          model                       text NOT NULL,
          tier                        text NOT NULL CHECK (tier = ANY ({TIERS})),
          effort                      text NULL CHECK (effort IN {EFFORTS}),
          call_kind                   text NOT NULL DEFAULT 'generate'
                                        CHECK (call_kind IN ('generate','count_tokens','embed',
                                                             'batch','health_probe')),
          routing_reason              text NOT NULL DEFAULT 'default'
                                        CHECK (routing_reason IN ('default','escalation','fallback',
                                               'budget_downgrade','policy_override')),
          reason_codes                text[] NOT NULL DEFAULT '{{}}',
          routing_policy_id           uuid NULL REFERENCES routing_policies(id) ON DELETE SET NULL,
          served_by_fallback          boolean NOT NULL DEFAULT false,
          retry_no                    smallint NOT NULL DEFAULT 0 CHECK (retry_no >= 0),
          input_tokens                integer NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
          output_tokens               integer NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
          cache_read_input_tokens     integer NOT NULL DEFAULT 0 CHECK (cache_read_input_tokens >= 0),
          cache_write_5m_input_tokens integer NOT NULL DEFAULT 0
                                        CHECK (cache_write_5m_input_tokens >= 0),
          cache_write_1h_input_tokens integer NOT NULL DEFAULT 0
                                        CHECK (cache_write_1h_input_tokens >= 0),
          cache_write_input_tokens    integer GENERATED ALWAYS AS
                                        (cache_write_5m_input_tokens + cache_write_1h_input_tokens) STORED,
          reasoning_tokens            integer NULL,
          prefix_tokens               integer NULL,
          cache_plan                  jsonb NULL,
          estimated_cost_usd          numeric(14,6) NOT NULL DEFAULT 0,
          cost_usd                    numeric(14,6) NOT NULL DEFAULT 0,
          usage_source                text NOT NULL DEFAULT 'provider'
                                        CHECK (usage_source IN ('provider','estimated','unknown')),
          settlement_status           text NOT NULL DEFAULT 'pending'
                                        CHECK (settlement_status IN ('pending','settled',
                                                                     'settlement_missing')),
          latency_ms                  integer NULL,
          ttft_ms                     integer NULL,
          status                      text NOT NULL CHECK (status IN ('success','retryable_error',
                                                                      'fatal_error','cancelled')),
          error_code                  text NULL,
          stop_reason                 text NULL,
          provider_request_id         text NULL,
          prompt_sha256               bytea NULL,
          metadata                    jsonb NOT NULL DEFAULT '{{}}'
                                        CHECK (jsonb_typeof(metadata) = 'object'),
          created_at                  timestamptz NOT NULL DEFAULT now(),
          FOREIGN KEY (organization_id, project_id)
            REFERENCES projects (organization_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_model_usage__project_time ON model_usage (project_id, created_at)")
    op.execute("CREATE INDEX ix_model_usage__exec ON model_usage (agent_execution_id)")
    op.execute("CREATE INDEX ix_model_usage__org_time ON model_usage (organization_id, created_at)")
    op.execute(
        "CREATE INDEX ix_model_usage__unsettled ON model_usage (created_at) "
        "WHERE settlement_status <> 'settled'"
    )
    for statement in tenant_rls("model_usage"):
        op.execute(statement)

    op.execute(
        """
        CREATE TABLE token_usage (
          id                       uuid PRIMARY KEY,
          organization_id          uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          project_id               uuid NULL,
          run_id                   uuid NULL,
          day                      date NOT NULL,
          model_config_id          uuid NOT NULL REFERENCES model_configurations(id),
          agent_role               text NOT NULL DEFAULT '',
          tier                     text NOT NULL,
          calls                    integer NOT NULL DEFAULT 0,
          failed_calls             integer NOT NULL DEFAULT 0,
          input_tokens             bigint NOT NULL DEFAULT 0,
          output_tokens            bigint NOT NULL DEFAULT 0,
          cache_read_input_tokens  bigint NOT NULL DEFAULT 0,
          cache_write_input_tokens bigint NOT NULL DEFAULT 0,
          cost_usd                 numeric(14,6) NOT NULL DEFAULT 0,
          failed_cost_usd          numeric(14,6) NOT NULL DEFAULT 0,
          updated_at               timestamptz NOT NULL DEFAULT now(),
          FOREIGN KEY (organization_id, project_id)
            REFERENCES projects (organization_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_token_usage__key ON token_usage (organization_id, "
        f"COALESCE(project_id, {NIL_UUID}), COALESCE(run_id, {NIL_UUID}), day, model_config_id, "
        "agent_role)"
    )
    for statement in tenant_rls("token_usage"):
        op.execute(statement)

    op.execute(
        """
        CREATE FUNCTION model_config_visible() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM model_configurations m WHERE m.id = NEW.model_config_id
                         AND (m.organization_id IS NULL
                              OR m.organization_id = NEW.organization_id)) THEN
            RAISE EXCEPTION 'model configuration % is not visible to this organization',
              NEW.model_config_id USING ERRCODE = 'foreign_key_violation';
          END IF;
          RETURN NEW;
        END
        $$;
        """
    )
    for table in ("model_usage", "token_usage"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_model_visible BEFORE INSERT OR UPDATE OF model_config_id, "
            f"organization_id ON {table} FOR EACH ROW EXECUTE FUNCTION model_config_visible()"
        )

    op.execute(
        f"""
        CREATE TABLE budgets (
          id                   uuid PRIMARY KEY,
          organization_id      uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          project_id           uuid NULL,
          scope_type           text NOT NULL
                                 CHECK (scope_type IN ('organization','project','run','task')),
          scope_id             uuid NOT NULL,
          scope_level          smallint GENERATED ALWAYS AS (CASE scope_type
                                 WHEN 'organization' THEN 1 WHEN 'project' THEN 2
                                 WHEN 'run' THEN 3 ELSE 4 END) STORED,
          parent_budget_id     uuid NULL REFERENCES budgets(id) ON DELETE CASCADE,
          period               text NOT NULL DEFAULT 'lifetime'
                                 CHECK (period IN ('monthly','lifetime')),
          period_start         date NULL,
          limit_usd            numeric(14,6) NULL CHECK (limit_usd IS NULL OR limit_usd >= 0),
          limit_tokens         bigint NULL CHECK (limit_tokens IS NULL OR limit_tokens >= 0),
          policy               text NOT NULL DEFAULT 'pause_for_approval'
                                 CHECK (policy IN ('stop','pause_for_approval','downgrade_tier')),
          warn_threshold_pct   smallint NOT NULL DEFAULT 80
                                 CHECK (warn_threshold_pct BETWEEN 1 AND 100),
          last_warned_pct      smallint NULL,
          reserved_usd         numeric(14,6) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
          spent_usd            numeric(14,6) NOT NULL DEFAULT 0 CHECK (spent_usd >= 0),
          reserved_tokens      bigint NOT NULL DEFAULT 0 CHECK (reserved_tokens >= 0),
          spent_tokens         bigint NOT NULL DEFAULT 0 CHECK (spent_tokens >= 0),
          retry_spent_usd      numeric(14,6) NOT NULL DEFAULT 0,
          retry_spent_tokens   bigint NOT NULL DEFAULT 0,
          max_retry_budget_pct smallint NOT NULL DEFAULT 30
                                 CHECK (max_retry_budget_pct BETWEEN 0 AND 100),
          exhausted_at         timestamptz NULL,
          {TIMESTAMPS},
          CHECK ((period = 'monthly') = (period_start IS NOT NULL)),
          CHECK (scope_type = 'organization' OR project_id IS NOT NULL),
          FOREIGN KEY (organization_id, project_id)
            REFERENCES projects (organization_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_budgets__scope ON budgets "
        "(scope_type, scope_id, period, COALESCE(period_start, '1970-01-01'))"
    )
    op.execute("CREATE INDEX ix_budgets__parent ON budgets (parent_budget_id)")
    op.execute(updated_at_trigger("budgets"))
    for statement in tenant_rls("budgets"):
        op.execute(statement)

    op.execute(
        """
        CREATE TABLE cost_records (
          id                 uuid PRIMARY KEY,
          organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          project_id         uuid NULL,
          run_id             uuid NULL,
          task_id            uuid NULL,
          agent_execution_id uuid NULL,
          model_usage_id     uuid NULL REFERENCES model_usage(id) ON DELETE SET NULL,
          budget_id          uuid NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
          kind               text NOT NULL
                               CHECK (kind IN ('reservation','settlement','release','adjustment')),
          reservation_id     uuid NULL REFERENCES cost_records(id) ON DELETE SET NULL,
          amount_usd         numeric(14,6) NOT NULL,
          tokens             bigint NOT NULL DEFAULT 0,
          is_retry           boolean NOT NULL DEFAULT false,
          is_batch           boolean NOT NULL DEFAULT false,
          expires_at         timestamptz NULL,
          usage_source       text NULL CHECK (usage_source IN ('provider','estimated','unknown')),
          note               text NULL CHECK (length(note) <= 500),
          created_at         timestamptz NOT NULL DEFAULT now(),
          FOREIGN KEY (organization_id, project_id)
            REFERENCES projects (organization_id, id) ON DELETE CASCADE,
          CHECK ((kind = 'reservation') = (expires_at IS NOT NULL)),
          CHECK (kind IN ('reservation','adjustment') OR reservation_id IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX ix_cost_records__budget ON cost_records (budget_id, created_at)")
    op.execute(
        "CREATE INDEX ix_cost_records__open_reservations ON cost_records (expires_at) "
        "WHERE kind = 'reservation'"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_cost_records__one_close ON cost_records (reservation_id) "
        "WHERE kind IN ('settlement','release')"
    )
    for statement in tenant_rls("cost_records"):
        op.execute(statement)

    # Least privilege beyond the default DML grants (01-roles.sql).
    op.execute("REVOKE UPDATE, DELETE ON cost_records FROM aifp_app")
    op.execute("REVOKE DELETE ON model_usage FROM aifp_app")
    op.execute("REVOKE INSERT, UPDATE, DELETE ON token_usage FROM aifp_app")
    op.execute("REVOKE DELETE ON budgets FROM aifp_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS cost_records")
    op.execute("DROP TABLE IF EXISTS budgets")
    op.execute("DROP TABLE IF EXISTS token_usage")
    op.execute("DROP TABLE IF EXISTS model_usage")
    op.execute("DROP FUNCTION IF EXISTS model_config_visible()")
    op.execute("DROP TABLE IF EXISTS routing_policies")
    op.execute("DROP TABLE IF EXISTS model_configurations")
    op.execute("DROP FUNCTION IF EXISTS model_configurations_scope()")
