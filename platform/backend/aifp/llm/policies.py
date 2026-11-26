"""Routing policies: versioned rules per scope (06 §9; 13 §2.22, §2.26).

Resolution order is project → organization → platform (05 §4.6); this slice serves the
platform and organization scopes. Every change writes a new version, deactivates the previous
one and is audited (``routing_policy.update``); ``agent_executions`` will store the version they
were routed under.

If the platform row is missing (``aifp seed`` not run yet), the shipped defaults in
``seed/routing.yaml`` are used, so routing never runs without a table.

Organization rules are checked against the registry before they are saved (422 otherwise):
models named in ``disabled_models`` or ``tier_models`` must be visible to the organization, and a
``tier_models`` entry must be eligible for that tier, enabled, and priced (verified or stale).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import FieldError, ProblemCode, problem
from aifp.core.ids import uuid7
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission
from aifp.iam.service import now_utc, require_org
from aifp.llm.models import ModelConfiguration, RoutingPolicy
from aifp.llm.registry import effective_pricing_status, require_platform_admin
from aifp.llm.routing_rules import EffectiveRules, OrgRules, PlatformRules, effective

ROUTING_SEED = Path(__file__).resolve().parent / "seed" / "routing.yaml"
ORG_POLICY_NAME = "Organization policy"


@cache
def shipped_platform_rules() -> PlatformRules:
    raw = yaml.safe_load(ROUTING_SEED.read_text(encoding="utf-8"))
    return PlatformRules.model_validate(raw["rules"])


@dataclass(frozen=True, slots=True)
class PolicyView:
    platform: PlatformRules
    platform_row: RoutingPolicy | None
    org_rules: OrgRules | None
    org_row: RoutingPolicy | None
    effective: EffectiveRules


def _scope(org_id: UUID | None) -> Any:
    return (
        RoutingPolicy.organization_id.is_(None)
        if org_id is None
        else RoutingPolicy.organization_id == org_id
    )


async def _active(session: AsyncSession, org_id: UUID | None) -> RoutingPolicy | None:
    policy: RoutingPolicy | None = await session.scalar(
        select(RoutingPolicy).where(
            _scope(org_id), RoutingPolicy.project_id.is_(None), RoutingPolicy.is_active
        )
    )
    return policy


async def platform_rules(session: AsyncSession) -> tuple[PlatformRules, RoutingPolicy | None]:
    row = await _active(session, None)
    shipped = shipped_platform_rules()
    if row is None:
        return shipped, None
    stored = PlatformRules.model_validate(row.rules)
    # A task type added since the row was seeded takes its shipped route, not the generic
    # fallback: the seed inserts a platform policy only when there is none.
    missing = {t: route for t, route in shipped.table.items() if t not in stored.table}
    if missing:
        stored = stored.model_copy(update={"table": {**stored.table, **missing}})
    return stored, row


async def org_policy(session: AsyncSession, *, user_id: UUID, org_id: UUID) -> PolicyView:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    return await _view(session, org_id)


async def _view(session: AsyncSession, org_id: UUID) -> PolicyView:
    platform, platform_row = await platform_rules(session)
    org_row = await _active(session, org_id)
    org_rules = OrgRules.model_validate(org_row.rules) if org_row else None
    return PolicyView(platform, platform_row, org_rules, org_row, effective(platform, org_rules))


async def effective_rules(session: AsyncSession, org_id: UUID) -> EffectiveRules:
    """The merged rules for routing (no permission check: the caller is the gateway)."""
    return (await _view(session, org_id)).effective


async def org_policy_versions(
    session: AsyncSession, *, user_id: UUID, org_id: UUID
) -> list[RoutingPolicy]:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_ROUTING)
    rows = await session.scalars(
        select(RoutingPolicy)
        .where(_scope(org_id), RoutingPolicy.project_id.is_(None))
        .order_by(RoutingPolicy.version.desc())
    )
    return list(rows)


async def _check_models(session: AsyncSession, org_id: UUID | None, rules: OrgRules) -> None:
    named = set(rules.disabled_models) | set(rules.tier_models.values())
    if not named:
        return
    visible: ColumnElement[bool] = ModelConfiguration.organization_id.is_(None)
    if org_id is not None:
        visible = or_(visible, ModelConfiguration.organization_id == org_id)
    rows = list(
        await session.scalars(
            select(ModelConfiguration).where(visible, ModelConfiguration.model_id.in_(named))
        )
    )
    known = {row.model_id for row in rows}
    errors: list[FieldError] = [
        FieldError(
            loc=("body", "rules", "disabled_models"),
            msg=f"Unknown model id {model_id!r}",
            type="unknown_model",
        )
        for model_id in rules.disabled_models
        if model_id not in known
    ]
    now = now_utc()
    for tier, model_id in rules.tier_models.items():
        loc = ("body", "rules", "tier_models", tier)
        candidates = [row for row in rows if row.model_id == model_id]
        if not candidates:
            errors.append(
                FieldError(loc=loc, msg=f"Unknown model id {model_id!r}", type="unknown_model")
            )
        elif not any(tier in row.tier_eligibility for row in candidates):
            errors.append(
                FieldError(
                    loc=loc, msg=f"{model_id} is not eligible for {tier}", type="tier_ineligible"
                )
            )
        elif not any(
            row.enabled and effective_pricing_status(row, now) != "unverified" for row in candidates
        ):
            errors.append(
                FieldError(
                    loc=loc,
                    msg=f"{model_id} is disabled or its pricing is unverified",
                    type="pricing_unverified",
                )
            )
    if errors:
        raise problem(ProblemCode.VALIDATION_FAILED, 422, errors=tuple(errors))


async def _next_version(session: AsyncSession, org_id: UUID | None) -> int:
    current = await session.scalar(
        select(func.max(RoutingPolicy.version)).where(
            _scope(org_id), RoutingPolicy.project_id.is_(None)
        )
    )
    return int(current or 0) + 1


async def _store(
    session: AsyncSession,
    *,
    org_id: UUID | None,
    user_id: UUID,
    name: str,
    rules: dict[str, Any],
    meta: RequestMeta,
) -> RoutingPolicy:
    version = await _next_version(session, org_id)
    await session.execute(
        update(RoutingPolicy)
        .where(_scope(org_id), RoutingPolicy.project_id.is_(None), RoutingPolicy.is_active)
        .values(is_active=False)
    )
    row = RoutingPolicy(
        id=uuid7(),
        organization_id=org_id,
        project_id=None,
        name=name,
        version=version,
        rules=rules,
        is_active=True,
        created_by=user_id,
    )
    session.add(row)
    await session.flush()
    await audit.record(
        session,
        action="routing_policy.update",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="routing_policy",
        target_id=row.id,
        details={"version": version, "scope": "organization" if org_id else "platform"},
    )
    await session.refresh(row)
    return row


async def put_org_policy(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    rules: OrgRules,
    meta: RequestMeta,
    expected_version: int | None = None,
) -> PolicyView:
    """Save a new version. ``expected_version`` (from If-Match) guards against lost updates."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_ROUTING)
    current = await _active(session, org_id)
    if expected_version is not None and (current.version if current else 0) != expected_version:
        raise problem(ProblemCode.PRECONDITION_FAILED, 412, "The policy changed since it was read")
    await _check_models(session, org_id, rules)
    await _store(
        session,
        org_id=org_id,
        user_id=user_id,
        name=ORG_POLICY_NAME,
        rules=rules.model_dump(mode="json", exclude_defaults=True),
        meta=meta,
    )
    return await _view(session, org_id)


async def put_platform_policy(
    session: AsyncSession, *, user_id: UUID, rules: PlatformRules, meta: RequestMeta
) -> tuple[PlatformRules, RoutingPolicy]:
    await require_platform_admin(session, user_id)
    await _check_models(
        session,
        None,
        OrgRules(tier_models=rules.tier_models, disabled_models=rules.disabled_models),
    )
    row = await _store(
        session,
        org_id=None,
        user_id=user_id,
        name="Platform default",
        rules=rules.model_dump(mode="json"),
        meta=meta,
    )
    return rules, row
