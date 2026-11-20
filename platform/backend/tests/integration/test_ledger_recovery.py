"""Model spend under a lost worker (E8.4, P8 slice 8): a call that recorded its usage and then
lost its worker before settling is settled by the reaper with exactly what it recorded, once:
the budgets count the money, the warning it crosses reaches the project, a second reaper pass
does nothing, and the stalled call settling late is refused instead of counting it twice.
Real PostgreSQL through the gateway."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.llm import budget
from aifp.llm.gateway import CallContext, LLMGateway
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    REQUEST,
    FixedUsage,
    app_sessions,
    gateway,
    org_with_project,
    system_sessions,
    verify_all,
)
from tests.integration.test_registry import seed

D = Decimal


async def money(owner_url: str) -> list[tuple[Any, ...]]:
    rows = await owner_sql(
        owner_url,
        "SELECT scope_type, spent_usd, reserved_usd, spent_tokens FROM budgets "
        "ORDER BY scope_level",
    )
    return [tuple(r) for r in rows]


async def test_a_call_lost_before_settling_is_charged_once(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_url = db_urls[1]
    await seed(system_url)
    await verify_all(owner_url)
    user, project = await org_with_project(users, "lost@ledger.test")

    # The worker dies after the provider answered and the usage row was written, before settling.
    lost: dict[str, Any] = {}

    async def dies(_self: LLMGateway, ctx: CallContext, reservation: Any, tally: Any) -> Any:
        lost["reservation"] = reservation
        raise RuntimeError("worker lost")

    monkeypatch.setattr(LLMGateway, "_settle", dies)
    with pytest.raises(RuntimeError, match="worker lost"):
        await gateway(app_sessions, {"claude-haiku-5-5": FixedUsage()}).call(
            CallContext(
                organization_id=user.org_id, project_id=project, task_type="classify_input"
            ),
            REQUEST,
        )
    monkeypatch.undo()
    [usage] = await owner_sql(owner_url, "SELECT id, cost_usd, settlement_status FROM model_usage")
    assert (usage.cost_usd, usage.settlement_status) == (D("0.000800"), "pending")
    before = await money(owner_url)
    assert [(scope, spent) for scope, spent, _, _ in before] == [
        ("organization", D(0)), ("project", D(0))
    ]  # fmt: skip
    assert all(reserved > 0 for _, _, reserved, _ in before)  # the reservation is still held

    # A project limit the call's cost crosses 80% of, then the reservation expires.
    await owner_sql(
        owner_url,
        "UPDATE budgets SET limit_usd = 0.001 WHERE scope_type = 'project' AND scope_id = :p",
        {"p": project},
    )
    await owner_sql(
        owner_url,
        "UPDATE cost_records SET expires_at = now() - interval '1 minute' "
        "WHERE kind = 'reservation'",
    )
    async with system_sessions() as s, s.begin():
        assert await budget.release_expired(s) == 1
    async with system_sessions() as s, s.begin():
        assert await budget.release_expired(s) == 0  # closed once

    # Settled with exactly what the call recorded: 500 in + 1500 out at $0.10 / $0.50 per MTok.
    assert await money(owner_url) == [
        ("organization", D("0.000800"), D(0), 2000),
        ("project", D("0.000800"), D(0), 2000),
    ]
    [state] = await owner_sql(owner_url, "SELECT settlement_status FROM model_usage")
    assert state[0] == "settled"
    records = await owner_sql(
        owner_url,
        "SELECT kind, amount_usd, tokens, model_usage_id, usage_source, note FROM cost_records "
        "ORDER BY created_at",
    )
    assert [r.kind for r in records] == ["reservation", "settlement"]
    settled = records[1]
    assert (settled.amount_usd, settled.tokens, settled.model_usage_id) == (
        D("0.000800"), 2000, usage.id
    )  # fmt: skip
    assert settled.usage_source == "provider"
    assert "reaper" in settled.note
    [warning] = await owner_sql(
        owner_url,
        "SELECT payload FROM run_events WHERE project_id = :p AND type = 'budget.warning'",
        {"p": project},
    )
    assert (warning.payload["scope_type"], warning.payload["pct"]) == ("project", 80)

    # The stalled call waking up and settling now is refused: the spend is counted once.
    with pytest.raises(IntegrityError):
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
            await budget.settle(
                s,
                lost["reservation"],
                actual_usd=D("0.000800"),
                actual_tokens=2000,
                usage_source="provider",
                model_usage_ids=(usage.id,),
            )
    assert [spent for _, spent, _, _ in await money(owner_url)] == [D("0.000800")] * 2
