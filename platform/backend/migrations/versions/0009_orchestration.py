"""Orchestration: runs, tasks, agent executions and their satellites (05 §4.4, §7 rev 0009; 08 A).

- ``agent_definitions``: platform rows (``organization_id IS NULL``) readable by every tenant and
  written by platform admins only; organizations may add their own (same policy shape as the
  model registry in 0007).
- ``execution_runs``, ``execution_tasks``, ``task_dependencies``, ``agent_executions``,
  ``task_artifacts``, ``approvals``, ``human_questions``, ``file_leases``: tenant tables
  (``TENANT(project)``) with the standard isolation policy.
- ``agent_messages``: partitioned by month like ``run_events``; partitions get RLS with no
  policy, so direct partition access only works for ``aifp_system``. The worker keeps two months
  of partitions ahead (``aifp_ensure_agent_message_partitions``).
- Append-only for ``aifp_app``: ``agent_messages`` and ``task_artifacts`` (no UPDATE/DELETE;
  artifacts are revised by inserting a new revision).
- Deferred foreign keys from earlier revisions: ``project_versions.run_id``,
  ``project_memory.created_by_agent_execution_id``, and the ``model_usage`` run/task/execution
  ids. Budgets keep their polymorphic ``scope_id`` without a foreign key.

Additions to 05 §4.4: checks on lengths and JSON shapes, ``ix_file_leases__run``, and
``ix_human_questions__expiry``. The requirements/architecture foreign keys to
``agent_executions`` come with 0010, which creates those tables.

Revision ID: 0009_orchestration
Revises: 0008_memory
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import (
    ORG_ID,
    PLATFORM_ADMIN,
    TIMESTAMPS,
    tenant_project_columns,
    tenant_rls,
    updated_at_trigger,
)

revision: str = "0009_orchestration"
down_revision: str | None = "0008_memory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NIL_UUID = "'00000000-0000-0000-0000-000000000000'::uuid"
INITIAL_MONTHS_AHEAD = 2
ROLES = (
    "'orchestrator','requirements_analyst','research','architect','database','uiux',"
    "'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review',"
    "'devops','documentation','security'"
)
TIERS = "'t1_light','t2_balanced','t3_reasoning'"
EFFORTS = "'low','medium','high','xhigh','max'"
TASK_TYPES = (
    "'extract_requirements','research_stack','design_architecture','design_database','design_ui',"
    "'scaffold','implement_backend','implement_frontend','implement_db_migration','integrate',"
    "'generate_tests','debug_failure','review_code','security_review','generate_devops',"
    "'generate_docs','extract_app_model','migrate_module','impact_analysis',"
    "'classify_input','extract_metadata','triage_files','summarize_document','summarize_module',"
    "'unify_spec','generate_task_graph','analyze_repository','equivalence_triage',"
    "'failure_triage','final_validation'"
)
GATES = (
    "ARRAY['requirements_coverage','install','compile','db_migration','backend_start',"
    "'frontend_start','unit_tests','api_tests','integration_tests','e2e_tests','regression_tests',"
    "'security','code_review','build','runtime','equivalence']"
)
ARTIFACT_TYPES = (
    "'requirements_spec','ambiguity_list','task_graph','replan_diff','triage_report',"
    "'research_notes','architecture_spec','adr','db_design','design_tokens','ui_inventory',"
    "'task_report','integration_report','mapping_notes','equivalence_hints','test_plan',"
    "'test_report','debug_report','review_findings','security_findings','failure_digest',"
    "'openapi_spec','junit_report','coverage_report','scanner_report','requirements_coverage',"
    "'screenshot','browser_trace','diff','log_excerpt','source_analysis','app_model',"
    "'compatibility_matrix','migration_plan','golden_cases','equivalence_report',"
    "'db_verification_report','feature_inventory','impact_report','change_report',"
    "'dependency_inventory','api_inventory','db_inventory','architecture_report',"
    "'tech_debt_report','security_report','code_quality_report','modernization_plan_draft',"
    "'delivery_report','other'"
)
ERROR_CLASSES = (
    "'provider_transient','provider_refusal','output_invalid','output_truncated','no_report',"
    "'turn_limit','stagnation','tool_error','lease_conflict','sandbox_unavailable',"
    "'budget_denied','worker_lost','cancelled','infra_exhausted','attempt_timeout','repetition',"
    "'no_progress'"
)
SHA1 = "char(40) NULL CHECK ({col} IS NULL OR {col} ~ '^[0-9a-f]{{40}}$')"


def _sha(column: str) -> str:
    return f"{column} " + SHA1.format(col=column)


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
        CREATE TABLE agent_definitions (
          id                uuid PRIMARY KEY,
          organization_id   uuid NULL REFERENCES organizations(id) ON DELETE CASCADE,
          role              text NOT NULL CHECK (role IN ({ROLES})),
          version           integer NOT NULL CHECK (version >= 1),
          manifest_version  text NOT NULL CHECK (length(manifest_version) BETWEEN 1 AND 120),
          name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
          description       text NOT NULL CHECK (length(description) <= 2000),
          role_kind         text NOT NULL CHECK (role_kind IN ('planner','analyst','writer','judge')),
          default_tier      text NOT NULL CHECK (default_tier IN ({TIERS})),
          default_effort    text NULL CHECK (default_effort IN ({EFFORTS})),
          escalation        jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(escalation) = 'object'),
          allowed_tools     text[] NOT NULL,
          playbook_manifest jsonb NOT NULL CHECK (jsonb_typeof(playbook_manifest) = 'object'),
          output_schema     jsonb NOT NULL CHECK (jsonb_typeof(output_schema) = 'object'),
          max_tool_turns    integer NOT NULL DEFAULT 40 CHECK (max_tool_turns BETWEEN 1 AND 200),
          enabled           boolean NOT NULL DEFAULT true,
          created_at        timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_agent_definitions__scope_role_version ON agent_definitions "
        f"(COALESCE(organization_id, {NIL_UUID}), role, version)"
    )
    for statement in _platform_scoped_rls("agent_definitions"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE execution_runs (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_no              integer NOT NULL CHECK (run_no >= 1),
          kind                text NOT NULL CHECK (kind IN ('analyze','plan','build','feature',
                                'modernize','migrate','test','fix','export')),
          status              text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running',
                                'paused','waiting_approval','completed','failed','cancelled',
                                'budget_exhausted')),
          phase               text NULL CHECK (phase IN ('analyzing','planning','architecture_ready',
                                'developing','integrating','testing','debugging','reviewing')),
          failure_reason      text NULL CHECK (failure_reason IN ('planning_failed','all_blocked',
                                'mandatory_gate_failed','wall_clock_exceeded','baseline_unusable',
                                'internal_error')),
          cancel_reason       text NULL CHECK (length(cancel_reason) <= 500),
          trigger             text NOT NULL DEFAULT 'user' CHECK (trigger IN ('user','api','system',
                                'resume')),
          requested_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          params              jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(params) = 'object'),
          plan                jsonb NULL CHECK (plan IS NULL OR jsonb_typeof(plan) = 'object'),
          plan_version        integer NOT NULL DEFAULT 0 CHECK (plan_version >= 0),
          estimate            jsonb NULL,
          budget_id           uuid NULL REFERENCES budgets(id) ON DELETE SET NULL,
          checkpoint_start_id uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
          checkpoint_end_id   uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
          git_branch          text NULL,
          parent_run_id       uuid NULL REFERENCES execution_runs(id) ON DELETE SET NULL,
          cancel_requested_at timestamptz NULL,
          pause_requested_at  timestamptz NULL,
          pause_mode          text NULL CHECK (pause_mode IN ('soft','now')),
          paused_reason       text NULL,
          llm_calls           integer NOT NULL DEFAULT 0 CHECK (llm_calls >= 0),
          error               jsonb NULL,
          summary             jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(summary) = 'object'),
          wall_clock_limit_s  integer NOT NULL DEFAULT 28800 CHECK (wall_clock_limit_s > 0),
          idempotency_key     text NULL CHECK (length(idempotency_key) <= 200),
          started_at          timestamptz NULL,
          completed_at        timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (project_id, run_no),
          CHECK ((failure_reason IS NULL) OR status = 'failed'),
          CHECK ((pause_mode IS NULL) = (pause_requested_at IS NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_execution_runs__one_active ON execution_runs (project_id) "
        "WHERE status IN ('queued','running','paused','waiting_approval','budget_exhausted')"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_execution_runs__idempotency ON execution_runs "
        "(project_id, idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_execution_runs__project ON execution_runs (project_id, run_no DESC)"
    )
    op.execute(
        "CREATE INDEX ix_execution_runs__org_status ON execution_runs (organization_id, status)"
    )
    op.execute(updated_at_trigger("execution_runs"))
    for statement in tenant_rls("execution_runs"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE execution_tasks (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id              uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_key            text NOT NULL CHECK (task_key ~ '^[a-z0-9][a-z0-9_.:-]{{0,120}}$'),
          role                text NOT NULL CHECK (role IN ({ROLES})),
          task_type           text NOT NULL CHECK (task_type IN ({TASK_TYPES})),
          inserted_cause      text NOT NULL DEFAULT 'plan' CHECK (inserted_cause IN ('plan',
                                'replan','system','debug','change_request','conflict_resolution',
                                'dependency','final_validation')),
          title               text NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
          spec                jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
          requirement_keys    text[] NOT NULL DEFAULT '{{}}',
          owned_paths         text[] NOT NULL DEFAULT '{{}}',
          read_paths          text[] NOT NULL DEFAULT '{{}}',
          gates               text[] NOT NULL DEFAULT '{{}}' CHECK (gates <@ {GATES}),
          condition           jsonb NULL CHECK (condition IS NULL OR jsonb_typeof(condition) = 'object'),
          priority            integer NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),
          critical_path       integer NOT NULL DEFAULT 0 CHECK (critical_path >= 0),
          estimate            jsonb NULL,
          complexity_score    smallint NULL CHECK (complexity_score BETWEEN 0 AND 100),
          complexity_features jsonb NOT NULL DEFAULT '{{}}',
          is_mandatory        boolean NOT NULL DEFAULT true,
          status              text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','ready',
                                'running','waiting','retrying','completed','failed','blocked',
                                'cancelled','skipped')),
          wait_reason         text NULL CHECK (wait_reason IN ('human_input','approval',
                                'change_request','provider_unavailable')),
          blocked_reason      text NULL CHECK (length(blocked_reason) <= 300),
          attempt_count       integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
          max_attempts        integer NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 10),
          infra_retry_count   integer NOT NULL DEFAULT 0 CHECK (infra_retry_count >= 0),
          retry_at            timestamptz NULL,
          tier_hint           text NULL CHECK (tier_hint IN ({TIERS})),
          current_agent_execution_id uuid NULL,
          worktree_ref        text NULL,
          {_sha("base_commit")},
          {_sha("merged_commit")},
          result              jsonb NULL,
          impl_status         text NULL CHECK (impl_status IN ('implemented','partial',
                                'not_implemented','blocked','needs_human_input')),
          error_fingerprint   text NULL CHECK (length(error_fingerprint) <= 128),
          last_error          jsonb NULL,
          budget_id           uuid NULL REFERENCES budgets(id) ON DELETE SET NULL,
          timeout_s           integer NOT NULL DEFAULT 7200 CHECK (timeout_s > 0),
          started_at          timestamptz NULL,
          completed_at        timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (run_id, task_key),
          CHECK (attempt_count <= max_attempts + 1),
          CHECK ((wait_reason IS NULL) OR status = 'waiting'),
          CHECK ((retry_at IS NULL) OR status = 'retrying'),
          CHECK (status <> 'completed' OR merged_commit IS NOT NULL OR owned_paths = '{{}}')
        )
        """
    )
    op.execute("CREATE INDEX ix_execution_tasks__run_status ON execution_tasks (run_id, status)")
    op.execute(
        "CREATE INDEX ix_execution_tasks__ready ON execution_tasks "
        "(run_id, critical_path DESC, priority DESC, created_at) WHERE status = 'ready'"
    )
    op.execute(
        "CREATE INDEX ix_execution_tasks__retry ON execution_tasks (retry_at) "
        "WHERE status = 'retrying'"
    )
    op.execute(
        "CREATE INDEX ix_execution_tasks__project_running ON execution_tasks (project_id) "
        "WHERE status = 'running'"
    )
    op.execute(updated_at_trigger("execution_tasks"))
    for statement in tenant_rls("execution_tasks"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE task_dependencies (
          {tenant_project_columns()},
          run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id            uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          depends_on_task_id uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          kind               text NOT NULL DEFAULT 'hard' CHECK (kind IN ('hard','order','on_failure')),
          PRIMARY KEY (task_id, depends_on_task_id),
          CHECK (task_id <> depends_on_task_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_task_dependencies__upstream ON task_dependencies (depends_on_task_id)"
    )
    op.execute("CREATE INDEX ix_task_dependencies__run ON task_dependencies (run_id)")
    for statement in tenant_rls("task_dependencies"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE agent_executions (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id              uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id             uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          execution_no        integer NOT NULL CHECK (execution_no >= 1),
          attempt_no          integer NOT NULL CHECK (attempt_no >= 1),
          attempt_kind        text NOT NULL DEFAULT 'initial' CHECK (attempt_kind IN ('initial',
                                'retry','continuation')),
          continues_agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          role                text NOT NULL CHECK (role IN ({ROLES})),
          agent_definition_id uuid NOT NULL REFERENCES agent_definitions(id),
          definition_version  integer NOT NULL,
          manifest_version    text NOT NULL,
          status              text NOT NULL DEFAULT 'running' CHECK (status IN ('running','reported',
                                'needs_human_input','failed','cancelled','budget_denied',
                                'interrupted')),
          error_class         text NULL CHECK (error_class IN ({ERROR_CLASSES})),
          cancel_requested_at timestamptz NULL,
          model_config_id     uuid NULL REFERENCES model_configurations(id),
          tier                text NULL CHECK (tier IN ({TIERS})),
          effort              text NULL CHECK (effort IN ({EFFORTS})),
          escalated           boolean NOT NULL DEFAULT false,
          route_decision      jsonb NULL,
          routing_policy_id   uuid NULL REFERENCES routing_policies(id) ON DELETE SET NULL,
          playbook_sha256     bytea NOT NULL CHECK (length(playbook_sha256) = 32),
          prompt_sha256       bytea NULL CHECK (prompt_sha256 IS NULL OR length(prompt_sha256) = 32),
          context_manifest    jsonb NOT NULL DEFAULT '{{}}',
          tool_turns          integer NOT NULL DEFAULT 0 CHECK (tool_turns >= 0),
          tool_calls          integer NOT NULL DEFAULT 0 CHECK (tool_calls >= 0),
          input_tokens        bigint NOT NULL DEFAULT 0,
          output_tokens       bigint NOT NULL DEFAULT 0,
          cache_read_input_tokens  bigint NOT NULL DEFAULT 0,
          cache_write_input_tokens bigint NOT NULL DEFAULT 0,
          cost_usd            numeric(14,6) NOT NULL DEFAULT 0,
          output              jsonb NULL,
          {_sha("attempt_commit")},
          {_sha("wip_commit")},
          error               jsonb NULL,
          error_fingerprint   text NULL CHECK (length(error_fingerprint) <= 128),
          worker_id           text NULL,
          started_at          timestamptz NOT NULL DEFAULT now(),
          completed_at        timestamptz NULL,
          UNIQUE (task_id, execution_no),
          CHECK ((attempt_kind = 'continuation') = (continues_agent_execution_id IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_agent_executions__task_attempt ON agent_executions (task_id, attempt_no)"
    )
    op.execute("CREATE INDEX ix_agent_executions__run ON agent_executions (run_id, started_at)")
    op.execute(
        "CREATE INDEX ix_agent_executions__project_role ON agent_executions "
        "(project_id, role, started_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_agent_executions__running ON agent_executions (project_id) "
        "WHERE status = 'running'"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_agent_executions__one_running ON agent_executions (task_id) "
        "WHERE status = 'running'"
    )
    for statement in tenant_rls("agent_executions"):
        op.execute(statement)
    op.execute(
        "ALTER TABLE execution_tasks ADD CONSTRAINT fk_execution_tasks__current_execution "
        "FOREIGN KEY (current_agent_execution_id) REFERENCES agent_executions(id) "
        "ON DELETE SET NULL"
    )

    op.execute(
        f"""
        CREATE TABLE agent_messages (
          id                 bigint GENERATED ALWAYS AS IDENTITY,
          {tenant_project_columns()},
          run_id             uuid NOT NULL,
          agent_execution_id uuid NOT NULL,
          seq                integer NOT NULL CHECK (seq >= 0),
          type               text NOT NULL CHECK (type IN ('system','user','assistant','tool_call',
                               'tool_result','report','request_change','human_question','note')),
          tool_name          text NULL,
          tool_call_id       text NULL,
          content            jsonb NOT NULL,
          content_object_key text NULL,
          content_tokens     integer NULL,
          is_error           boolean NOT NULL DEFAULT false,
          duration_ms        integer NULL,
          created_at         timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (id, created_at)
        ) PARTITION BY RANGE (created_at)
        """
    )
    op.execute("CREATE INDEX ix_agent_messages__exec ON agent_messages (agent_execution_id, seq)")
    for statement in tenant_rls("agent_messages"):
        op.execute(statement)
    op.execute("REVOKE UPDATE, DELETE ON agent_messages FROM aifp_app")
    op.execute(
        """
        CREATE FUNCTION aifp_ensure_agent_message_partitions(months_ahead integer) RETURNS integer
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
            part := format('agent_messages_y%sm%s', to_char(month_start, 'YYYY'),
                           to_char(month_start, 'MM'));
            IF to_regclass(part) IS NULL THEN
              EXECUTE format(
                'CREATE TABLE %I PARTITION OF agent_messages FOR VALUES FROM (%L) TO (%L)',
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
        "REVOKE ALL ON FUNCTION aifp_ensure_agent_message_partitions(integer) FROM PUBLIC, aifp_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION aifp_ensure_agent_message_partitions(integer) TO aifp_system"
    )
    op.execute(f"SELECT aifp_ensure_agent_message_partitions({INITIAL_MONTHS_AHEAD})")

    op.execute(
        f"""
        CREATE TABLE task_artifacts (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id            uuid NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          type               text NOT NULL CHECK (type IN ({ARTIFACT_TYPES})),
          name               text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
          media_type         text NOT NULL,
          revision           integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
          parent_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,
          inline_content     text NULL CHECK (length(inline_content) <= 65536),
          object_key         text NULL,
          size_bytes         bigint NOT NULL CHECK (size_bytes >= 0),
          sha256             bytea NOT NULL CHECK (length(sha256) = 32),
          metadata           jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(metadata) = 'object'),
          created_at         timestamptz NOT NULL DEFAULT now(),
          CHECK ((inline_content IS NULL) <> (object_key IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_task_artifacts__run ON task_artifacts (run_id, type)")
    op.execute(
        "CREATE INDEX ix_task_artifacts__project_type ON task_artifacts "
        "(project_id, type, created_at DESC)"
    )
    op.execute("CREATE INDEX ix_task_artifacts__task ON task_artifacts (task_id)")
    for statement in tenant_rls("task_artifacts"):
        op.execute(statement)
    op.execute("REVOKE UPDATE, DELETE ON task_artifacts FROM aifp_app")

    op.execute(
        f"""
        CREATE TABLE approvals (
          id             uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id         uuid NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id        uuid NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          kind           text NOT NULL CHECK (kind IN ('plan','budget_overrun',
                           'destructive_db_change','deployment','external_side_effect',
                           'network_egress','dependency_major_upgrade')),
          status         text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved',
                           'rejected','expired','cancelled')),
          title          text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
          details        jsonb NOT NULL CHECK (jsonb_typeof(details) = 'object'),
          payload_sha256 bytea NOT NULL CHECK (length(payload_sha256) = 32),
          required_role  text NOT NULL DEFAULT 'editor' CHECK (required_role IN ('maintainer',
                           'editor')),
          requested_by_agent_execution_id uuid NULL REFERENCES agent_executions(id)
                           ON DELETE SET NULL,
          decided_by     uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          decided_at     timestamptz NULL,
          decision_note  text NULL CHECK (length(decision_note) <= 2000),
          expires_at     timestamptz NOT NULL DEFAULT (now() + interval '7 days'),
          created_at     timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_approvals__pending ON approvals (project_id, created_at) "
        "WHERE status = 'pending'"
    )
    op.execute(
        "CREATE INDEX ix_approvals__expiry ON approvals (expires_at) WHERE status = 'pending'"
    )
    for statement in tenant_rls("approvals"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE human_questions (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id            uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          question           text NOT NULL CHECK (length(question) BETWEEN 1 AND 4000),
          options            jsonb NULL CHECK (options IS NULL OR jsonb_typeof(options) = 'array'),
          context            jsonb NOT NULL DEFAULT '{{}}',
          status             text NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered',
                               'expired','cancelled')),
          answer             jsonb NULL,
          answered_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          answered_at        timestamptz NULL,
          expires_at         timestamptz NOT NULL DEFAULT (now() + interval '72 hours'),
          created_at         timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_human_questions__open ON human_questions (project_id) "
        "WHERE status = 'open'"
    )
    op.execute(
        "CREATE INDEX ix_human_questions__expiry ON human_questions (expires_at) "
        "WHERE status = 'open'"
    )
    for statement in tenant_rls("human_questions"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE file_leases (
          id          uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id      uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          task_id     uuid NOT NULL REFERENCES execution_tasks(id) ON DELETE CASCADE,
          path_glob   text NOT NULL CHECK (length(path_glob) BETWEEN 1 AND 400),
          granted_by  text NOT NULL DEFAULT 'owned_paths' CHECK (granted_by IN ('owned_paths',
                        'integrator_grant','debug_grant')),
          acquired_at timestamptz NOT NULL DEFAULT now(),
          expires_at  timestamptz NOT NULL,
          released_at timestamptz NULL
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_file_leases__active ON file_leases (project_id) WHERE released_at IS NULL"
    )
    op.execute("CREATE INDEX ix_file_leases__task ON file_leases (task_id)")
    for statement in tenant_rls("file_leases"):
        op.execute(statement)

    # Deferred foreign keys from earlier revisions.
    op.execute(
        "ALTER TABLE project_versions ADD CONSTRAINT fk_project_versions__run "
        "FOREIGN KEY (run_id) REFERENCES execution_runs(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE project_memory ADD CONSTRAINT fk_project_memory__agent_execution "
        "FOREIGN KEY (created_by_agent_execution_id) REFERENCES agent_executions(id) "
        "ON DELETE SET NULL"
    )
    for column, target in (
        ("run_id", "execution_runs"),
        ("task_id", "execution_tasks"),
        ("agent_execution_id", "agent_executions"),
    ):
        op.execute(
            f"ALTER TABLE model_usage ADD CONSTRAINT fk_model_usage__{column} "
            f"FOREIGN KEY ({column}) REFERENCES {target}(id) ON DELETE SET NULL"
        )


def downgrade() -> None:
    for column in ("run_id", "task_id", "agent_execution_id"):
        op.execute(f"ALTER TABLE model_usage DROP CONSTRAINT IF EXISTS fk_model_usage__{column}")
    op.execute(
        "ALTER TABLE project_memory DROP CONSTRAINT IF EXISTS fk_project_memory__agent_execution"
    )
    op.execute("ALTER TABLE project_versions DROP CONSTRAINT IF EXISTS fk_project_versions__run")
    for table in (
        "file_leases",
        "human_questions",
        "approvals",
        "task_artifacts",
        "agent_messages",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS aifp_ensure_agent_message_partitions(integer)")
    op.execute(
        "ALTER TABLE execution_tasks DROP CONSTRAINT IF EXISTS fk_execution_tasks__current_execution"
    )
    for table in (
        "agent_executions",
        "task_dependencies",
        "execution_tasks",
        "execution_runs",
        "agent_definitions",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
