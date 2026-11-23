"""The cache-read share a call's cost estimate may assume (07 §7.3, gap analysis G-16).

The pre-call estimate priced every input token at the full rate, as if nothing were ever read
from the prompt cache. Inside an attempt most of the input is: each turn sends again the prefix
the turn before wrote. Reservations were several times the settled cost, and a run's budget
looked used up while most of it was only held.

:func:`observed` reads what the same role's recent calls in the same run actually got from the
cache; :func:`expected_share` turns that into the share the estimate assumes, kept on the safe
side of the observation:

- no assumption from fewer than :data:`MIN_CALLS` calls (the default, :data:`DEFAULT_SHARE`, is
  a cache miss);
- :data:`DISCOUNT` of the observed share, never more than :data:`MAX_SHARE`, rounded down to a
  whole percent: the estimate is never below the cache-miss price by more than what was seen;
- the gateway asks only for a call that continues a conversation; an attempt's first call can
  read at most the role and project prefix, and is estimated as a miss.

The reservation is settled with the provider's reported usage either way (07 §7.4); this only
moves the amount held meanwhile.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULT_SHARE = Decimal(0)  # no history: price the call as a cache miss
MIN_CALLS = 3
RECENT_CALLS = 30
RECENT_HOURS = 6
DISCOUNT = Decimal("0.8")
MAX_SHARE = Decimal("0.8")
_PERCENT = Decimal("0.01")


def expected_share(cache_read_tokens: int, input_tokens: int, calls: int) -> Decimal:
    """The share (0 to :data:`MAX_SHARE`) of a call's input the estimate prices as cache reads.
    ``input_tokens`` is everything the calls sent: uncached, cache reads and cache writes."""
    if calls < MIN_CALLS or input_tokens <= 0 or cache_read_tokens <= 0:
        return DEFAULT_SHARE
    seen = min(Decimal(1), Decimal(cache_read_tokens) / Decimal(input_tokens))
    return min(MAX_SHARE, seen * DISCOUNT).quantize(_PERCENT, rounding=ROUND_DOWN)


async def observed(
    session: AsyncSession, *, project_id: UUID | None, run_id: UUID, agent_role: str
) -> Decimal:
    """:func:`expected_share` of the role's last :data:`RECENT_CALLS` successful calls in the
    run, within the last :data:`RECENT_HOURS` hours."""
    row = (
        await session.execute(
            text(
                "SELECT count(*), COALESCE(sum(cache_read), 0), COALESCE(sum(total), 0) FROM ("
                "  SELECT cache_read_input_tokens AS cache_read, input_tokens "
                "    + cache_read_input_tokens + cache_write_5m_input_tokens "
                "    + cache_write_1h_input_tokens AS total FROM model_usage "
                "  WHERE run_id = :run "
                "    AND (CAST(:project AS uuid) IS NULL OR project_id = CAST(:project AS uuid)) "
                "    AND status = 'success' AND metadata ->> 'agent_role' = :role "
                "    AND created_at > now() - make_interval(hours => :hours) "
                "  ORDER BY created_at DESC LIMIT :n) recent"
            ),
            {
                "run": run_id,
                "project": project_id,
                "role": agent_role,
                "hours": RECENT_HOURS,
                "n": RECENT_CALLS,
            },
        )
    ).one()
    return expected_share(int(row[1]), int(row[2]), int(row[0]))
