"""``token_usage`` rollups from the usage ledger (07 §11.1, 05 §4.6).

A worker maintenance task (``aifp_system``, one worker at a time) runs every minute:

1. Read the watermark: the last ``model_usage.id`` processed (``maintenance_watermarks``).
2. Take up to ``batch`` newer rows. Their groups, plus the groups of rows in a 5-minute
   *overlap* before the watermark, are "touched". UUIDv7 ids are time-ordered, but a row can
   commit a moment after a newer one; the overlap catches such late commits.
3. Recompute every touched group from ``model_usage`` and upsert it. Recomputing whole groups
   makes the job idempotent: overlap rows are never counted twice.
4. Move the watermark.

Grain: ``(organization, project, run, agent_role, model_config, day)``, days in UTC.
``agent_role`` comes from ``model_usage.metadata.agent_role`` ('' when the call had none).
``tier`` is the highest tier the model served in the group. Usage rows are never changed after
they are written (only ``settlement_status``), so a finished group stays correct.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7, uuid7_timestamp_ms

WATERMARK = "token_usage_rollup"
OVERLAP_MS = 5 * 60 * 1000
NIL = "'00000000-0000-0000-0000-000000000000'::uuid"

_UPSERT = text(
    f"""
    WITH touched AS (
      SELECT DISTINCT organization_id, project_id, run_id,
             COALESCE(metadata->>'agent_role', '') AS agent_role, model_config_id,
             (created_at AT TIME ZONE 'UTC')::date AS day
      FROM model_usage
      WHERE id > :lower AND id <= :upper
    ), agg AS (
      SELECT t.organization_id, t.project_id, t.run_id, t.agent_role, t.model_config_id, t.day,
             max(u.tier) AS tier,
             count(*) AS calls,
             count(*) FILTER (WHERE u.status <> 'success') AS failed_calls,
             sum(u.input_tokens) AS input_tokens,
             sum(u.output_tokens) AS output_tokens,
             sum(u.cache_read_input_tokens) AS cache_read_input_tokens,
             sum(u.cache_write_input_tokens) AS cache_write_input_tokens,
             COALESCE(sum(u.cost_usd), 0) AS cost_usd,
             COALESCE(sum(u.cost_usd) FILTER (WHERE u.status <> 'success'), 0) AS failed_cost_usd
      FROM touched t
      JOIN model_usage u
        ON u.organization_id = t.organization_id
       AND u.project_id IS NOT DISTINCT FROM t.project_id
       AND u.run_id IS NOT DISTINCT FROM t.run_id
       AND COALESCE(u.metadata->>'agent_role', '') = t.agent_role
       AND u.model_config_id = t.model_config_id
       AND u.created_at >= (t.day::timestamp AT TIME ZONE 'UTC')
       AND u.created_at < ((t.day + 1)::timestamp AT TIME ZONE 'UTC')
      GROUP BY t.organization_id, t.project_id, t.run_id, t.agent_role, t.model_config_id, t.day
    )
    INSERT INTO token_usage (id, organization_id, project_id, run_id, day, model_config_id,
                             agent_role, tier, calls, failed_calls, input_tokens, output_tokens,
                             cache_read_input_tokens, cache_write_input_tokens, cost_usd,
                             failed_cost_usd, updated_at)
    SELECT gen_random_uuid(), organization_id, project_id, run_id, day, model_config_id,
           agent_role, tier, calls, failed_calls, input_tokens, output_tokens,
           cache_read_input_tokens, cache_write_input_tokens, cost_usd, failed_cost_usd, now()
    FROM agg
    ON CONFLICT (organization_id, COALESCE(project_id, {NIL}), COALESCE(run_id, {NIL}), day,
                 model_config_id, agent_role)
    DO UPDATE SET tier = EXCLUDED.tier,
                  calls = EXCLUDED.calls,
                  failed_calls = EXCLUDED.failed_calls,
                  input_tokens = EXCLUDED.input_tokens,
                  output_tokens = EXCLUDED.output_tokens,
                  cache_read_input_tokens = EXCLUDED.cache_read_input_tokens,
                  cache_write_input_tokens = EXCLUDED.cache_write_input_tokens,
                  cost_usd = EXCLUDED.cost_usd,
                  failed_cost_usd = EXCLUDED.failed_cost_usd,
                  updated_at = now()
    """  # noqa: S608 - constants only
)
_WATERMARK = text("SELECT last_id FROM maintenance_watermarks WHERE name = :name FOR UPDATE")
# PostgreSQL 16 has no max(uuid): take the last id of the ordered batch instead.
_UPPER = text(
    "SELECT id FROM (SELECT id FROM model_usage WHERE id > :after ORDER BY id LIMIT :batch) s "
    "ORDER BY id DESC LIMIT 1"
)
_SAVE = text(
    "INSERT INTO maintenance_watermarks (name, last_id, updated_at) VALUES (:name, :id, now()) "
    "ON CONFLICT (name) DO UPDATE SET last_id = EXCLUDED.last_id, updated_at = now()"
)
_FLOOR = UUID(int=0)


def overlap_floor(last_id: UUID) -> UUID:
    """The smallest UUIDv7 of the millisecond ``OVERLAP_MS`` before ``last_id``."""
    floor_ms = max(0, uuid7_timestamp_ms(last_id) - OVERLAP_MS)
    return uuid7(timestamp_ms=floor_ms, random_bytes=bytes(10))


async def rollup_token_usage(session: AsyncSession, *, batch: int = 20_000) -> int:
    """One rollup pass (as ``aifp_system``). Returns the number of groups upserted."""
    last_id: UUID | None = await session.scalar(_WATERMARK, {"name": WATERMARK})
    after = last_id or _FLOOR
    newest: UUID | None = await session.scalar(_UPPER, {"after": after, "batch": batch})
    upper = newest or last_id
    if upper is None:
        return 0  # no usage yet
    lower = overlap_floor(last_id) if last_id is not None else _FLOOR
    result = await session.execute(_UPSERT, {"lower": lower, "upper": upper})
    if newest is not None:
        await session.execute(_SAVE, {"name": WATERMARK, "id": newest})
    return int(getattr(result, "rowcount", 0) or 0)
