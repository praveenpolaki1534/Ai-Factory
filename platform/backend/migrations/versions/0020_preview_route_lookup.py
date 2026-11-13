"""Route lookup for the preview gateway (08 §D3, 09 SC-36).

``aifp_preview_route(text)`` returns where an active preview's requests go: its status, routes,
token hash and expiry. The gateway knows only the preview's public id (130 random bits in the
host name) and belongs to no tenant, so the lookup cannot run under RLS. Like
``aifp_project_org`` (0003), the function is SECURITY DEFINER, owned by the BYPASSRLS role
``aifp_system``, and returns nothing but what the gateway needs: no organization, project, user
or commit.

In production the gateway asks the sandbox-runner, never the api (12 §4); the api serves this
lookup only in local development and CI, where there is no runner.

Revision ID: 0020_preview_route_lookup
Revises: 0019_preview_sessions
Create Date: 2026-11-13
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0020_preview_route_lookup"
down_revision: str | None = "0019_preview_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION aifp_preview_route(p_public_id text)
        RETURNS TABLE (status text, routes jsonb, services jsonb, token_hash bytea,
                       expires_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT s.status, s.routes, s.services, s.token_hash, s.expires_at
          FROM preview_sessions s
          WHERE s.public_id = p_public_id AND s.status IN ('starting','ready','error')
        $$;
        """
    )
    op.execute("ALTER FUNCTION aifp_preview_route(text) OWNER TO aifp_system")
    op.execute("REVOKE ALL ON FUNCTION aifp_preview_route(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION aifp_preview_route(text) TO aifp_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS aifp_preview_route(text)")
