"""Requirements, traceability and architecture (05 §4.3, §7 rev 0015; 14 §6).

- ``project_requirements``: the unified specification as rows, with stable project-local keys
  (``REQ-0001``, ``US-0003``, ``AC-0003.2``). ``impl_status`` is set only by the final
  validation (08 §B4): ``aifp_app`` may not update it through the user-edit path, which the
  service enforces (the API never accepts it).
- ``requirement_links``: the traceability matrix (document chunk → requirement → task → file →
  test → gate).
- ``project_architectures``: versioned architecture; at most one ``approved`` per project.
- ``project_modules``: module boundaries of an architecture version.

All four are tenant tables (``TENANT(project)``) with the standard RLS policy. Additions to 05:
``CHECK``s on the key format, text sizes and jsonb shapes, and the foreign keys to
``agent_executions`` (which exists since 0009).

Revision ID: 0015_requirements_architecture
Revises: 0014_task_timeout_error_class
Create Date: 2026-11-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0015_requirements_architecture"
down_revision: str | None = "0014_task_timeout_error_class"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = (
    "'orchestrator','requirements_analyst','research','architect','database','uiux',"
    "'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review',"
    "'devops','documentation','security'"
)
TABLES = ("project_modules", "project_architectures", "requirement_links", "project_requirements")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE project_requirements (
          id                uuid PRIMARY KEY,
          {tenant_project_columns()},
          req_key           text NOT NULL CHECK (req_key ~ '^(REQ|US|AC)-[0-9]{{3,5}}(\\.[0-9]{{1,3}})?$'),
          kind              text NOT NULL CHECK (kind IN ('functional','non_functional','constraint',
                              'user_story','acceptance_criterion')),
          parent_id         uuid NULL REFERENCES project_requirements(id) ON DELETE CASCADE,
          title             text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
          description       text NOT NULL CHECK (length(description) <= 20000),
          priority          text NOT NULL DEFAULT 'should'
                              CHECK (priority IN ('must','should','could','wont')),
          module_key        text NULL,
          req_status        text NOT NULL DEFAULT 'draft' CHECK (req_status IN ('draft','confirmed',
                              'conflicting','duplicate','rejected','superseded')),
          impl_status       text NOT NULL DEFAULT 'not_implemented' CHECK (impl_status IN
                              ('implemented','partial','not_implemented','blocked','needs_human_input')),
          impl_evidence     jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(impl_evidence) = 'object'),
          source_refs       jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(source_refs) = 'array'),
          conflict_group_id uuid NULL,
          ambiguity_notes   text NULL,
          version           integer NOT NULL DEFAULT 1 CHECK (version >= 1),
          created_by        text NOT NULL DEFAULT 'agent' CHECK (created_by IN ('agent','user','system')),
          created_by_agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          {TIMESTAMPS},
          UNIQUE (project_id, req_key)
        )
        """
    )
    op.execute(updated_at_trigger("project_requirements"))
    op.execute(
        "CREATE INDEX ix_project_requirements__project_kind ON project_requirements "
        "(project_id, kind, impl_status)"
    )
    op.execute(
        "CREATE INDEX ix_project_requirements__conflict ON project_requirements "
        "(conflict_group_id) WHERE conflict_group_id IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_project_requirements__parent ON project_requirements (parent_id)")

    op.execute(
        f"""
        CREATE TABLE requirement_links (
          id             uuid PRIMARY KEY,
          {tenant_project_columns()},
          requirement_id uuid NOT NULL REFERENCES project_requirements(id) ON DELETE CASCADE,
          relation       text NOT NULL CHECK (relation IN ('derived_from','implemented_by',
                           'verified_by','conflicts_with','duplicates','supersedes','depends_on')),
          target_kind    text NOT NULL CHECK (target_kind IN ('task','file','symbol','test','gate',
                           'endpoint','document_chunk','requirement')),
          target_id      uuid NULL,
          target_ref     text NULL CHECK (target_ref IS NULL OR length(target_ref) <= 1000),
          confidence     numeric(3,2) NULL CHECK (confidence BETWEEN 0 AND 1),
          created_by     text NOT NULL CHECK (created_by IN ('agent','user','system')),
          agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          created_at     timestamptz NOT NULL DEFAULT now(),
          CHECK (target_id IS NOT NULL OR target_ref IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_requirement_links__req ON requirement_links (requirement_id, relation)"
    )
    op.execute(
        "CREATE INDEX ix_requirement_links__target ON requirement_links "
        "(project_id, target_kind, target_ref)"
    )
    op.execute(
        "CREATE INDEX ix_requirement_links__target_id ON requirement_links (target_id) "
        "WHERE target_id IS NOT NULL"
    )

    op.execute(
        f"""
        CREATE TABLE project_architectures (
          id            uuid PRIMARY KEY,
          {tenant_project_columns()},
          version       integer NOT NULL CHECK (version >= 1),
          status        text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','superseded')),
          summary       text NOT NULL CHECK (length(summary) <= 20000),
          document_object_key text NULL,
          stack         jsonb NOT NULL CHECK (jsonb_typeof(stack) = 'object'),
          components    jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(components) = 'array'),
          api_contract_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,
          data_model    jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(data_model) = 'object'),
          decisions     jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(decisions) = 'array'),
          created_by_agent_execution_id uuid NULL REFERENCES agent_executions(id) ON DELETE SET NULL,
          approved_by   uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          approved_at   timestamptz NULL,
          created_at    timestamptz NOT NULL DEFAULT now(),
          UNIQUE (project_id, version)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_project_architectures__approved ON project_architectures "
        "(project_id) WHERE status = 'approved'"
    )

    op.execute(
        f"""
        CREATE TABLE project_modules (
          id              uuid PRIMARY KEY,
          {tenant_project_columns()},
          architecture_id uuid NOT NULL REFERENCES project_architectures(id) ON DELETE CASCADE,
          module_key      text NOT NULL CHECK (module_key ~ '^[a-z0-9][a-z0-9_.-]{{0,80}}$'),
          name            text NOT NULL,
          kind            text NOT NULL CHECK (kind IN ('frontend','backend','database','shared',
                            'infra','docs','tests')),
          description     text NULL,
          paths           text[] NOT NULL DEFAULT '{{}}',
          depends_on      text[] NOT NULL DEFAULT '{{}}',
          owner_role      text NULL CHECK (owner_role IN ({ROLES})),
          status          text NOT NULL DEFAULT 'planned'
                            CHECK (status IN ('planned','in_progress','implemented','verified')),
          {TIMESTAMPS},
          UNIQUE (architecture_id, module_key)
        )
        """
    )
    op.execute(updated_at_trigger("project_modules"))

    for table in reversed(TABLES):
        for statement in tenant_rls(table):
            op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
