"""Project memory and the usage-rollup watermark (05 §4.5, §4.6, §7 rev 0008; 14 §2.1; 07 §11.1).

- ``project_memory``: tenant table (``TENANT(project)``). One current row per
  ``(project, kind, scope_key)``. An update inserts version n+1 and flips the previous row's
  ``is_current`` in the same transaction; content is never mutated.
- Column grants keep it append-only for ``aifp_app``: UPDATE only on ``is_current`` and
  ``checkpoint_id`` (back-filled at checkpoint time, the only in-place change 05 allows), no DELETE.
  Rows go when their project is purged (cascade).
- ``created_by_agent_execution_id`` gets its foreign key with the orchestration revision.
- ``maintenance_watermarks``: system-only progress markers for maintenance jobs (the
  ``token_usage`` rollup keeps its last processed ``model_usage.id`` here). RLS with no policy and
  no grants for ``aifp_app``: only ``aifp_system`` (BYPASSRLS) reads or writes it.

Additions to 05 §4.5: ``CHECK`` on version, tokens and content size, ``jsonb`` shape check, and
``ix_project_memory__project_kind``.

Revision ID: 0008_memory
Revises: 0007_llm_registry_ledger
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import rls_without_policy, tenant_project_columns, tenant_rls

revision: str = "0008_memory"
down_revision: str | None = "0007_llm_registry_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'project_summary','architecture_summary','module_summary','convention','decision',"
    "'known_issue','execution_summary','task_status','agent_note','glossary','unified_spec'"
)
ROLES = (
    "'orchestrator','requirements_analyst','research','architect','database','uiux',"
    "'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review',"
    "'devops','documentation','security'"
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE project_memory (
          id              uuid PRIMARY KEY,
          {tenant_project_columns()},
          kind            text NOT NULL CHECK (kind IN ({KINDS})),
          scope_key       text NOT NULL DEFAULT '' CHECK (length(scope_key) <= 300),
          owner_role      text NULL CHECK (owner_role IN ({ROLES})),
          content         text NOT NULL CHECK (length(content) <= 400000),
          content_tokens  integer NOT NULL CHECK (content_tokens >= 0),
          content_sha256  bytea NOT NULL CHECK (length(content_sha256) = 32),
          source_refs     jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(source_refs) = 'array'),
          version         integer NOT NULL CHECK (version >= 1),
          is_current      boolean NOT NULL DEFAULT true,
          checkpoint_id   uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
          supersedes_id   uuid NULL REFERENCES project_memory(id) ON DELETE SET NULL,
          created_by_agent_execution_id uuid NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          UNIQUE (project_id, kind, scope_key, version)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_project_memory__current ON project_memory "
        "(project_id, kind, scope_key) WHERE is_current"
    )
    op.execute(
        "CREATE INDEX ix_project_memory__project_kind ON project_memory (project_id, kind) "
        "WHERE is_current"
    )
    for statement in tenant_rls("project_memory"):
        op.execute(statement)
    op.execute("REVOKE UPDATE, DELETE ON project_memory FROM aifp_app")
    op.execute("GRANT UPDATE (is_current, checkpoint_id) ON project_memory TO aifp_app")

    op.execute(
        """
        CREATE TABLE maintenance_watermarks (
          name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_]{0,62}$'),
          last_id     uuid NULL,
          updated_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    for statement in rls_without_policy("maintenance_watermarks"):
        op.execute(statement)
    op.execute("REVOKE ALL ON maintenance_watermarks FROM aifp_app, aifp_readonly")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS maintenance_watermarks")
    op.execute("DROP TABLE IF EXISTS project_memory")
