"""Execution and quality evidence: sandboxes, execs, test runs and gate results (05 §4.7, 08 B-C).

- ``sandbox_environments``: the registry of sandboxes (the runner owns containers; the local
  development backend owns processes).
- ``sandbox_execs``: the evidence ledger for every command. Written at start, updated once at
  exit, immutable afterwards (append-only for ``aifp_app`` except the exit update).
- ``test_runs`` / ``test_results``: parsed from machine-readable reports, never from model text.
- ``quality_gate_results``: gate result v2 rows. A ``pass``/``warn``/``fail`` row needs at least
  one exec (except the two computed gates).

All tenant tables (``TENANT(project)``). Numbered 0010 ahead of the requirements tables, which
move to 0011 (P4). ``preview_sessions`` comes with previews (0013).

Revision ID: 0010_execution_quality
Revises: 0009_orchestration
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0010_execution_quality"
down_revision: str | None = "0009_orchestration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GATES = (
    "'requirements_coverage','install','compile','db_migration','backend_start','frontend_start',"
    "'unit_tests','api_tests','integration_tests','e2e_tests','regression_tests','security',"
    "'code_review','build','runtime','equivalence'"
)
SHA1 = "commit_sha char(40) NOT NULL CHECK (commit_sha ~ '^[0-9a-f]{40}$')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE sandbox_environments (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id             uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
          task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
          agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          kind               text NOT NULL CHECK (kind IN ('task','gate','preview','analysis','import')),
          image              text NOT NULL,
          image_digest       text NULL,
          runner_host        text NOT NULL,
          container_id       text NULL,
          status             text NOT NULL DEFAULT 'provisioning' CHECK (status IN ('provisioning',
                               'ready','running','stopped','failed','destroyed')),
          cpu_limit          numeric(4,2) NOT NULL DEFAULT 2,
          memory_mb          integer NOT NULL DEFAULT 4096,
          disk_mb            integer NOT NULL DEFAULT 10240,
          pids_limit         integer NOT NULL DEFAULT 512,
          network            text NOT NULL DEFAULT 'none' CHECK (network IN ('none','project')),
          network_name       text NULL,
          workspace_path     text NOT NULL,
          mount_mode         text NOT NULL DEFAULT 'rw' CHECK (mount_mode IN ('rw','ro')),
          services           jsonb NOT NULL DEFAULT '[]',
          ports              jsonb NOT NULL DEFAULT '[]',
          labels             jsonb NOT NULL DEFAULT '{{}}',
          started_at         timestamptz NULL,
          stopped_at         timestamptz NULL,
          expires_at         timestamptz NOT NULL,
          destroyed_at       timestamptz NULL,
          last_error         jsonb NULL,
          {TIMESTAMPS}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_sandbox_environments__live ON sandbox_environments (project_id, status) "
        "WHERE status <> 'destroyed'"
    )
    op.execute(
        "CREATE INDEX ix_sandbox_environments__expiry ON sandbox_environments (expires_at) "
        "WHERE status <> 'destroyed'"
    )
    op.execute(
        "CREATE INDEX ix_sandbox_environments__task ON sandbox_environments (task_id) "
        "WHERE task_id IS NOT NULL"
    )
    op.execute(updated_at_trigger("sandbox_environments"))
    for statement in tenant_rls("sandbox_environments"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE sandbox_execs (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          sandbox_id          uuid NOT NULL REFERENCES sandbox_environments(id) ON DELETE CASCADE,
          run_id              uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
          task_id             uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
          agent_execution_id  uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          step_no             integer NULL,
          origin              text NOT NULL CHECK (origin IN ('agent_tool','gate','orchestrator',
                                'preview','import','terminal')),
          gate_type           text NULL CHECK (gate_type IN ({GATES})),
          gate_scope          text NULL CHECK (gate_scope IN ('task','checkpoint','final')),
          argv                text[] NOT NULL,
          cwd                 text NOT NULL DEFAULT '.',
          env_keys            text[] NOT NULL DEFAULT '{{}}',
          egress_profile      text NULL CHECK (egress_profile IN ('npm','pypi','composer','nuget',
                                'maven','git-import')),
          tty                 boolean NOT NULL DEFAULT false,
          timeout_s           integer NOT NULL CHECK (timeout_s > 0),
          status              text NOT NULL DEFAULT 'running' CHECK (status IN ('running','exited',
                                'timed_out','killed','lost')),
          exit_code           integer NULL,
          signal              text NULL,
          timed_out           boolean NOT NULL DEFAULT false,
          oom_killed          boolean NOT NULL DEFAULT false,
          output_truncated    boolean NOT NULL DEFAULT false,
          stdout_bytes        bigint NULL,
          stderr_bytes        bigint NULL,
          log_ref             text NULL,
          stdout_object_key   text NULL,
          stderr_object_key   text NULL,
          output_excerpt      text NULL CHECK (length(output_excerpt) <= 16384),
          reports             jsonb NOT NULL DEFAULT '[]',
          started_at          timestamptz NOT NULL DEFAULT now(),
          ended_at            timestamptz NULL,
          duration_ms         integer NULL,
          CHECK (status = 'running' OR ended_at IS NOT NULL),
          CHECK (status <> 'exited' OR exit_code IS NOT NULL),
          CHECK ((gate_type IS NULL) = (gate_scope IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_sandbox_execs__agent_exec ON sandbox_execs (agent_execution_id, started_at) "
        "WHERE agent_execution_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_sandbox_execs__task ON sandbox_execs (task_id, started_at) "
        "WHERE task_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_sandbox_execs__run ON sandbox_execs (run_id, started_at) "
        "WHERE run_id IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_sandbox_execs__sandbox ON sandbox_execs (sandbox_id, started_at)")
    op.execute(
        "CREATE UNIQUE INDEX ux_sandbox_execs__step ON sandbox_execs (agent_execution_id, step_no) "
        "WHERE step_no IS NOT NULL"
    )
    for statement in tenant_rls("sandbox_execs"):
        op.execute(statement)
    op.execute("REVOKE DELETE ON sandbox_execs FROM aifp_app")

    op.execute(
        f"""
        CREATE TABLE test_runs (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id             uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
          task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
          sandbox_id         uuid NULL REFERENCES sandbox_environments(id) ON DELETE SET NULL,
          exec_id            uuid NULL REFERENCES sandbox_execs(id) ON DELETE SET NULL,
          suite_kind         text NOT NULL CHECK (suite_kind IN ('unit','api','integration','e2e',
                               'regression','equivalence','frontend')),
          is_baseline        boolean NOT NULL DEFAULT false,
          framework          text NOT NULL,
          command            text[] NOT NULL,
          {SHA1},
          status             text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running',
                               'passed','failed','error','cancelled','timed_out')),
          exit_code          integer NULL,
          tests_total        integer NULL,
          tests_passed       integer NULL,
          tests_failed       integer NULL,
          tests_skipped      integer NULL,
          tests_errored      integer NULL,
          coverage_line_pct  numeric(5,2) NULL,
          duration_ms        integer NULL,
          report_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,
          log_ref            text NULL,
          started_at         timestamptz NULL,
          completed_at       timestamptz NULL,
          created_at         timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_test_runs__run ON test_runs (run_id)")
    op.execute(
        "CREATE INDEX ix_test_runs__baseline ON test_runs (project_id, suite_kind) WHERE is_baseline"
    )
    for statement in tenant_rls("test_runs"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE test_results (
          id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          {tenant_project_columns()},
          test_run_id       uuid NOT NULL REFERENCES test_runs(id) ON DELETE CASCADE,
          test_id           text NOT NULL,
          name              text NOT NULL,
          file_path         text NULL,
          status            text NOT NULL CHECK (status IN ('passed','failed','skipped','error')),
          flaky             boolean NOT NULL DEFAULT false,
          duration_ms       integer NULL,
          failure_message   text NULL CHECK (length(failure_message) <= 4096),
          failure_trace_ref text NULL,
          requirement_keys  text[] NOT NULL DEFAULT '{{}}'
        )
        """
    )
    op.execute("CREATE INDEX ix_test_results__run_status ON test_results (test_run_id, status)")
    op.execute("CREATE INDEX ix_test_results__req ON test_results USING gin (requirement_keys)")
    for statement in tenant_rls("test_results"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE quality_gate_results (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE SET NULL,
          gate_type          text NOT NULL CHECK (gate_type IN ({GATES})),
          scope              text NOT NULL CHECK (scope IN ('task','checkpoint','final')),
          checkpoint_name    text NULL,
          status             text NOT NULL CHECK (status IN ('pass','warn','fail','not_run','error')),
          blocking           boolean NOT NULL,
          is_mandatory       boolean NOT NULL,
          schema_version     smallint NOT NULL DEFAULT 2,
          result             jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
          evidence_exec_ids  uuid[] NOT NULL DEFAULT '{{}}',
          evidence_exit_code integer NULL,
          test_run_id        uuid NULL REFERENCES test_runs(id) ON DELETE SET NULL,
          log_ref            text NULL,
          report_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,
          {SHA1},
          attempt            integer NOT NULL DEFAULT 1,
          created_at         timestamptz NOT NULL DEFAULT now(),
          CHECK ((scope = 'checkpoint') = (checkpoint_name IS NOT NULL)),
          CHECK (status IN ('not_run','error') OR gate_type IN ('requirements_coverage','code_review')
                 OR cardinality(evidence_exec_ids) >= 1)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_quality_gate_results__run_gate ON quality_gate_results "
        "(run_id, gate_type, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_quality_gate_results__commit ON quality_gate_results "
        "(project_id, commit_sha, gate_type)"
    )
    for statement in tenant_rls("quality_gate_results"):
        op.execute(statement)
    op.execute("REVOKE UPDATE, DELETE ON quality_gate_results FROM aifp_app")


def downgrade() -> None:
    for table in (
        "quality_gate_results",
        "test_results",
        "test_runs",
        "sandbox_execs",
        "sandbox_environments",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
