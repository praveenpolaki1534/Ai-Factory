"""Migration jobs (05 ``migration_jobs``, 15 §3; P6).

One row per ``migrate`` run: what migrates to what, how (strategy, preservation, data), and its
progress (stage, the AppModel it was planned from, the mapping summary, modules). The run's own
status is the job's lifecycle; stage progress is also in the run's events.

A tenant table (``TENANT(project)``) with the standard RLS policy. As 05, except:

- ``source_stack`` defaults to ``{}``: the api creates the row before the planning job has read
  the source, which fills it in;
- ``app_model_artifact_id`` points at the run's ``source_analysis`` artifact, which holds the
  AppModel (a separate ``app_model`` artifact arrives with AppModel revisions);
- ``preservation`` and ``data_migration`` take only what P6 builds (``strict``/``contract``;
  ``none``/``schema_only``); the wider values of 05 arrive with their features.

Revision ID: 0023_migration_jobs
Revises: 0022_product_scope
Create Date: 2026-11-17
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0023_migration_jobs"
down_revision: str | None = "0022_product_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAGES = (
    "('analysis','extraction','mapping','planning','scaffold','db_conversion',"
    "'module_migration','test_generation','equivalence','fix_loop','reports','done')"
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE migration_jobs (
          id                    uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id                uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          source_stack          jsonb NOT NULL DEFAULT '{{}}'
                                  CHECK (jsonb_typeof(source_stack) = 'object'),
          target_stack          jsonb NOT NULL CHECK (jsonb_typeof(target_stack) = 'object'),
          source_database       text NULL,
          target_database       text NULL,
          strategy              text NOT NULL CHECK (strategy IN ('incremental','complete')),
          scope                 jsonb NOT NULL DEFAULT '"all"',
          preservation          text NOT NULL DEFAULT 'strict'
                                  CHECK (preservation IN ('strict','contract')),
          data_migration        text NOT NULL DEFAULT 'none'
                                  CHECK (data_migration IN ('none','schema_only')),
          test_requirements     jsonb NOT NULL DEFAULT '{{}}'
                                  CHECK (jsonb_typeof(test_requirements) = 'object'),
          stage                 text NOT NULL DEFAULT 'analysis' CHECK (stage IN {STAGES}),
          app_model_artifact_id uuid NULL REFERENCES task_artifacts(id) ON DELETE SET NULL,
          app_model_revision    integer NOT NULL DEFAULT 0 CHECK (app_model_revision >= 0),
          mapping_summary       jsonb NOT NULL DEFAULT '{{}}'
                                  CHECK (jsonb_typeof(mapping_summary) = 'object'),
          modules_total         integer NOT NULL DEFAULT 0 CHECK (modules_total >= 0),
          modules_done          integer NOT NULL DEFAULT 0 CHECK (modules_done >= 0),
          equivalence_summary   jsonb NOT NULL DEFAULT '{{}}'
                                  CHECK (jsonb_typeof(equivalence_summary) = 'object'),
          error                 jsonb NULL CHECK (error IS NULL OR jsonb_typeof(error) = 'object'),
          created_by            uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          completed_at          timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (run_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_migration_jobs__project ON migration_jobs (project_id, created_at DESC)"
    )
    op.execute(updated_at_trigger("migration_jobs"))
    for statement in tenant_rls("migration_jobs"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS migration_jobs")
