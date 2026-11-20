"""Change requests and merge conflicts resolved by follow-up tasks (04 §9.3, 08 §A15.3), end to end
with scripted agents and real git. No real model is called."""

from __future__ import annotations

import hashlib
import os
import subprocess
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.llm.types import LLMRequest
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    ToolTurn,
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)

ROUTES = "ROUTES = []\n"


def report(summary: str, files: list[str], status: str = "completed") -> tuple[str, dict[str, Any]]:
    return ("task.report", {"status": status, "summary": summary, "changed_files": files})


def patch(path: str, old_content: str, search: str, replace: str) -> tuple[str, dict[str, Any]]:
    return (
        "fs.apply_patch",
        {
            "path": path,
            "expected_sha256": hashlib.sha256(old_content.encode()).hexdigest(),
            "edits": [{"search": search, "replace": replace}],
        },
    )


def request_text(req: LLMRequest) -> str:
    return "\n".join(b.text or "" for b in (*req.system, *req.messages[0].content))


async def show(w: World, spec: str) -> str:
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, out, _ = await w.executor.workspace.git(repo, "show", spec)
    return out


async def dependencies(w: World, key: str) -> list[str]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT up.task_key FROM task_dependencies d "
        "JOIN execution_tasks t ON t.id = d.task_id "
        "JOIN execution_tasks up ON up.id = d.depends_on_task_id WHERE t.task_key = :k",
        {"k": key},
    )
    return [r[0] for r in rows]


async def test_change_request_follow_up_then_the_requester_resumes(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("api", owned_paths=["app/api/**"]),
        task("worker", owned_paths=["app/worker/**"], depends_on=["api"]),
    )
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()  # api completes; worker is dispatched

    request = {
        "target_paths": ["app/api/routes.py", ".git/config"],  # the .git path is dropped
        "reason": "The worker needs a jobs route.",
        "proposed_change": "Add 'jobs' to ROUTES.",
    }
    w.provider.turns = [[("task.request_change", request)]]
    assert await w.execute("worker") is Outcome.CHANGE_REQUEST
    worker = await w.task("worker")
    assert (worker.status, worker.wait_reason) == ("waiting", "change_request")
    [entry] = worker.spec["change_requests"]
    assert (entry["paths"], entry["follow_ups"], entry["owners"], entry["status"]) == (
        ["app/api/routes.py"], ["cr-worker-1"], ["api"], "open",
    )  # fmt: skip
    follow = await w.task("cr-worker-1")
    assert (follow.role, follow.task_type, follow.inserted_cause, follow.owned_paths) == (
        "backend_dev", "implement_backend", "change_request", ["app/api/routes.py"],
    )  # fmt: skip
    assert "Add 'jobs' to ROUTES." in follow.spec["goal"]
    assert await dependencies(w, "cr-worker-1") == ["api"]

    await w.tick()  # the follow-up is dispatched
    w.provider.turns = [
        [patch("app/api/routes.py", ROUTES, "ROUTES = []", "ROUTES = ['jobs']")],
        [report("Added the jobs route.", ["app/api/routes.py"])],
    ]
    assert await w.execute("cr-worker-1") is Outcome.REPORTED
    await w.tick()  # the follow-up merged: the worker resumes and is dispatched again
    worker = await w.task("worker")
    assert (worker.status, worker.attempt_count, worker.max_attempts) == ("running", 2, 4)
    assert worker.spec["change_requests"][0]["status"] == "merged"

    first_call = len(w.provider.requests)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/worker/jobs.py", "content": "JOBS = []\n"})],
        [report("Jobs worker.", ["app/worker/jobs.py"])],
    ]
    assert await w.execute("worker") is Outcome.REPORTED
    seen = request_text(w.provider.requests[first_call])
    assert "Your earlier change requests" in seen
    assert "app/api/routes.py: merged (follow-ups cr-worker-1)" in seen
    await w.tick()
    assert (await w.task("worker")).status == "completed"
    assert await show(w, "aif/run/1:app/api/routes.py") == "ROUTES = ['jobs']\n"


async def test_an_owner_that_waits_for_the_requester_is_not_waited_for(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("api", owned_paths=["app/api/**"]),
        task("client", owned_paths=["app/client/**"], depends_on=["api"]),
    )
    w.provider.turns = [change("app/client/config.py")]  # client waits for api: no cycle allowed
    assert await w.execute("api") is Outcome.CHANGE_REQUEST
    follow = await w.task("cr-api-1")
    assert follow.role == "backend_dev"  # still the owner's role
    assert await dependencies(w, "cr-api-1") == []
    await w.tick()
    assert (await w.task("cr-api-1")).status == "running"  # not stuck behind client
    assert (await w.task("client")).status == "pending"
    w.provider.turns = [
        [("fs.write_new", {"path": "app/client/config.py", "content": "W = 2\n"})],
        [report("Config.", ["app/client/config.py"])],
    ]
    assert await w.execute("cr-api-1") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "running"  # resumed


def change(*paths: str) -> ToolTurn:
    return [
        (
            "task.request_change",
            {"target_paths": list(paths), "reason": "Shared config.", "proposed_change": "W = 2"},
        )
    ]


async def set_column(w: World, key: str, assignment: str) -> None:
    await owner_sql(
        w.owner_url, f"UPDATE execution_tasks SET {assignment} WHERE task_key = :k", {"k": key}
    )


async def test_unowned_paths_go_to_an_integrator_and_bad_requests_fail(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("worker", owned_paths=["app/worker/**"]))
    w.provider.turns = [change(".git/config")]
    assert await w.execute("worker") is Outcome.FAILED
    worker = await w.task("worker")
    assert worker.status == "retrying"
    assert "change request not possible" in str(worker.last_error)

    await set_column(w, "worker", "retry_at = now()")
    await w.tick()  # the retry is due and dispatched
    w.provider.turns = [change("config/settings.toml")]
    assert await w.execute("worker") is Outcome.CHANGE_REQUEST
    follow = await w.task("cr-worker-1")
    assert (follow.role, follow.task_type, follow.gates) == ("integrator", "integrate", [])
    assert await dependencies(w, "cr-worker-1") == []

    # A follow-up that ends badly blocks the task that waits for it.
    await set_column(w, "cr-worker-1", "status = 'failed'")
    await w.tick()
    worker = await w.task("worker")
    assert (worker.status, worker.blocked_reason) == ("blocked", "follow_up_failed:cr-worker-1")


async def test_a_merge_conflict_is_resolved_by_an_integrator(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("items", gates=[]))
    run_tree = w.executor.workspace.run_worktree(w.org, w.project, 1)

    def meanwhile(_: LLMRequest) -> ToolTurn:
        # Another task merged the same new file while this attempt was running.
        (run_tree / "app").mkdir(exist_ok=True)
        (run_tree / "app" / "items.py").write_bytes(b"ITEMS = [2]\n")
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid"}  # fmt: skip
        for args in (["add", "--all"], ["commit", "--quiet", "-m", "other task"]):
            subprocess.run(["git", "-C", str(run_tree), *args], check=True, env=env)
        return [report("Items.", ["app/items.py"])]

    w.provider.turns = [
        [("fs.write_new", {"path": "app/items.py", "content": "ITEMS = [1]\n"})],
        meanwhile,
    ]
    assert await w.execute("items") is Outcome.REPORTED
    items = await w.task("items")
    assert (items.status, items.wait_reason) == ("waiting", "change_request")
    assert items.spec["change_requests"][0]["kind"] == "conflict"
    resolution = await w.task("resolve-items-a1")
    assert (resolution.role, resolution.inserted_cause, resolution.owned_paths) == (
        "integrator", "conflict_resolution", ["app/**", "app/items.py"],
    )  # fmt: skip
    assert "+ITEMS = [1]" in resolution.spec["goal"]

    await w.tick()  # dispatches the resolution
    w.provider.turns = [
        [patch("app/items.py", "ITEMS = [2]\n", "ITEMS = [2]", "ITEMS = [1, 2]")],
        [report("Kept both items.", ["app/items.py"])],
    ]
    assert await w.execute("resolve-items-a1") is Outcome.REPORTED
    await w.tick()  # the resolution merged: the original task completes with it
    items, resolution = await w.task("items"), await w.task("resolve-items-a1")
    assert (items.status, items.merged_commit) == ("completed", resolution.merged_commit)
    assert items.attempt_count == 1
    assert await show(w, "aif/run/1:app/items.py") == "ITEMS = [1, 2]\n"
    summary = await owner_sql(
        w.owner_url,
        "SELECT content FROM project_memory WHERE kind = 'execution_summary' AND is_current "
        "AND scope_key = :k",
        {"k": f"task:{items.id}"},
    )
    assert "### items: items" in summary[0][0]


def alembic_migration(revision: str, down: str) -> str:
    return f"revision = {revision!r}\ndown_revision = {down!r}\n"


async def test_two_migrations_on_the_same_parent_are_resolved_like_a_conflict(
    world: World,  # noqa: F811
) -> None:
    """Two parallel tasks each added migration 0007 on 0006: the run branch had two Alembic
    heads and a sprint's checkpoint failed twice on it. The second merge is undone instead, and
    an integrator re-parents its migration."""
    w = world
    await plan(
        w,
        task("tags", owned_paths=["migrations/versions/0007_tags.py"], gates=[]),
        task("notes", owned_paths=["migrations/versions/0007_notes.py"], gates=[]),
    )
    await w.executor.workspace.ensure_run_branch(w.org, w.project, 1)
    run_tree = w.executor.workspace.run_worktree(w.org, w.project, 1)
    (run_tree / "migrations" / "versions").mkdir(parents=True)
    (run_tree / "alembic.ini").write_text("[alembic]\nscript_location = migrations\n")
    (run_tree / "migrations" / "versions" / "0006_orders.py").write_text(
        "revision = '0006'\ndown_revision = None\n"
    )
    await w.executor.workspace.git(run_tree, "add", "--all")
    await w.executor.workspace.git(run_tree, "commit", "--quiet", "-m", "The schema so far")

    for key in ("tags", "notes"):
        path = f"migrations/versions/0007_{key}.py"
        w.provider.turns = [
            [("fs.write_new", {"path": path, "content": alembic_migration(f"0007_{key}", "0006")})],
            [report(key, [path])],
        ]
        assert await w.execute(key) is Outcome.REPORTED
    assert (await w.task("tags")).status == "completed"
    notes = await w.task("notes")
    assert (notes.status, notes.wait_reason) == ("waiting", "change_request")
    resolution = await w.task("resolve-notes-a1")
    goal = resolution.spec["goal"]
    assert "would break the database migrations" in goal
    assert "2 Alembic heads (0007_notes, 0007_tags)" in goal
    assert resolution.spec["conflict"]["paths"] == [
        "migrations/versions/0007_notes.py",
        "migrations/versions/0007_tags.py",
    ]
    assert not (run_tree / "migrations" / "versions" / "0007_notes.py").exists()
