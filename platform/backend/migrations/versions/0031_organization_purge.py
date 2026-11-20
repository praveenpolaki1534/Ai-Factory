"""Organization deletion and purge (05 §11 step 4, E9.8, P9 slice 9).

- ``audit_logs`` stays append-only, with one exception: the organization purge anonymises the
  organization's entries (``organization_id``, ``ip`` and ``user_agent`` set NULL, ``details``
  scrubbed). The trigger allows that update only in a transaction that set
  ``aifp.audit_anonymise = 'on'`` (``aifp_app`` has no UPDATE on the table at all) and only when
  every other column is unchanged. Deletes stay blocked.
- ``preview_sessions.stop_reason`` gains ``organization_deleted``.

Revision ID: 0031_organization_purge
Revises: 0030_export_rebuild
Create Date: 2026-11-20
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0031_organization_purge"
down_revision: str | None = "0030_export_rebuild"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REASONS = "'user','idle','max_lifetime','project_deleted','revoked','error'"


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_logs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'UPDATE'
             AND coalesce(current_setting('aifp.audit_anonymise', true), '') = 'on'
             AND NEW.organization_id IS NULL AND NEW.ip IS NULL AND NEW.user_agent IS NULL
             AND NEW.id = OLD.id
             AND NEW.project_id IS NOT DISTINCT FROM OLD.project_id
             AND NEW.actor_type = OLD.actor_type
             AND NEW.actor_id IS NOT DISTINCT FROM OLD.actor_id
             AND NEW.action = OLD.action
             AND NEW.target_type IS NOT DISTINCT FROM OLD.target_type
             AND NEW.target_id IS NOT DISTINCT FROM OLD.target_id
             AND NEW.outcome = OLD.outcome
             AND NEW.request_id IS NOT DISTINCT FROM OLD.request_id
             AND NEW.created_at = OLD.created_at
          THEN
            RETURN NEW;
          END IF;
          RAISE EXCEPTION 'audit_logs is append-only';
        END $$;
        """
    )
    op.execute(
        "ALTER TABLE preview_sessions DROP CONSTRAINT preview_sessions_stop_reason_check, "
        "ADD CONSTRAINT preview_sessions_stop_reason_check CHECK (stop_reason IN "
        f"({_REASONS},'organization_deleted'))"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE preview_sessions SET stop_reason = 'project_deleted' "
        "WHERE stop_reason = 'organization_deleted'"
    )
    op.execute(
        "ALTER TABLE preview_sessions DROP CONSTRAINT preview_sessions_stop_reason_check, "
        f"ADD CONSTRAINT preview_sessions_stop_reason_check CHECK (stop_reason IN ({_REASONS}))"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_logs_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END $$;
        """
    )
