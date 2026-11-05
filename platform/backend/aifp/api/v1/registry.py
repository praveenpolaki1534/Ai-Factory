"""/api/v1/orgs/{org_id}/models (registry) and /routing-policy (13 §2.22, 06 §5, §9).

Organizations see platform models and their own. They add and edit only their own (``org:admin``);
platform rows are managed under ``/admin/models`` (13 §2.26). Money is a decimal string with six
places (``"4.000000"``); requests accept numbers or strings. ``POST …/routing-policy/simulate``
runs the router without side effects. Project routing policies arrive with P3.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Response, status
from pydantic import AfterValidator, BaseModel, Field, PlainSerializer

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.etag import etag_for, require_if_match
from aifp.api.v1.schemas import Name, Page, RequestModel, Timestamp
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, problem
from aifp.iam.service import now_utc
from aifp.llm import policies, registry
from aifp.llm import router as model_router
from aifp.llm.models import ModelConfiguration
from aifp.llm.registry import PRICE_FIELDS, ModelView, price_column
from aifp.llm.routing_rules import EffectiveRules, Effort, OrgRules, Tier

router = APIRouter(tags=["models"])

SIX_PLACES = Decimal("0.000001")


def _money_str(value: Decimal) -> str:
    return format(value.quantize(SIX_PLACES), "f")


MoneyOut = Annotated[Decimal, PlainSerializer(_money_str, return_type=str, when_used="json")]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]
Discount = Annotated[Decimal, Field(ge=0, le=1, max_digits=4, decimal_places=3)]


def _unique(values: list[Any]) -> list[Any]:
    if len(set(values)) != len(values):
        msg = "values must be unique"
        raise ValueError(msg)
    return values


Tiers = Annotated[list[Tier], Field(min_length=1, max_length=3), AfterValidator(_unique)]
Efforts = Annotated[list[Effort], Field(min_length=1, max_length=5), AfterValidator(_unique)]
HttpsUrl = Annotated[str, Field(pattern=r"^https://[^\s]+$", max_length=2048)]


# --- schemas ------------------------------------------------------------------------------------


class Prices(BaseModel):
    input: MoneyOut | None
    output: MoneyOut | None
    cache_read: MoneyOut | None
    cache_write_5m: MoneyOut | None
    cache_write_1h: MoneyOut | None


class PriceTierOut(BaseModel):
    above_prompt_tokens: int
    applies_to: str
    input: MoneyOut | None
    output: MoneyOut | None
    cache_read: MoneyOut | None
    cache_write_5m: MoneyOut | None
    cache_write_1h: MoneyOut | None


class ModelProviderRef(BaseModel):
    id: UUID
    kind: str
    name: str
    scope: Literal["platform", "organization"]


class ModelOut(BaseModel):
    id: UUID
    scope: Literal["platform", "organization"]
    provider: ModelProviderRef
    model_id: str
    display_name: str
    tier_eligibility: list[Tier]
    max_input_tokens: int
    max_output_tokens: int
    pricing_kind: Literal["api", "self_hosted"]
    pricing_status: Literal["verified", "unverified", "stale"]
    prices: Prices
    price_derived: list[str]
    price_tiers: list[PriceTierOut]
    batch_discount: MoneyOut | None
    infra_cost_per_hour: MoneyOut | None
    infra_cost_per_mtok: MoneyOut | None
    pricing_source_url: str | None
    pricing_verified_at: Timestamp | None
    pricing_verified_by: UUID | None
    capabilities: dict[str, Any]
    effort_levels_allowed: list[Effort]
    requires_retention_days: int | None
    availability_status: Literal["available", "degraded", "unavailable", "disabled"]
    priority: int
    enabled: bool
    created_at: Timestamp
    updated_at: Timestamp


class PricesIn(RequestModel):
    input: Money | None = None
    output: Money | None = None
    cache_read: Money | None = None
    cache_write_5m: Money | None = None
    cache_write_1h: Money | None = None


class PriceTierIn(RequestModel):
    above_prompt_tokens: int = Field(ge=1)
    applies_to: Literal["whole_request"] = "whole_request"
    input: Money
    output: Money
    cache_read: Money | None = None
    cache_write_5m: Money | None = None
    cache_write_1h: Money | None = None


class ModelCreate(RequestModel):
    provider_id: UUID
    model_id: Annotated[str, Field(min_length=1, max_length=200, pattern=r"^\S+$")]
    display_name: Name
    tier_eligibility: Tiers
    max_input_tokens: int = Field(ge=1, le=10_000_000)
    max_output_tokens: int = Field(ge=1, le=1_000_000)
    pricing_kind: Literal["api", "self_hosted"] = "api"
    prices: PricesIn = Field(default_factory=PricesIn)
    price_tiers: list[PriceTierIn] = Field(default_factory=list, max_length=5)
    batch_discount: Discount | None = None
    infra_cost_per_hour: Money | None = None
    infra_cost_per_mtok: Money | None = None
    capabilities: dict[str, Any] | None = None
    effort_levels_allowed: Efforts | None = None
    requires_retention_days: int | None = Field(default=None, ge=1, le=3650)
    priority: int = Field(default=100, ge=0, le=10_000)


class ModelPatch(RequestModel):
    enabled: bool | None = None
    display_name: Name | None = None
    tier_eligibility: Tiers | None = None
    priority: int | None = Field(default=None, ge=0, le=10_000)
    effort_levels_allowed: Efforts | None = None
    max_input_tokens: int | None = Field(default=None, ge=1, le=10_000_000)
    max_output_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    prices: PricesIn | None = None
    price_tiers: list[PriceTierIn] | None = Field(default=None, max_length=5)
    batch_discount: Discount | None = None
    infra_cost_per_hour: Money | None = None
    infra_cost_per_mtok: Money | None = None
    capabilities: dict[str, Any] | None = None
    requires_retention_days: int | None = Field(default=None, ge=1, le=3650)
    availability_status: Literal["available", "degraded", "unavailable", "disabled"] | None = None


class VerifyPricingIn(RequestModel):
    source_url: HttpsUrl
    prices: PricesIn
    price_tiers: list[PriceTierIn] | None = Field(default=None, max_length=5)
    batch_discount: Discount | None = None
    infra_cost_per_hour: Money | None = None
    infra_cost_per_mtok: Money | None = None
    confirm: Literal[True] = Field(description="Confirms the prices match source_url")


class RoutingPolicyOut(BaseModel):
    scope: Literal["organization", "platform"]
    id: UUID | None
    version: int
    platform_version: int | None
    rules: OrgRules
    effective: EffectiveRules
    updated_at: Timestamp | None
    updated_by: UUID | None


class RoutingPolicyIn(RequestModel):
    rules: OrgRules


class RoutingPolicyVersionOut(BaseModel):
    id: UUID
    version: int
    is_active: bool
    rules: dict[str, Any]
    created_at: Timestamp
    created_by: UUID | None


# --- mapping ------------------------------------------------------------------------------------


def _tier_out(raw: dict[str, Any]) -> PriceTierOut:
    def money(key: str) -> Decimal | None:
        value = raw.get(f"{key}_per_mtok")
        return Decimal(str(value)) if value is not None else None

    return PriceTierOut(
        above_prompt_tokens=int(raw["above_prompt_tokens"]),
        applies_to=str(raw.get("applies_to", "whole_request")),
        **{name: money(name) for name in PRICE_FIELDS},
    )


def model_out(view: ModelView, now: datetime | None = None) -> ModelOut:
    config, provider = view.config, view.provider
    short = {price_column(name): name for name in PRICE_FIELDS}
    return ModelOut(
        id=config.id,
        scope="platform" if config.organization_id is None else "organization",
        provider=ModelProviderRef(
            id=provider.id,
            kind=provider.kind,
            name=provider.name,
            scope="platform" if provider.organization_id is None else "organization",
        ),
        model_id=config.model_id,
        display_name=config.display_name,
        tier_eligibility=config.tier_eligibility,  # type: ignore[arg-type]
        max_input_tokens=config.max_input_tokens,
        max_output_tokens=config.max_output_tokens,
        pricing_kind=config.pricing_kind,  # type: ignore[arg-type]
        pricing_status=registry.effective_pricing_status(config, now or now_utc()),  # type: ignore[arg-type]
        prices=Prices(**{name: getattr(config, price_column(name)) for name in PRICE_FIELDS}),
        price_derived=[short.get(name, name) for name in config.price_derived],
        price_tiers=[_tier_out(t) for t in config.price_tiers or []],
        batch_discount=config.batch_discount,
        infra_cost_per_hour=config.infra_cost_per_hour,
        infra_cost_per_mtok=config.infra_cost_per_mtok,
        pricing_source_url=config.pricing_source_url,
        pricing_verified_at=config.pricing_verified_at,
        pricing_verified_by=config.pricing_verified_by,
        capabilities=config.capabilities,
        effort_levels_allowed=config.effort_levels_allowed,  # type: ignore[arg-type]
        requires_retention_days=config.requires_retention_days,
        availability_status=config.availability_status,  # type: ignore[arg-type]
        priority=config.priority,
        enabled=config.enabled,
        created_at=config.created_at,
        updated_at=config.updated_at,
    )


def tiers_json(tiers: list[PriceTierIn]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tier in tiers:
        item: dict[str, Any] = {
            "above_prompt_tokens": tier.above_prompt_tokens,
            "applies_to": tier.applies_to,
        }
        for name in PRICE_FIELDS:
            value = getattr(tier, name)
            if value is not None:
                item[f"{name}_per_mtok"] = str(value)
        out.append(item)
    return out


def _capabilities(raw: dict[str, Any]) -> dict[str, Any]:
    try:
        return registry.validate_capabilities(raw)
    except ValueError as exc:
        raise problem(ProblemCode.VALIDATION_FAILED, 422, f"capabilities: {exc}") from exc


def model_changes(body: ModelPatch) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key in body.model_fields_set:
        value = getattr(body, key)
        if key == "prices":
            if value is not None:
                for name in value.model_fields_set:
                    changes[price_column(name)] = getattr(value, name)
        elif key == "price_tiers":
            changes[key] = tiers_json(value or [])
        elif key == "capabilities":
            if value is not None:
                changes[key] = _capabilities(value)
        elif value is None and key in {
            "enabled",
            "display_name",
            "tier_eligibility",
            "priority",
            "effort_levels_allowed",
            "max_input_tokens",
            "max_output_tokens",
            "availability_status",
        }:
            continue  # not nullable
        else:
            changes[key] = value
    return changes


def precondition(if_match: str | None) -> Any:
    def check(config: ModelConfiguration) -> None:
        require_if_match(if_match, etag_for(config.id, config.updated_at))

    return check


# --- models -------------------------------------------------------------------------------------


@router.get("/orgs/{org_id}/models", response_model=Page[ModelOut])
async def list_models(org_id: UUID, db: DbDep, principal: PrincipalDep) -> Page[ModelOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        views = await registry.list_models(db, user_id=principal.user_id, org_id=org_id)
        now = now_utc()
        return Page(items=[model_out(v, now) for v in views])


@router.post("/orgs/{org_id}/models", status_code=status.HTTP_201_CREATED, response_model=ModelOut)
async def create_model(
    org_id: UUID,
    body: ModelCreate,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ModelOut:
    fields: dict[str, Any] = body.model_dump(exclude={"prices", "price_tiers", "capabilities"})
    for name in PRICE_FIELDS:
        fields[price_column(name)] = getattr(body.prices, name)
    fields["price_tiers"] = tiers_json(body.price_tiers)
    fields["capabilities"] = _capabilities(body.capabilities) if body.capabilities else None
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await registry.create_model(
            db, user_id=principal.user_id, org_id=org_id, fields=fields, meta=meta
        )
        response.headers["ETag"] = etag_for(view.config.id, view.config.updated_at)
        return model_out(view)


@router.get("/orgs/{org_id}/models/{model_config_id}", response_model=ModelOut)
async def get_model(
    org_id: UUID, model_config_id: UUID, response: Response, db: DbDep, principal: PrincipalDep
) -> ModelOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await registry.get_model(
            db, user_id=principal.user_id, org_id=org_id, model_config_id=model_config_id
        )
        response.headers["ETag"] = etag_for(view.config.id, view.config.updated_at)
        return model_out(view)


@router.patch("/orgs/{org_id}/models/{model_config_id}", response_model=ModelOut)
async def update_model(
    org_id: UUID,
    model_config_id: UUID,
    body: ModelPatch,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> ModelOut:
    changes = model_changes(body)
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await registry.update_model(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            model_config_id=model_config_id,
            changes=changes,
            meta=meta,
            precondition=precondition(if_match),
        )
        response.headers["ETag"] = etag_for(view.config.id, view.config.updated_at)
        return model_out(view)


async def verify(
    *,
    org_id: UUID | None,
    model_config_id: UUID,
    body: VerifyPricingIn,
    db: DbDep,
    principal_user_id: UUID,
    meta: MetaDep,
) -> ModelView:
    return await registry.verify_pricing(
        db,
        user_id=principal_user_id,
        org_id=org_id,
        model_config_id=model_config_id,
        prices={name: getattr(body.prices, name) for name in PRICE_FIELDS},
        tiers=tiers_json(body.price_tiers) if body.price_tiers is not None else None,
        batch_discount=body.batch_discount,
        infra_cost_per_hour=body.infra_cost_per_hour,
        infra_cost_per_mtok=body.infra_cost_per_mtok,
        source_url=body.source_url,
        meta=meta,
    )


@router.post("/orgs/{org_id}/models/{model_config_id}/verify-pricing", response_model=ModelOut)
async def verify_pricing(
    org_id: UUID,
    model_config_id: UUID,
    body: VerifyPricingIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ModelOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await verify(
            org_id=org_id,
            model_config_id=model_config_id,
            body=body,
            db=db,
            principal_user_id=principal.user_id,
            meta=meta,
        )
        return model_out(view)


# --- routing policy -----------------------------------------------------------------------------


def _policy_etag(version: int) -> str:
    return f'"rp-v{version}"'


def _expected_version(if_match: str | None) -> int | None:
    if if_match is None or if_match.strip() == "*":
        return None
    value = if_match.strip().strip('"')
    if value.startswith("rp-v") and value[4:].isdigit():
        return int(value[4:])
    raise problem(ProblemCode.PRECONDITION_FAILED, 412, "The policy changed since it was read")


def _policy_out(view: policies.PolicyView) -> RoutingPolicyOut:
    row = view.org_row
    return RoutingPolicyOut(
        scope="organization" if row else "platform",
        id=row.id if row else None,
        version=row.version if row else 0,
        platform_version=view.platform_row.version if view.platform_row else None,
        rules=view.org_rules or OrgRules(),
        effective=view.effective,
        updated_at=row.created_at if row else None,
        updated_by=row.created_by if row else None,
    )


@router.get("/orgs/{org_id}/routing-policy", response_model=RoutingPolicyOut)
async def get_routing_policy(
    org_id: UUID, response: Response, db: DbDep, principal: PrincipalDep
) -> RoutingPolicyOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await policies.org_policy(db, user_id=principal.user_id, org_id=org_id)
        out = _policy_out(view)
        response.headers["ETag"] = _policy_etag(out.version)
        return out


@router.put("/orgs/{org_id}/routing-policy", response_model=RoutingPolicyOut)
async def put_routing_policy(
    org_id: UUID,
    body: RoutingPolicyIn,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> RoutingPolicyOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await policies.put_org_policy(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            rules=body.rules,
            meta=meta,
            expected_version=_expected_version(if_match),
        )
        out = _policy_out(view)
        response.headers["ETag"] = _policy_etag(out.version)
        return out


@router.get("/orgs/{org_id}/routing-policy/versions", response_model=Page[RoutingPolicyVersionOut])
async def routing_policy_versions(
    org_id: UUID, db: DbDep, principal: PrincipalDep
) -> Page[RoutingPolicyVersionOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        rows = await policies.org_policy_versions(db, user_id=principal.user_id, org_id=org_id)
        return Page(
            items=[
                RoutingPolicyVersionOut(
                    id=r.id,
                    version=r.version,
                    is_active=r.is_active,
                    rules=r.rules,
                    created_at=r.created_at,
                    created_by=r.created_by,
                )
                for r in rows
            ]
        )


# --- routing simulation -------------------------------------------------------------------------


class SimulateNeeds(RequestModel):
    tools: bool = False
    strict_tools: bool = False
    vision: bool = False
    pdf: bool = False
    structured_output: bool = False


class SimulateIn(RequestModel):
    task_type: Annotated[str, Field(min_length=1, max_length=64)]
    complexity_score: int = Field(default=0, ge=0, le=100)
    context_tokens: int = Field(default=0, ge=0, le=10_000_000)
    attempt_no: int = Field(default=1, ge=1, le=3)
    failure: Literal["quality", "infrastructure"] | None = None
    requires: SimulateNeeds = Field(default_factory=SimulateNeeds)
    budgets_enforced: bool = True
    budget_remaining_usd: Money | None = None
    budget_policy: Literal["stop", "pause_for_approval", "downgrade_tier"] = "stop"


class SimulatedRoute(BaseModel):
    model_config_id: UUID
    model_id: str
    tier: Tier
    effort: Effort | None
    max_tokens: int
    estimated_cost_usd: MoneyOut
    routing_reason: str
    reason_codes: list[str]
    fallback_chain: list[str]  # model ids, in order


class SimulatedCandidate(BaseModel):
    model_config_id: UUID
    model_id: str
    tier: Tier
    eligible: bool
    reasons: list[str]
    effort: Effort | None
    estimated_cost_usd: MoneyOut


class SimulateOut(BaseModel):
    selected: SimulatedRoute | None
    error: str | None  # no_route_available | budget_denied
    candidates: list[SimulatedCandidate]


@router.post("/orgs/{org_id}/routing-policy/simulate", response_model=SimulateOut)
async def simulate_routing(
    org_id: UUID, body: SimulateIn, db: DbDep, principal: PrincipalDep
) -> SimulateOut:
    """What the router would choose, and why every other model would or would not qualify.

    Changes nothing. Circuit-breaker health lives in the workers, so it is not reflected here.
    """
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await policies.org_policy(db, user_id=principal.user_id, org_id=org_id)
        candidates = await registry.candidates_for(db, org_id)
    task = model_router.TaskCtx(
        task_type=body.task_type,
        complexity_score=body.complexity_score,
        est_context_tokens=body.context_tokens,
        needs=model_router.CapabilityNeeds(**body.requires.model_dump()),
        budgets_enforced=body.budgets_enforced,
    )
    budget_view = (
        model_router.BudgetView(body.budget_remaining_usd, body.budget_policy, "simulation")
        if body.budget_remaining_usd is not None
        else None
    )
    plan, evaluations, error = model_router.simulate(
        task,
        model_router.AttemptCtx(body.attempt_no, body.failure),
        view.effective,
        candidates,
        budget_view,
    )
    names = {c.model_config_id: c.model_id for c in candidates}
    selected = None
    if plan is not None:
        d = plan.decision
        selected = SimulatedRoute(
            model_config_id=d.model_config_id,
            model_id=d.model_id,
            tier=d.tier,  # type: ignore[arg-type]
            effort=d.effort,  # type: ignore[arg-type]
            max_tokens=d.max_tokens,
            estimated_cost_usd=d.estimated_cost_usd,
            routing_reason=d.routing_reason,
            reason_codes=list(d.reason_codes),
            fallback_chain=[names[i] for i in d.fallback_chain],
        )
    return SimulateOut(
        selected=selected,
        error=error,
        candidates=[
            SimulatedCandidate(
                model_config_id=e.candidate.model_config_id,
                model_id=e.candidate.model_id,
                tier=e.tier,  # type: ignore[arg-type]
                eligible=e.eligible,
                reasons=list(e.reasons),
                effort=e.effort,  # type: ignore[arg-type]
                estimated_cost_usd=e.estimated_cost_usd,
            )
            for e in evaluations
        ],
    )
