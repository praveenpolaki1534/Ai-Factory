"""Gate results bound to the tree they ran on (G-18); a full-text index of file contents (G-19).

**Tree hash.** ``quality_gate_results.commit_sha`` binds a result to a commit. Two commits can
hold exactly the same files (a merge commit that changes nothing, a commit recreated with another
message): their trees are equal and so is everything a gate reads. ``tree_sha`` is that tree's
hash (``git rev-parse <commit>^{tree}``), filled when the result is recorded by a caller that has
the repository; null for results stored before this revision and for callers without it. Gate
reuse (:func:`aifp.gates.runner.reusable`) matches on the commit or on the tree.

**File contents.** ``code_file_chunks`` holds the text of every indexed file of a code index
(``code_files.indexed``: not vendored, generated, binary or oversized) in chunks of some tens of
lines, each with a ``tsvector`` the database generates from the chunk: the ``simple``
configuration (no stemming, no stop words) over the text with every run of characters that are
not ASCII letters or digits replaced by a space, so identifiers split at ``_`` and ``.`` the same
way everywhere (:mod:`aifp.indexing.fulltext`). The incremental indexer maintains it with the
file rows; a file's chunks go with the file (``ON DELETE CASCADE``). A tenant table with the
standard RLS policy, like the other index tables. The unused ``embeddings`` table is left alone.

Revision ID: 0043_release_tree_hash_text_index
Revises: 0038_audit_anchors
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_project_columns, tenant_rls

revision: str = "0043_release_tree_hash_text_index"
down_revision: str | None = "0042_spend_unpriced_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE quality_gate_results ADD COLUMN tree_sha char(40) NULL "
        "CHECK (tree_sha ~ '^[0-9a-f]{40}$')"
    )
    op.execute(
        "CREATE INDEX ix_quality_gate_results__tree ON quality_gate_results "
        "(run_id, tree_sha, gate_type) WHERE tree_sha IS NOT NULL"
    )

    op.execute(
        f"""
        CREATE TABLE code_file_chunks (
          id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          {tenant_project_columns()},
          index_id   uuid NOT NULL REFERENCES codebase_indexes(id) ON DELETE CASCADE,
          file_id    uuid NOT NULL REFERENCES code_files(id) ON DELETE CASCADE,
          start_line integer NOT NULL CHECK (start_line >= 1),
          end_line   integer NOT NULL,
          content    text NOT NULL CHECK (length(content) BETWEEN 1 AND 20000),
          tsv        tsvector GENERATED ALWAYS AS (
                       to_tsvector('simple'::regconfig,
                                   regexp_replace(content, '[^a-zA-Z0-9]+', ' ', 'g'))) STORED,
          CHECK (end_line >= start_line)
        )
        """
    )
    op.execute("CREATE INDEX ix_code_file_chunks__tsv ON code_file_chunks USING gin (tsv)")
    op.execute("CREATE INDEX ix_code_file_chunks__file ON code_file_chunks (file_id, start_line)")
    op.execute("CREATE INDEX ix_code_file_chunks__index ON code_file_chunks (index_id)")
    for statement in tenant_rls("code_file_chunks"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS code_file_chunks")
    op.execute("DROP INDEX IF EXISTS ix_quality_gate_results__tree")
    op.execute("ALTER TABLE quality_gate_results DROP COLUMN tree_sha")
