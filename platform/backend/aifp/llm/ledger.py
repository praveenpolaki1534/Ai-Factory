"""Usage ledger writer: one ``model_usage`` row per transport call (05 §4.6, 06 §7.1, §12).

Failed calls get a row too, priced at whatever usage the provider reported. A row whose cost
is not known has ``cost_usd`` NULL, never zero, and a served model the registry does not know
has no ``model_config_id`` (a Claude session's, :mod:`aifp.agents.session_gateway`). The row stays
``settlement_status = 'pending'`` until the budget manager settles its reservation (the
reservation id is in ``metadata.reservation_id``, which the reaper uses to mark orphans
``settlement_missing``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.llm.types import Usage

_INSERT = text(
    "INSERT INTO model_usage (id, organization_id, project_id, run_id, task_id, "
    "agent_execution_id, model_config_id, provider, model, tier, effort, call_kind, "
    "routing_reason, reason_codes, served_by_fallback, retry_no, input_tokens, output_tokens, "
    "cache_read_input_tokens, cache_write_5m_input_tokens, cache_write_1h_input_tokens, "
    "reasoning_tokens, estimated_cost_usd, cost_usd, usage_source, latency_ms, status, error_code, "
    "stop_reason, provider_request_id, cache_plan, prompt_sha256, metadata) VALUES (:id, :org, "
    ":project, :run, :task, :exec, "
    ":model_config_id, :provider, :model, :tier, :effort, :call_kind, :routing_reason, "
    ":reason_codes, :served_by_fallback, :retry_no, :input_tokens, :output_tokens, :cache_read, "
    ":cache_write_5m, :cache_write_1h, :reasoning, :estimated, :cost, :usage_source, :latency, "
    ":status, :error_code, :stop_reason, :request_id, CAST(:cache_plan AS jsonb), :prompt_sha256, "
    "CAST(:metadata AS jsonb))"
)


# A cache read is priced at a tenth of an input token (07 §6): budgets count it so.
CACHE_READ_DIVISOR = 10


@dataclass(frozen=True, slots=True)
class UsageRow:
    organization_id: UUID
    model_config_id: UUID | None  # None: the served model is not in the registry
    provider: str
    model: str
    tier: str
    status: str  # success | retryable_error | fatal_error | cancelled
    project_id: UUID | None = None
    run_id: UUID | None = None
    task_id: UUID | None = None
    agent_execution_id: UUID | None = None
    effort: str | None = None
    call_kind: str = "generate"
    routing_reason: str = "default"
    reason_codes: tuple[str, ...] = ()
    served_by_fallback: bool = False
    retry_no: int = 0
    usage: Usage | None = None
    estimated_cost_usd: Decimal = Decimal(0)
    cost_usd: Decimal | None = Decimal(0)  # None: unknown (no registry price), never zero
    latency_ms: int | None = None
    error_code: str | None = None
    stop_reason: str | None = None
    provider_request_id: str | None = None
    cache_plan: dict[str, str] | None = None  # 07 §3.4, from the CachePlanner
    prompt_sha256: bytes | None = None  # role-scoped prefix fingerprint (07 §11.2 prefix churn)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def usage_source(self) -> str:
        if self.usage is None:
            return "unknown"
        return "provider" if self.usage.source == "reported" else "estimated"

    @property
    def tokens(self) -> int:
        if self.usage is None:
            return 0
        return self.usage.prompt_tokens + self.usage.output_tokens

    @property
    def budget_tokens(self) -> int:
        """The tokens a budget counts: cache reads at a tenth, as they are priced. Every turn of
        an agent re-sends its conversation from the cache; counted in full, a long task (a PRD
        read chunk by chunk) ran out of its token budget with most of it spent on cache reads
        that cost a tenth of an input token."""
        if self.usage is None:
            return 0
        u = self.usage
        return (
            u.input_tokens
            + u.cache_write_input_tokens
            + u.cache_read_input_tokens // CACHE_READ_DIVISOR
            + u.output_tokens
        )


async def record_usage(session: AsyncSession, row: UsageRow) -> UUID:
    usage = row.usage or Usage(input_tokens=0, output_tokens=0)
    usage_id = uuid7()
    await session.execute(
        _INSERT,
        {
            "id": usage_id,
            "org": row.organization_id,
            "project": row.project_id,
            "run": row.run_id,
            "task": row.task_id,
            "exec": row.agent_execution_id,
            "model_config_id": row.model_config_id,
            "provider": row.provider,
            "model": row.model,
            "tier": row.tier,
            "effort": row.effort,
            "call_kind": row.call_kind,
            "routing_reason": row.routing_reason,
            "reason_codes": list(row.reason_codes),
            "served_by_fallback": row.served_by_fallback,
            "retry_no": row.retry_no,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read": usage.cache_read_input_tokens,
            "cache_write_5m": usage.cache_write_5m_tokens,
            "cache_write_1h": usage.cache_write_1h_tokens,
            "reasoning": usage.reasoning_tokens,
            "estimated": row.estimated_cost_usd,
            "cost": row.cost_usd,
            "usage_source": row.usage_source,
            "latency": row.latency_ms,
            "status": row.status,
            "error_code": row.error_code,
            "stop_reason": row.stop_reason,
            "request_id": row.provider_request_id,
            "cache_plan": json.dumps(row.cache_plan) if row.cache_plan else None,
            "prompt_sha256": row.prompt_sha256,
            "metadata": json.dumps(row.metadata, default=str),
        },
    )
    return usage_id


# What the router's latency key is computed from: successful calls of the last hour, and only
# models with enough of them for a median to mean something. Session rows are one row per attempt
# (minutes), not a call's latency, so they are left out.
LATENCY_WINDOW_S = 3600
LATENCY_MIN_CALLS = 5
_LATENCY = text(
    "SELECT model_config_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50 "
    "FROM model_usage WHERE organization_id = :org AND status = 'success' "
    "AND latency_ms IS NOT NULL AND model_config_id IS NOT NULL "
    "AND provider <> 'claude_session' "
    "AND created_at >= now() - make_interval(secs => :window) "
    "GROUP BY model_config_id HAVING count(*) >= :calls"
)


async def recent_latency(session: AsyncSession, organization_id: UUID) -> dict[UUID, int]:
    """The organization's recent median latency per model, in milliseconds (06 §6.7 step 6):
    the snapshot :func:`aifp.llm.router.select` orders otherwise equal candidates by."""
    rows = await session.execute(
        _LATENCY,
        {"org": organization_id, "window": LATENCY_WINDOW_S, "calls": LATENCY_MIN_CALLS},
    )
    return {row.model_config_id: round(row.p50) for row in rows}
