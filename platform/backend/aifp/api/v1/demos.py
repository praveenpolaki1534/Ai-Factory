"""Phase demos (:mod:`aifp.gates.e2e`): the end-to-end tests of a release's stories, recorded in a
browser when its build reaches the final checkpoint, or when a person records them again with a
``test`` run of the ``e2e`` suite.

- ``GET /projects/{id}/demos``: the recorded demos, newest first: per run, its release (if any),
  when and on which commit it was recorded, and every story's clip with its steps (captions),
  their screenshots and whether they passed (``project:view``).
- ``GET /projects/{id}/demos/{run_id}/files/{name}``: a clip (``video/webm``, with byte ranges
  so a player can seek) or a step's screenshot (``image/png``).
"""

from __future__ import annotations

import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from pydantic import Field
from sqlalchemy import text

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.v1.schemas import ResponseModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import not_found
from aifp.core.objectstore import ObjectStore
from aifp.gates import e2e
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require

router = APIRouter(tags=["demos"])
MAX_RUNS = 20
FILE_NAME = re.compile(r"^[0-9]{3}(?:-[0-9]{2})?\.(webm|png)$")
CHUNK = 2 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024 * 1024
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


class DemoStepOut(ResponseModel):
    text: str
    ok: bool | None = Field(description="True: passed; False: where the test failed")
    at_ms: int
    screenshot_url: str | None


class DemoClipOut(ResponseModel):
    story: str = Field(description="The user story's key (REQ-...) or name")
    title: str
    test: str | None
    status: Literal["pass", "fail", "error"]
    error: str | None
    duration_ms: int
    video_url: str | None
    screenshot_url: str | None = Field(description="Where a test without steps ended")
    steps: list[DemoStepOut]


class DemoOut(ResponseModel):
    run_id: UUID
    run_no: int
    run_kind: str
    release: int | None
    recorded_at: str | None
    commit: str | None
    status: str | None = Field(description="The gate's verdict on the recorded tests")
    passed: int
    failed: int
    clips: list[DemoClipOut]


class DemoListOut(ResponseModel):
    items: list[DemoOut]


def _url(project_id: UUID, run_id: UUID, name: Any) -> str | None:
    if not isinstance(name, str) or not FILE_NAME.match(name):
        return None
    return f"/api/v1/projects/{project_id}/demos/{run_id}/files/{name}"


def _demo(project_id: UUID, row: Any, manifest: dict[str, Any]) -> DemoOut:
    clips: list[DemoClipOut] = []
    for test in manifest.get("tests") or []:
        if not isinstance(test, dict):
            continue
        state = str(test.get("status") or "error")
        clips.append(
            DemoClipOut(
                story=str(test.get("story") or ""),
                title=str(test.get("title") or test.get("test") or ""),
                test=test.get("test") if isinstance(test.get("test"), str) else None,
                status=state if state in {"pass", "fail"} else "error",  # type: ignore[arg-type]
                error=str(test["error"])[:1500] if test.get("error") else None,
                duration_ms=int(test.get("duration_ms") or 0),
                video_url=_url(project_id, row.id, test.get("video")),
                screenshot_url=_url(project_id, row.id, test.get("shot")),
                steps=[
                    DemoStepOut(
                        text=str(s.get("text") or ""),
                        ok=s.get("ok") if isinstance(s.get("ok"), bool) else None,
                        at_ms=int(s.get("at_ms") or 0),
                        screenshot_url=_url(project_id, row.id, s.get("shot")),
                    )
                    for s in test.get("steps") or []
                    if isinstance(s, dict)
                ],
            )
        )
    release = row.release
    return DemoOut(
        run_id=row.id,
        run_no=row.run_no,
        run_kind=row.kind,
        release=int(release) if isinstance(release, int) else None,
        recorded_at=manifest.get("recorded_at"),
        commit=manifest.get("commit"),
        status=manifest.get("status"),
        passed=sum(1 for c in clips if c.status == "pass"),
        failed=sum(1 for c in clips if c.status != "pass"),
        clips=clips,
    )


@router.get("/projects/{project_id}/demos", response_model=DemoListOut)
async def list_demos(
    project_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> DemoListOut:
    store: ObjectStore = request.app.state.object_store
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        org_id = access.project.organization_id
        rows = (
            await db.execute(
                text(
                    "SELECT id, run_no, kind, (params -> 'release') AS release FROM execution_runs "
                    "WHERE project_id = :p AND kind IN ('build', 'test') "
                    "ORDER BY run_no DESC LIMIT :n"
                ),
                {"p": project_id, "n": MAX_RUNS},
            )
        ).all()
    items: list[DemoOut] = []
    for row in rows:
        manifest = await e2e.stored_demo(store, org_id, project_id, row.id)
        if manifest is not None:
            items.append(_demo(project_id, row, manifest))
    return DemoListOut(items=items)


@router.get(
    "/projects/{project_id}/demos/{run_id}/files/{name}",
    response_class=Response,
    responses={200: {"content": {"video/webm": {}, "image/png": {}}}, 206: {}},
)
async def get_demo_file(
    project_id: UUID,
    run_id: UUID,
    name: str,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
) -> Response:
    """A clip or a screenshot of a recorded demo; clips answer byte ranges."""
    found = FILE_NAME.match(name)
    if found is None:
        raise not_found()
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        known = await db.scalar(
            text("SELECT 1 FROM execution_runs WHERE id = :r AND project_id = :p"),
            {"r": run_id, "p": project_id},
        )
        org_id = access.project.organization_id
    if known is None:
        raise not_found()
    store: ObjectStore = request.app.state.object_store
    key = e2e.demo_key(org_id, project_id, run_id, name)
    if not await store.exists(key):
        raise not_found()
    media = "video/webm" if found.group(1) == "webm" else "image/png"
    # A recorded demo never changes; it is the tenant's, so it is cached privately only.
    headers = {
        "Cache-Control": "private, max-age=86400",
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": "bytes",
    }
    wanted = RANGE.match(request.headers.get("range", "").strip())
    if wanted is None:
        data, total = await store.read_range(key, 0, MAX_FILE_BYTES)
        return Response(content=data, media_type=media, headers=headers)
    _, total = await store.read_range(key, 0, 1)
    start_s, end_s = wanted.groups()
    if start_s == "":  # the last N bytes
        length = min(int(end_s or 0), total)
        start, end = total - length, total - 1
    else:
        start = int(start_s)
        end = min(int(end_s) if end_s else start + CHUNK - 1, total - 1)
    if start >= total or end < start:
        return Response(
            status_code=416,  # range not satisfiable
            headers={**headers, "Content-Range": f"bytes */{total}"},
        )
    data, _ = await store.read_range(key, start, end - start + 1)
    return Response(
        content=data,
        status_code=status.HTTP_206_PARTIAL_CONTENT,
        media_type=media,
        headers={**headers, "Content-Range": f"bytes {start}-{start + len(data) - 1}/{total}"},
    )


__all__ = ["router"]
