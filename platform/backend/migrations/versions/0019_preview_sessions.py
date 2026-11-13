"""Preview sessions (05 §4.8, 08 Part D).

- ``preview_sessions``: one row per started preview of a project: the commit it runs, its
  services, its routes and how it ended. One active preview per project (a partial unique
  index); the per-organization limit is checked in the service layer.

A tenant table (``TENANT(project)``) with the standard RLS policy. Differences from 05:

- ``sandbox_id`` is nullable: the api creates the row and a worker provisions the sandbox, so
  the row exists before its sandbox does;
- ``services`` holds each started service's state (name, port, status, the runner's service
  reference, the end of its output when it failed). 05 has only ``routes``, which says where
  requests go, not what was started.

Revision ID: 0019_preview_sessions
Revises: 0018_workspace_reads
Create Date: 2026-11-13
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_project_columns, tenant_rls

revision: str = "0019_preview_sessions"
down_revision: str | None = "0018_workspace_reads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE = "('starting','ready','error')"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE preview_sessions (
          id               uuid PRIMARY KEY,
          {tenant_project_columns()},
          public_id        text NOT NULL CHECK (public_id ~ '^[a-z2-7]{{26}}$'),
          sandbox_id       uuid NULL REFERENCES sandbox_environments(id) ON DELETE SET NULL,
          commit_sha       char(40) NOT NULL,
          source_ref       text NOT NULL CHECK (source_ref IN ('checkpoint','run_head','main')),
          services         jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(services) = 'array'),
          routes           jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(routes) = 'array'),
          status           text NOT NULL DEFAULT 'starting' CHECK (status IN ('starting','ready',
                             'error','stopped','expired')),
          stop_reason      text NULL CHECK (stop_reason IN ('user','idle','max_lifetime',
                             'project_deleted','revoked','error')),
          error            jsonb NULL CHECK (error IS NULL OR jsonb_typeof(error) = 'object'),
          token_hash       bytea NOT NULL,
          runtime_errors_count integer NOT NULL DEFAULT 0,
          idle_timeout_s   integer NOT NULL DEFAULT 1800,
          last_activity_at timestamptz NULL,
          expires_at       timestamptz NOT NULL,
          stopped_at       timestamptz NULL,
          created_by       uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now(),
          UNIQUE (public_id),
          CHECK ((status IN ('stopped','expired')) = (stopped_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_preview_sessions__one_active ON preview_sessions (project_id) "
        f"WHERE status IN {ACTIVE}"
    )
    op.execute(
        "CREATE INDEX ix_preview_sessions__org_active ON preview_sessions (organization_id) "
        f"WHERE status IN {ACTIVE}"
    )
    op.execute(
        "CREATE INDEX ix_preview_sessions__project ON preview_sessions (project_id, created_at DESC)"
    )
    for statement in tenant_rls("preview_sessions"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS preview_sessions")
