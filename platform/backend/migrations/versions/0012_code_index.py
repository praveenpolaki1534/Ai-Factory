"""The code index (05 §4.5, §7 rev 0012; 14 §7).

- ``codebase_indexes``: one live, incrementally updated index per ``(project, ref)``. The run
  branches of a project share one rolling index: the next run takes the previous run's row over
  and updates it from its head commit (one active run per project), so runs never rebuild.
- ``code_files``: one row per tracked file (secret files excluded); ``indexed = false`` for
  vendored, generated, binary and oversized files. The scan columns are populated in P5.
- ``code_symbols``: definitions with spans, signatures and docstrings; ``tsv`` for full-text
  matches on names, signatures and docstrings.
- ``code_edges``: the dependency graph (``code.related``); populated with the edge extractors.
- ``embeddings``: optional vectors (14 §7.4, P5 opt-in); ANN indexes are created per model on
  demand.

All five are tenant tables (``TENANT(project)``) with the standard RLS policy. Additions to 05:
``CHECK`` on the commit sha and hash lengths, and ``ix_code_symbols__name_trgm`` for substring
matches on symbol names (14 §8 step 2).

Revision ID: 0012_code_index
Revises: 0011_job_recovery
Create Date: 2026-11-08
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import TIMESTAMPS, tenant_project_columns, tenant_rls, updated_at_trigger

revision: str = "0012_code_index"
down_revision: str | None = "0011_job_recovery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SYMBOL_KINDS = (
    "'module','class','interface','type','function','method','component','hook','route','model',"
    "'table','migration','test','config_key','constant'"
)
EDGE_KINDS = (
    "'imports','calls','extends','implements','references','renders','tests','routes_to',"
    "'uses_model','depends_on_package'"
)
TABLES = ("embeddings", "code_edges", "code_symbols", "code_files", "codebase_indexes")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE codebase_indexes (
          id                 uuid PRIMARY KEY,
          {tenant_project_columns()},
          ref_name           text NOT NULL CHECK (length(ref_name) BETWEEN 1 AND 200),
          head_commit_sha    char(40) NOT NULL CHECK (head_commit_sha ~ '^[0-9a-f]{{40}}$'),
          status             text NOT NULL DEFAULT 'pending'
                               CHECK (status IN ('pending','indexing','ready','failed','stale')),
          languages          jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(languages) = 'object'),
          stats              jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(stats) = 'object'),
          embedding_model    text NULL,
          last_full_build_at timestamptz NULL,
          error              jsonb NULL,
          {TIMESTAMPS},
          UNIQUE (project_id, ref_name)
        )
        """
    )
    op.execute(updated_at_trigger("codebase_indexes"))

    op.execute(
        f"""
        CREATE TABLE code_files (
          id                    uuid PRIMARY KEY,
          {tenant_project_columns()},
          index_id              uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
          path                  text NOT NULL CHECK (length(path) BETWEEN 1 AND 1024),
          content_sha256        bytea NOT NULL CHECK (length(content_sha256) = 32),
          language              text NULL,
          size_bytes            integer NOT NULL CHECK (size_bytes >= 0),
          line_count            integer NOT NULL CHECK (line_count >= 0),
          module_path           text NULL,
          indexed               boolean NOT NULL DEFAULT true,
          is_vendored           boolean NOT NULL DEFAULT false,
          is_generated          boolean NOT NULL DEFAULT false,
          is_test               boolean NOT NULL DEFAULT false,
          is_instruction_file   boolean NOT NULL DEFAULT false,
          parse_status          text NOT NULL DEFAULT 'parsed'
                                  CHECK (parse_status IN ('parsed','skipped','error')),
          public_signature_hash bytea NULL,
          summary               text NULL,
          summary_sha           bytea NULL,
          summary_state         text NOT NULL DEFAULT 'fresh'
                                  CHECK (summary_state IN ('fresh','stale_minor','stale','none')),
          summary_tokens        integer NULL,
          scan_verdict          text NULL CHECK (scan_verdict IN ('clean','warning','critical')),
          scan_findings         jsonb NOT NULL DEFAULT '[]',
          updated_at            timestamptz NOT NULL DEFAULT now(),
          UNIQUE (index_id, path)
        )
        """
    )
    op.execute("CREATE INDEX ix_code_files__path_trgm ON code_files USING gin (path gin_trgm_ops)")
    op.execute("CREATE INDEX ix_code_files__module ON code_files (index_id, module_path)")
    op.execute(
        "CREATE INDEX ix_code_files__scan ON code_files (project_id) "
        "WHERE scan_verdict = 'critical' OR is_instruction_file"
    )

    op.execute(
        f"""
        CREATE TABLE code_symbols (
          id               uuid PRIMARY KEY,
          {tenant_project_columns()},
          index_id         uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
          file_id          uuid NOT NULL REFERENCES code_files(id) ON DELETE CASCADE,
          kind             text NOT NULL CHECK (kind IN ({SYMBOL_KINDS})),
          name             text NOT NULL CHECK (length(name) BETWEEN 1 AND 300),
          qualified_name   text NOT NULL CHECK (length(qualified_name) BETWEEN 1 AND 1500),
          signature        text NULL,
          docstring        text NULL,
          parent_symbol_id uuid NULL REFERENCES code_symbols(id) ON DELETE CASCADE,
          start_line       integer NOT NULL CHECK (start_line >= 1),
          end_line         integer NOT NULL,
          content_sha256   bytea NOT NULL CHECK (length(content_sha256) = 32),
          summary          text NULL,
          metadata         jsonb NOT NULL DEFAULT '{{}}' CHECK (jsonb_typeof(metadata) = 'object'),
          tsv              tsvector GENERATED ALWAYS AS (
                             to_tsvector('simple', coalesce(name,'') || ' ' || coalesce(qualified_name,'') || ' ' ||
                                                   coalesce(signature,'') || ' ' || coalesce(docstring,'') || ' ' ||
                                                   coalesce(summary,''))) STORED,
          CHECK (end_line >= start_line)
        )
        """
    )
    op.execute("CREATE INDEX ix_code_symbols__tsv ON code_symbols USING gin (tsv)")
    op.execute("CREATE INDEX ix_code_symbols__qname ON code_symbols (index_id, qualified_name)")
    op.execute("CREATE INDEX ix_code_symbols__kind_name ON code_symbols (index_id, kind, name)")
    op.execute("CREATE INDEX ix_code_symbols__file ON code_symbols (file_id)")
    op.execute(
        "CREATE INDEX ix_code_symbols__name_trgm ON code_symbols USING gin (name gin_trgm_ops)"
    )
    op.execute("CREATE INDEX ix_code_symbols__parent ON code_symbols (parent_symbol_id)")

    op.execute(
        f"""
        CREATE TABLE code_edges (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          {tenant_project_columns()},
          index_id      uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
          kind          text NOT NULL CHECK (kind IN ({EDGE_KINDS})),
          src_file_id   uuid NOT NULL REFERENCES code_files(id) ON DELETE CASCADE,
          src_symbol_id uuid NULL REFERENCES code_symbols(id) ON DELETE CASCADE,
          dst_file_id   uuid NULL REFERENCES code_files(id) ON DELETE CASCADE,
          dst_symbol_id uuid NULL REFERENCES code_symbols(id) ON DELETE CASCADE,
          dst_ref       text NULL,
          metadata      jsonb NOT NULL DEFAULT '{{}}',
          CHECK (dst_file_id IS NOT NULL OR dst_symbol_id IS NOT NULL OR dst_ref IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX ix_code_edges__src ON code_edges (index_id, src_file_id)")
    op.execute("CREATE INDEX ix_code_edges__dst_file ON code_edges (index_id, dst_file_id)")
    op.execute("CREATE INDEX ix_code_edges__dst_symbol ON code_edges (dst_symbol_id)")
    op.execute(
        "CREATE INDEX ix_code_edges__dst_ref ON code_edges (index_id, dst_ref) "
        "WHERE dst_ref IS NOT NULL"
    )

    op.execute(
        f"""
        CREATE TABLE embeddings (
          id              uuid PRIMARY KEY,
          {tenant_project_columns()},
          owner_kind      text NOT NULL
                            CHECK (owner_kind IN ('code_symbol','code_file','document_chunk','memory')),
          owner_id        uuid NOT NULL,
          embedding_model text NOT NULL,
          dim             integer NOT NULL CHECK (dim > 0),
          content_sha256  bytea NOT NULL CHECK (length(content_sha256) = 32),
          embedding       vector NOT NULL,
          created_at      timestamptz NOT NULL DEFAULT now(),
          UNIQUE (owner_kind, owner_id, embedding_model),
          CHECK (vector_dims(embedding) = dim)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_embeddings__project_model ON embeddings "
        "(project_id, embedding_model, owner_kind)"
    )

    for table in reversed(TABLES):
        for statement in tenant_rls(table):
            op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
