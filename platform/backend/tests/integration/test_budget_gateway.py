"""Budget manager (07 §7, TS-O unit), LLM gateway (06 §2) and provider factory (P2 slice 3)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aifp.core.db import create_sessionmaker, tenant_transaction
from aifp.core.sealing import Sealer, aad, generate_key_pair_pem, keyring_from_pems, load_public_key
from aifp.llm import budget
from aifp.llm.gateway import CallContext, LLMGateway
from aifp.llm.health import CircuitBreaker
from aifp.llm.models import CREDENTIAL_PURPOSE, CREDENTIALS_TABLE
from aifp.llm.provider import CONSERVATIVE, Done, ProviderCapabilities, StreamEvent, UsageUpdate
from aifp.llm.providers import CredentialProviders
from aifp.llm.router import Candidate
from aifp.llm.testing.faults import FaultInjectionProvider
from aifp.llm.types import (
    AllRoutesFailed,
    BudgetDenied,
    ContentBlock,
    LLMRequest,
    LLMResponse,
    Message,
    ProviderUnavailable,
    Refused,
    StopReason,
    Usage,
)
from aifp.orchestrator.guards import check_role_tokens, count_call
from tests.integration.conftest import ApiUser, Users, owner_sql
from tests.integration.test_registry import seed

D = Decimal


# --- fixtures -----------------------------------------------------------------------------------


@pytest.fixture
async def app_sessions(db_urls: tuple[str, str]) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(db_urls[0], pool_size=10, max_overflow=60)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def system_sessions(system_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(system_url, pool_size=2, max_overflow=0)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


async def org_with_project(users: Users, email: str) -> tuple[ApiUser, UUID]:
    user = await users.register(email, "Budget Co")
    project = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
    assert project.status_code == 201, project.text
    return user, UUID(project.json()["id"])


async def verify_all(owner_url: str) -> None:
    await owner_sql(
        owner_url,
        "UPDATE model_configurations SET pricing_status = 'verified', "
        "pricing_verified_at = now(), pricing_source_url = 'https://example.com/pricing'",
    )


async def set_project_limit(owner_url: str, project_id: UUID, limit: str, policy: str) -> None:
    await owner_sql(
        owner_url,
        "UPDATE budgets SET limit_usd = :l, policy = :p WHERE scope_type = 'project' "
        "AND scope_id = :id",
        {"l": D(limit), "p": policy, "id": project_id},
    )


async def chain_for(
    sessions: async_sessionmaker[AsyncSession], org: UUID, project: UUID, task: UUID | None = None
) -> budget.BudgetChain:
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        return await budget.ensure_chain(s, org_id=org, project_id=project, task_id=task)


async def rows(
    sessions: async_sessionmaker[AsyncSession], org: UUID, chain: budget.BudgetChain
) -> list[budget.BudgetRow]:
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        return await budget.load_rows(s, chain.budget_ids)


# --- budget manager: TS-O (unit) ----------------------------------------------------------------


async def test_reserve_then_settle_moves_money_and_links_the_ledger(
    users: Users, db_urls: tuple[str, str], app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    user, project = await org_with_project(users, "reserve@budget.test")
    org = user.org_id
    chain = await chain_for(app_sessions, org, project)
    org_row, project_row = await rows(app_sessions, org, chain)
    assert (org_row.scope_type, org_row.limit_usd, org_row.policy) == ("organization", None, "stop")
    assert (project_row.limit_usd, project_row.policy) == (D("25.000000"), "pause_for_approval")

    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        reservation = await budget.reserve(s, chain, amount_usd=D("0.360000"), tokens=52_000)
    after_reserve = await rows(app_sessions, org, chain)
    assert [r.reserved_usd for r in after_reserve] == [D("0.360000")] * 2
    assert [r.reserved_tokens for r in after_reserve] == [52_000] * 2

    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        crossed = await budget.settle(
            s, reservation, actual_usd=D("0.104000"), actual_tokens=71_000, usage_source="provider"
        )
    assert crossed == []
    settled = await rows(app_sessions, org, chain)
    assert [(r.reserved_usd, r.spent_usd, r.spent_tokens) for r in settled] == [
        (D(0), D("0.104000"), 71_000)
    ] * 2
    ledger = await owner_sql(
        db_urls[1],
        "SELECT kind, amount_usd, reservation_id IS NOT NULL, expires_at IS NOT NULL "
        "FROM cost_records ORDER BY created_at, kind DESC",
    )
    assert [tuple(r) for r in ledger] == [
        ("reservation", D("0.360000"), False, True),
        ("settlement", D("0.104000"), True, False),
    ]


async def test_concurrent_reservations_never_exceed_the_limit(
    users: Users, db_urls: tuple[str, str], app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    """TS-O: 50 parallel reservations of $0.05 against a $1.00 project budget."""
    user, project = await org_with_project(users, "race@budget.test")
    org = user.org_id
    chain = await chain_for(app_sessions, org, project)
    await set_project_limit(db_urls[1], project, "1.00", "stop")

    async def one() -> tuple[str, str | None]:
        try:
            async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
                await budget.reserve(s, chain, amount_usd=D("0.05"), tokens=1_000)
        except BudgetDenied as denied:
            return denied.policy, denied.scope
        return "reserved", None

    outcomes = await asyncio.gather(*(one() for _ in range(50)))
    assert outcomes.count(("reserved", None)) == 20
    assert outcomes.count(("stop", "project")) == 30
    project_row = (await rows(app_sessions, org, chain))[1]
    assert project_row.reserved_usd == D("1.000000")
    assert project_row.reserved_usd <= project_row.limit_usd  # type: ignore[operator]


async def test_retry_budget_and_innermost_policy(
    users: Users, db_urls: tuple[str, str], app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    user, project = await org_with_project(users, "retry@budget.test")
    org, task = user.org_id, uuid.uuid4()
    chain = await chain_for(app_sessions, org, project, task)
    task_row = (await rows(app_sessions, org, chain))[2]
    # By default a task has a token ceiling (a medium implementation task's, for a task the
    # orchestrator does not know), and its retries may use two thirds of it (G-06).
    assert (task_row.scope_type, task_row.limit_tokens, task_row.policy) == (
        "task",
        3_600_000,
        "stop",
    )
    assert task_row.max_retry_budget_pct == 67
    # A project that chooses a limit (max_tokens_per_task) and a retry share gets them enforced:
    # 30% of 1.5M is 450k for retries.
    await owner_sql(
        db_urls[1],
        "UPDATE budgets SET limit_tokens = 1500000, max_retry_budget_pct = 30 WHERE id = :id",
        {"id": task_row.id},
    )

    async def reserve(tokens: int, *, is_retry: bool, usd: str = "0.01") -> budget.Reservation:
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            return await budget.reserve(
                s, chain, amount_usd=D(usd), tokens=tokens, is_retry=is_retry
            )

    first = await reserve(100_000, is_retry=False)
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await budget.settle(
            s, first, actual_usd=D("0.01"), actual_tokens=100_000, usage_source="provider"
        )
    retry = await reserve(400_000, is_retry=True)  # 400k <= 30% of 1.5M
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await budget.settle(
            s, retry, actual_usd=D("0.01"), actual_tokens=400_000, usage_source="provider"
        )
    with pytest.raises(BudgetDenied) as denied:
        await reserve(60_000, is_retry=True)  # 460k > 450k retry budget
    assert (denied.value.scope, denied.value.policy) == ("retry", "stop")
    await reserve(30_000, is_retry=False)  # a first attempt is still fine

    # The innermost exhausted scope decides the policy (project, not organization).
    await set_project_limit(db_urls[1], project, "0.05", "pause_for_approval")
    await owner_sql(
        db_urls[1],
        "UPDATE budgets SET limit_usd = 0.04 WHERE scope_type = "
        "'organization' AND organization_id = :o",
        {"o": org},
    )
    with pytest.raises(BudgetDenied) as both:
        await reserve(1_000, is_retry=False, usd="0.05")
    assert (both.value.scope, both.value.policy) == ("project", "pause_for_approval")


async def test_warnings_fire_once_per_crossing(
    users: Users, db_urls: tuple[str, str], app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    user, project = await org_with_project(users, "warn@budget.test")
    org = user.org_id
    chain = await chain_for(app_sessions, org, project)
    await set_project_limit(db_urls[1], project, "1.00", "stop")
    seen: list[tuple[str, int]] = []
    for spend in ("0.85", "0.03", "0.03", "0.20"):
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            reservation = await budget.reserve(s, chain, amount_usd=D("0"), tokens=0)
            crossed = await budget.settle(
                s, reservation, actual_usd=D(spend), actual_tokens=10, usage_source="provider"
            )
        seen += [(e.type, e.pct) for e in crossed]
    assert seen == [("budget.warning", 80), ("budget.warning", 90), ("budget.exhausted", 100)]
    project_row = (await rows(app_sessions, org, chain))[1]
    assert project_row.exhausted_at is not None
    with pytest.raises(BudgetDenied):  # an exhausted budget takes no further reservations
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await budget.reserve(s, chain, amount_usd=D("0"), tokens=0)


async def test_reaper_releases_expired_reservations(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],
    system_sessions: async_sessionmaker[AsyncSession],
    system_url: str,
) -> None:
    await seed(system_url)
    user, project = await org_with_project(users, "reap@budget.test")
    org = user.org_id
    chain = await chain_for(app_sessions, org, project)
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        reservation = await budget.reserve(s, chain, amount_usd=D("0.50"), tokens=5_000)
    await owner_sql(
        db_urls[1],
        ORPHAN_USAGE,
        {"o": org, "p": project, "r": str(reservation.id)},
    )
    await owner_sql(db_urls[1], "UPDATE cost_records SET expires_at = now() - interval '1 minute'")
    async with system_sessions() as s, s.begin():
        assert await budget.release_expired(s) == 1
    async with system_sessions() as s, s.begin():
        assert await budget.release_expired(s) == 0  # closed exactly once
    assert [r.reserved_usd for r in await rows(app_sessions, org, chain)] == [D(0), D(0)]
    # The call recorded a (failed, unpriced) attempt: settled with it, not released (P8 slice 8).
    state = await owner_sql(db_urls[1], "SELECT settlement_status FROM model_usage")
    assert [r[0] for r in state] == ["settled"]
    kinds = await owner_sql(db_urls[1], "SELECT kind FROM cost_records ORDER BY created_at")
    assert [r[0] for r in kinds] == ["reservation", "settlement"]
    # A reservation whose call recorded nothing is released.
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await budget.reserve(s, chain, amount_usd=D("0.25"), tokens=1_000)
    await owner_sql(
        db_urls[1],
        "UPDATE cost_records SET expires_at = now() - interval '1 minute' "
        "WHERE kind = 'reservation'",
    )
    async with system_sessions() as s, s.begin():
        assert await budget.release_expired(s) == 1
    kinds = await owner_sql(db_urls[1], "SELECT kind FROM cost_records ORDER BY created_at")
    assert [r[0] for r in kinds] == ["reservation", "settlement", "reservation", "release"]
    assert [r.reserved_usd for r in await rows(app_sessions, org, chain)] == [D(0), D(0)]


# --- gateway ------------------------------------------------------------------------------------


@dataclass
class FixedUsage:
    """A provider answering every call with the same text and usage."""

    usage: Usage = field(default_factory=lambda: Usage(input_tokens=500, output_tokens=1_500))
    key: str = "anthropic"
    calls: int = 0
    model: str | None = None  # the model this double stands in for (set by the factory)

    @property
    def provider_key(self) -> str:
        return self.key

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities:
        return CONSERVATIVE

    async def call(self, req: LLMRequest) -> LLMResponse:
        self.calls += 1
        await asyncio.sleep(0)
        return LLMResponse(
            content=(ContentBlock.of_text("invoice"),),
            stop_reason=StopReason.END_TURN,
            stop_details=None,
            usage=self.usage,
            provider_model_id=self.model or req.model_config_id,
            provider_request_id=f"req-{self.calls}",
            latency_ms=3,
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]:
        response = await self.call(req)
        yield UsageUpdate(response.usage)
        yield Done(response)

    async def count_tokens(self, req: LLMRequest) -> int | None:
        return None

    async def list_models(self) -> list[dict[str, Any]]:
        return []

    async def health_probe(self, provider_model_id: str) -> bool:
        return True


@dataclass
class ByModel:
    """Provider factory for tests: one provider per model id."""

    providers: dict[str, Any]

    async def provider(self, candidate: Candidate, organization_id: UUID) -> Any:
        if candidate.model_id not in self.providers:
            raise ProviderUnavailable(f"no test provider for {candidate.model_id}")
        provider = self.providers[candidate.model_id]
        inner = getattr(provider, "inner", provider)
        if isinstance(inner, FixedUsage):
            inner.model = candidate.model_id
        return provider


ORPHAN_USAGE = (
    "INSERT INTO model_usage (id, organization_id, project_id, model_config_id, provider, model, "
    "tier, status, metadata) SELECT gen_random_uuid(), :o, :p, id, 'anthropic', model_id, "
    "'t1_light', 'retryable_error', jsonb_build_object('reservation_id', CAST(:r AS text)) "
    "FROM model_configurations WHERE model_id = 'claude-haiku-5-5'"
)

REQUEST = LLMRequest(
    model_config_id="routed",
    system=(ContentBlock.of_text("Classify the document type."),),
    messages=(Message.user("INVOICE #12 - total due 4.20 EUR"),),
)


async def no_sleep(_seconds: float) -> None:
    return None


def gateway(sessions: async_sessionmaker[AsyncSession], providers: dict[str, Any]) -> LLMGateway:
    return LLMGateway(
        sessions=sessions,
        providers=ByModel(providers),
        breaker=CircuitBreaker(),
        sleep=no_sleep,
        call_guard=count_call,  # the worker counts run calls the same way (07 §7.7)
        reserve_guard=check_role_tokens,  # and limits each role's tokens (07 §7.2)
    )


async def test_gateway_routes_reserves_calls_records_and_settles(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],
    system_url: str,
) -> None:
    """Exit criterion (1): a single-shot classification runs router → budget → adapter → ledger."""
    await seed(system_url)
    await verify_all(db_urls[1])
    user, project = await org_with_project(users, "e2e@gateway.test")
    haiku = FixedUsage()
    result = await gateway(app_sessions, {"claude-haiku-5-5": haiku}).call(
        CallContext(organization_id=user.org_id, project_id=project, task_type="classify_input"),
        REQUEST,
    )
    assert result.response.text == "invoice"
    assert (result.decision.model_id, result.decision.tier, result.decision.effort) == (
        "claude-haiku-5-5",
        "t1_light",
        "low",
    )
    # 500 x $0.10 + 1500 x $0.50 per MTok
    assert result.cost_usd == D("0.000800")
    usage = await owner_sql(
        db_urls[1],
        "SELECT status, model, tier, effort, routing_reason, input_tokens, output_tokens, "
        "cost_usd, settlement_status, usage_source, provider_request_id, reason_codes "
        "FROM model_usage",
    )
    assert [tuple(r) for r in usage] == [
        (
            "success",
            "claude-haiku-5-5",
            "t1_light",
            "low",
            "default",
            500,
            1500,
            D("0.000800"),
            "settled",
            "provider",
            "req-1",
            ["default:classify_input", "complexity:low", "primary"],
        )
    ]
    money = await owner_sql(
        db_urls[1],
        "SELECT kind, amount_usd, model_usage_id IS NOT NULL FROM cost_records ORDER BY created_at",
    )
    assert [r[0] for r in money] == ["reservation", "settlement"]
    assert money[1][1:] == (D("0.000800"), True)
    spent = await owner_sql(
        db_urls[1], "SELECT scope_type, spent_usd, reserved_usd FROM budgets ORDER BY scope_level"
    )
    assert [tuple(r) for r in spent] == [
        ("organization", D("0.000800"), D(0)),
        ("project", D("0.000800"), D(0)),
    ]


async def test_failed_attempts_are_recorded_priced_and_settled(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],
    system_url: str,
) -> None:
    await seed(system_url)
    await verify_all(db_urls[1])
    user, project = await org_with_project(users, "fallback@gateway.test")
    ctx = CallContext(organization_id=user.org_id, project_id=project, task_type="classify_input")
    down = FaultInjectionProvider(FixedUsage(), always="overloaded_529")
    sonnet = FixedUsage()
    result = await gateway(
        app_sessions, {"claude-haiku-5-5": down, "claude-sonnet-5-5": sonnet}
    ).call(ctx, REQUEST)
    assert result.served_model_config_id != result.decision.model_config_id
    rows_ = await owner_sql(
        db_urls[1],
        "SELECT model, status, retry_no, routing_reason, error_code, usage_source, "
        "settlement_status FROM model_usage ORDER BY created_at, retry_no",
    )
    assert [tuple(r) for r in rows_] == [
        *(
            (
                "claude-haiku-5-5",
                "retryable_error",
                n,
                "default",
                "overloaded",
                "unknown",
                "settled",
            )
            for n in range(4)
        ),
        ("claude-sonnet-5-5", "success", 0, "fallback", None, "provider", "settled"),
    ]
    # Sonnet prices: 500 x $2 + 1500 x $10 per MTok
    assert result.cost_usd == D("0.016000")

    refusing = FaultInjectionProvider(FixedUsage(), always="refusal")
    with pytest.raises(Refused):
        await gateway(app_sessions, {"claude-haiku-5-5": refusing}).call(ctx, REQUEST)
    with pytest.raises(AllRoutesFailed):
        await gateway(
            app_sessions,
            {
                m: FaultInjectionProvider(FixedUsage(), always="provider_down")
                for m in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
            },
        ).call(ctx, REQUEST)
    open_reservations = await owner_sql(
        db_urls[1],
        "SELECT count(*) FROM cost_records r WHERE kind = 'reservation' AND NOT EXISTS "
        "(SELECT 1 FROM cost_records c WHERE c.reservation_id = r.id)",
    )
    assert open_reservations[0][0] == 0  # TS-P: no orphan reservations
    refused = await owner_sql(
        db_urls[1],
        "SELECT status, error_code, cost_usd > 0 FROM model_usage WHERE error_code = 'refused'",
    )
    assert [tuple(r) for r in refused] == [("fatal_error", "refused", True)]
    reserved = await owner_sql(db_urls[1], "SELECT sum(reserved_usd) FROM budgets")
    assert reserved[0][0] == D(0)


async def test_budget_denial_happens_before_any_call_and_warnings_reach_the_project(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],
    system_url: str,
) -> None:
    await seed(system_url)
    await verify_all(db_urls[1])
    user, project = await org_with_project(users, "deny@gateway.test")
    ctx = CallContext(organization_id=user.org_id, project_id=project, task_type="classify_input")
    await chain_for(app_sessions, user.org_id, project)
    await set_project_limit(db_urls[1], project, "0.0001", "pause_for_approval")
    haiku = FixedUsage()
    with pytest.raises(BudgetDenied) as denied:
        await gateway(app_sessions, {"claude-haiku-5-5": haiku}).call(ctx, REQUEST)
    assert denied.value.policy == "pause_for_approval"
    assert haiku.calls == 0
    assert (await owner_sql(db_urls[1], "SELECT count(*) FROM model_usage"))[0][0] == 0

    await set_project_limit(db_urls[1], project, "0.0011", "stop")
    bigger = FixedUsage(usage=Usage(input_tokens=500, output_tokens=1_900))  # $0.001
    result = await gateway(app_sessions, {"claude-haiku-5-5": bigger}).call(ctx, REQUEST)
    assert [e.type for e in result.events] == ["budget.warning"]  # 0.001 / 0.0011 = 90.9%
    events = await owner_sql(
        db_urls[1],
        "SELECT type, payload->>'scope', payload->>'pct' FROM run_events "
        "WHERE type LIKE 'budget.%'",
    )
    assert [tuple(r) for r in events] == [("budget.warning", "project", "90")]


async def test_twenty_concurrent_calls_never_overspend(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],
    system_url: str,
) -> None:
    """Exit criterion (3): no overspend beyond one in-flight reservation under 20 calls."""
    await seed(system_url)
    await verify_all(db_urls[1])
    user, project = await org_with_project(users, "load@gateway.test")
    await chain_for(app_sessions, user.org_id, project)
    await set_project_limit(db_urls[1], project, "0.010", "stop")
    ctx = CallContext(organization_id=user.org_id, project_id=project, task_type="classify_input")
    shared = FixedUsage()
    gw = gateway(app_sessions, {"claude-haiku-5-5": shared})

    async def one() -> str:
        try:
            await gw.call(ctx, REQUEST)
        except BudgetDenied:
            return "denied"
        return "ok"

    outcomes = await asyncio.gather(*(one() for _ in range(20)))
    project_row = await owner_sql(
        db_urls[1],
        "SELECT spent_usd, reserved_usd, limit_usd FROM budgets WHERE scope_type = 'project'",
    )
    spent, reserved, limit = project_row[0]
    max_reservation = await owner_sql(
        db_urls[1], "SELECT max(amount_usd) FROM cost_records WHERE kind = 'reservation'"
    )
    assert reserved == D(0)
    assert spent <= limit + max_reservation[0][0]
    assert spent <= limit  # actual cost stayed under every reservation here
    assert outcomes.count("ok") == shared.calls
    assert outcomes.count("denied") > 0


# --- provider factory ---------------------------------------------------------------------------


async def test_credential_providers_unseal_the_org_key_into_the_adapter(
    users: Users,
    db_urls: tuple[str, str],
    system_sessions: async_sessionmaker[AsyncSession],
    system_url: str,
) -> None:
    await seed(system_url)
    user, _ = await org_with_project(users, "keys@gateway.test")
    private_pem, public_pem = generate_key_pair_pem()
    sealer = Sealer(load_public_key(public_pem), kek_id=1)
    provider_row = await owner_sql(
        db_urls[1], "SELECT id FROM model_providers WHERE organization_id IS NULL"
    )
    credential_id = uuid.uuid4()
    secret = "sk-ant-api03-org-key-for-the-gateway-0123456789"
    sealed = sealer.seal(
        secret,
        aad(
            organization_id=user.org_id,
            table=CREDENTIALS_TABLE,
            record_id=credential_id,
            purpose=CREDENTIAL_PURPOSE,
        ),
    )
    await owner_sql(
        db_urls[1],
        "INSERT INTO provider_credentials (id, organization_id, provider_id, label, ciphertext, "
        "nonce, wrapped_dek, kek_id, fingerprint, status) VALUES (:id, :o, :p, 'org key', :c, "
        ":n, :w, 1, :f, 'valid')",
        {
            "id": credential_id,
            "o": user.org_id,
            "p": provider_row[0][0],
            "c": sealed.ciphertext,
            "n": sealed.nonce,
            "w": sealed.wrapped_dek,
            "f": sealed.fingerprint,
        },
    )
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            json={
                "id": "msg",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "stop_details": None,
                "usage": {"input_tokens": 3, "output_tokens": 1},
            },
        )

    factory = CredentialProviders(
        system_sessions=system_sessions,
        keyring=keyring_from_pems(private_pem, 1),
        http_client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(answer)),
    )
    async with system_sessions() as s, s.begin():
        from aifp.iam.service import now_utc
        from aifp.llm.registry import _views, _visible, candidate_of

        views = await _views(s, _visible(None))
    haiku = next(
        candidate_of(v, now=now_utc()) for v in views if v.config.model_id == "claude-haiku-5-5"
    )
    adapter = await factory.provider(haiku, user.org_id)
    assert await factory.provider(haiku, user.org_id) is adapter  # cached per credential version
    response = await adapter.call(
        LLMRequest(
            model_config_id=str(haiku.model_config_id),
            system=(),
            messages=(Message.user("hi"),),
            stream=False,
            max_tokens=100,
        )
    )
    assert response.text == "ok"
    assert seen[0].headers["authorization"] == f"Bearer {secret}"
    assert json.loads(seen[0].content)["model"] == "claude-haiku-5-5"

    other, _ = await org_with_project(users, "nokey@gateway.test")
    from aifp.llm.types import AuthError

    with pytest.raises(AuthError):
        await factory.provider(haiku, other.org_id)  # another org never gets this key
    await factory.aclose()
