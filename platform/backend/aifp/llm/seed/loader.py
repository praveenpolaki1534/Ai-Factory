"""Idempotent registry and routing seed (05 §8, 06 §5.2).

- Platform providers are inserted when no platform provider of that name exists.
- Models are inserted with ``ON CONFLICT (provider_id, model_id) DO NOTHING``: admin-edited
  prices, switches and verification are never overwritten.
- The platform routing policy is inserted as version 1 when no active platform policy exists.
- Seeded prices start ``unverified``; a platform admin verifies them (06 §8.3).

Runs as ``aifp_system`` (platform rows are not writable through tenant RLS).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.llm.models import ModelConfiguration, ModelProvider, RoutingPolicy
from aifp.llm.registry import (
    ALL_EFFORTS,
    PRICE_FIELDS,
    capabilities_json,
    default_capabilities,
    price_column,
    validate_capabilities,
)
from aifp.llm.routing_rules import PlatformRules, Tier

SEED_DIR = Path(__file__).resolve().parent
MODELS_SEED = SEED_DIR / "models.yaml"
ROUTING_SEED = SEED_DIR / "routing.yaml"

PriceName = Literal["input", "output", "cache_read", "cache_write_5m", "cache_write_1h"]
Money = Decimal


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SeedTier(_Strict):
    above_prompt_tokens: int = Field(ge=1)
    applies_to: Literal["whole_request"] = "whole_request"
    input_per_mtok: Money = Field(ge=0)
    output_per_mtok: Money = Field(ge=0)
    cache_read_per_mtok: Money | None = Field(default=None, ge=0)
    cache_write_5m_per_mtok: Money | None = Field(default=None, ge=0)
    cache_write_1h_per_mtok: Money | None = Field(default=None, ge=0)


class SeedPricing(_Strict):
    kind: Literal["api", "self_hosted"] = "api"
    currency: Literal["USD"] = "USD"
    input_per_mtok: Money | None = Field(default=None, ge=0)
    output_per_mtok: Money | None = Field(default=None, ge=0)
    cache_read_per_mtok: Money | None = Field(default=None, ge=0)
    cache_write_5m_per_mtok: Money | None = Field(default=None, ge=0)
    cache_write_1h_per_mtok: Money | None = Field(default=None, ge=0)
    derived: list[PriceName] = Field(default_factory=list)
    tiers: list[SeedTier] = Field(default_factory=list)
    batch_discount: Money | None = Field(default=None, ge=0, le=1)
    infra_cost_per_hour: Money | None = Field(default=None, ge=0)
    infra_cost_per_mtok: Money | None = Field(default=None, ge=0)
    source_url: str | None = None


class SeedProvider(_Strict):
    key: str
    kind: Literal["anthropic", "openai", "gemini", "openai_compatible"]
    name: str = Field(min_length=1, max_length=120)
    base_url: str | None = None


class SeedModel(_Strict):
    provider: str
    model_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    tier_eligibility: list[Tier] = Field(min_length=1)
    priority: int = Field(default=100, ge=0, le=10_000)
    enabled: bool = True
    max_input_tokens: int = Field(ge=1)
    max_output_tokens: int = Field(ge=1)
    requires_retention_days: int | None = Field(default=None, ge=1)
    effort_levels_allowed: list[str] = Field(default_factory=lambda: list(ALL_EFFORTS))
    capabilities: dict[str, Any] | None = None  # None: the adapter's known flags
    pricing: SeedPricing


class ModelSeed(_Strict):
    schema_version: Literal[1]
    providers: list[SeedProvider]
    models: list[SeedModel]


class RoutingSeed(_Strict):
    schema_version: Literal[1]
    name: str
    rules: PlatformRules


def load_model_seed(path: Path = MODELS_SEED) -> ModelSeed:
    seed = ModelSeed.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    keys = {p.key for p in seed.providers}
    for model in seed.models:
        if model.provider not in keys:
            msg = f"{model.model_id}: unknown provider {model.provider!r}"
            raise ValueError(msg)
    return seed


def load_routing_seed(path: Path = ROUTING_SEED) -> RoutingSeed:
    return RoutingSeed.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@dataclass
class SeedReport:
    providers_created: list[str] = field(default_factory=list)
    models_created: list[str] = field(default_factory=list)
    models_kept: list[str] = field(default_factory=list)
    routing_policy_created: bool = False


def _tier_json(tier: SeedTier) -> dict[str, Any]:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in tier.model_dump().items()}


def _row(model: SeedModel, provider: ModelProvider) -> dict[str, Any]:
    pricing = model.pricing
    caps = (
        validate_capabilities(model.capabilities)
        if model.capabilities is not None
        else capabilities_json(default_capabilities(provider.kind, model.model_id))
    )
    row: dict[str, Any] = {
        "id": uuid7(),
        "organization_id": None,
        "provider_id": provider.id,
        "model_id": model.model_id,
        "display_name": model.display_name,
        "tier_eligibility": list(model.tier_eligibility),
        "max_input_tokens": model.max_input_tokens,
        "max_output_tokens": model.max_output_tokens,
        "pricing_kind": pricing.kind,
        "pricing_status": "unverified",
        "price_derived": [price_column(name) for name in pricing.derived],
        "price_tiers": [_tier_json(t) for t in pricing.tiers],
        "batch_discount": pricing.batch_discount,
        "infra_cost_per_hour": pricing.infra_cost_per_hour,
        "infra_cost_per_mtok": pricing.infra_cost_per_mtok,
        "pricing_source_url": pricing.source_url,
        "capabilities": caps,
        "effort_levels_allowed": list(model.effort_levels_allowed),
        "requires_retention_days": model.requires_retention_days,
        "priority": model.priority,
        "enabled": model.enabled,
    }
    for name in PRICE_FIELDS:
        row[price_column(name)] = getattr(pricing, f"{name}_per_mtok")
    return row


async def apply_seed(
    session: AsyncSession,
    *,
    models: ModelSeed | None = None,
    routing: RoutingSeed | None = None,
) -> SeedReport:
    """Insert what is missing; runs in the caller's transaction (as ``aifp_system``)."""
    models = models or load_model_seed()
    routing = routing or load_routing_seed()
    report = SeedReport()

    providers: dict[str, ModelProvider] = {}
    for spec in models.providers:
        existing = await session.scalar(
            select(ModelProvider).where(
                ModelProvider.organization_id.is_(None), ModelProvider.name == spec.name
            )
        )
        if existing is None:
            existing = ModelProvider(
                id=uuid7(),
                organization_id=None,
                kind=spec.kind,
                name=spec.name,
                base_url=spec.base_url,
                status="active",
                config={},
            )
            session.add(existing)
            await session.flush()
            report.providers_created.append(spec.name)
        providers[spec.key] = existing

    for spec_model in models.models:
        provider = providers[spec_model.provider]
        inserted = await session.scalar(
            insert(ModelConfiguration)
            .values(**_row(spec_model, provider))
            .on_conflict_do_nothing(index_elements=["provider_id", "model_id"])
            .returning(ModelConfiguration.id)
        )
        target = report.models_created if inserted else report.models_kept
        target.append(spec_model.model_id)

    active = await session.scalar(
        select(RoutingPolicy.id).where(
            RoutingPolicy.organization_id.is_(None),
            RoutingPolicy.project_id.is_(None),
            RoutingPolicy.is_active,
        )
    )
    if active is None:
        session.add(
            RoutingPolicy(
                id=uuid7(),
                organization_id=None,
                project_id=None,
                name=routing.name,
                version=1,
                rules=routing.rules.model_dump(mode="json"),
                is_active=True,
                created_by=None,
            )
        )
        await session.flush()
        report.routing_policy_created = True
    return report
