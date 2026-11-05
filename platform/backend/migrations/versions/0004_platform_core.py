"""Platform core (05 §4.9, §5.3, §6, §9; §7 rev 0004).

jobs, audit_logs (append-only), idempotency_keys, run_events (monthly partitions) + NOTIFY trigger.

Policies beyond plain tenant isolation:
- ``audit_logs``: tenants read their own rows; inserts may also carry ``organization_id IS NULL``
  (auth events before any org context). Updates and deletes are revoked and blocked by trigger.
- ``jobs``: tenants may enqueue and read their own jobs; claim/heartbeat/finish run as
  ``aifp_system`` (BYPASSRLS), per 05 §4.9.
- ``run_events``: tenant isolation on the parent; partitions get RLS with no policy, so direct
  partition access by ``aifp_app`` sees nothing.

Revision ID: 0004_platform_core
Revises: 0003_projects_documents
Create Date: 2026-11-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import ORG_ID, tenant_project_columns, tenant_rls

revision: str = "0004_platform_core"
down_revision: str | None = "0003_projects_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Partitions for the current month and the next two (05 §6). The `partition_maintenance` job keeps
# creating them two months ahead from P1 slice 2 on.
INITIAL_MONTHS_AHEAD = 2


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE jobs (
          id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          organization_id  uuid NULL,
          queue            text NOT NULL DEFAULT 'default' CHECK (queue IN ('default','orchestrator',
                             'agents','gates','ingestion','indexing','sandbox','export','llm_batch',
                             'maintenance')),
          job_type         text NOT NULL,
          payload          jsonb NOT NULL,
          dedupe_key       text NULL,
          priority         smallint NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),
          status           text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running',
                             'succeeded','failed','cancelled','dead')),
          run_after        timestamptz NOT NULL DEFAULT now(),
          attempts         integer NOT NULL DEFAULT 0,
          max_attempts     integer NOT NULL DEFAULT 5,
          locked_by        text NULL,
          lease_expires_at timestamptz NULL,
          heartbeat_at     timestamptz NULL,
          lost_count       integer NOT NULL DEFAULT 0,
          last_error       jsonb NULL,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now(),
          finished_at      timestamptz NULL
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_jobs__dedupe ON jobs (job_type, dedupe_key) "
        "WHERE dedupe_key IS NOT NULL AND status IN ('queued','running')"
    )
    op.execute(
        "CREATE INDEX ix_jobs__claim ON jobs (queue, priority DESC, run_after, id) "
        "WHERE status = 'queued'"
    )
    op.execute(
        "CREATE INDEX ix_jobs__running_by_org ON jobs (organization_id, job_type) "
        "WHERE status = 'running'"
    )
    op.execute(
        "CREATE INDEX ix_jobs__expired_leases ON jobs (lease_expires_at) WHERE status = 'running'"
    )
    op.execute("ALTER TABLE jobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE jobs FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_enqueue ON jobs FOR INSERT WITH CHECK (organization_id = {ORG_ID})"
    )
    op.execute(f"CREATE POLICY tenant_read ON jobs FOR SELECT USING (organization_id = {ORG_ID})")

    op.execute(
        """
        CREATE TABLE audit_logs (
          id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          organization_id uuid NULL REFERENCES organizations(id) ON DELETE SET NULL,
          project_id      uuid NULL,
          actor_type      text NOT NULL CHECK (actor_type IN ('user','api_token','system','agent')),
          actor_id        text NULL,
          action          text NOT NULL CHECK (action ~ '^[a-z_]+(\\.[a-z_]+)+$'),
          target_type     text NULL,
          target_id       text NULL,
          outcome         text NOT NULL DEFAULT 'success'
                            CHECK (outcome IN ('success','denied','failure')),
          ip              inet NULL,
          user_agent      text NULL,
          request_id      text NULL,
          details         jsonb NOT NULL DEFAULT '{}',
          created_at      timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_audit_logs__org_time ON audit_logs (organization_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_audit_logs__project_time ON audit_logs (project_id, created_at DESC) "
        "WHERE project_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_audit_logs__action ON audit_logs (organization_id, action, created_at DESC)"
    )
    op.execute(
        """
        CREATE FUNCTION audit_logs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_audit_logs_immutable BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION audit_logs_immutable()"
    )
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM aifp_app")
    op.execute("ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_read ON audit_logs FOR SELECT USING (organization_id = {ORG_ID})"
    )
    op.execute(
        "CREATE POLICY tenant_append ON audit_logs FOR INSERT "
        f"WITH CHECK (organization_id IS NULL OR organization_id = {ORG_ID})"
    )

    op.execute(
        """
        CREATE TABLE idempotency_keys (
          user_id         uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          key             text NOT NULL CHECK (length(key) BETWEEN 8 AND 128),
          organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          method_path     text NOT NULL,
          request_sha256  bytea NOT NULL,
          response_status integer NULL,
          response_body   jsonb NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          expires_at      timestamptz NOT NULL,
          PRIMARY KEY (user_id, key)
        )
        """
    )
    for statement in tenant_rls("idempotency_keys"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE run_events (
          id         bigint GENERATED ALWAYS AS IDENTITY,
          {tenant_project_columns()},
          run_id     uuid NULL,
          task_id    uuid NULL,
          type       text NOT NULL CHECK (type ~ '^[a-z_]+\\.[a-z_.]+$'),
          payload    jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (id, created_at)
        ) PARTITION BY RANGE (created_at)
        """
    )
    op.execute("CREATE INDEX ix_run_events__project_id ON run_events (project_id, id)")
    op.execute(
        "CREATE INDEX ix_run_events__run ON run_events (run_id, id) WHERE run_id IS NOT NULL"
    )
    for statement in tenant_rls("run_events"):
        op.execute(statement)
    # Partition maintenance (05 §6) runs in the worker as aifp_system, which cannot create tables.
    # This owner-defined function is the only path: it creates missing monthly partitions (with
    # RLS forced, no policy) and nothing else.
    op.execute(
        """
        CREATE FUNCTION aifp_ensure_run_event_partitions(months_ahead integer) RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
          month_start date := date_trunc('month', now())::date;
          part text;
          created integer := 0;
        BEGIN
          IF months_ahead < 0 OR months_ahead > 24 THEN
            RAISE EXCEPTION 'months_ahead must be between 0 and 24';
          END IF;
          FOR i IN 0..months_ahead LOOP
            part := format('run_events_y%sm%s', to_char(month_start, 'YYYY'), to_char(month_start, 'MM'));
            IF to_regclass(part) IS NULL THEN
              EXECUTE format(
                'CREATE TABLE %I PARTITION OF run_events FOR VALUES FROM (%L) TO (%L)',
                part, month_start, (month_start + interval '1 month')::date);
              EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', part);
              EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', part);
              created := created + 1;
            END IF;
            month_start := (month_start + interval '1 month')::date;
          END LOOP;
          RETURN created;
        END
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION aifp_ensure_run_event_partitions(integer) FROM PUBLIC, aifp_app"
    )
    op.execute("GRANT EXECUTE ON FUNCTION aifp_ensure_run_event_partitions(integer) TO aifp_system")
    op.execute(f"SELECT aifp_ensure_run_event_partitions({INITIAL_MONTHS_AHEAD})")
    op.execute(
        """
        CREATE FUNCTION notify_run_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          -- payload <= 8000 bytes: ids only; subscribers fetch the row (05 §5.3)
          PERFORM pg_notify('project_events', NEW.project_id::text || ':' || NEW.id::text);
          RETURN NULL;
        END $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_run_events_notify AFTER INSERT ON run_events "
        "FOR EACH ROW EXECUTE FUNCTION notify_run_event()"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS run_events CASCADE")
    op.execute("DROP FUNCTION IF EXISTS aifp_ensure_run_event_partitions(integer)")
    op.execute("DROP FUNCTION IF EXISTS notify_run_event()")
    op.execute("DROP TABLE IF EXISTS idempotency_keys")
    op.execute("DROP TABLE IF EXISTS audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_immutable()")
    op.execute("DROP TABLE IF EXISTS jobs")
