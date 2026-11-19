"""Sprints of a phase: the approved features of a release, grouped in the order they are built.

The platform plans the sprints itself (:mod:`aifp.requirements.sprints`): each feature's size is
its story points, and a sprint holds up to the scope's capacity. A person may move a feature to
another sprint; that choice is kept here, and the features nobody moved are planned again around
it.

- ``project_scope_items.sprint_no``: the sprint a person put the feature in (NULL: the platform's
  plan). A feature moved to another release loses it.
- ``project_scopes.sprint_points``: the story points a sprint holds (S = 1, M = 2, L = 4) when a
  person set it; NULL: sized to the phase (about six sprints, at least eight points each).

Revision ID: 0029_scope_sprints
Revises: 0028_visual_parity_gate
Create Date: 2026-11-19
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0029_scope_sprints"
down_revision: str | None = "0028_visual_parity_gate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE project_scope_items ADD COLUMN sprint_no smallint NULL "
        "CONSTRAINT ck_project_scope_items__sprint_no CHECK (sprint_no BETWEEN 1 AND 20)"
    )
    op.execute(
        "ALTER TABLE project_scopes ADD COLUMN sprint_points smallint NULL "
        "CONSTRAINT ck_project_scopes__sprint_points CHECK (sprint_points BETWEEN 2 AND 40)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE project_scopes DROP COLUMN sprint_points")
    op.execute("ALTER TABLE project_scope_items DROP COLUMN sprint_no")
