"""Intelligent transformation (18): the ``transform`` run, its dossier and the three new roles.

A ``transform`` run studies an imported application before it is migrated and writes a versioned
**transformation dossier**: reverse engineering, business analysis, research, strategies,
opportunities, a roadmap, a PRD and a prototype. It writes documents, never target code.

- ``transformation_dossiers``: one per ``transform`` run, numbered per project. A later version
  names its parent; approving one supersedes the earlier ones.
- ``dossier_items``: every finding, recommendation and requirement as a row with a stable key and
  revisions. A person approves, rejects, edits or defers each one; an edit is a new revision and
  the earlier one is kept. Evidence is a list of ``{class, ref, ...}`` entries.
- ``research_sources``: what the research step fetched from the web, per organization: the query,
  the page, the quoted passage and when it was read. Later runs reuse it before searching again.

Names stored in CHECK constraints are widened: the roles ``strategist``, ``innovation`` and
``cost_analyst``; the run kind ``transform``; the task types of the dossier's sections; the
approval kind ``transformation`` (the dossier a person submits before the migration may start).
The numbering skips 0048 and 0049, which ``platform/enterprise`` uses.

Revision ID: 0050_transformation
Revises: 0043_tree_hash_text_index
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0050_transformation"
down_revision: str | None = "0043_tree_hash_text_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES_BEFORE = (
    "'orchestrator','requirements_analyst','research','architect','database','uiux',"
    "'frontend_dev','backend_dev','integrator','migration','testing','debugging','code_review',"
    "'devops','documentation','security'"
)
NEW_ROLES = "'strategist','innovation','cost_analyst'"
ROLES_AFTER = f"{ROLES_BEFORE},{NEW_ROLES}"
# table, column: every place a role name is checked
ROLE_COLUMNS = (
    ("project_memory", "owner_role"),
    ("agent_definitions", "role"),
    ("execution_tasks", "role"),
    ("agent_executions", "role"),
    ("project_modules", "owner_role"),
)

KINDS_BEFORE = "'analyze','plan','build','feature','modernize','migrate','test','fix','export'"
KINDS_AFTER = f"{KINDS_BEFORE},'transform'"

TASK_TYPES_BEFORE = (
    "'extract_requirements','research_stack','design_architecture','design_database','design_ui',"
    "'scaffold','implement_backend','implement_frontend','implement_db_migration','integrate',"
    "'generate_tests','debug_failure','review_code','security_review','generate_devops',"
    "'generate_docs','extract_app_model','migrate_module','impact_analysis','classify_input',"
    "'extract_metadata','triage_files','summarize_document','summarize_module','unify_spec',"
    "'generate_task_graph','analyze_repository','equivalence_triage','failure_triage',"
    "'final_validation'"
)
NEW_TASK_TYPES = (
    "'reverse_engineer','business_analysis','market_research','compliance_review',"
    "'architecture_options','process_redesign','opportunities','cost_model','strategy',"
    "'write_prd','prototype_spec'"
)
TASK_TYPES_AFTER = f"{TASK_TYPES_BEFORE},{NEW_TASK_TYPES}"

APPROVALS_BEFORE = (
    "'plan','budget_overrun','destructive_db_change','deployment','external_side_effect',"
    "'network_egress','dependency_major_upgrade'"
)
APPROVALS_AFTER = f"{APPROVALS_BEFORE},'transformation'"

SECTIONS = (
    "'reverse_engineering','business_analysis','research','compliance','architecture',"
    "'process','opportunities','cost','strategy','roadmap','requirements','prototype'"
)


def _replace_check(table: str, column: str, marker: str, values: str) -> None:
    """Drop the CHECK on ``column`` that lists ``marker`` and create it again with ``values``."""
    name = f"ck_{table}__{column}"
    op.execute(
        f"""
        DO $$
        DECLARE found text;
        BEGIN
          SELECT conname INTO found FROM pg_constraint
          WHERE conrelid = '{table}'::regclass AND contype = 'c'
            AND pg_get_constraintdef(oid) LIKE '%{column}%'
            AND pg_get_constraintdef(oid) LIKE '%''{marker}''%';
          IF found IS NULL THEN
            RAISE EXCEPTION 'the check on {table}.{column} was not found';
          END IF;
          EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', found);
        END $$;
        """  # noqa: S608 - table, column and marker are the constants of this migration
    )
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({values}))")


def _checks(roles: str, kinds: str, task_types: str, approvals: str) -> None:
    for table, column in ROLE_COLUMNS:
        _replace_check(table, column, "requirements_analyst", roles)
    _replace_check("execution_runs", "kind", "modernize", kinds)
    _replace_check("execution_tasks", "task_type", "migrate_module", task_types)
    _replace_check("approvals", "kind", "budget_overrun", approvals)


def upgrade() -> None:
    _checks(ROLES_AFTER, KINDS_AFTER, TASK_TYPES_AFTER, APPROVALS_AFTER)

    op.execute(
        f"""
        CREATE TABLE transformation_dossiers (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          run_id             uuid NOT NULL REFERENCES execution_runs(id) ON DELETE CASCADE,
          version            integer NOT NULL CHECK (version >= 1),
          parent_version     integer NULL CHECK (parent_version IS NULL OR parent_version >= 1),
          status             text NOT NULL DEFAULT 'draft'
                               CHECK (status IN ('draft','in_review','approved','superseded',
                                                 'failed')),
          depth              text NOT NULL DEFAULT 'standard'
                               CHECK (depth IN ('quick','standard','deep')),
          commit_sha         text NOT NULL CHECK (length(commit_sha) BETWEEN 7 AND 64),
          context            jsonb NOT NULL DEFAULT '{{}}'
                               CHECK (jsonb_typeof(context) = 'object'),
          sections           jsonb NOT NULL DEFAULT '{{}}'
                               CHECK (jsonb_typeof(sections) = 'object'),
          selected_strategy  text NULL CHECK (selected_strategy IS NULL
                               OR length(selected_strategy) <= 60),
          approval_id        uuid NULL REFERENCES approvals(id) ON DELETE SET NULL,
          approved_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          approved_at        timestamptz NULL,
          created_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          {TIMESTAMPS},
          UNIQUE (project_id, version),
          UNIQUE (run_id)
        )
        """
    )
    op.execute(updated_at_trigger("transformation_dossiers"))
    for statement in tenant_rls("transformation_dossiers"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE dossier_items (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          dossier_id         uuid NOT NULL REFERENCES transformation_dossiers(id)
                               ON DELETE CASCADE,
          item_key           text NOT NULL CHECK (item_key ~ '^[A-Z]{{2}}(-[A-Za-z0-9]+)+$'
                               AND length(item_key) <= 80),
          revision           integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
          is_current         boolean NOT NULL DEFAULT true,
          section            text NOT NULL CHECK (section IN ({SECTIONS})),
          kind               text NOT NULL CHECK (length(kind) BETWEEN 1 AND 40),
          class              text NOT NULL DEFAULT 'existing'
                               CHECK (class IN ('existing','mandatory','improvement','future')),
          title              text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
          body_md            text NOT NULL DEFAULT '' CHECK (length(body_md) <= 20000),
          data               jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(data) = 'object'),
          evidence           jsonb NOT NULL DEFAULT '[]'
                               CHECK (jsonb_typeof(evidence) = 'array'),
          confidence         numeric(3,2) NULL CHECK (confidence IS NULL
                               OR confidence BETWEEN 0 AND 1),
          origin             text NOT NULL DEFAULT 'model'
                               CHECK (origin IN ('deterministic','model','person')),
          status             text NOT NULL DEFAULT 'proposed'
                               CHECK (status IN ('proposed','approved','rejected','deferred')),
          stale              boolean NOT NULL DEFAULT false,
          depends_on         text[] NOT NULL DEFAULT '{{}}',
          position           integer NOT NULL DEFAULT 0,
          note               text NULL CHECK (note IS NULL OR length(note) <= 2000),
          edited_by          uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          decided_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          decided_at         timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (dossier_id, item_key, revision)
        )
        """
    )
    op.execute(updated_at_trigger("dossier_items"))
    op.execute(
        "CREATE UNIQUE INDEX uq_dossier_items__current ON dossier_items (dossier_id, item_key) "
        "WHERE is_current"
    )
    op.execute(
        "CREATE INDEX ix_dossier_items__section ON dossier_items (dossier_id, section, position) "
        "WHERE is_current"
    )
    for statement in tenant_rls("dossier_items"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE research_sources (
          id                 uuid PRIMARY KEY,
          organization_id    uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          query              text NOT NULL CHECK (length(query) BETWEEN 1 AND 400),
          query_hash         text NOT NULL CHECK (length(query_hash) = 64),
          provider           text NOT NULL CHECK (length(provider) BETWEEN 1 AND 40),
          url                text NOT NULL CHECK (length(url) BETWEEN 8 AND 2000),
          title              text NOT NULL DEFAULT '' CHECK (length(title) <= 500),
          quote              text NOT NULL DEFAULT '' CHECK (length(quote) <= 4000),
          content_hash       text NOT NULL CHECK (length(content_hash) = 64),
          scan_verdict       text NOT NULL DEFAULT 'clean'
                               CHECK (scan_verdict IN ('clean','warning','critical')),
          retrieved_at       timestamptz NOT NULL,
          {TIMESTAMPS},
          UNIQUE (organization_id, query_hash, url)
        )
        """
    )
    op.execute(updated_at_trigger("research_sources"))
    op.execute(
        "CREATE INDEX ix_research_sources__query ON research_sources "
        "(organization_id, query_hash, retrieved_at DESC)"
    )
    for statement in tenant_rls("research_sources"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS research_sources")
    op.execute("DROP TABLE IF EXISTS dossier_items")
    op.execute("DROP TABLE IF EXISTS transformation_dossiers")
    # Rows of the new kinds would break the narrower checks: they go with the feature.
    op.execute("DELETE FROM approvals WHERE kind = 'transformation'")
    op.execute("DELETE FROM execution_runs WHERE kind = 'transform'")
    op.execute(f"DELETE FROM agent_definitions WHERE role IN ({NEW_ROLES})")  # noqa: S608
    _checks(ROLES_BEFORE, KINDS_BEFORE, TASK_TYPES_BEFORE, APPROVALS_BEFORE)
