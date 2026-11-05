"""Model registry (06 §5, §8.1-8.3; 13 §2.22, §2.26).

Organizations see platform rows (``organization_id IS NULL``) and their own rows. They manage only
their own (``org:admin``). A platform admin manages platform rows through ``/admin/models``.

Pricing rules:
- A price change through :func:`update_model` resets ``pricing_status`` to ``unverified``.
  Only :func:`verify_pricing` sets ``verified`` (with source URL, verifier and time).
- ``verified`` turns ``stale`` 90 days after verification. A job will persist that; reads already
  report it, so nothing shows a stale price as fresh.
- Enabling a model whose pricing is ``unverified`` answers ``409 pricing_unverified``: unverified
  models are excluded from budget-enforced routing (06 §8.1), so an enabled-but-unusable switch
  would mislead.
- :func:`pricing_of` turns a row into the cost engine's :class:`~aifp.llm.pricing.ModelPricing`.
  Missing cache prices fall back to conservative upper bounds (read = input, writes = 2 x input), so
  a missing price can only overstate cost, never hide it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import set_platform_admin
from aifp.core.errors import ProblemCode, conflict, forbidden, not_found, problem
from aifp.core.ids import uuid7
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.models import User
from aifp.iam.policy import OrgPermission
from aifp.iam.service import now_utc, require_org
from aifp.llm.adapters.anthropic import CLAUDE_CAPABILITIES
from aifp.llm.health import CircuitBreaker
from aifp.llm.models import ModelConfiguration, ModelProvider, ProviderKind
from aifp.llm.pricing import ModelPricing, PriceTier, Rates
from aifp.llm.provider import CONSERVATIVE, ProviderCapabilities
from aifp.llm.router import Candidate

STALE_AFTER = timedelta(days=90)
ALL_EFFORTS = ["low", "medium", "high", "xhigh", "max"]
PRICE_FIELDS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")
PRICING_COLUMNS = frozenset(
    {
        *(f"price_{name}_per_mtok" for name in PRICE_FIELDS),
        "price_tiers",
        "batch_discount",
        "infra_cost_per_hour",
        "infra_cost_per_mtok",
        "pricing_kind",
    }
)
EDITABLE_COLUMNS = PRICING_COLUMNS | {
    "enabled",
    "display_name",
    "tier_eligibility",
    "priority",
    "effort_levels_allowed",
    "max_input_tokens",
    "max_output_tokens",
    "capabilities",
    "requires_retention_days",
    "availability_status",
}


def price_column(name: str) -> str:
    return f"price_{name}_per_mtok"


# --- pure helpers -------------------------------------------------------------------------------


def effective_pricing_status(config: ModelConfiguration, now: datetime) -> str:
    verified_at = config.pricing_verified_at
    if config.pricing_status == "verified" and verified_at and now - verified_at > STALE_AFTER:
        return "stale"
    return config.pricing_status


def capabilities_json(caps: ProviderCapabilities) -> dict[str, Any]:
    raw = dataclasses.asdict(caps)
    raw["effort_levels"] = list(caps.effort_levels)
    return raw


def default_capabilities(kind: str, model_id: str) -> ProviderCapabilities:
    if kind == ProviderKind.ANTHROPIC:
        return CLAUDE_CAPABILITIES.get(model_id, CONSERVATIVE)
    return CONSERVATIVE


def capabilities_of(config: ModelConfiguration) -> ProviderCapabilities:
    """Stored capability JSON over the conservative defaults; unknown keys are ignored."""
    known = {field.name for field in dataclasses.fields(ProviderCapabilities)}
    values = {**dataclasses.asdict(CONSERVATIVE)}
    values.update({k: v for k, v in (config.capabilities or {}).items() if k in known})
    values["effort_levels"] = tuple(values.get("effort_levels") or ())
    return ProviderCapabilities(**values)


def validate_capabilities(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Complete a partial capability mapping and check it against ProviderCapabilities."""
    known = {field.name for field in dataclasses.fields(ProviderCapabilities)}
    unknown = sorted(set(raw) - known)
    if unknown:
        msg = f"unknown capability fields: {', '.join(unknown)}"
        raise ValueError(msg)
    values = {**dataclasses.asdict(CONSERVATIVE), **raw}
    values["effort_levels"] = tuple(values.get("effort_levels") or ())
    try:
        return capabilities_json(ProviderCapabilities(**values))
    except TypeError as exc:  # pragma: no cover - dataclass arity is fixed above
        raise ValueError(str(exc)) from exc


def _decimal(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def pricing_of(config: ModelConfiguration) -> ModelPricing | None:
    """The cost engine's view of a row; None for an API model without input/output prices."""
    discount = config.batch_discount or Decimal(0)
    if config.pricing_kind == "self_hosted":
        return ModelPricing(
            base=Rates(Decimal(0), Decimal(0)),
            kind="self_hosted",
            infra_cost_per_mtok=config.infra_cost_per_mtok,
        )
    if config.price_input_per_mtok is None or config.price_output_per_mtok is None:
        return None

    def rates(source: Mapping[str, Any]) -> Rates:
        input_rate = _decimal(source["input"])
        assert input_rate is not None
        conservative_write = input_rate * 2
        return Rates(
            input=input_rate,
            output=_decimal(source["output"]) or Decimal(0),
            cache_read=_decimal(source.get("cache_read")) or input_rate,
            cache_write_5m=_decimal(source.get("cache_write_5m")) or conservative_write,
            cache_write_1h=_decimal(source.get("cache_write_1h")) or conservative_write,
        )

    base = rates({name: getattr(config, price_column(name)) for name in PRICE_FIELDS})
    tiers = tuple(
        PriceTier(
            above_prompt_tokens=int(tier["above_prompt_tokens"]),
            rates=rates({name: tier.get(f"{name}_per_mtok") for name in PRICE_FIELDS}),
        )
        for tier in config.price_tiers or []
    )
    return ModelPricing(base=base, tiers=tiers, batch_discount=discount)


# --- queries ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ModelView:
    config: ModelConfiguration
    provider: ModelProvider


def _visible(org_id: UUID | None) -> Any:
    scope = ModelConfiguration.organization_id.is_(None)
    if org_id is None:
        return scope
    return or_(scope, ModelConfiguration.organization_id == org_id)


async def _views(session: AsyncSession, *conditions: Any) -> list[ModelView]:
    rows = await session.execute(
        select(ModelConfiguration, ModelProvider)
        .join(ModelProvider, ModelProvider.id == ModelConfiguration.provider_id)
        .where(*conditions)
        .order_by(
            ModelConfiguration.organization_id.is_not(None),
            ModelConfiguration.priority,
            ModelConfiguration.model_id,
            ModelConfiguration.id,
        )
    )
    return [ModelView(config, provider) for config, provider in rows]


async def list_models(session: AsyncSession, *, user_id: UUID, org_id: UUID) -> list[ModelView]:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    return await _views(session, _visible(org_id))


async def list_platform_models(session: AsyncSession, *, user_id: UUID) -> list[ModelView]:
    await require_platform_admin(session, user_id)
    return await _views(session, _visible(None))


async def _view(session: AsyncSession, model_config_id: UUID, org_id: UUID | None) -> ModelView:
    views = await _views(session, ModelConfiguration.id == model_config_id, _visible(org_id))
    if not views:
        raise not_found()
    return views[0]


async def get_model(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, model_config_id: UUID
) -> ModelView:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    return await _view(session, model_config_id, org_id)


def candidate_of(
    view: ModelView, *, now: datetime, breaker: CircuitBreaker | None = None
) -> Candidate:
    """A registry row as the router sees it (06 §6.7)."""
    config, provider = view.config, view.provider
    return Candidate(
        model_config_id=config.id,
        model_id=config.model_id,
        provider_key=provider.kind,
        tiers=tuple(config.tier_eligibility),
        enabled=config.enabled and provider.status == "active",
        availability_status=config.availability_status,
        pricing_status=effective_pricing_status(config, now),
        pricing_kind=config.pricing_kind,
        pricing=pricing_of(config),
        capabilities=capabilities_of(config),
        effort_levels_allowed=tuple(config.effort_levels_allowed),
        max_input_tokens=config.max_input_tokens,
        max_output_tokens=config.max_output_tokens,
        requires_retention_days=config.requires_retention_days,
        priority=config.priority,
        health=breaker.state(provider.kind, config.model_id) if breaker else "closed",
        provider_id=provider.id,
    )


async def candidates_for(
    session: AsyncSession, org_id: UUID, *, breaker: CircuitBreaker | None = None
) -> list[Candidate]:
    """Every model the organization can route to (platform rows and its own). Tenant context."""
    now = now_utc()
    return [
        candidate_of(v, now=now, breaker=breaker) for v in await _views(session, _visible(org_id))
    ]


async def require_platform_admin(session: AsyncSession, user_id: UUID) -> None:
    """403 unless the user is a platform admin now (re-read, not trusted from the session)."""
    user = await session.get(User, user_id)
    if user is None or user.deleted_at is not None or not user.is_platform_admin:
        raise forbidden()
    await set_platform_admin(session)


# --- writes -------------------------------------------------------------------------------------


async def create_model(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    fields: Mapping[str, Any],
    meta: RequestMeta,
) -> ModelView:
    """Add an organization model: starts ``unverified`` and disabled (13 §2.22)."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    provider = await session.get(ModelProvider, fields["provider_id"])
    if provider is None or provider.organization_id not in {None, org_id}:
        raise not_found()
    values = {k: v for k, v in fields.items() if k in EDITABLE_COLUMNS | {"model_id"}}
    values.pop("enabled", None)
    if values.get("capabilities") is None:
        caps = default_capabilities(provider.kind, str(fields["model_id"]))
        values["capabilities"] = capabilities_json(caps)
    config = ModelConfiguration(
        id=uuid7(),
        organization_id=org_id,
        provider_id=provider.id,
        pricing_status="unverified",
        enabled=False,
        effort_levels_allowed=list(values.pop("effort_levels_allowed", None) or ALL_EFFORTS),
        **values,
    )
    session.add(config)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise conflict("This provider already has a configuration for that model id") from exc
    await audit.record(
        session,
        action="model.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="model_configuration",
        target_id=config.id,
        details={"model_id": config.model_id, "provider_id": str(provider.id)},
    )
    await session.refresh(config)
    return ModelView(config, provider)


async def _editable(
    session: AsyncSession, *, user_id: UUID, org_id: UUID | None, model_config_id: UUID
) -> ModelView:
    """The row a caller may change: own org rows (org:admin), or platform rows (platform admin)."""
    if org_id is None:
        await require_platform_admin(session, user_id)
        view = await _view(session, model_config_id, None)
    else:
        await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
        view = await _view(session, model_config_id, org_id)
        if view.config.organization_id is None:
            raise forbidden()  # platform rows are managed by platform admins (13 §2.26)
    return view


async def update_model(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID | None,
    model_config_id: UUID,
    changes: Mapping[str, Any],
    meta: RequestMeta,
    precondition: Callable[[ModelConfiguration], None] | None = None,
) -> ModelView:
    """``precondition`` runs on the current row first (the api checks ``If-Match`` there)."""
    view = await _editable(session, user_id=user_id, org_id=org_id, model_config_id=model_config_id)
    config = view.config
    if precondition is not None:
        precondition(config)
    unknown = sorted(set(changes) - EDITABLE_COLUMNS)
    if unknown:
        msg = f"not editable: {', '.join(unknown)}"
        raise ValueError(msg)
    price_changed = any(
        key in PRICING_COLUMNS and getattr(config, key) != value for key, value in changes.items()
    )
    for key, value in changes.items():
        setattr(config, key, value)
    if price_changed:
        config.pricing_status = "unverified"
    if changes.get("enabled") and effective_pricing_status(config, now_utc()) == "unverified":
        raise problem(
            ProblemCode.PRICING_UNVERIFIED,
            409,
            "Verify this model's pricing before enabling it: unverified models are excluded "
            "from budget-enforced routing.",
        )
    await session.flush()
    await audit.record(
        session,
        action="model.update",
        meta=meta,
        actor_id=user_id,
        organization_id=config.organization_id,
        target_type="model_configuration",
        target_id=config.id,
        details={"fields": sorted(changes), "pricing_reset": price_changed},
    )
    await session.refresh(config)
    return ModelView(config, view.provider)


async def verify_pricing(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID | None,
    model_config_id: UUID,
    prices: Mapping[str, Decimal | None],
    tiers: Iterable[Mapping[str, Any]] | None,
    batch_discount: Decimal | None,
    infra_cost_per_hour: Decimal | None,
    infra_cost_per_mtok: Decimal | None,
    source_url: str,
    meta: RequestMeta,
) -> ModelView:
    """Record admin-confirmed prices and mark them verified (06 §8.3 steps 1-2).

    The onboarding suite (step 3) is not run yet; it needs real calls with a capped budget.
    """
    view = await _editable(session, user_id=user_id, org_id=org_id, model_config_id=model_config_id)
    config = view.config
    if config.pricing_kind == "api" and (
        prices.get("input") is None or prices.get("output") is None
    ):
        raise problem(
            ProblemCode.VALIDATION_FAILED, 422, "Input and output prices are required to verify"
        )
    for name in PRICE_FIELDS:
        setattr(config, price_column(name), prices.get(name))
    if tiers is not None:
        config.price_tiers = [dict(tier) for tier in tiers]
    if batch_discount is not None:
        config.batch_discount = batch_discount
    config.infra_cost_per_hour = infra_cost_per_hour
    config.infra_cost_per_mtok = infra_cost_per_mtok
    config.price_derived = []  # every price is now admin-confirmed
    config.pricing_source_url = source_url
    config.pricing_verified_at = now_utc()
    config.pricing_verified_by = user_id
    config.pricing_status = "verified"
    await session.flush()
    await audit.record(
        session,
        action="model.verify_pricing",
        meta=meta,
        actor_id=user_id,
        organization_id=config.organization_id,
        target_type="model_configuration",
        target_id=config.id,
        details={
            "model_id": config.model_id,
            "source_url": source_url,
            "prices": {k: str(v) if v is not None else None for k, v in prices.items()},
        },
    )
    await session.refresh(config)
    return ModelView(config, view.provider)
