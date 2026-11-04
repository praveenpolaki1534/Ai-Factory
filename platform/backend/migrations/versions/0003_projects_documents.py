"""Projects and documents (05 §4.2, §7 rev 0003).

projects, project_members, project_sources (credential columns arrive in 0013), project_versions,
project_documents, document_chunks. All are tenant tables with forced RLS.

Also ``aifp_project_org(uuid)``: project-scoped routes derive the organization from the project
(13 §1.4), but RLS hides the project until ``app.org_id`` is set. This SECURITY DEFINER function,
owned by the BYPASSRLS role ``aifp_system``, returns only the owning organization id; access is
then decided by membership checks, and non-members get 404 (SC-08).

Revision ID: 0003_projects_documents
Revises: 0002_iam
Create Date: 2026-11-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0003_projects_documents"
down_revision: str | None = "0002_iam"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = (
    "projects",
    "project_members",
    "project_sources",
    "project_versions",
    "project_documents",
    "document_chunks",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE projects (
          id               uuid PRIMARY KEY,
          organization_id  uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
          name             text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
          slug             text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9-]{{1,62}}$'),
          description      text NULL,
          mode             text NOT NULL CHECK (mode IN ('build','modernize','migrate')),
          status           text NOT NULL DEFAULT 'created' CHECK (status IN ('created','analyzing',
                             'planning','architecture_ready','developing','integrating','testing',
                             'debugging','reviewing','completed','failed','paused')),
          paused_from_status text NULL,
          app_type         text NULL CHECK (app_type IN ('web_app','api_service','fullstack',
                             'admin_dashboard','static_site','cli_tool','other')),
          tech_stack       jsonb NOT NULL DEFAULT '{{}}',
          source_stack     jsonb NULL,
          target_stack     jsonb NULL,
          ai_mode          text NOT NULL DEFAULT 'balanced'
                             CHECK (ai_mode IN ('economy','balanced','quality')),
          autonomy         text NOT NULL DEFAULT 'supervised'
                             CHECK (autonomy IN ('autonomous','supervised')),
          visibility       text NOT NULL DEFAULT 'private'
                             CHECK (visibility IN ('private','organization')),
          settings         jsonb NOT NULL DEFAULT '{{}}',
          workspace_path   text NULL,
          current_version_id uuid NULL,
          last_activity_at timestamptz NOT NULL DEFAULT now(),
          created_by       uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          deleted_at       timestamptz NULL,
          {TIMESTAMPS},
          UNIQUE (organization_id, id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_projects__org_slug ON projects (organization_id, slug) "
        "WHERE deleted_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_projects__org_status ON projects (organization_id, status) "
        "WHERE deleted_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_projects__org_activity ON projects (organization_id, last_activity_at DESC) "
        "WHERE deleted_at IS NULL"
    )
    op.execute("CREATE INDEX ix_projects__name_trgm ON projects USING gin (name gin_trgm_ops)")
    op.execute(updated_at_trigger("projects"))

    op.execute(
        f"""
        CREATE TABLE project_members (
          {tenant_project_columns()},
          user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          role       text NOT NULL CHECK (role IN ('maintainer','editor','viewer')),
          added_by   uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (project_id, user_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_project_members__user ON project_members (user_id)")

    op.execute(
        f"""
        CREATE TABLE project_sources (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          kind                text NOT NULL CHECK (kind IN ('git','zip','upload','generated')),
          provider            text NULL
                                CHECK (provider IN ('github','gitlab','bitbucket','generic_git')),
          repo_url            text NULL,
          requested_ref       text NULL,
          resolved_commit_sha char(40) NULL,
          auth_kind           text NOT NULL DEFAULT 'none'
                                CHECK (auth_kind IN ('none','token_transient')),
          object_key          text NULL,
          size_bytes          bigint NULL,
          file_count          integer NULL,
          status              text NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending','importing','imported','failed','rejected')),
          error               jsonb NULL,
          baseline_version_id uuid NULL,
          imported_at         timestamptz NULL,
          created_by          uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          deleted_at          timestamptz NULL,
          {TIMESTAMPS}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_project_sources__project ON project_sources (project_id) "
        "WHERE deleted_at IS NULL"
    )
    op.execute(updated_at_trigger("project_sources"))

    op.execute(
        f"""
        CREATE TABLE project_versions (
          id                uuid PRIMARY KEY,
          {tenant_project_columns()},
          version_no        integer NOT NULL,
          kind              text NOT NULL CHECK (kind IN ('baseline','integration','run_final',
                              'manual','pre_restore')),
          git_ref           text NOT NULL,
          commit_sha        char(40) NOT NULL,
          parent_version_id uuid NULL REFERENCES project_versions(id) ON DELETE SET NULL,
          run_id            uuid NULL,
          label             text NULL,
          description       text NULL,
          stats             jsonb NOT NULL DEFAULT '{{}}',
          gate_summary      jsonb NOT NULL DEFAULT '{{}}',
          memory_snapshot   jsonb NOT NULL DEFAULT '{{}}',
          bundle_object_key text NULL,
          created_by        uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          created_at        timestamptz NOT NULL DEFAULT now(),
          UNIQUE (project_id, version_no),
          UNIQUE (project_id, git_ref)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_project_versions__project ON project_versions (project_id, version_no DESC)"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_project_versions__baseline ON project_versions (project_id) "
        "WHERE kind = 'baseline'"
    )
    op.execute(
        "ALTER TABLE projects ADD CONSTRAINT fk_projects__current_version "
        "FOREIGN KEY (current_version_id) REFERENCES project_versions(id) ON DELETE SET NULL"
    )

    op.execute(
        f"""
        CREATE TABLE project_documents (
          id                  uuid PRIMARY KEY,
          {tenant_project_columns()},
          filename            text NOT NULL,
          extension           text NULL,
          declared_media_type text NULL,
          media_type          text NOT NULL,
          doc_kind            text NOT NULL DEFAULT 'other' CHECK (doc_kind IN ('prd','srs','brd',
                                'tech_spec','api_spec','db_schema','design','screenshot','diagram',
                                'reference','source_archive','other')),
          size_bytes          bigint NOT NULL,
          sha256              bytea NOT NULL,
          object_key          text NOT NULL,
          status              text NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded',
                                'validating','extracting','indexing','ingested','failed','rejected')),
          error               jsonb NULL,
          page_count          integer NULL,
          char_count          integer NULL,
          token_count         integer NULL,
          language            text NULL,
          metadata            jsonb NOT NULL DEFAULT '{{}}',
          injection_scan      jsonb NULL,
          quarantined_chunks  integer NOT NULL DEFAULT 0,
          duplicate_of_id     uuid NULL REFERENCES project_documents(id) ON DELETE SET NULL,
          supersedes_id       uuid NULL REFERENCES project_documents(id) ON DELETE SET NULL,
          uploaded_by         uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          ingested_at         timestamptz NULL,
          deleted_at          timestamptz NULL,
          {TIMESTAMPS}
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_project_documents__project ON project_documents (project_id, created_at DESC) "
        "WHERE deleted_at IS NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_project_documents__sha ON project_documents (project_id, sha256) "
        "WHERE deleted_at IS NULL"
    )
    op.execute(updated_at_trigger("project_documents"))

    op.execute(
        f"""
        CREATE TABLE document_chunks (
          id               uuid PRIMARY KEY,
          {tenant_project_columns()},
          document_id      uuid NOT NULL REFERENCES project_documents(id) ON DELETE CASCADE,
          ordinal          integer NOT NULL,
          kind             text NOT NULL CHECK (kind IN ('text','heading','table','code','image',
                             'api_operation','schema_entity')),
          heading_path     text[] NOT NULL DEFAULT '{{}}',
          page_from        integer NULL,
          page_to          integer NULL,
          content          text NOT NULL,
          content_tokens   integer NOT NULL,
          content_sha256   bytea NOT NULL,
          metadata         jsonb NOT NULL DEFAULT '{{}}',
          scan_verdict     text NOT NULL DEFAULT 'clean'
                             CHECK (scan_verdict IN ('clean','warning','critical')),
          scan_findings    jsonb NOT NULL DEFAULT '[]',
          redactions_count integer NOT NULL DEFAULT 0,
          quarantined      boolean NOT NULL DEFAULT false,
          released_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          released_at      timestamptz NULL,
          release_note     text NULL,
          tsv              tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
          created_at       timestamptz NOT NULL DEFAULT now(),
          UNIQUE (document_id, ordinal),
          CHECK (NOT quarantined OR scan_verdict = 'critical'),
          CHECK ((released_at IS NULL) = (released_by IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_document_chunks__tsv ON document_chunks USING gin (tsv)")
    op.execute(
        "CREATE INDEX ix_document_chunks__project_sha ON document_chunks (project_id, content_sha256)"
    )
    op.execute(
        "CREATE INDEX ix_document_chunks__quarantine ON document_chunks (project_id) "
        "WHERE quarantined AND released_at IS NULL"
    )

    for table in TENANT_TABLES:
        for statement in tenant_rls(table):
            op.execute(statement)

    op.execute(
        """
        CREATE FUNCTION aifp_project_org(p_project_id uuid) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT organization_id FROM projects WHERE id = p_project_id
        $$;
        """
    )
    op.execute("ALTER FUNCTION aifp_project_org(uuid) OWNER TO aifp_system")
    op.execute("REVOKE ALL ON FUNCTION aifp_project_org(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION aifp_project_org(uuid) TO aifp_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS aifp_project_org(uuid)")
    op.execute("ALTER TABLE projects DROP CONSTRAINT IF EXISTS fk_projects__current_version")
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
