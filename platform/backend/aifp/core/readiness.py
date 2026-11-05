"""Readiness checks behind ``GET /readyz`` (13 §1.13).

Check failures are logged in full server-side but reported publicly only as a short, generic
detail: ``/readyz`` is unauthenticated, so driver errors (hosts, role names) must not leak.
The object-store check is added together with the ``ObjectStore`` abstraction (P1, E1.5).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine

from aifp.core.logging import get_logger

log = get_logger(__name__)

DEFAULT_CHECK_TIMEOUT_S = 3.0


@dataclass(frozen=True, slots=True)
class CheckResult:
    ok: bool
    detail: str | None = None


ReadinessCheck = Callable[[], Awaitable[CheckResult]]


async def run_checks(
    checks: Mapping[str, ReadinessCheck], timeout_s: float = DEFAULT_CHECK_TIMEOUT_S
) -> dict[str, CheckResult]:
    async def run_one(name: str, check: ReadinessCheck) -> CheckResult:
        try:
            return await asyncio.wait_for(check(), timeout=timeout_s)
        except TimeoutError:
            log.warning("readiness.check_timeout", check=name, timeout_s=timeout_s)
            return CheckResult(ok=False, detail="timed out")
        except Exception as exc:  # every failure must become a "fail" result, never a 500
            log.warning(
                "readiness.check_failed", check=name, error_type=type(exc).__name__, exc_info=exc
            )
            return CheckResult(ok=False, detail="unavailable")

    names = list(checks)
    results = await asyncio.gather(*(run_one(n, checks[n]) for n in names))
    return dict(zip(names, results, strict=True))


def database_check(engine: AsyncEngine) -> ReadinessCheck:
    async def check() -> CheckResult:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return CheckResult(ok=True)

    return check


class _Checkable(Protocol):
    async def check(self) -> None: ...


def object_store_check(store: _Checkable) -> ReadinessCheck:
    async def check() -> CheckResult:
        await store.check()
        return CheckResult(ok=True)

    return check


def migrations_check(engine: AsyncEngine, expected_heads: frozenset[str]) -> ReadinessCheck:
    async def check() -> CheckResult:
        try:
            async with engine.connect() as conn:
                rows = await conn.execute(text("SELECT version_num FROM alembic_version"))
                current = frozenset(str(r[0]) for r in rows)
        except ProgrammingError:
            log.warning("readiness.schema_not_migrated")
            return CheckResult(ok=False, detail="schema not migrated")
        if current != expected_heads:
            log.warning(
                "readiness.schema_not_at_head",
                current=sorted(current),
                expected=sorted(expected_heads),
            )
            return CheckResult(ok=False, detail="schema not at expected migration head")
        return CheckResult(ok=True)

    return check
