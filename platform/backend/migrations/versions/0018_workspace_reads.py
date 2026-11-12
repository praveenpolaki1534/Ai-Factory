"""Requests for a repository read that the api hands to a worker (13 §2.15, 12 §3).

- ``workspace_reads``: one short-lived row per request. The api inserts it with the operation
  and its parameters, the worker stores the answer (``result``, and ``data`` for a file's
  bytes), the api deletes the row when it has read the answer. Rows nobody collected are
  removed with the project's next request.

A tenant table (``TENANT(project)``) with the standard RLS policy. Not in 05: the production
topology gives the api no workspace volume, and this table is how the file endpoints work there.

Revision ID: 0018_workspace_reads
Revises: 0017_security_gate_evidence
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_project_columns, tenant_rls

revision: str = "0018_workspace_reads"
down_revision: str | None = "0017_security_gate_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE workspace_reads (
          id            uuid PRIMARY KEY,
          {tenant_project_columns()},
          op            text NOT NULL CHECK (op IN ('tree','blob','search','diff','status',
                          'commits')),
          params        jsonb NOT NULL CHECK (jsonb_typeof(params) = 'object'),
          status        text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','done','failed')),
          result        jsonb NULL CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
          data          bytea NULL CHECK (data IS NULL OR length(data) <= 8388608),
          error         text NULL CHECK (error IS NULL OR error IN ('not_found','too_large',
                          'unavailable')),
          created_at    timestamptz NOT NULL DEFAULT now(),
          completed_at  timestamptz NULL,
          CHECK ((status = 'failed') = (error IS NOT NULL)),
          CHECK ((status = 'done') = (result IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_workspace_reads__project ON workspace_reads (project_id, created_at)"
    )
    for statement in tenant_rls("workspace_reads"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS workspace_reads")
