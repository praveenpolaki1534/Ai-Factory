"""Requirement intelligence (gap analysis G-10): questions about the specification, the pairs a
model was asked about, and the specification's quality.

- ``requirement_questions``: a question to a person about the project's requirements, before
  anything is built. ``human_questions`` cannot hold it: that table belongs to a run's task
  (``run_id`` and ``task_id`` are required, an answer resumes the task, an unanswered question
  expires and blocks it), and a question about the specification has neither a run nor a
  deadline. ``kind`` is ``ambiguity`` (an analyst's note on one requirement) or ``conflict`` (a
  group of requirements that disagree). ``subject`` identifies what is asked, so the same
  ambiguity or conflict is asked once. ``status``: ``open``; ``answered`` by a person;
  ``assumed`` when a scope was approved without an answer (``scope_id``, with the assumption in
  ``answer``); ``cancelled`` when the requirement changed and the question no longer applies.
- ``requirement_pair_checks``: one row per pair of requirements a model was asked "do these
  contradict?" (:mod:`aifp.agents.contradictions`), so a pair is asked once and a conflict the
  model found can be told from one the lexical rule found.
- ``project_scopes.quality``: the approved specification's quality (deterministic checks, and
  the scores and gaps of one model call), shown with the scope; it never blocks.

Revision ID: 0040_reqplan_questions
Revises: 0038_audit_anchors
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from migrations.sql import tenant_project_columns, tenant_rls

revision: str = "0040_reqplan_questions"
down_revision: str | None = "0039_memory_learning_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE requirement_questions (
          id               uuid PRIMARY KEY,
          {tenant_project_columns()},
          kind             text NOT NULL CHECK (kind IN ('ambiguity','conflict')),
          subject          text NOT NULL CHECK (length(subject) BETWEEN 1 AND 200),
          requirement_keys jsonb NOT NULL DEFAULT '[]'
                             CHECK (jsonb_typeof(requirement_keys) = 'array'),
          question         text NOT NULL CHECK (length(question) BETWEEN 1 AND 4000),
          options          jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(options) = 'array'),
          context          jsonb NOT NULL DEFAULT '{{}}',
          rank             integer NOT NULL DEFAULT 0,
          status           text NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered',
                             'assumed','cancelled')),
          answer           jsonb NULL,
          answered_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
          answered_at      timestamptz NULL,
          scope_id         uuid NULL REFERENCES project_scopes(id) ON DELETE SET NULL,
          created_at       timestamptz NOT NULL DEFAULT now(),
          UNIQUE (project_id, subject)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_requirement_questions__open ON requirement_questions (project_id, rank) "
        "WHERE status IN ('open', 'assumed')"
    )
    for statement in tenant_rls("requirement_questions"):
        op.execute(statement)

    op.execute(
        f"""
        CREATE TABLE requirement_pair_checks (
          id            uuid PRIMARY KEY,
          {tenant_project_columns()},
          first_id      uuid NOT NULL REFERENCES project_requirements(id) ON DELETE CASCADE,
          second_id     uuid NOT NULL REFERENCES project_requirements(id) ON DELETE CASCADE,
          reason        text NOT NULL CHECK (reason IN ('borderline','constraint')),
          contradicts   boolean NOT NULL,
          statement     text NULL CHECK (statement IS NULL OR statement IN ('first','second',
                          'both')),
          why           text NOT NULL DEFAULT '' CHECK (length(why) <= 500),
          found_by      text NOT NULL DEFAULT 'model' CHECK (found_by IN ('model')),
          model         text NULL,
          created_at    timestamptz NOT NULL DEFAULT now(),
          CHECK (first_id <> second_id),
          UNIQUE (first_id, second_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_requirement_pair_checks__project ON requirement_pair_checks (project_id)"
    )
    for statement in tenant_rls("requirement_pair_checks"):
        op.execute(statement)

    op.execute(
        "ALTER TABLE project_scopes ADD COLUMN quality jsonb NULL "
        "CONSTRAINT ck_project_scopes__quality "
        "CHECK (quality IS NULL OR jsonb_typeof(quality) = 'object')"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE project_scopes DROP COLUMN IF EXISTS quality")
    op.execute("DROP TABLE IF EXISTS requirement_pair_checks")
    op.execute("DROP TABLE IF EXISTS requirement_questions")
