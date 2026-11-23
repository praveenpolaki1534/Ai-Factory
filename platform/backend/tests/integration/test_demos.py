"""Phase demos (aifp.api.v1.demos): a release's stories recorded in a browser, listed with their
clips, steps and screenshots, and played back with byte ranges. The recording itself is the
``e2e_tests`` gate's (aifp.gates.e2e); here the stored demo is written directly."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.gates import e2e
from aifp.orchestrator import service
from tests.integration.conftest import OBJECT_ROOT, Users
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)

CLIP = bytes(range(256)) * 40  # 10 240 bytes standing in for a video


async def test_a_recorded_phase_demo_is_listed_and_played_back(
    users: Users,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    tmp_path: Path,
) -> None:
    user, project = await org_with_project(users, "demo@product.test")
    base = f"/api/v1/projects/{project}/demos"
    assert (await user.get(base)).json() == {"items": []}

    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        run = await service.create_run(
            s, organization_id=user.org_id, project_id=project, kind="build", params={"release": 1}
        )
        run_id, run_no = run.id, run.run_no
    (tmp_path / "001.webm").write_bytes(CLIP)
    (tmp_path / "001-01.png").write_bytes(b"\x89PNG one")
    (tmp_path / "001-02.png").write_bytes(b"\x89PNG two")
    results: list[dict[str, Any]] = [
        {
            "file": "e2e/test_req_0001.py",
            "test": "test_sign_in",
            "story": "REQ-0001",
            "title": "REQ-0001 Sign in",
            "status": "pass",
            "error": None,
            "steps": [
                {"text": "AC-0001.1 The form asks", "ok": True, "at_ms": 5, "shot": "001-01.png"},
                {"text": "AC-0001.2 In the app", "ok": True, "at_ms": 900, "shot": "001-02.png"},
            ],
            "video": "001.webm",
            "duration_ms": 2100,
        },
        {
            "file": "e2e/test_req_0002.py",
            "test": "test_orders",
            "story": "REQ-0002",
            "title": "REQ-0002 Orders",
            "status": "fail",
            "error": "TimeoutError: waiting for get_by_role('button', name='Place order')",
            "steps": [],
            "duration_ms": 10000,
        },
    ]
    await e2e.store_demo(
        LocalObjectStore(OBJECT_ROOT),
        user.org_id,
        project,
        run_id,
        tmp_path,
        results,
        {"commit": "abc123", "status": "fail", "recorded_at": "2026-11-19T10:00:00+00:00"},
    )

    [demo] = (await user.get(base)).json()["items"]
    assert (demo["run_no"], demo["release"], demo["commit"]) == (run_no, 1, "abc123")
    assert (demo["passed"], demo["failed"]) == (1, 1)
    sign_in, orders = demo["clips"]
    files = f"{base}/{run_id}/files"
    assert sign_in["video_url"] == f"{files}/001.webm"
    assert [s["screenshot_url"] for s in sign_in["steps"]] == [
        f"{files}/001-01.png",
        f"{files}/001-02.png",
    ]
    assert (orders["status"], orders["video_url"]) == ("fail", None)
    assert orders["error"].startswith("TimeoutError")

    whole = await user.get(sign_in["video_url"])
    assert whole.status_code == 200
    assert whole.headers["content-type"] == "video/webm"
    assert whole.headers["accept-ranges"] == "bytes"
    assert whole.content == CLIP
    part = await user.get(sign_in["video_url"], headers={"Range": "bytes=100-199"})
    assert part.status_code == 206
    assert part.headers["content-range"] == f"bytes 100-199/{len(CLIP)}"
    assert part.content == CLIP[100:200]
    tail = await user.get(sign_in["video_url"], headers={"Range": "bytes=-10"})
    assert tail.content == CLIP[-10:]
    beyond = await user.get(sign_in["video_url"], headers={"Range": f"bytes={len(CLIP)}-"})
    assert beyond.status_code == 416
    shot = await user.get(sign_in["steps"][0]["screenshot_url"])
    assert (shot.status_code, shot.headers["content-type"]) == (200, "image/png")

    # Only the recorded files of a run of this project.
    assert (await user.get(f"{files}/results.json")).status_code == 404
    assert (await user.get(f"{files}/009.webm")).status_code == 404
    other_user, other = await org_with_project(users, "other-demo@product.test")
    stranger = await other_user.get(f"/api/v1/projects/{other}/demos/{run_id}/files/001.webm")
    assert stranger.status_code == 404
    outsider = await other_user.get(sign_in["video_url"])
    assert outsider.status_code in {403, 404}
    assert isinstance(UUID(demo["run_id"]), UUID)
