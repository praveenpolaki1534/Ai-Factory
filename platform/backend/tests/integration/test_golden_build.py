"""The nightly golden build (aifp.orchestrator.golden) on PostgreSQL: the worker's maintenance
queues it at its hour, the job makes the golden project once and starts a build run whose plan
needs no approval, and a run's end is recorded: a failure as a ``golden.failed`` event, a success
with the delivered version's readiness score. No model is called: the build itself is the
orchestrator's, and the tests end its runs directly."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import approvals, golden, service
from aifp.scorecard import service as scorecards
from tests.integration.conftest import Users, make_settings, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)

Sessions = async_sessionmaker[AsyncSession]


def at_hour(hour: int) -> datetime:
    return datetime.now(UTC).astimezone().replace(hour=hour, minute=10, second=0, microsecond=0)


async def golden_jobs(owner_url: str) -> list[tuple[Any, ...]]:
    rows = await owner_sql(
        owner_url,
        "SELECT organization_id, payload, dedupe_key, status FROM jobs "
        "WHERE job_type = 'golden_build' ORDER BY id",
    )
    return [tuple(r) for r in rows]


async def golden_state(owner_url: str, project_id: UUID) -> dict[str, Any]:
    [row] = await owner_sql(
        owner_url, "SELECT settings -> 'golden' FROM projects WHERE id = :p", {"p": project_id}
    )
    value = row[0]
    state: dict[str, Any] = value if isinstance(value, dict) else json.loads(value)
    return state


async def events_of(owner_url: str, project_id: UUID) -> list[tuple[str, dict[str, Any]]]:
    rows = await owner_sql(
        owner_url,
        "SELECT type, payload FROM run_events WHERE project_id = :p AND type LIKE 'golden.%' "
        "ORDER BY id",
        {"p": project_id},
    )
    return [(r[0], r[1] if isinstance(r[1], dict) else json.loads(r[1])) for r in rows]


def job(org: UUID, day: str | None) -> Job:
    return Job(1, org, "default", "golden_build", {"day": day}, 1, 3, 0)


def context(sessions: Sessions) -> JobContext:
    # The scorecard is replaced in the test that scores; these only have to be there.
    return JobContext(
        app_sessions=sessions, services={"object_store": object(), "workspace": object()}
    )


async def test_the_maintenance_queues_the_job_at_its_hour_once(
    users: Users,
    db_urls: tuple[str, str],
    system_sessions: Sessions,  # noqa: F811
) -> None:
    user = await users.register("ops@golden.test", "Golden Ops")
    org = user.org_id
    settings = make_settings(
        db_urls[0],
        golden_build_enabled=True,
        golden_build_hour=3,
        golden_build_organization=str(org),
    )

    async def tick(when: datetime, config: Any = settings) -> int:
        async with system_sessions() as session, session.begin():
            return await golden.schedule(session, config, now=when)

    # Off, misnamed, or not yet the hour: nothing.
    assert (
        await tick(at_hour(3), make_settings(db_urls[0], golden_build_organization=str(org))) == 0
    )
    unknown = make_settings(
        db_urls[0], golden_build_enabled=True, golden_build_organization="no-such-org"
    )
    assert await tick(at_hour(3), unknown) == 0
    assert await tick(at_hour(2)) == 0
    assert await golden_jobs(db_urls[1]) == []
    # At the hour: one job for the night, kept once while it waits.
    assert await tick(at_hour(3)) == 1
    assert await tick(at_hour(4)) == 0
    [(job_org, payload, key, status)] = await golden_jobs(db_urls[1])
    assert (job_org, key, status) == (org, f"golden:{org}", "queued")
    assert payload == {"day": at_hour(3).date().isoformat()}
    # The organization can be named by its slug too.
    slug = user.org.get("slug")
    if slug:
        async with system_sessions() as session, session.begin():
            assert await golden.organization_id(session, str(slug)) == org


async def test_the_golden_project_is_made_once(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: Sessions,  # noqa: F811
) -> None:
    user = await users.register("once@golden.test", "Golden Once")
    org = user.org_id
    made = await asyncio.gather(*(golden.ensure_project(app_sessions, org) for _ in range(3)))
    assert len(set(made)) == 1
    assert await golden.ensure_project(app_sessions, org) == made[0]
    rows = await owner_sql(
        db_urls[1],
        "SELECT id, name, mode, visibility, tech_stack, settings FROM projects "
        "WHERE organization_id = :o",
        {"o": org},
    )
    [(project_id, name, mode, visibility, stack, project_settings)] = rows
    assert (project_id, name, mode, visibility) == (
        made[0],
        "Golden build",
        "build",
        "organization",
    )
    assert stack["frontend"]["framework"] == "react"
    assert project_settings["readiness"] == {"auto": False}
    assert project_settings["require_plan_approval"] is False
    assert project_settings["golden"]["runs"] == []
    # The organization's people see it in their project list.
    listed = await user.get("/api/v1/projects")
    assert [p["name"] for p in listed.json()["items"]] == ["Golden build"]


async def test_a_night_starts_a_build_and_its_end_is_recorded(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: Sessions,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_url = db_urls[1]
    user = await users.register("night@golden.test", "Golden Night")
    org = user.org_id
    # The organization asks for plan approval: the golden project's own rule wins, nobody waits.
    await owner_sql(
        owner_url,
        "UPDATE organizations SET settings = settings || '{\"require_plan_approval\": true}' "
        "WHERE id = :o",
        {"o": org},
    )
    night = "2026-11-20"
    await golden.golden_build(job(org, night), context(app_sessions))
    [project] = await owner_sql(
        owner_url, "SELECT id FROM projects WHERE organization_id = :o", {"o": org}
    )
    project_id = project[0]
    runs = await owner_sql(
        owner_url,
        "SELECT id, run_no, kind, trigger, status, params FROM execution_runs "
        "WHERE project_id = :p",
        {"p": project_id},
    )
    [(run_id, run_no, kind, trigger, status, params)] = runs
    assert (run_no, kind, trigger, status) == (1, "build", "system", "queued")
    assert params["prompt"] == golden.SPEC
    assert params["options"] == {"skip_plan_approval": True}
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        run = await service.get_run(s, project_id, run_id)
        assert not await approvals.plan_approval_required(s, run)
    # The same night again (a second delivery of the job): no second run.
    await golden.golden_build(job(org, night), context(app_sessions))
    assert len(await owner_sql(owner_url, "SELECT 1 FROM execution_runs")) == 1
    state = await golden_state(owner_url, project_id)
    assert state["last_day"] == night
    [entry] = state["runs"]
    assert (entry["status"], entry["run_no"], entry["day"]) == ("running", 1, night)
    assert golden.pending(state)

    # While it builds, a check records nothing.
    await golden.golden_build(job(org, None), context(app_sessions))
    assert (await golden_state(owner_url, project_id))["runs"][0]["status"] == "running"

    # It fails: recorded with the reason, and raised as an event on the project.
    await owner_sql(
        owner_url,
        "UPDATE execution_runs SET status = 'failed', failure_reason = 'internal_error', "
        'error = \'{"message": "the planner answered nothing"}\', completed_at = now() '
        "WHERE id = :r",
        {"r": run_id},
    )
    await golden.golden_build(job(org, None), context(app_sessions))
    state = await golden_state(owner_url, project_id)
    [entry] = state["runs"]
    assert entry["status"] == "failed"
    assert entry["reason"] == "failed: internal_error: the planner answered nothing"
    assert state["last_failed"]["run_no"] == 1
    assert not golden.pending(state)
    kinds = [kind for kind, _ in await events_of(owner_url, project_id)]
    assert kinds == ["golden.started", "golden.failed"]
    [(_, failed)] = [e for e in await events_of(owner_url, project_id) if e[0] == "golden.failed"]
    assert failed["reason"] == entry["reason"]

    # The next night it passes, and the delivered version's readiness score is recorded.
    scored: list[str] = []

    async def compute(_ws: Any, _store: Any, o: UUID, p: UUID, commit: str) -> dict[str, Any]:
        assert (o, p) == (org, project_id)
        scored.append(commit)
        return {"overall": 8.7}

    monkeypatch.setattr(scorecards, "compute", compute)
    next_night = (datetime.fromisoformat(night) + timedelta(days=1)).date().isoformat()
    await golden.golden_build(job(org, next_night), context(app_sessions))
    [second] = await owner_sql(
        owner_url, "SELECT id FROM execution_runs WHERE run_no = 2 AND project_id = :p",
        {"p": project_id},
    )  # fmt: skip
    version = uuid7()
    await owner_sql(
        owner_url,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha, run_id) VALUES (:v, :o, :p, 1, 'run_final', 'aif/cp/2/final', "
        ":sha, :r)",
        {"v": version, "o": org, "p": project_id, "sha": "c" * 40, "r": second[0]},
    )
    await owner_sql(
        owner_url,
        "UPDATE execution_runs SET status = 'completed', completed_at = now(), "
        "checkpoint_end_id = :v WHERE id = :r",
        {"v": version, "r": second[0]},
    )
    await golden.golden_build(job(org, None), context(app_sessions))
    state = await golden_state(owner_url, project_id)
    assert [r["status"] for r in state["runs"]] == ["failed", "passed"]
    assert state["runs"][1]["readiness_score"] == 8.7
    assert state["last_passed"]["score"] == 8.7
    assert scored == ["c" * 40]
    assert [kind for kind, _ in await events_of(owner_url, project_id)] == [
        "golden.started", "golden.failed", "golden.started", "golden.passed",
    ]  # fmt: skip


async def test_a_night_that_cannot_start_is_skipped_and_on_demand_runs_again(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: Sessions,  # noqa: F811
) -> None:
    owner_url = db_urls[1]
    user = await users.register("busy@golden.test", "Golden Busy")
    org = user.org_id
    first = await golden.nightly(app_sessions, org, day="2026-11-20", store=None, workspace=None)
    assert first["started"]["status"] == "running"
    # Asked again the same day (the manage command forces it): a run is still going on.
    again = await golden.nightly(
        app_sessions, org, day="2026-11-20", store=None, workspace=None, force=True
    )
    assert again["started"]["status"] == "skipped"
    assert "still active" in again["started"]["reason"]
    project_id = UUID(first["project_id"])
    assert [k for k, _ in await events_of(owner_url, project_id)] == [
        "golden.started",
        "golden.skipped",
    ]
    # Completed without a version: passed, with why there is no score.
    await owner_sql(
        owner_url,
        "UPDATE execution_runs SET status = 'completed', completed_at = now() "
        "WHERE project_id = :p",
        {"p": project_id},
    )
    done = await golden.nightly(app_sessions, org, day=None, store=None, workspace=None)
    [settled] = done["settled"]
    assert (settled["status"], settled["readiness_score"]) == ("passed", None)
    assert settled["score_note"] == "the run delivered no version to score"
