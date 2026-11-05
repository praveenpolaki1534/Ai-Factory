"""Cost engine (06 §8.1-8.2). Money is ``Decimal``, quantized to 6 places (``numeric(12,6)``).

For one call with usage ``u`` on a model::

    prompt_tokens = u.input_tokens + u.cache_read_input_tokens + u.cache_write_input_tokens
    rates = the price tier selected by prompt_tokens, else the base rates
    cost = (u.input_tokens * input + u.cache_read * cache_read + u.cache_write_5m * write_5m
            + u.cache_write_1h * write_1h + u.output_tokens * output) / 1e6
    batch: cost * (1 - batch_discount)        # Anthropic: 50% off all tokens incl. cache

Long-prompt tiers use the conservative ``whole_request`` interpretation (the tier's rates apply to
the whole call) until marginal billing is confirmed at seeding (06 §8.2).

Self-hosted models (``kind="self_hosted"``) have no per-token API charge. With an operator-set
``infra_cost_per_mtok`` they are priced per token; without one the cost is ``None`` ("cost not
configured"), never zero: dashboards must not show such a model as free (06 §8.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from aifp.llm.types import Usage

MTOK = Decimal(1_000_000)
MONEY = Decimal("0.000001")
_ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Rates:
    """USD per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal = _ZERO
    cache_write_5m: Decimal = _ZERO
    cache_write_1h: Decimal = _ZERO


@dataclass(frozen=True, slots=True)
class PriceTier:
    above_prompt_tokens: int
    rates: Rates
    applies_to: Literal["whole_request"] = "whole_request"


@dataclass(frozen=True, slots=True)
class ModelPricing:
    base: Rates
    kind: Literal["api", "self_hosted"] = "api"
    tiers: tuple[PriceTier, ...] = ()
    batch_discount: Decimal = _ZERO
    infra_cost_per_mtok: Decimal | None = None  # self-hosted only

    def rates_for(self, prompt_tokens: int) -> Rates:
        """The highest tier whose threshold the prompt exceeds, else the base rates."""
        chosen = self.base
        for tier in sorted(self.tiers, key=lambda t: t.above_prompt_tokens):
            if prompt_tokens > tier.above_prompt_tokens:
                chosen = tier.rates
        return chosen


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def cost_usd(usage: Usage, pricing: ModelPricing, *, batch: bool = False) -> Decimal | None:
    """Cost of one call; ``None`` for a self-hosted model without a configured infra cost."""
    if pricing.kind == "self_hosted":
        if pricing.infra_cost_per_mtok is None:
            return None
        tokens = usage.prompt_tokens + usage.output_tokens
        return money(Decimal(tokens) * pricing.infra_cost_per_mtok / MTOK)
    rates = pricing.rates_for(usage.prompt_tokens)
    total = (
        Decimal(usage.input_tokens) * rates.input
        + Decimal(usage.cache_read_input_tokens) * rates.cache_read
        + Decimal(usage.cache_write_5m_tokens) * rates.cache_write_5m
        + Decimal(usage.cache_write_1h_tokens) * rates.cache_write_1h
        + Decimal(usage.output_tokens) * rates.output
    ) / MTOK
    if batch:
        total *= 1 - pricing.batch_discount
    return money(total)


def estimate_cost_usd(
    pricing: ModelPricing,
    *,
    est_input_tokens: int,
    max_tokens: int,
    cache_read_share: Decimal = _ZERO,
    batch: bool = False,
) -> Decimal | None:
    """Pre-call upper bound (06 §8.2, 07 §7.3): ``max_tokens`` is assumed as output.

    ``cache_read_share`` (0-1) is the expected share of input served from cache, taken from recent
    calls of the same role; the default 0 prices every input token at full rate.
    """
    if not _ZERO <= cache_read_share <= 1:
        msg = "cache_read_share must be between 0 and 1"
        raise ValueError(msg)
    cached = int((Decimal(est_input_tokens) * cache_read_share).to_integral_value())
    usage = Usage(
        input_tokens=est_input_tokens - cached,
        output_tokens=max_tokens,
        cache_read_input_tokens=cached,
    )
    return cost_usd(usage, pricing, batch=batch)
