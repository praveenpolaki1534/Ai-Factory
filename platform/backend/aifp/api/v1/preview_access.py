"""Opening a preview from a browser (13 §2.18, 09 SC-35, 08 §D3).

- ``POST /projects/{project_id}/preview/{preview_id}/url`` (``project:view_preview``): a fresh
  exchange URL on the preview's own host,
  ``<scheme>://<preview id>[--<service>].<preview domain>/__aifp/auth?t=<token>``. The token is
  an Ed25519-signed JWS that lives ``AIFP_PREVIEW_TOKEN_TTL_S`` seconds; the preview gateway
  exchanges it once for a cookie on that host and redirects to ``/``, or to ``next`` when the URL
  names one: a preview with no frontend opens on its backend's API docs (FastAPI ``/docs``)
  instead of a ``404`` at ``/``. ``409
  preview_not_running`` unless the preview is ready. Served when ``AIFP_PREVIEW_SIGNING_KEY`` is
  set.
- ``GET /internal/preview-routes/{preview_id}`` (not under ``/api/v1``): where the gateway sends
  a preview's requests. Signed with the worker/runner request scheme (09 SC-18) using
  ``AIFP_SANDBOX_RUNNER_HMAC_SECRET``; anything else is ``401``. Served only in local and ci,
  where there is no sandbox-runner: in production the gateway asks the runner and never
  reaches the api (12 §4).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep, SettingsDep
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, not_found, problem
from aifp.iam.policy import ProjectPermission
from aifp.preview import service, tokens
from aifp.projects.service import load_access, require

router = APIRouter(tags=["preview"])
internal_router = APIRouter(include_in_schema=False)

_PREVIEW_ID = re.compile(r"^([a-z2-7]{26})(?:--(backend|frontend))?$")
SKEW_S = 60
_seen: dict[str, float] = {}  # nonces of route lookups, until they could no longer be replayed


class PreviewUrlOut(BaseModel):
    url: str
    expires_in: int


@router.post("/projects/{project_id}/preview/{preview_id}/url", response_model=PreviewUrlOut)
async def preview_url(
    project_id: UUID, preview_id: str, db: DbDep, principal: PrincipalDep, settings: SettingsDep
) -> PreviewUrlOut:
    match = _PREVIEW_ID.fullmatch(preview_id)
    if match is None or settings.preview_signing_key is None:
        raise not_found()
    public_id, wanted = match.group(1), match.group(2)
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW_PREVIEW)
        preview = await service.current(db, project_id)
    if preview is None or preview.public_id != public_id:
        raise not_found()
    names = {str(s.get("name")) for s in preview.services if s.get("status") == "ready"}
    if preview.status != "ready" or (wanted is not None and wanted not in names):
        raise conflict("The preview is not running", ProblemCode.PREVIEW_NOT_RUNNING)
    token = tokens.issue(
        tokens.load_key(settings.preview_signing_key.get_secret_value()),
        preview_id=public_id,
        project_id=project_id,
        org_id=access.project.organization_id,
        user_id=principal.user_id,
        ttl_s=settings.preview_token_ttl_s,
    )
    # A frontend with a backend opens on the preview's own host, where `/api` goes to the backend
    # and the rest to the frontend. On `<id>--frontend` everything goes to the frontend, and the
    # application's API calls (to the preview's origin, VITE_API_URL) would be cross-site calls
    # without the gateway's cookie: "the API could not be reached".
    label = _host_label(public_id, wanted, names)
    host = f"{label}.{settings.preview_domain}"
    landing = _landing(preview.services, wanted)
    after = "" if landing == "/" else f"&next={quote(landing, safe='/')}"
    return PreviewUrlOut(
        url=f"{settings.preview_scheme}://{host}/__aifp/auth?t={token}{after}",
        expires_in=settings.preview_token_ttl_s,
    )


def _host_label(public_id: str, wanted: str | None, ready: set[str]) -> str:
    """The host label a link opens on: the preview's own for a frontend that has a backend (see
    :func:`preview_url`), else the one that was asked for."""
    if wanted is None or (wanted == "frontend" and "backend" in ready):
        return public_id
    return f"{public_id}--{wanted}"


def _landing(services: list[dict[str, Any]], wanted: str | None) -> str:
    """Where the browser lands after the exchange: ``/``, except for a backend with nothing in
    front of it (no ready frontend, or the backend's own host), which opens on its API docs when
    its adapter has them; FastAPI answers ``/`` with ``404``."""
    ready = {str(s.get("name")): s for s in services if s.get("status") == "ready"}
    if wanted == "frontend" or (wanted is None and "frontend" in ready):
        return "/"
    docs = (ready.get("backend") or {}).get("docs_path")
    if isinstance(docs, str) and docs.startswith("/") and not docs.startswith("//"):
        return docs
    return "/"


def _authentic(request: Request, secret: str, now: float) -> bool:
    """The gateway's signature over ``ts \\n nonce \\n METHOD \\n path \\n sha256(body)``, as the
    worker signs its requests to the sandbox-runner; each nonce is accepted once."""
    headers = request.headers
    timestamp = headers.get("x-aifp-timestamp", "")
    nonce = headers.get("x-aifp-nonce", "")
    if not timestamp.isdigit() or abs(now - int(timestamp)) > SKEW_S:
        return False
    if len(nonce) != 32 or any(c not in "0123456789abcdef" for c in nonce):
        return False
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    message = "\n".join(
        [timestamp, nonce, request.method.upper(), path, hashlib.sha256(b"").hexdigest()]
    )
    expected = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, headers.get("x-aifp-signature", "")):
        return False
    for old in [n for n, until in _seen.items() if until <= now]:
        del _seen[old]
    if nonce in _seen:
        return False
    _seen[nonce] = now + 2 * SKEW_S
    return True


@internal_router.get("/internal/preview-routes/{preview_id}")
async def preview_routes(
    preview_id: str, request: Request, db: DbDep, settings: SettingsDep
) -> dict[str, Any]:
    secret = settings.sandbox_runner_hmac_secret
    if secret is None or not _authentic(request, secret.get_secret_value(), time.time()):
        raise problem(ProblemCode.UNAUTHENTICATED, 401, "The request is not signed")
    if _PREVIEW_ID.fullmatch(preview_id) is None or "--" in preview_id:
        raise not_found()
    async with db.begin():
        row = (
            await db.execute(text("SELECT * FROM aifp_preview_route(:id)"), {"id": preview_id})
        ).one_or_none()
    if row is None:
        raise not_found()
    expires: datetime = row.expires_at
    return {
        "preview_id": preview_id,
        "status": row.status,
        "routes": row.routes,
        # Where each service listens, for its own host name (`<preview id>--<service>`).
        "services": [
            {"name": s.get("name"), "host": "127.0.0.1", "port": s.get("port")}
            for s in row.services
            if s.get("status") == "ready" and not s.get("ref")
        ],
        "token_hash": bytes(row.token_hash).hex(),
        "expires_at": expires.isoformat(),
    }
