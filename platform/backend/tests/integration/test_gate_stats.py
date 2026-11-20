"""Gate pass rates (E8.5, P8 slice 6): per gate type, first time and in all, by day, with the
false-pass count, over the projects the caller can see and the window. Real PostgreSQL through
the API."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from tests.integration.conftest import Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_run_views import owner

SHA = "7" * 40


async def gate(
    w: World, gate_type: str, status: str, attempt: int, *, days_ago: int = 0,
    metrics: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    """A task gate result; a judgement pass carries metrics (its evidence), any other non-not_run
    result an exec id (the table's own rule)."""
    judgement = gate_type in {"code_review", "security", "requirements_coverage"}
    execs = [] if judgement or status == "not_run" else [str(uuid4())]
    result = {"schema_version": 2, "gate_type": gate_type, "status": status,
              "blockers": [], "metrics": metrics or {}}  # fmt: skip
    await owner_sql(
        w.owner_url,
        "INSERT INTO quality_gate_results (id, organization_id, project_id, run_id, gate_type, "
        "scope, status, blocking, is_mandatory, result, evidence_exec_ids, commit_sha, attempt, "
        "created_at) VALUES (gen_random_uuid(), :o, :p, :r, :g, 'task', :s, true, true, "
        "CAST(:result AS jsonb), CAST(:execs AS uuid[]), :sha, :a, "
        "now() - make_interval(days => :d))",
        {"o": w.org, "p": w.project, "r": w.run_id, "g": gate_type, "s": status, "a": attempt,
         "result": json.dumps(result), "execs": execs, "sha": SHA, "d": days_ago},
    )  # fmt: skip


@pytest.mark.forges_passes  # one code_review pass without evidence, for SM-07
async def test_gate_pass_rates_per_gate_first_time_and_by_day(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    reviewed = {"findings": 0}
    await gate(w, "code_review", "pass", 1, metrics=reviewed)
    await gate(w, "code_review", "fail", 1)
    await gate(w, "code_review", "pass", 2, metrics=reviewed)  # after a debugging attempt
    await gate(w, "code_review", "pass", 1, days_ago=3)  # nothing behind it: a false pass
    await gate(w, "security", "warn", 1, metrics=reviewed)
    await gate(w, "compile", "fail", 1)
    await gate(w, "compile", "error", 2)
    await gate(w, "compile", "not_run", 1)
    await gate(w, "compile", "fail", 1, days_ago=10)  # outside a 7-day window

    stats_url = f"/api/v1/orgs/{w.org}/gate-stats"
    got = await owner(w).get(stats_url, params={"window": "7d"})
    assert got.status_code == 200, got.text
    stats = got.json()
    by_gate = {g["gate_type"]: g for g in stats["gates"]}
    review = by_gate["code_review"]
    assert (review["ran"], review["passed"], review["failed"]) == (4, 3, 1)
    assert review["pass_rate"] == 0.75
    assert (review["first_try_ran"], review["first_try_pass_rate"]) == (3, round(2 / 3, 4))
    assert (by_gate["security"]["warned"], by_gate["security"]["pass_rate"]) == (1, 1.0)
    compile_ = by_gate["compile"]
    assert (compile_["ran"], compile_["failed"], compile_["errored"], compile_["not_run"]) == (
        2, 1, 1, 1
    )  # fmt: skip
    assert compile_["pass_rate"] == 0.0
    assert (stats["ran"], stats["pass_rate"]) == (7, round(4 / 7, 4))
    assert stats["first_try_pass_rate"] == round(3 / 5, 4)
    assert [d["ran"] for d in stats["daily"]] == [1, 6]  # three days ago, today
    assert stats["false_passes"] == 1
    assert stats["projects"] == 1

    # A wider window takes the older result in.
    wide = (await owner(w).get(stats_url, params={"window": "30d"})).json()
    assert {g["gate_type"]: g["ran"] for g in wide["gates"]}["compile"] == 3

    # Only projects the caller can see: a member who is not on this private project sees none,
    # and another organization's caller gets nothing.
    member = await users.register("member@gatestats.test")
    await owner_sql(
        w.owner_url,
        "INSERT INTO organization_members (organization_id, user_id, role) VALUES (:o, :u, "
        "'member')",
        {"o": w.org, "u": member.id},
    )
    await owner_sql(
        w.owner_url, "UPDATE projects SET visibility = 'private' WHERE id = :p", {"p": w.project}
    )
    theirs = (await member.get(stats_url)).json()
    assert (theirs["projects"], theirs["gates"], theirs["false_passes"]) == (0, [], 0)
    hidden = await member.get(stats_url, params={"project_id": str(w.project)})
    assert hidden.status_code == 404
    stranger = await users.register("stranger@gatestats.test", "Elsewhere")
    assert (await stranger.get(stats_url)).status_code in {403, 404}
    one = await owner(w).get(stats_url, params={"project_id": str(w.project)})
    assert one.json()["ran"] == stats["ran"] + 1  # the 30-day default window
