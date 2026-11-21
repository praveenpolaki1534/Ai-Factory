"""Scheduled integrity checks (P8 slice 13; migration 0033): the worker's daily task verifies
the audit hash chains and runs the false-pass audit, records each run, and skips until a day has
passed; a tampered chain and a forged pass are found; a check that fails to run is recorded as
``error`` without stopping the other; old rows go; platform admins read the latest of each.
Real PostgreSQL."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.orchestrator import integrity
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_gate_stats import gate
from tests.integration.test_run_views import owner


async def run_due(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as s, s.begin():
        return await integrity.run_due(s)


async def checks(w: World) -> list[Any]:
    return await owner_sql(
        w.owner_url,
        "SELECT kind, status, summary, findings FROM integrity_checks ORDER BY finished_at, kind",
    )


@pytest.mark.forges_passes  # one code_review pass without evidence, for the audit to find
async def test_integrity_is_checked_daily_and_findings_are_kept(
    world: World,  # noqa: F811
    users: Users,
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world
    await gate(w, "code_review", "pass", 1)  # a pass with nothing behind it

    # The first run: both checks, the chains intact and the forged pass found.
    assert await run_due(system_sessions) == 2
    first = {r.kind: r for r in await checks(w)}
    chain, passes = first["audit_chain"], first["false_passes"]
    assert chain.status == "ok"
    assert chain.summary["breaks"] == 0
    assert chain.summary["entries"] > 0
    assert (passes.status, passes.summary["false_passes"]) == ("findings", 1)
    assert passes.findings[0]["kind"] == "gate"

    # Not again until a day has passed (a restarted worker does not repeat them).
    assert await run_due(system_sessions) == 0
    await owner_sql(
        w.owner_url, "UPDATE integrity_checks SET finished_at = now() - interval '25 hours'"
    )

    # A tampered chain is found; a check that cannot run is an error, and the other still runs.
    await owner_sql(w.owner_url, "ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_logs_immutable")
    try:
        await owner_sql(
            w.owner_url,
            "UPDATE audit_logs SET details = '{\"forged\": true}' WHERE chain_key = :o "
            "AND chain_seq = 1",
            {"o": w.org},
        )
    finally:
        await owner_sql(
            w.owner_url, "ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_logs_immutable"
        )

    async def fails(*_args: Any) -> Any:
        raise RuntimeError("the audit could not run")

    monkeypatch.setattr(integrity, "false_passes", fails)
    assert await run_due(system_sessions) == 2
    latest = {r.kind: r for r in (await checks(w))[-2:]}
    assert latest["audit_chain"].status == "findings"
    assert latest["audit_chain"].findings[0]["problem"] == "altered"
    assert latest["audit_chain"].summary["broken_chains"] == 1
    assert latest["false_passes"].status == "error"
    assert latest["false_passes"].summary["error"] == "RuntimeError"
    monkeypatch.undo()

    # Platform admins read the latest of each; nobody else.
    assert (await owner(w).get("/api/v1/admin/integrity")).status_code == 403
    admin = await users.register("root@integrity.test", "Operators")
    await owner_sql(
        w.owner_url, "UPDATE users SET is_platform_admin = true WHERE id = :u", {"u": admin.id}
    )
    got = await admin.get("/api/v1/admin/integrity")
    assert got.status_code == 200, got.text
    items = {i["kind"]: i for i in got.json()["items"]}
    assert (items["audit_chain"]["status"], items["false_passes"]["status"]) == (
        "findings", "error"
    )  # fmt: skip
    assert items["audit_chain"]["findings"][0]["chain_key"] == str(w.org)

    # Rows past KEEP are removed.
    await owner_sql(
        w.owner_url, "UPDATE integrity_checks SET finished_at = now() - interval '100 days'"
    )
    assert await run_due(system_sessions) == 2
    assert len(await checks(w)) == 2  # only the run just made
