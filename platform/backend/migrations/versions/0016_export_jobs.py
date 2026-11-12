"""Export jobs (05 §4.8, §7 rev 0016; 09 SC-44).

- ``export_jobs``: one row per requested export of a checkpoint. The worker fills in the object
  key, size, SHA-256 and the secret-scan summary; a blocked export keeps its findings (paths and
  rule names, never values) in ``secret_scan`` and ``error``.

A tenant table (``TENANT(project)``) with the standard RLS policy. 05 plans this revision as
``preview_export_secrets`` with ``preview_sessions`` and ``project_env_secrets`` too; those two
arrive with their own features. Additions to 05: ``CHECK``s on the jsonb shapes and the digest
length.

Revision ID: 0016_export_jobs
Revises: 0015_requirements_architecture
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_project_columns, tenant_rls

revision: str = "0016_export_jobs"
down_revision: str | None = "0015_requirements_architecture"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE export_jobs (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          version_id          uuid NOT NULL REFERENCES project_versions(id) ON DELETE CASCADE,
          kind                text NOT NULL CHECK (kind IN ('source_zip','docs_zip','test_reports',
                                'migration_report','project_config','git_push')),
          status              text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running',
                                'succeeded','failed','expired')),
          options             jsonb NOT NULL DEFAULT '{{}}'
                                CHECK (jsonb_typeof(options) = 'object'),
          object_key          text NULL,
          size_bytes          bigint NULL CHECK (size_bytes IS NULL OR size_bytes >= 0),
          sha256              bytea NULL CHECK (sha256 IS NULL OR length(sha256) = 32),
          secret_scan         jsonb NULL
                                CHECK (secret_scan IS NULL OR jsonb_typeof(secret_scan) = 'object'),
          error               jsonb NULL CHECK (error IS NULL OR jsonb_typeof(error) = 'object'),
          download_expires_at timestamptz NULL,
          requested_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at          timestamptz NOT NULL DEFAULT now(),
          completed_at        timestamptz NULL,
          CHECK ((status = 'succeeded') = (object_key IS NOT NULL AND sha256 IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_export_jobs__project ON export_jobs (project_id, created_at DESC)")
    for statement in tenant_rls("export_jobs"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS export_jobs")
