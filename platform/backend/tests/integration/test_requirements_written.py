"""Two causes of a failed release build, fixed (a KEKA run: its requirements task wrote all 64
features of the PDF in one file, its answers ran past the output limit three times, each cut-off
``fs.write_new`` lost its content, ran anyway, and the repetition guard stopped the task):

- a tool call cut off by the output limit never runs; the agent is told why and how to split it;
- a release build's requirements are approved: the platform writes ``docs/requirements.md`` from
  the scope, without a model, for any ``extract_requirements`` task of the run.

Scripted agents; no model is called."""

from __future__ import annotations

import dataclasses
import json
from typing import Any
from uuid import UUID

from aifp.agents.runtime import Outcome
from aifp.agents.scope import parse
from aifp.core.db import tenant_transaction
from aifp.llm.types import LLMRequest, LLMResponse, StopReason
from aifp.requirements import scope
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)
from tests.integration.test_followups import report
from tests.integration.test_gates_runtime import gates_on
from tests.integration.test_scope import ANSWER

DOC = "# Requirements\n\n- FR-1 Courses are listed.\n"


def cut_off(w: World, call_numbers: set[int]) -> None:
    """The provider's answers with these numbers stop at the output limit."""
    provider = w.provider
    original = provider.call

    async def call(req: LLMRequest) -> LLMResponse:
        response = await original(req)
        if provider.calls in call_numbers:
            return dataclasses.replace(response, stop_reason=StopReason.MAX_TOKENS)
        return response

    provider.call = call  # type: ignore[method-assign]


async def test_a_call_cut_off_by_the_output_limit_never_runs(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("notes", owned_paths=["docs/**"], role="documentation",
                       task_type="generate_docs"))  # fmt: skip
    cut_off(w, {1})
    w.provider.turns = [
        # Cut off: the content never arrived.
        [("fs.write_new", {"path": "docs/requirements.md"})],
        [("fs.write_new", {"path": "docs/requirements.md", "content": DOC})],
        [report("The requirements, in a smaller file.", ["docs/requirements.md"])],
    ]
    assert await w.execute("notes") is Outcome.REPORTED
    told = await owner_sql(
        w.owner_url,
        "SELECT tool_name, content->>'error', content->>'message' FROM agent_messages "
        "WHERE type = 'tool_result' AND is_error ORDER BY seq",
    )
    assert [(r[0], r[1]) for r in told] == [("fs.write_new", "output_truncated")]
    assert "split it into several smaller files" in told[0][2]
    # The cut-off call was answered without running: no schema error, no repetition.
    second = w.provider.requests[1].messages[-1].content[0]
    assert second.is_error
    assert "output_truncated" in (second.text or json.dumps(second.data or {}))


async def approve_release_one(w: World, app_sessions: Any) -> None:  # noqa: F811
    assert w.user is not None
    base = f"/api/v1/projects/{w.project}/scope"
    started = (await w.user.post(f"{base}/propose")).json()
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await scope.store(
            s, organization_id=w.org, project_id=w.project, scope_id=UUID(started["id"]),
            proposal=parse(ANSWER, {}), cost_usd=0.1,
        )  # fmt: skip
    items = (await w.user.get(base)).json()["items"]
    choices = [{"id": i["id"], "selected": True, "release_no": 1} for i in items]
    approved = await w.user.post(f"{base}/{started['id']}/approve", json={"items": choices})
    assert approved.status_code == 200, approved.text
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET params = params || CAST(:p AS jsonb) WHERE id = :r",
        {"p": json.dumps({"release": 1}), "r": w.run_id},
    )


async def test_a_release_builds_requirements_are_written_by_the_platform(
    world: World,  # noqa: F811
    app_sessions: Any,  # noqa: F811
) -> None:
    w = world
    gates_on(w)
    await approve_release_one(w, app_sessions)
    # The planner's own extraction task (planned before the platform wrote them, or re-planned):
    # it never reaches a model in a release build.
    await plan(
        w,
        task(
            "reqs", role="requirements_analyst", task_type="extract_requirements",
            owned_paths=["docs/requirements/**"],
            # As a re-plan gave it: the run's coverage, which one task cannot satisfy.
            gates=["requirements_coverage"],
        ),
    )  # fmt: skip
    assert await w.execute("reqs") is Outcome.REPORTED
    assert not w.provider.requests  # no model call at all
    reqs = await w.task("reqs")
    assert reqs.status == "completed", reqs.last_error
    [gate] = await owner_sql(
        w.owner_url,
        "SELECT status, result->>'reason' FROM quality_gate_results "
        "WHERE gate_type = 'requirements_coverage'",
    )
    assert gate[0] == "warn"
    assert "checked at the run's checkpoints" in gate[1]
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, written, _ = await w.executor.workspace.git(repo, "show", "aif/run/1:docs/requirements.md")
    assert written.startswith("# Requirements: Shop, Phase 1 (MVP)")
    assert "#### REQ-0001 Create a course" in written
    assert "- **AC-0001.1** It is listed" in written
    assert "| REQ-0001 Create a course | Courses | AC-0001.1, AC-0001.2 |" in written
    assert "Roles: Instructor, Administrator" in written


async def test_a_task_that_used_its_change_requests_reports_instead_of_failing(
    world: World,  # noqa: F811
) -> None:
    """A review that found something new after every fix asked for a fourth change: the request
    is refused while the agent can still act, and it reports what is left."""
    w = world
    await plan(w, task("review", owned_paths=["docs/**"], role="documentation",
                       task_type="generate_docs"))  # fmt: skip
    used = [{"kind": "change", "paths": ["app/x.py"], "status": "done"}] * 3
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET spec = spec || CAST(:s AS jsonb) WHERE task_key = 'review'",
        {"s": json.dumps({"change_requests": used})},
    )
    ask = {"target_paths": ["app/main.py"], "reason": "Headers.", "proposed_change": "Add them."}
    w.provider.turns = [
        [("task.request_change", ask)],
        [report("Reviewed; one finding left for the owners (blockers).", [])],
    ]
    assert await w.execute("review") is Outcome.REPORTED
    told = await owner_sql(
        w.owner_url,
        "SELECT content->>'error' FROM agent_messages WHERE type = 'tool_result' AND is_error",
    )
    assert [r[0] for r in told] == ["change_requests_used"]
    assert (await w.task("review")).status == "completed"
