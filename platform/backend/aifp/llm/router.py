"""Model router: one ``(model, effort)`` decision per agent attempt (06 §6). Pure, no I/O.

Steps (06 §6.7):

1. **Default route** from the policy table for the ``task_type`` (else the fallback route and a
   ``unmapped:<task_type>`` reason), with effort by complexity band (0-29 / 30-59 / 60-100).
2. **Overrides.** A ``task_overrides`` entry replaces tier/effort; ``pinned`` wins over escalation.
3. **Escalation** (06 §6.6): attempt 2 after a *quality* failure raises effort one level (capped at
   ``high`` on t1/t2, ``xhigh`` on t3); attempt 3+ moves one tier up at that tier's medium effort
   (t3 stays t3 at ``xhigh``).
4. ``max_effort`` caps the effort.
5. **Candidates** at the tier must pass every filter in :func:`evaluate`. If none does, the next
   tier **up** is tried (never down). Otherwise :class:`NoRouteAvailable` lists every rejection.
6. **Choice:** the policy's ``tier_models`` preference, then available before degraded, then
   ``priority``, then estimated cost, then observed latency, then id. Ties are broken by id, so
   routing is deterministic. Latency is the recent median per model that the gateway read from
   the usage ledger (:data:`Latency`), in steps of :data:`LATENCY_STEP_MS` so that two models a
   few milliseconds apart do not swap places from one call to the next (a swap costs the prompt
   cache); a model with no recent calls sorts after the measured ones.
7. **Fallback chain:** other eligible models of the tier (other providers first), then the next tier
   up (06 §7.3).
8. **Budget gate** (06 §6.8): if the estimate exceeds the remaining budget, ``downgrade_tier``
   re-selects one tier down for downgradable task types (never ``never_downgrade``); otherwise
   :class:`BudgetDenied` with the binding scope's policy (``pause_for_approval`` when a
   ``downgrade_tier`` scope cannot downgrade this task, 07 §7.6).

Each decision carries its reason codes, so a downgrade is never invisible.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal
from uuid import UUID

from aifp.llm.health import BreakerState
from aifp.llm.pricing import ModelPricing, estimate_cost_usd
from aifp.llm.provider import ProviderCapabilities
from aifp.llm.routing_rules import EFFORTS, TIERS, EffectiveRules
from aifp.llm.types import BudgetDenied, NoRouteAvailable

ZERO = Decimal(0)
CONTEXT_HEADROOM = Decimal("1.10")
ESCALATION_EFFORT_CAP = {"t1_light": "high", "t2_balanced": "high", "t3_reasoning": "xhigh"}
RoutingReason = Literal["default", "escalation", "fallback", "budget_downgrade", "policy_override"]
BudgetPolicy = Literal["stop", "pause_for_approval", "downgrade_tier"]
# Recent median latency in milliseconds by model configuration: a snapshot the caller took.
Latency = Mapping[UUID, int]
LATENCY_STEP_MS = 500


@dataclass(frozen=True, slots=True)
class CapabilityNeeds:
    tools: bool = False
    strict_tools: bool = False
    vision: bool = False
    pdf: bool = False
    structured_output: bool = False


@dataclass(frozen=True, slots=True)
class TaskCtx:
    task_type: str
    complexity_score: int = 0
    est_context_tokens: int = 0
    needs: CapabilityNeeds = field(default_factory=CapabilityNeeds)
    budgets_enforced: bool = True
    cache_read_share: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class AttemptCtx:
    attempt_no: int = 1
    failure: Literal["quality", "infrastructure"] | None = None


@dataclass(frozen=True, slots=True)
class Candidate:
    model_config_id: UUID
    model_id: str
    provider_key: str
    tiers: tuple[str, ...]
    enabled: bool
    availability_status: str
    pricing_status: str  # effective: verified / stale / unverified
    pricing_kind: str
    pricing: ModelPricing | None
    capabilities: ProviderCapabilities
    effort_levels_allowed: tuple[str, ...]
    max_input_tokens: int
    max_output_tokens: int
    requires_retention_days: int | None
    priority: int
    health: BreakerState = "closed"
    provider_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class BudgetView:
    remaining_usd: Decimal | None  # None: no limit anywhere in the chain
    policy: BudgetPolicy = "stop"
    scope: str | None = None


@dataclass(frozen=True, slots=True)
class Evaluation:
    candidate: Candidate
    tier: str
    reasons: tuple[str, ...]  # empty = eligible
    effort: str | None
    estimated_cost_usd: Decimal

    @property
    def eligible(self) -> bool:
        return not self.reasons


@dataclass(frozen=True, slots=True)
class RouteDecision:
    model_config_id: UUID
    model_id: str
    provider_key: str
    tier: str
    effort: str | None
    max_tokens: int
    cache_ttl: Literal["5m", "1h"]
    fallback_chain: tuple[UUID, ...]
    reason_codes: tuple[str, ...]
    routing_reason: RoutingReason
    estimated_cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class RoutePlan:
    decision: RouteDecision
    evaluations: tuple[Evaluation, ...]  # every candidate at the tiers considered


@dataclass(frozen=True, slots=True)
class _Base:
    tier: str
    effort: str
    max_tokens: int
    reasons: tuple[str, ...]
    routing_reason: RoutingReason


def _band(score: int) -> int:
    return 0 if score < 30 else 1 if score < 60 else 2


def _raise_effort(effort: str, cap: str) -> str:
    raised = EFFORTS[min(EFFORTS.index(effort) + 1, len(EFFORTS) - 1)]
    return raised if EFFORTS.index(raised) <= EFFORTS.index(cap) else cap


def base_route(rules: EffectiveRules, task: TaskCtx, attempt: AttemptCtx) -> _Base:
    reasons: list[str] = []
    reason: RoutingReason = "default"
    tier: str
    effort: str
    route = rules.table.get(task.task_type)  # type: ignore[call-overload]
    if route is None:
        tier, effort, max_tokens = (
            rules.fallback.tier,
            rules.fallback.effort,
            rules.fallback.max_tokens,
        )
        efforts = (effort, effort, effort)
        reasons.append(f"unmapped:{task.task_type}")
    else:
        band = _band(task.complexity_score)
        tier, effort, max_tokens = route.tier, route.effort[band], route.max_tokens
        efforts = route.effort
        reasons += [f"default:{task.task_type}", f"complexity:{('low', 'medium', 'high')[band]}"]

    override = rules.task_overrides.get(task.task_type)  # type: ignore[call-overload]
    if override is not None and not override.pinned:
        tier, effort = override.tier or tier, override.effort or effort
        reasons.append("policy:override")
        reason = "policy_override"

    if attempt.attempt_no == 2 and attempt.failure == "quality":
        raised = _raise_effort(effort, ESCALATION_EFFORT_CAP[tier])
        if raised != effort:
            effort = raised
            reasons.append("retry:effort+1")
            reason = "escalation"
    elif attempt.attempt_no >= 3:
        if tier == "t3_reasoning":
            effort = "xhigh"
        else:
            tier = TIERS[TIERS.index(tier) + 1]
            effort = efforts[1]
        reasons.append("retry:escalate")
        reason = "escalation"

    if override is not None and override.pinned:
        tier, effort = override.tier or tier, override.effort or effort
        reasons.append("policy:pinned")
        reason = "policy_override"

    if EFFORTS.index(effort) > EFFORTS.index(rules.max_effort):
        effort = rules.max_effort
        reasons.append("cap:max_effort")
    return _Base(tier, effort, max_tokens, tuple(reasons), reason)


def _effort_for(candidate: Candidate, effort: str) -> tuple[str | None, bool]:
    """The effort sent to this model and whether the model can take it."""
    supported = candidate.capabilities.effort_levels
    if not supported:
        return None, True  # no effort control: send none
    return effort, effort in supported and effort in candidate.effort_levels_allowed


def evaluate(
    candidate: Candidate,
    *,
    tier: str,
    effort: str,
    max_tokens: int,
    task: TaskCtx,
    rules: EffectiveRules,
) -> Evaluation:
    """Why a candidate cannot serve this attempt at ``tier`` (empty reasons = eligible)."""
    caps, needs = candidate.capabilities, task.needs
    checks: list[tuple[bool, str]] = [
        (not candidate.enabled, "disabled"),
        (tier not in candidate.tiers, "tier_ineligible"),
        (
            candidate.availability_status not in {"available", "degraded"},
            f"availability:{candidate.availability_status}",
        ),
        (candidate.health == "open", "breaker_open"),
        (candidate.provider_key not in rules.allowed_providers, "provider_not_allowed"),
        (rules.zdr_required and candidate.requires_retention_days is not None, "retention"),
        (rules.local_only and candidate.pricing_kind != "self_hosted", "not_local"),
        (candidate.model_id in rules.disabled_models, "disabled_by_policy"),
        (needs.tools and not caps.tools, "no_tools"),
        (needs.strict_tools and not caps.strict_tools, "no_strict_tools"),
        (needs.vision and not caps.vision, "no_vision"),
        (needs.pdf and not caps.documents_pdf, "no_pdf"),
        (needs.structured_output and not caps.structured_output, "no_structured_output"),
        (
            Decimal(candidate.max_input_tokens)
            < Decimal(task.est_context_tokens) * CONTEXT_HEADROOM,
            "context_too_small",
        ),
        (task.budgets_enforced and candidate.pricing_status == "unverified", "pricing_unverified"),
        (
            task.budgets_enforced and candidate.pricing_kind == "api" and candidate.pricing is None,
            "no_price",
        ),
    ]
    reasons = [code for failed, code in checks if failed]
    sent_effort, effort_ok = _effort_for(candidate, effort)
    if not effort_ok:
        reasons.append("effort_unsupported")
    cost = ZERO
    if candidate.pricing is not None:
        cost = (
            estimate_cost_usd(
                candidate.pricing,
                est_input_tokens=task.est_context_tokens,
                max_tokens=min(max_tokens, candidate.max_output_tokens),
                cache_read_share=task.cache_read_share,
            )
            or ZERO
        )
    return Evaluation(candidate, tier, tuple(reasons), sent_effort, cost)


def latency_rank(latency: Latency | None, model_config_id: UUID) -> tuple[bool, int]:
    """Where a model's observed latency puts it among otherwise equal candidates: measured
    before unmeasured, then by median in whole :data:`LATENCY_STEP_MS` steps."""
    observed = (latency or {}).get(model_config_id)
    if observed is None or observed < 0:
        return True, 0
    return False, observed // LATENCY_STEP_MS


def _order_key(
    evaluation: Evaluation, preferred: str | None, latency: Latency | None = None
) -> tuple[object, ...]:
    c = evaluation.candidate
    return (
        c.model_id != preferred,
        c.availability_status == "degraded",
        c.priority,
        evaluation.estimated_cost_usd,
        *latency_rank(latency, c.model_config_id),
        str(c.model_config_id),
    )


def _pick(
    candidates: Sequence[Candidate],
    base: _Base,
    task: TaskCtx,
    rules: EffectiveRules,
    latency: Latency | None = None,
) -> tuple[Evaluation | None, list[Evaluation], list[str], str]:
    """Best eligible evaluation, searching the tier then tiers above; also the fallbacks."""
    evaluations: list[Evaluation] = []
    reasons = list(base.reasons)
    start = TIERS.index(base.tier)
    for index, tier in enumerate(TIERS[start:]):
        at_tier = [
            evaluate(
                c, tier=tier, effort=base.effort, max_tokens=base.max_tokens, task=task, rules=rules
            )
            for c in candidates
        ]
        evaluations += at_tier
        eligible = sorted(
            (e for e in at_tier if e.eligible),
            key=lambda e: _order_key(e, rules.tier_models.get(tier), latency),
        )
        if eligible:
            if index:
                reasons.append(f"widen:{tier}")
            best = eligible[0]
            same_tier = sorted(
                eligible[1:],
                key=lambda e: (
                    e.candidate.provider_key == best.candidate.provider_key,
                    *_order_key(e, None, latency),
                ),
            )
            above: list[Evaluation] = []
            for higher in TIERS[start + index + 1 :]:
                above += sorted(
                    (
                        e
                        for c in candidates
                        if (
                            e := evaluate(
                                c,
                                tier=higher,
                                effort=base.effort,
                                max_tokens=base.max_tokens,
                                task=task,
                                rules=rules,
                            )
                        ).eligible
                        and c.model_config_id != best.candidate.model_config_id
                    ),
                    key=lambda e: _order_key(e, None, latency),
                )
            seen: set[UUID] = set()
            fallbacks = []
            for e in [*same_tier, *above]:
                if e.candidate.model_config_id not in seen:
                    seen.add(e.candidate.model_config_id)
                    fallbacks.append(e)
            return best, fallbacks, reasons, tier
    return None, evaluations, reasons, base.tier


def select(
    task: TaskCtx,
    attempt: AttemptCtx,
    rules: EffectiveRules,
    candidates: Sequence[Candidate],
    budget: BudgetView | None = None,
    latency: Latency | None = None,
) -> RoutePlan:
    base = base_route(rules, task, attempt)
    best, rest, reasons, tier = _pick(candidates, base, task, rules, latency)
    if best is None:
        rejections = {f"{e.candidate.model_id}@{e.tier}": e.reasons for e in rest if not e.eligible}
        raise NoRouteAvailable(
            f"No model can serve {task.task_type} at {base.tier} or above", rejections=rejections
        )
    routing_reason = base.routing_reason
    fallbacks = rest

    over_budget = (
        budget is not None
        and budget.remaining_usd is not None
        and best.estimated_cost_usd > budget.remaining_usd
    )
    if over_budget:
        assert budget is not None
        downgradable = (
            task.task_type in rules.downgradable_task_types
            and task.task_type not in rules.never_downgrade
            and TIERS.index(tier) > 0
        )
        if budget.policy == "downgrade_tier" and downgradable:
            lower = TIERS[TIERS.index(tier) - 1]
            down = _Base(lower, base.effort, base.max_tokens, base.reasons, "budget_downgrade")
            cheaper, cheaper_rest, _, _ = _pick(
                [c for c in candidates if lower in c.tiers], down, task, rules, latency
            )
            if (
                cheaper is not None
                and budget.remaining_usd is not None
                and cheaper.estimated_cost_usd <= budget.remaining_usd
            ):
                best, fallbacks, tier = cheaper, cheaper_rest, lower
                reasons.append(f"budget:downgrade:{lower}")
                routing_reason = "budget_downgrade"
                over_budget = False
        if over_budget:
            # 07 §7.6: a task that cannot be downgraded falls back to pause_for_approval.
            policy = "pause_for_approval" if budget.policy == "downgrade_tier" else budget.policy
            raise BudgetDenied(
                f"The estimated cost {best.estimated_cost_usd} exceeds the remaining budget "
                f"{budget.remaining_usd}",
                policy=policy,
                scope=budget.scope,
            )

    candidate = best.candidate
    decision = RouteDecision(
        model_config_id=candidate.model_config_id,
        model_id=candidate.model_id,
        provider_key=candidate.provider_key,
        tier=tier,
        effort=best.effort,
        max_tokens=min(base.max_tokens, candidate.max_output_tokens),
        cache_ttl="5m",
        fallback_chain=tuple(e.candidate.model_config_id for e in fallbacks),
        reason_codes=tuple(reasons),
        routing_reason=routing_reason,
        estimated_cost_usd=best.estimated_cost_usd,
    )
    return RoutePlan(decision, (best, *fallbacks))


def simulate(
    task: TaskCtx,
    attempt: AttemptCtx,
    rules: EffectiveRules,
    candidates: Sequence[Candidate],
    budget: BudgetView | None = None,
) -> tuple[RoutePlan | None, list[Evaluation], str | None]:
    """Selection plus every candidate's eligibility at the routed tier (13 §2.22 simulate)."""
    base = base_route(rules, task, attempt)
    evaluations = [
        evaluate(
            c,
            tier=base.tier,
            effort=base.effort,
            max_tokens=base.max_tokens,
            task=task,
            rules=rules,
        )
        for c in candidates
    ]
    try:
        return select(task, attempt, rules, candidates, budget), evaluations, None
    except (NoRouteAvailable, BudgetDenied) as exc:
        return None, evaluations, exc.code
