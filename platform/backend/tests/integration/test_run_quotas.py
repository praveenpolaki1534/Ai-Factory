"""SC-21's run quotas (09 §7.6, FR-SEC-12, P8 slice 2): the runs a person starts are bounded per
organisation (active at once) and per project (started in the last hour), refused with ``429
quota_exceeded``, the reason and when to try again; a run the platform starts itself is never
refused. Real PostgreSQL through the API."""

from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.settings import get_settings
from aifp.orchestrator import service
from tests.integration.conftest import ApiUser, Users, owner_sql
from tests.integration.test_budget_gateway import app_sessions  # noqa: F401 - fixture


async def project(user: ApiUser, name: str) -> UUID:
    made = await user.post("/api/v1/projects", json={"name": name, "mode": "build"})
    assert made.status_code == 201, made.text
    return UUID(made.json()["id"])


async def end_runs(owner_url: str, project_id: UUID) -> None:
    await owner_sql(
        owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() "
        "WHERE project_id = :p",
        {"p": project_id},
    )


async def start(user: ApiUser, project_id: UUID) -> httpx.Response:
    return await user.post(
        f"/api/v1/projects/{project_id}/analyze", json={"prompt": "A notes app with tags."}
    )


@pytest.fixture(autouse=True)
def fresh_settings() -> Iterator[None]:
    """The limits this test sets must not outlive it (``get_settings`` is cached)."""
    yield
    get_settings.cache_clear()


async def test_runs_a_person_starts_are_bounded(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811 - fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIFP_ORG_MAX_CONCURRENT_RUNS", "3")
    monkeypatch.setenv("AIFP_PROJECT_RUN_STARTS_PER_HOUR", "2")
    get_settings.cache_clear()  # the settings are cached: read the limits above
    user = await users.register("quota@runs.test", "Quota Co")
    projects = [await project(user, f"P{n}") for n in range(5)]

    # Three runs active at once in the organisation, then the fourth project is refused.
    for p in projects[:3]:
        started = await start(user, p)
        assert started.status_code == 202, started.text
    refused = await start(user, projects[3])
    assert refused.status_code == 429, refused.text
    body = refused.json()
    assert body["code"] == "quota_exceeded"
    assert "already has 3 active runs (the limit is 3)" in body["detail"]
    assert body["context"] == {"quota": "concurrent_runs", "active": 3, "limit": 3}
    assert refused.headers["Retry-After"] == "60"

    # A run the platform starts itself (a readiness fix, say) is never refused by a quota.
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        own = await service.create_run(
            s, organization_id=user.org_id, project_id=projects[4], kind="analyze",
            params={}, trigger="system",
        )  # fmt: skip
    assert own.run_no == 1

    # One ends: the organisation has room again.
    await end_runs(db_urls[1], projects[0])
    await end_runs(db_urls[1], projects[4])
    again = await start(user, projects[0])
    assert again.status_code == 202, again.text

    # Starts per project per hour count every run started, ended or not: the third is refused.
    await end_runs(db_urls[1], projects[0])
    third = await start(user, projects[0])
    assert third.status_code == 429, third.text
    assert third.json()["context"] == {"quota": "run_starts_per_hour", "started": 2, "limit": 2}
    assert "started 2 runs in the last hour (the limit is 2)" in third.json()["detail"]
    assert 1 <= int(third.headers["Retry-After"]) <= 3600
