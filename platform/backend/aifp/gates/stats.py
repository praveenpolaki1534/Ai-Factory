"""Gate pass rates (E8.5, P8 slice 6): how often each gate passes, first time and in all, over
the projects the caller can see (the dashboard's visibility, :func:`visible_projects`).

Over the window's gate results (``quality_gate_results``):

- per gate type: how many ran (``pass``, ``warn``, ``fail`` or ``error``; ``not_run`` is counted
  apart and never in a rate), and of those how many passed (``pass`` or ``warn``: a warning does
  not block). ``pass_rate`` is passed / ran.
- ``first_try_pass_rate`` (11 §11's metric): the same over results recorded at attempt 1, a
  task's first attempt or a checkpoint before any debugging cycle.
- ``daily``: the pass rate of each UTC day that has results, for the trend.
- ``false_passes``: SM-07, the passes the false-pass audit finds without their evidence
  (:mod:`aifp.gates.audit`); the target is 0.

A rate with nothing behind it is ``None``; nothing is estimated.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.analytics.dashboard import WINDOWS, visible_projects
from aifp.core.errors import not_found
from aifp.gates.audit import false_pass_count, false_passes

RAN = "('pass', 'warn', 'fail', 'error')"
PASSED = "('pass', 'warn')"


@dataclass(frozen=True, slots=True)
class GateStat:
    gate_type: str
    ran: int
    passed: int
    warned: int
    failed: int
    errored: int
    not_run: int
    pass_rate: float | None
    first_try_ran: int
    first_try_pass_rate: float | None


@dataclass(frozen=True, slots=True)
class DayStat:
    day: date
    ran: int
    passed: int
    pass_rate: float | None


@dataclass(frozen=True, slots=True)
class GateStats:
    window: str
    projects: int
    ran: int
    pass_rate: float | None
    first_try_pass_rate: float | None
    gates: list[GateStat]
    daily: list[DayStat]
    false_passes: int


def _rate(passed: int, total: int) -> float | None:
    return round(passed / total, 4) if total else None


async def org_gate_stats(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    window: str = "30d",
    project_id: UUID | None = None,
) -> GateStats:
    _, visible = await visible_projects(session, user_id=user_id, org_id=org_id)
    ids = [p["id"] for p in visible]
    if project_id is not None:
        if project_id not in ids:
            raise not_found()
        ids = [project_id]
    since = datetime.now(UTC) - timedelta(days=WINDOWS[window])
    params = {"ids": ids, "since": since}
    where = "project_id = ANY(CAST(:ids AS uuid[])) AND created_at >= :since"
    by_gate = await session.execute(
        text(
            "SELECT gate_type, "  # noqa: S608 - constants only
            f"count(*) FILTER (WHERE status IN {RAN}) AS ran, "
            "count(*) FILTER (WHERE status = 'pass') AS passed, "
            "count(*) FILTER (WHERE status = 'warn') AS warned, "
            "count(*) FILTER (WHERE status = 'fail') AS failed, "
            "count(*) FILTER (WHERE status = 'error') AS errored, "
            "count(*) FILTER (WHERE status = 'not_run') AS not_run, "
            f"count(*) FILTER (WHERE attempt = 1 AND status IN {RAN}) AS first_ran, "
            f"count(*) FILTER (WHERE attempt = 1 AND status IN {PASSED}) AS first_passed "
            f"FROM quality_gate_results WHERE {where} GROUP BY gate_type ORDER BY gate_type"
        ),
        params,
    )
    gates: list[GateStat] = []
    totals = {"ran": 0, "passed": 0, "first_ran": 0, "first_passed": 0}
    for row in by_gate:
        passed = int(row.passed) + int(row.warned)
        gates.append(
            GateStat(
                gate_type=row.gate_type,
                ran=int(row.ran),
                passed=int(row.passed),
                warned=int(row.warned),
                failed=int(row.failed),
                errored=int(row.errored),
                not_run=int(row.not_run),
                pass_rate=_rate(passed, int(row.ran)),
                first_try_ran=int(row.first_ran),
                first_try_pass_rate=_rate(int(row.first_passed), int(row.first_ran)),
            )
        )
        totals["ran"] += int(row.ran)
        totals["passed"] += passed
        totals["first_ran"] += int(row.first_ran)
        totals["first_passed"] += int(row.first_passed)
    daily = [
        DayStat(row.day, int(row.ran), int(row.passed), _rate(int(row.passed), int(row.ran)))
        for row in await session.execute(
            text(
                "SELECT (created_at AT TIME ZONE 'UTC')::date AS day, "  # noqa: S608
                f"count(*) FILTER (WHERE status IN {RAN}) AS ran, "
                f"count(*) FILTER (WHERE status IN {PASSED}) AS passed "
                f"FROM quality_gate_results WHERE {where} GROUP BY 1 ORDER BY 1"
            ),
            params,
        )
    ]
    # The audit reads what the session may: this organization's rows (RLS), then only the
    # projects the caller can see.
    seen = set(ids)
    found = [f for f in await false_passes(session, since) if f.project_id in seen]
    return GateStats(
        window=window,
        projects=len(ids),
        ran=totals["ran"],
        pass_rate=_rate(totals["passed"], totals["ran"]),
        first_try_pass_rate=_rate(totals["first_passed"], totals["first_ran"]),
        gates=gates,
        daily=daily,
        false_passes=false_pass_count(found),
    )
