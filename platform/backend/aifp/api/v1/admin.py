"""/api/v1/admin: platform administration, registry and routing slice (13 §2.26).

Platform admins (``users.is_platform_admin``, re-read on each request) manage the platform
registry rows and the platform default routing policy, restore deleted organizations inside
their window (05 §11 step 4), and read the scheduled integrity checks (P8 slice 13). Browser
sessions only: API tokens never carry platform-admin rights. Same shapes as the organization
routes (13 §2.22).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Response
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, MetaDep, SessionPrincipalDep
from aifp.api.etag import etag_for
from aifp.api.v1.registry import (
    ModelOut,
    ModelPatch,
    VerifyPricingIn,
    model_changes,
    model_out,
    precondition,
    verify,
)
from aifp.api.v1.schemas import Page, Timestamp
from aifp.core.db import tenant_transaction
from aifp.iam import service as iam
from aifp.iam.service import now_utc
from aifp.llm import policies, registry
from aifp.llm.routing_rules import PlatformRules

router = APIRouter(prefix="/admin", tags=["admin"])


class PlatformPolicyOut(BaseModel):
    id: UUID | None
    version: int
    seeded: bool  # False: the shipped defaults, `aifp seed` has not stored them yet
    rules: PlatformRules
    updated_at: Timestamp | None
    updated_by: UUID | None


@router.get("/models", response_model=Page[ModelOut])
async def list_platform_models(db: DbDep, principal: SessionPrincipalDep) -> Page[ModelOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        views = await registry.list_platform_models(db, user_id=principal.user_id)
        now = now_utc()
        return Page(items=[model_out(v, now) for v in views])


@router.patch("/models/{model_config_id}", response_model=ModelOut)
async def update_platform_model(
    model_config_id: UUID,
    body: ModelPatch,
    response: Response,
    db: DbDep,
    principal: SessionPrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> ModelOut:
    changes: dict[str, Any] = model_changes(body)
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await registry.update_model(
            db,
            user_id=principal.user_id,
            org_id=None,
            model_config_id=model_config_id,
            changes=changes,
            meta=meta,
            precondition=precondition(if_match),
        )
        response.headers["ETag"] = etag_for(view.config.id, view.config.updated_at)
        return model_out(view)


@router.post("/models/{model_config_id}/verify-pricing", response_model=ModelOut)
async def verify_platform_pricing(
    model_config_id: UUID,
    body: VerifyPricingIn,
    db: DbDep,
    principal: SessionPrincipalDep,
    meta: MetaDep,
) -> ModelOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await verify(
            org_id=None,
            model_config_id=model_config_id,
            body=body,
            db=db,
            principal_user_id=principal.user_id,
            meta=meta,
        )
        return model_out(view)


@router.get("/routing-policy", response_model=PlatformPolicyOut)
async def get_platform_policy(db: DbDep, principal: SessionPrincipalDep) -> PlatformPolicyOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await registry.require_platform_admin(db, principal.user_id)
        rules, row = await policies.platform_rules(db)
        return PlatformPolicyOut(
            id=row.id if row else None,
            version=row.version if row else 0,
            seeded=row is not None,
            rules=rules,
            updated_at=row.created_at if row else None,
            updated_by=row.created_by if row else None,
        )


@router.put("/routing-policy", response_model=PlatformPolicyOut)
async def put_platform_policy(
    body: PlatformRules, db: DbDep, principal: SessionPrincipalDep, meta: MetaDep
) -> PlatformPolicyOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        rules, row = await policies.put_platform_policy(
            db, user_id=principal.user_id, rules=body, meta=meta
        )
        return PlatformPolicyOut(
            id=row.id,
            version=row.version,
            seeded=True,
            rules=rules,
            updated_at=row.created_at,
            updated_by=row.created_by,
        )


class DeletedOrgOut(BaseModel):
    id: UUID
    name: str
    slug: str
    deleted_at: Timestamp
    restorable_until: Timestamp


@router.get("/orgs/deleted", response_model=Page[DeletedOrgOut])
async def list_deleted_orgs(db: DbDep, principal: SessionPrincipalDep) -> Page[DeletedOrgOut]:
    """Deleted organizations still inside their 30-day restore window (05 §11 step 4)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        orgs = await iam.deleted_organizations(db, user_id=principal.user_id)
        items = []
        for org in orgs:
            assert org.deleted_at is not None
            items.append(
                DeletedOrgOut(
                    id=org.id,
                    name=org.name,
                    slug=org.slug,
                    deleted_at=org.deleted_at,
                    restorable_until=org.deleted_at + iam.ORG_RESTORE_WINDOW,
                )
            )
    return Page(items=items)


class RestoredOrgOut(BaseModel):
    id: UUID
    name: str
    slug: str


@router.post("/orgs/{org_id}/restore", response_model=RestoredOrgOut)
async def restore_org(
    org_id: UUID, db: DbDep, principal: SessionPrincipalDep, meta: MetaDep
) -> RestoredOrgOut:
    """Undo an organization's deletion inside its window; past it, ``404``."""
    async with tenant_transaction(db, user_id=principal.user_id):
        org = await iam.restore_organization(
            db, user_id=principal.user_id, org_id=org_id, meta=meta
        )
        return RestoredOrgOut(id=org.id, name=org.name, slug=org.slug)


class IntegrityCheckOut(BaseModel):
    kind: str
    status: str  # ok | findings | error
    summary: dict[str, Any]
    findings: list[dict[str, Any]]
    started_at: Timestamp
    finished_at: Timestamp


class IntegrityOut(BaseModel):
    items: list[IntegrityCheckOut]


@router.get("/integrity", response_model=IntegrityOut)
async def get_integrity(db: DbDep, principal: SessionPrincipalDep) -> IntegrityOut:
    """The latest run of each scheduled integrity check: the audit hash chains and the
    false-pass audit (``aifp.orchestrator.integrity``). Empty until the worker has run them."""
    async with tenant_transaction(db, user_id=principal.user_id):
        await registry.require_platform_admin(db, principal.user_id)
        rows = await db.execute(
            text(
                "SELECT DISTINCT ON (kind) kind, status, summary, findings, started_at, "
                "finished_at FROM integrity_checks ORDER BY kind, finished_at DESC"
            )
        )
        return IntegrityOut(
            items=[
                IntegrityCheckOut(
                    kind=r.kind,
                    status=r.status,
                    summary=dict(r.summary),
                    findings=list(r.findings),
                    started_at=r.started_at,
                    finished_at=r.finished_at,
                )
                for r in rows
            ]
        )
