"""Pushing an extend project's feature back to its Git repository (17 §5.4, E4): the api checks
who asks and for which run, and seals the token into the job; the worker turns the change since
the import into a patch and runs the real push script, here against a local upstream repository
standing in for the provider (no network in tests), which gets a new branch and nothing else.
Real git, PostgreSQL and object store."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.objectstore import LocalObjectStore
from aifp.core.sealing import keyring_from_pems
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.sandbox.client import ExecResult
from aifp.sources import git
from aifp.sources.push import INTEGRATION_STATUS_JOB, PUSH_JOB, source_push
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, Users, add_org_member, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)
from tests.integration.test_git_import import TOKEN, FakeImporter, git_users  # noqa: F401

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
REPO_URL = "https://github.com/acme/notes.git"
FEATURE = "Add a pinned flag to notes\nwith an endpoint to pin a note."
SH = shutil.which("sh")


def run_git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "user.name=Upstream",
         "-c", "user.email=upstream@example.test", *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return done.stdout.strip()


class FakePusher:
    """The runner's import_exec, running the real push script on the host: ``/workspace`` is the
    push's work directory and the provider's URL is the local upstream repository."""

    egress = True

    def __init__(self, upstream: Path) -> None:
        self.upstream = upstream
        self.calls: list[dict[str, Any]] = []

    async def import_exec(
        self, workdir: Path, argv: list[str], *, stdin: str | None, timeout_s: int
    ) -> ExecResult:
        self.calls.append({"argv": argv, "stdin": stdin, "timeout": timeout_s,
                           "patch": (workdir / "change.patch").read_text("utf-8"),
                           "message": (workdir / "message.txt").read_text("utf-8")})  # fmt: skip
        script = (
            argv[2]
            .replace("/tmp/aifp-git", (workdir / "home").as_posix())
            .replace("/workspace", workdir.as_posix())
            .replace("protocol.https.allow=always", "protocol.file.allow=always")
        )
        args = list(argv[3:])
        args[2] = self.upstream.as_posix()  # $2: the repository's URL
        assert SH is not None
        process = await asyncio.create_subprocess_exec(
            SH, "-c", script, *args,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, err = await process.communicate((stdin or "").encode())
        return ExecResult(
            status="exited",
            exit_code=process.returncode or 0,
            stdout=out.decode("utf-8", "replace"),
            stderr=err.decode("utf-8", "replace"),
            duration_ms=1,
        )


@pytest.mark.skipif(SH is None, reason="the push script needs a POSIX shell")
async def test_a_completed_feature_is_pushed_to_a_new_branch(
    git_users: tuple[Users, str],  # noqa: F811 - fixture
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    users, private_pem = git_users
    owner = db_urls[1]

    async def public(host: str) -> list[str]:
        return ["140.82.112.3"]

    monkeypatch.setattr(git, "check_resolution", public)  # no DNS in tests

    # The provider's repository: the application at the commit it is imported from.
    upstream = tmp_path / "upstream"
    shutil.copytree(FIXTURES / "fastapi-mini", upstream)
    run_git(upstream, "init", "--quiet", "--initial-branch=main")
    run_git(upstream, "add", "--all")
    run_git(upstream, "commit", "--quiet", "-m", "The application")
    upstream_sha = run_git(upstream, "rev-parse", "HEAD")

    user = await users.register("push@extend.test", "Push Co")
    created = await user.post("/api/v1/projects", json={"name": "Notes", "mode": "extend"})
    project = UUID(created.json()["id"])
    base = f"/api/v1/projects/{project}"
    accepted = await user.post(f"{base}/repository", json={"url": REPO_URL, "ref": "main"})
    assert accepted.status_code == 202, accepted.text
    [(import_job, import_payload)] = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE job_type = :t", {"t": IMPORT_JOB}
    )
    users.app.state.workspace = workspace
    importer = FakeImporter(
        "fastapi-mini",
        ExecResult(status="exited", exit_code=0, stdout=f"{upstream_sha}\n", stderr="",
                   duration_ms=1),
    )  # fmt: skip
    ctx = JobContext(
        app_sessions=app_sessions,
        system_sessions=system_sessions,
        services={
            "workspace": workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            "sandboxes": SimpleNamespace(client=importer),
            "keyring": keyring_from_pems(private_pem, 1),
        },
    )
    await source_import(
        Job(import_job, user.org_id, "ingestion", IMPORT_JOB, import_payload, 0, 3, 0), ctx
    )
    [(baseline_sha,)] = await owner_sql(
        owner,
        "SELECT v.commit_sha FROM project_sources s JOIN project_versions v "
        "ON v.id = s.baseline_version_id WHERE s.project_id = :p",
        {"p": project},
    )

    # The feature, delivered on the platform's repository: a change to the application and the
    # platform's own context beside it.
    started = await user.post(f"{base}/features", json={"description": FEATURE})
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    push_url = f"{base}/runs/{run_id}/push"
    body = {"token": TOKEN}
    early = await user.post(push_url, json=body)
    assert early.status_code == 409, early.text  # not completed yet
    assert "completed feature run" in early.json()["detail"]

    repo = workspace.repo_dir(user.org_id, project)
    tree = tmp_path / "delivered"
    await workspace.git(repo, "worktree", "add", "--quiet", "--detach", str(tree), baseline_sha)
    notes = tree / "app" / "notes.py"
    pin = b'\n\n@router.put("/api/notes/{id}/pin")\ndef pin_note(id: int):\n    return {"id": id}\n'
    notes.write_bytes(notes.read_bytes() + pin)
    (tree / "tests" / "test_pinned.py").write_text("def test_pinned():\n    assert True\n", "utf-8")
    (tree / ".ai-factory" / "knowledge").mkdir(parents=True)
    (tree / ".ai-factory" / "knowledge" / "PROJECT_OVERVIEW.md").write_text("# Notes\n", "utf-8")
    await workspace.git(tree, "add", "--all")
    await workspace.git(tree, "commit", "--quiet", "-m", "The feature")
    _, head, _ = await workspace.git(tree, "rev-parse", "HEAD")
    head = head.strip()
    await workspace.git(repo, "update-ref", "refs/heads/aif/cp/1/final", head)
    [(version_id,)] = await owner_sql(
        owner,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha, run_id) VALUES (gen_random_uuid(), :org, :p, 2, 'run_final', "
        "'aif/cp/1/final', :sha, :r) RETURNING id",
        {"org": user.org_id, "p": project, "sha": head, "r": run_id},
    )
    await owner_sql(
        owner,
        "UPDATE execution_runs SET status = 'completed', phase = NULL, completed_at = now(), "
        "checkpoint_end_id = :v WHERE id = :r",
        {"v": version_id, "r": run_id},
    )

    # Only someone who may approve deployments pushes, and only with a token.
    viewer = await users.register("viewer@extend.test", "Elsewhere")
    await add_org_member(owner, user.org_id, viewer.id, "member")
    granted = await user.put(f"{base}/members/{viewer.id}", json={"role": "viewer"})
    assert granted.status_code in {200, 201}, granted.text
    assert (await viewer.post(push_url, json=body)).status_code == 403
    missing = await user.post(push_url, json={})
    assert missing.status_code == 422, missing.text
    bad = await user.post(push_url, json={**body, "branch": "-oops"})
    assert bad.status_code == 422, bad.text
    assert (await user.get(push_url)).json()["status"] == "none"  # nothing asked yet

    queued = await user.post(push_url, json=body)
    assert queued.status_code == 202, queued.text
    assert queued.json()["status"] == "queued"
    assert queued.json()["branch"] == "ai-factory/feature-1"
    again = await user.post(push_url, json=body)
    assert again.status_code == 409, again.text  # one push at a time
    [(push_job, push_payload)] = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE job_type = :t", {"t": PUSH_JOB}
    )
    assert set(push_payload["token"]) == {"ciphertext", "nonce", "wrapped_dek", "kek_id"}
    leaked = await owner_sql(
        owner,
        "SELECT count(*) FROM jobs WHERE payload::text LIKE :t UNION ALL SELECT count(*) FROM "
        "execution_runs WHERE summary::text LIKE :t UNION ALL SELECT count(*) FROM audit_logs "
        "WHERE details::text LIKE :t",
        {"t": f"%{TOKEN}%"},
    )
    assert [r[0] for r in leaked] == [0, 0, 0]  # sealed, never in the clear

    # The worker pushes the change since the import onto the imported commit, on a new branch.
    pusher = FakePusher(upstream)
    ctx.services["sandboxes"] = SimpleNamespace(client=pusher)
    await source_push(Job(push_job, user.org_id, "ingestion", PUSH_JOB, push_payload, 0, 3, 0), ctx)
    [call] = pusher.calls
    assert call["argv"][3:6] == ["aifp-push", "token", REPO_URL]
    assert call["argv"][6:] == [upstream_sha, "ai-factory/feature-1", "main", "imported"]
    assert TOKEN not in " ".join(call["argv"])  # the token is on stdin only
    assert call["stdin"] == f"x-access-token\n{TOKEN}\n"
    assert ".ai-factory" not in call["patch"]
    assert call["message"] == ("Add a pinned flag to notes\n\nBuilt by AI Factory, run #1.\n")
    done = (await user.get(push_url)).json()
    assert (done["status"], done["branch"], done["error"]) == ("pushed", "ai-factory/feature-1",
                                                               None)  # fmt: skip
    assert done["compare_url"] == (
        "https://github.com/acme/notes/compare/main...ai-factory/feature-1?expand=1"
    )
    pushed = run_git(upstream, "rev-parse", "refs/heads/ai-factory/feature-1")
    assert done["commit"] == pushed
    assert run_git(upstream, "rev-parse", f"{pushed}^") == upstream_sha
    assert run_git(upstream, "rev-parse", "refs/heads/main") == upstream_sha  # untouched
    files = run_git(upstream, "diff", "--name-only", upstream_sha, pushed).splitlines()
    assert files == ["app/notes.py", "tests/test_pinned.py"]
    assert "def pin_note" in run_git(upstream, "show", f"{pushed}:app/notes.py")
    author = run_git(upstream, "log", "-1", "--format=%an <%ae>", pushed)
    assert author == "AI Factory <ai-factory@noreply.invalid>"
    [(left,)] = await owner_sql(owner, "SELECT payload FROM jobs WHERE id = :i", {"i": push_job})
    assert "token" not in left  # deleted once used (SC-31)
    [(event,)] = await owner_sql(
        owner,
        "SELECT payload FROM run_events WHERE type = 'project.source_pushed' AND project_id = :p",
        {"p": project},
    )
    assert (event["status"], event["commit"]) == ("pushed", pushed)

    # The same branch again: never overwritten; the run says why.
    await owner_sql(owner, "DELETE FROM jobs WHERE id = :i", {"i": push_job})
    requeued = await user.post(push_url, json=body)
    assert requeued.status_code == 202, requeued.text
    [(second_job, second_payload)] = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE job_type = :t", {"t": PUSH_JOB}
    )
    await source_push(
        Job(second_job, user.org_id, "ingestion", PUSH_JOB, second_payload, 0, 3, 0), ctx
    )
    refused = (await user.get(push_url)).json()
    assert refused["status"] == "failed"
    assert refused["error"].startswith("a branch of that name already exists")
    assert run_git(upstream, "rev-parse", "refs/heads/ai-factory/feature-1") == pushed

    # --- E10: onto the latest commit of the branch. The upstream moved on after the import; the
    # change is merged three-way onto its new head.
    readme = upstream / "README.md"
    readme.write_text(readme.read_text("utf-8") + "\nMoved on after the import.\n", "utf-8")
    run_git(upstream, "commit", "--quiet", "-am", "Upstream moves on")
    moved = run_git(upstream, "rev-parse", "HEAD")
    # The run built items of the project's tool: they will hear about the pull request.
    await owner_sql(
        owner,
        "UPDATE execution_runs SET params = params || CAST(:x AS jsonb) WHERE id = :r",
        {"x": '{"external_items": [{"id": "i1", "key": "HR-7"}]}', "r": run_id},
    )
    await owner_sql(owner, "DELETE FROM jobs WHERE job_type = :t", {"t": PUSH_JOB})
    latest = {**body, "branch": "ai-factory/feature-1-latest", "onto": "latest"}
    queued_latest = await user.post(push_url, json=latest)
    assert queued_latest.status_code == 202, queued_latest.text
    assert queued_latest.json()["onto"] == "latest"
    [(latest_job, latest_payload)] = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE job_type = :t", {"t": PUSH_JOB}
    )
    await source_push(
        Job(latest_job, user.org_id, "ingestion", PUSH_JOB, latest_payload, 0, 3, 0), ctx
    )
    assert pusher.calls[-1]["argv"][-1] == "latest"
    merged = (await user.get(push_url)).json()
    assert (merged["status"], merged["onto"]) == ("pushed", "latest"), merged
    head = run_git(upstream, "rev-parse", "refs/heads/ai-factory/feature-1-latest")
    assert run_git(upstream, "rev-parse", f"{head}^") == moved  # on the new head
    assert "def pin_note" in run_git(upstream, "show", f"{head}:app/notes.py")
    assert "Moved on after the import." in run_git(upstream, "show", f"{head}:README.md")
    [(told,)] = await owner_sql(
        owner,
        "SELECT payload FROM jobs WHERE job_type = :t AND dedupe_key LIKE :k",
        {"t": INTEGRATION_STATUS_JOB, "k": f"integration-status:{run_id}:pushed:%"},
    )
    assert (told["event"], told["branch"]) == ("pushed", "ai-factory/feature-1-latest")
    assert told["link"] == merged["compare_url"]

    # Something else than the two choices is refused.
    bad = await user.post(push_url, json={**body, "branch": "x", "onto": "elsewhere"})
    assert bad.status_code == 422

    # A change the latest commit conflicts with is refused, and says what to do.
    notes = upstream / "app" / "notes.py"
    notes.write_text(notes.read_text("utf-8") + "\n\n# the upstream's own ending\n", "utf-8")
    run_git(upstream, "commit", "--quiet", "-am", "Upstream edits the same place")
    await owner_sql(owner, "DELETE FROM jobs WHERE job_type = :t", {"t": PUSH_JOB})
    conflicting = {**body, "branch": "ai-factory/feature-1-conflict", "onto": "latest"}
    assert (await user.post(push_url, json=conflicting)).status_code == 202
    [(conflict_job, conflict_payload)] = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE job_type = :t", {"t": PUSH_JOB}
    )
    await source_push(
        Job(conflict_job, user.org_id, "ingestion", PUSH_JOB, conflict_payload, 0, 3, 0), ctx
    )
    clash = (await user.get(push_url)).json()
    assert clash["status"] == "failed"
    assert clash["error"].startswith("the change conflicts with the latest commit of the branch")
    branches = run_git(upstream, "branch", "--list", "ai-factory/feature-1-conflict")
    assert branches == ""  # nothing pushed
