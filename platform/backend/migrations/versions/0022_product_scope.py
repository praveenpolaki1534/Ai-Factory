"""Product scope: the platform's proposal of what to build, and the person's selection.

A PRD states some of an application; a production application of that kind needs more (roles,
admin, reports, notifications, audit, integrations). Before planning, the platform proposes the
whole product and a person chooses what to build, release by release.

- ``project_scopes``: one proposal per version: the application's domain, its roles and modules,
  its status (``proposing`` while the analyst works, ``proposed``, ``approved``, ``failed``).
- ``project_scope_items``: the proposed features. ``tier`` says where a feature comes from:
  ``prd`` (the documents state it), ``standard`` (what an application of this kind normally
  has), ``extra`` (optional: AI features, integrations). ``selected`` and ``release_no`` are the
  person's choice; approval turns selected items into confirmed requirements
  (``requirement_id``).
- ``project_requirements.release_no``: the release a requirement is built in; NULL for
  requirements that came from elsewhere (they belong to every release).

Proposals live apart from ``project_requirements`` so that unification, coverage and the
requirements page never treat a suggestion as something the documents state.

Revision ID: 0022_product_scope
Revises: 0021_api_contract_gate
Create Date: 2026-11-17
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0022_product_scope"
down_revision: str | None = "0021_api_contract_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE project_scopes (
          id            uuid PRIMARY KEY,
          {tenant_project_columns()},
          version       integer NOT NULL CHECK (version >= 1),
          status        text NOT NULL DEFAULT 'proposing' CHECK (status IN ('proposing',
                          'proposed','approved','failed','superseded')),
          domain        text NULL CHECK (domain IS NULL OR length(domain) <= 300),
          summary       text NULL CHECK (summary IS NULL OR length(summary) <= 4000),
          roles         jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(roles) = 'array'),
          modules       jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(modules) = 'array'),
          error         text NULL,
          cost_usd      numeric(12,6) NULL,
          created_by    uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          approved_by   uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          approved_at   timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (project_id, version)
        )
        """
    )
    op.execute(updated_at_trigger("project_scopes"))
    op.execute(
        f"""
        CREATE TABLE project_scope_items (
          id             uuid PRIMARY KEY,
          {tenant_project_columns()},
          scope_id       uuid NOT NULL REFERENCES project_scopes(id) ON DELETE CASCADE,
          position       integer NOT NULL,
          module_key     text NOT NULL CHECK (length(module_key) BETWEEN 1 AND 80),
          title          text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
          story          text NOT NULL DEFAULT '' CHECK (length(story) <= 2000),
          description    text NOT NULL DEFAULT '' CHECK (length(description) <= 8000),
          roles          jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(roles) = 'array'),
          acceptance     jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(acceptance) = 'array'),
          tier           text NOT NULL CHECK (tier IN ('prd','standard','extra')),
          priority       text NOT NULL DEFAULT 'should'
                           CHECK (priority IN ('must','should','could','wont')),
          size           text NOT NULL DEFAULT 'M' CHECK (size IN ('S','M','L')),
          rationale      text NOT NULL DEFAULT '' CHECK (length(rationale) <= 2000),
          source_refs    jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(source_refs) = 'array'),
          selected       boolean NOT NULL DEFAULT false,
          release_no     integer NOT NULL DEFAULT 1 CHECK (release_no BETWEEN 1 AND 9),
          requirement_id uuid NULL REFERENCES project_requirements(id) ON DELETE SET NULL,
          {TIMESTAMPS},
          UNIQUE (scope_id, position)
        )
        """
    )
    op.execute(updated_at_trigger("project_scope_items"))
    op.execute(
        "CREATE INDEX ix_project_scope_items__scope ON project_scope_items (scope_id, module_key)"
    )
    op.execute(
        "CREATE INDEX ix_project_scopes__project ON project_scopes (project_id, version DESC)"
    )
    for table in ("project_scopes", "project_scope_items"):
        for statement in tenant_rls(table):
            op.execute(statement)
    op.execute(
        "ALTER TABLE project_requirements ADD COLUMN release_no integer NULL "
        "CHECK (release_no IS NULL OR release_no BETWEEN 1 AND 9)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE project_requirements DROP COLUMN IF EXISTS release_no")
    op.execute("DROP TABLE IF EXISTS project_scope_items")
    op.execute("DROP TABLE IF EXISTS project_scopes")
