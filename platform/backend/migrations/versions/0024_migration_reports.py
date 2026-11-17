"""Migration reports (05 §4, 15 §12; P6 slice 4).

A snapshot of a migration's report, one row per format, the content in the object store. The
``final`` report is written when the migration's run completes; the live report the API serves
is built from the same data on request.

Revision ID: 0024_migration_reports
Revises: 0023_migration_jobs
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_project_columns, tenant_rls

revision: str = "0024_migration_reports"
down_revision: str | None = "0023_migration_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE migration_reports (
          id               uuid PRIMARY KEY,
          {tenant_project_columns()},
          migration_job_id uuid NOT NULL REFERENCES migration_jobs(id) ON DELETE CASCADE,
          kind             text NOT NULL CHECK (kind IN ('analysis','compatibility','progress',
                                                         'final','limitations')),
          format           text NOT NULL CHECK (format IN ('md','json','html')),
          object_key       text NOT NULL,
          summary          jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(summary) = 'object'),
          created_at       timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_migration_reports__job ON migration_reports (migration_job_id, kind)"
    )
    for statement in tenant_rls("migration_reports"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS migration_reports")
