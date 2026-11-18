"""The LLM gateway with one-shot Claude session answers (``AIFP_AGENT_BACKEND=claude_session``).

Coding tasks run their turn loop in a session (:mod:`aifp.agents.session_runtime`). The rest of
a build asks the model for one JSON document at a time: the task graph (planner), a triage
report, extracted requirements and a document's classification. Those calls go through
:meth:`LLMGateway.call` with an ``output_schema`` and no tools. For an organization that builds
with the session, :class:`SessionGateway` answers them with a one-shot session instead of the
provider key, so a build spends no API credit at all.

The answer comes back as a normal :class:`~aifp.llm.gateway.GatewayResult`: the callers parse
``response.text`` and repair rejected answers exactly as they do with a provider. Errors use the
gateway's types: the plan's usage limit is :class:`~aifp.llm.types.QuotaExhausted` (the run
pauses with the reason), a missing sign-in :class:`~aifp.llm.types.AuthError`, a failed CLI
:class:`~aifp.llm.types.ProviderUnavailable` (the job retries). No budget is reserved and the call
is not counted towards ``max_llm_calls_per_run``; its tokens are recorded at no cost.

Calls with tools, calls without a schema and organizations that chose their provider key go to
the provider exactly as before.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.session import ORG_SETTING, PROVIDER, ClaudeCodeBackend
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.llm import ledger, policies, registry
from aifp.llm.gateway import CallContext, GatewayResult, LLMGateway
from aifp.llm.router import AttemptCtx, RouteDecision, TaskCtx, base_route
from aifp.llm.types import (
    ContentBlock,
    LLMRequest,
    LLMResponse,
    Message,
    Role,
    StopReason,
    Usage,
)

log = get_logger(__name__)
UNREGISTERED = UUID(int=0)  # the served model is not in the registry: no ledger row
PREVIOUS = "Your previous answer was:"


async def uses_session(sessions: async_sessionmaker[AsyncSession], org_id: UUID) -> bool:
    """Whether the organization builds with the session (the default where it is offered)."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        chosen = await session.scalar(
            text("SELECT settings->>:key FROM organizations WHERE id = :id"),
            {"key": ORG_SETTING, "id": org_id},
        )
    return bool(chosen != "api")


async def routed_tier(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    *,
    task_type: str,
    complexity_score: int = 0,
    attempt_no: int = 1,
    failure: Literal["quality", "infrastructure"] | None = None,
) -> tuple[str, str]:
    """The tier and effort the API router gives this call under the organization's routing
    policy (06 §6.4-6.6): the task type's route, effort by complexity, one effort level up on a
    second attempt after a quality failure and one tier up from the third. A session runs that
    tier's model (:data:`~aifp.agents.session.TIER_MODELS`), so tests, reviews and documents get
    the balanced model and only the work routed to t3 gets the strongest."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        rules = await policies.effective_rules(session, org_id)
    base = base_route(rules, TaskCtx(task_type, complexity_score), AttemptCtx(attempt_no, failure))
    return base.tier, base.effort


async def record_usage(
    sessions: async_sessionmaker[AsyncSession],
    *,
    organization_id: UUID,
    model: str,
    usage: Usage,
    status: str,
    latency_ms: int,
    preferred_tier: str | None = None,
    project_id: UUID | None = None,
    run_id: UUID | None = None,
    task_id: UUID | None = None,
    agent_execution_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> tuple[UUID, str] | None:
    """A session's tokens as one ``model_usage`` row at no cost: ``(model config, tier)``.

    ``model_usage`` needs a registry row, so a served model the registry does not know is only
    logged. No reservation was made, so the row is written already settled."""
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=None, org_id=organization_id),
    ):
        candidates = await registry.candidates_for(session, organization_id)
        known = sorted(
            (c for c in candidates if c.tiers and model.startswith(c.model_id)),
            key=lambda c: len(c.model_id),
        )
        if not known:
            log.warning(
                "session.usage_unrecorded",
                model=model,
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.output_tokens,
            )
            return None
        served = known[-1]
        tier = preferred_tier if preferred_tier in served.tiers else served.tiers[0]
        usage_id = await ledger.record_usage(
            session,
            ledger.UsageRow(
                organization_id=organization_id,
                project_id=project_id,
                run_id=run_id,
                task_id=task_id,
                agent_execution_id=agent_execution_id,
                model_config_id=served.model_config_id,
                provider=PROVIDER,
                model=model,
                tier=tier,
                status=status,
                reason_codes=(PROVIDER,),
                usage=usage,
                latency_ms=latency_ms,
                metadata={"billing": "subscription", **(metadata or {})},
            ),
        )
        await session.execute(
            text("UPDATE model_usage SET settlement_status = 'settled' WHERE id = :id"),
            {"id": usage_id},
        )
    return served.model_config_id, tier


def _text(message: Message) -> str:
    return "\n\n".join(b.text or "" for b in message.content if b.type == "text")


def render_prompt(messages: tuple[Message, ...]) -> str:
    """The conversation as one prompt: each call is a fresh session. A repair round reads as the
    first message, the rejected answer and what was wrong with it."""
    parts: list[str] = []
    for message in messages:
        body = _text(message)
        parts.append(f"{PREVIOUS}\n{body}" if message.role is Role.ASSISTANT else body)
    return "\n\n".join(p for p in parts if p.strip())


class SessionGateway(LLMGateway):
    def __init__(self, *, backend: ClaudeCodeBackend, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.backend = backend

    async def call(self, ctx: CallContext, request: LLMRequest) -> GatewayResult:
        if (
            request.output_schema is None
            or request.tools
            or not await uses_session(self._sessions, ctx.organization_id)
        ):
            return await super().call(ctx, request)
        schema = request.output_schema
        tier, effort = await routed_tier(
            self._sessions,
            ctx.organization_id,
            task_type=ctx.task_type,
            complexity_score=ctx.complexity_score,
            attempt_no=ctx.attempt_no,
            failure=ctx.failure,
        )
        answer = await self.backend.answer(
            system="\n\n".join(b.text or "" for b in request.system),
            prompt=render_prompt(request.messages),
            schema=schema.json_schema,
            effort=request.effort or effort,
            tier=tier,
        )
        model = answer.model or PROVIDER
        usage = answer.usage or Usage(input_tokens=0, output_tokens=0, source="estimated")
        recorded = await record_usage(
            self._sessions,
            organization_id=ctx.organization_id,
            model=model,
            usage=usage,
            status="success",
            latency_ms=answer.latency_ms,
            preferred_tier=tier,
            project_id=ctx.project_id,
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            agent_execution_id=ctx.agent_execution_id,
            metadata={"agent_role": ctx.agent_role, "task_type": ctx.task_type},
        )
        config_id, tier = recorded or (UNREGISTERED, "t2_balanced")
        log.info(
            "session.answered",
            task_type=ctx.task_type,
            schema=schema.name,
            model=model,
            latency_ms=answer.latency_ms,
            output_tokens=usage.output_tokens,
        )
        return GatewayResult(
            response=LLMResponse(
                content=(ContentBlock.of_text(answer.text),),
                stop_reason=StopReason.END_TURN,
                stop_details=None,
                usage=usage,
                provider_model_id=model,
                provider_request_id=None,
                latency_ms=answer.latency_ms,
            ),
            decision=RouteDecision(
                model_config_id=config_id,
                model_id=model,
                provider_key=PROVIDER,
                tier=tier,
                effort=request.effort,
                max_tokens=request.max_tokens,
                cache_ttl="5m",
                fallback_chain=(),
                reason_codes=(PROVIDER,),
                routing_reason="default",
                estimated_cost_usd=Decimal(0),
            ),
            served_model_config_id=config_id,
            cost_usd=Decimal(0),
            usage_ids=(),
            events=(),
        )
