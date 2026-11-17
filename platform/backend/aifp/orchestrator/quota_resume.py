"""Resume runs the provider's usage limit paused, once usage is back (worker maintenance).

A run paused with ``paused_reason = provider_quota`` (:func:`guards.pause_for_quota`) waited for a
person to press Resume, so a limit reached overnight cost the whole night. It is resumed here when:

- the provider said when the limit resets (``… it resets at 2026-11-17 09:50 UTC`` in
  ``summary.paused_limit.message``) and that time has passed, or
- the account behind the agent backend changed since the pause (a ``claude_session`` worker whose
  CLI was signed in with another account).

Resuming is safe to get wrong: a call the provider still refuses pauses the run again and the
refused attempt is given back (08 §A11). A run with neither signal stays paused for a person.
The account is kept as a short hash: the run summary is shown to the project's members.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.logging import get_logger
from aifp.orchestrator import service
from aifp.orchestrator.guards import PAUSED_LIMIT, PROVIDER_QUOTA
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.states import RunStatus

log = get_logger(__name__)

RESETS = re.compile(r"resets at (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) UTC")
GRACE = timedelta(minutes=1)  # the provider's window opens a little after the minute it names
ACCOUNT_KEY = "account"
RESETS_KEY = "resets_at"
BATCH = 50

Account = Callable[[], Awaitable[str | None]]


def reset_time(message: str | None) -> datetime | None:
    """When the provider's message says the limit resets; None when it does not say."""
    found = RESETS.search(message or "")
    if found is None:
        return None
    return datetime.strptime(found.group(1), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


def account_mark(account: str) -> str:
    return hashlib.sha256(account.strip().lower().encode()).hexdigest()[:16]


async def resume_due(
    session: AsyncSession, *, account: Account | None = None, now: datetime | None = None
) -> int:
    """Resume the quota-paused runs whose usage is back; returns how many were resumed."""
    runs = list(
        await session.scalars(
            select(ExecutionRun)
            .where(
                ExecutionRun.status == RunStatus.PAUSED.value,
                ExecutionRun.paused_reason == PROVIDER_QUOTA,
            )
            .order_by(ExecutionRun.id)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    if not runs:
        return 0
    now = now or datetime.now(UTC)
    current = await account() if account is not None else None
    mark = account_mark(current) if current else None
    resumed = 0
    for run in runs:
        limit = dict((run.summary or {}).get(PAUSED_LIMIT) or {})
        resets = reset_time(limit.get("message"))
        seen = limit.get(ACCOUNT_KEY)
        if resets is not None and now >= resets + GRACE:
            why = "limit_reset"
        elif mark is not None and seen is not None and seen != mark:
            why = "account_changed"
        else:
            # Remember which account hit the limit and when it resets, for the next pass and
            # for the clients ("resumes by itself at …").
            noted = {**limit}
            if mark is not None and seen is None:
                noted[ACCOUNT_KEY] = mark
            if resets is not None:
                noted[RESETS_KEY] = resets.isoformat()
            if noted != limit:
                run.summary = {**(run.summary or {}), PAUSED_LIMIT: noted}
            continue
        await service.resume(session, run, now=now)
        log.info("quota_resume.resumed", run_id=str(run.id), reason=why)
        resumed += 1
    return resumed
