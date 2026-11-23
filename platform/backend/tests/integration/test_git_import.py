"""Git import (13 §2.8, 09 SC-29..SC-31): the API checks the URL and seals a token for the worker;
the import job clones in an import sandbox (a stand-in here: no network in tests), commits the
clone as the baseline, and deletes the sealed token once used. Real git, PostgreSQL and object
store."""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.objectstore import LocalObjectStore
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.core.sealing import generate_key_pair_pem, keyring_from_pems
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.main_api import create_app
from aifp.sandbox.client import ExecResult
from aifp.sources import git
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, Users, make_settings, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
UPSTREAM = "0123456789abcdef0123456789abcdef01234567"
TOKEN = "github_pat_" + "x" * 40  # the shape of a token, not a real one


class FakeImporter:
    """The runner's import_exec: "clones" a fixture into ``<workdir>/import``."""

    egress = True

    def __init__(self, fixture: str | None, result: ExecResult | None = None) -> None:
        self.fixture = fixture
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def import_exec(
        self, workdir: Path, argv: list[str], *, stdin: str | None, timeout_s: int
    ) -> ExecResult:
        self.calls.append({"workdir": workdir, "argv": argv, "stdin": stdin, "timeout": timeout_s})
        if self.fixture is not None:
            shutil.copytree(FIXTURES / self.fixture, workdir / "import")
            (workdir / "import" / ".git" / "hooks").mkdir(parents=True)
            (workdir / "import" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        return self.result or ExecResult(
            status="exited", exit_code=0, stdout=f"{UPSTREAM}\n", stderr="", duration_ms=10
        )


@pytest.fixture
async def git_users(db_urls: tuple[str, str]) -> AsyncIterator[tuple[Users, str]]:
    private_pem, public_pem = generate_key_pair_pem()
    settings = make_settings(
        db_urls[0],
        sandbox_backend="runner",
        sandbox_runner_url="http://runner.invalid:8100",
        sandbox_runner_key=SecretStr("worker:" + "k" * 40),
        sandbox_egress=True,
        master_public_key=SecretStr(public_pem),
        master_key_id=1,
    )
    app = create_app(settings)
    factory = Users(app)
    try:
        yield factory, private_pem
    finally:
        await factory.close()
        await app.state.engine.dispose()


async def test_a_git_repository_becomes_the_baseline(
    git_users: tuple[Users, str],
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    users, private_pem = git_users
    owner = db_urls[1]

    async def public(host: str) -> list[str]:
        return ["140.82.112.3"]

    monkeypatch.setattr(git, "check_resolution", public)  # no DNS in tests
    user = await users.register("git@import.test", "Git Co")
    project = await user.post("/api/v1/projects", json={"name": "Legacy", "mode": "migrate"})
    base = f"/api/v1/projects/{project.json()['id']}"

    # --- URLs that are not clonable are refused before anything is stored
    for bad in ("http://github.com/acme/shop", "https://user:pw@github.com/acme/shop",
                "https://10.0.0.1/acme/shop", "https://evil.example/acme/shop"):  # fmt: skip
        refused = await user.post(f"{base}/repository", json={"url": bad})
        assert (refused.status_code, refused.json()["code"]) == (422, "git_url_rejected"), bad
    assert (await user.get(f"{base}/sources")).json() == {"items": []}

    # --- a private repository with a transient token
    accepted = await user.post(
        f"{base}/repository",
        json={"url": "https://github.com/acme/laravel-mini.git", "ref": "main",
              "auth": {"kind": "token_transient", "token": TOKEN}},
    )  # fmt: skip
    assert accepted.status_code == 202, accepted.text
    source = accepted.json()
    assert (source["kind"], source["provider"], source["status"], source["auth_kind"]) == (
        "git", "github", "importing", "token_transient",
    )  # fmt: skip
    assert source["repo_url"] == "https://github.com/acme/laravel-mini.git"
    [(job_id, payload)] = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE job_type = :t", {"t": IMPORT_JOB}
    )
    assert set(payload["token"]) == {"ciphertext", "nonce", "wrapped_dek", "kek_id"}
    stored = await owner_sql(
        owner,
        "SELECT count(*) FROM jobs WHERE payload::text LIKE :t "
        "UNION ALL SELECT count(*) FROM project_sources WHERE row_to_json(project_sources)::text "
        "LIKE :t UNION ALL SELECT count(*) FROM audit_logs WHERE details::text LIKE :t",
        {"t": f"%{TOKEN}%"},
    )
    assert [r[0] for r in stored] == [0, 0, 0]  # sealed, never in the clear

    # --- the worker clones in an import sandbox and commits the clone as the baseline
    importer = FakeImporter("laravel-mini")
    users.app.state.workspace = workspace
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
    job = Job(job_id, user.org_id, "ingestion", IMPORT_JOB, payload, 0, 3, 0)
    await source_import(job, ctx)
    [call] = importer.calls
    assert call["argv"][:5] == ["sh", "-c", git.CLONE_SCRIPT, "aifp-import", "token"]
    assert call["argv"][-2:] == ["https://github.com/acme/laravel-mini.git", "main"]
    assert TOKEN not in " ".join(call["argv"])  # the token is on stdin only
    assert call["stdin"] == f"x-access-token\n{TOKEN}\n"
    assert not call["workdir"].exists()  # the clone's directory is gone

    done = (await user.get(f"{base}/sources/{source['id']}")).json()
    assert (done["status"], done["resolved_commit_sha"], done["error"]) == (
        "imported", UPSTREAM, None,
    )  # fmt: skip
    assert done["file_count"] > 10
    tree = (await user.get(f"{base}/files", params={"depth": 2})).json()
    paths = {e["path"] for e in tree["entries"]}
    assert {"composer.json", "routes"} <= paths
    assert not any(p.startswith(".git") for p in paths)
    [(left,)] = await owner_sql(owner, "SELECT payload FROM jobs WHERE id = :id", {"id": job_id})
    assert "token" not in left  # deleted once used (SC-31)

    # --- a repository that is not there (or a token that cannot read it)
    second = await users.register("git2@import.test", "Git Two")
    other = await second.post("/api/v1/projects", json={"name": "Gone", "mode": "migrate"})
    other_base = f"/api/v1/projects/{other.json()['id']}"
    missing = await second.post(f"{other_base}/repository",
                                json={"url": "https://gitlab.com/acme/gone"})  # fmt: skip
    assert missing.status_code == 202, missing.text
    rows = await owner_sql(
        owner, "SELECT id, payload FROM jobs WHERE payload ->> 'source_id' = :s",
        {"s": missing.json()["id"]},
    )  # fmt: skip
    [(missing_job, missing_payload)] = rows
    failing = FakeImporter(
        None,
        ExecResult(status="exited", exit_code=128, stdout="",
                   stderr="remote: Repository not found.\nfatal: repository not found\n",
                   duration_ms=5),
    )  # fmt: skip
    ctx.services["sandboxes"] = SimpleNamespace(client=failing)
    await source_import(
        Job(missing_job, second.org_id, "ingestion", IMPORT_JOB, missing_payload, 0, 3, 0), ctx
    )
    assert failing.calls[0]["stdin"] is None  # no token, nothing on stdin
    result = (await second.get(f"{other_base}/sources/{missing.json()['id']}")).json()
    assert result["status"] == "rejected"
    assert result["error"]["message"].startswith("The repository was not found")


async def test_without_the_runner_git_import_is_not_served(users: Users) -> None:
    user = await users.register("nogit@import.test", "No Git")
    project = (await user.post("/api/v1/projects", json={"name": "P", "mode": "migrate"})).json()
    answer = await user.post(
        f"/api/v1/projects/{project['id']}/repository", json={"url": "https://github.com/a/b"}
    )
    assert answer.status_code in {404, 405}
    listed = await user.post(
        f"/api/v1/orgs/{user.org_id}/git/branches", json={"url": "https://github.com/a/b"}
    )
    assert listed.status_code in {404, 405}


async def test_a_repeated_git_import_is_answered_once(
    git_users: tuple[Users, str],
    db_urls: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """13 §1.7 (P10 slice 2): a git import repeated with its Idempotency-Key, after the api died
    before answering, gets the first answer and starts no second import; the token never enters
    the stored key."""
    users, _ = git_users

    async def public(host: str) -> list[str]:
        return ["140.82.112.3"]

    monkeypatch.setattr(git, "check_resolution", public)
    user = await users.register("again@import.test", "Again Co")
    project = await user.post("/api/v1/projects", json={"name": "Legacy", "mode": "migrate"})
    url = f"/api/v1/projects/{project.json()['id']}/repository"
    body = {"url": "https://github.com/acme/laravel-mini.git", "ref": "main",
            "auth": {"kind": "token_transient", "token": TOKEN}}  # fmt: skip
    key = {"Idempotency-Key": "git-import-0001"}
    first = await user.post(url, json=body, headers=key)
    assert first.status_code == 202, first.text
    again = await user.post(url, json=body, headers=key)
    assert (again.status_code, again.json()) == (202, first.json())
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.headers["Location"] == first.headers["Location"]
    other = await user.post(url, json={**body, "ref": "develop"}, headers=key)
    assert (other.status_code, other.json()["code"]) == (409, "idempotency_conflict")
    [jobs] = await owner_sql(
        db_urls[1], "SELECT count(*) FROM jobs WHERE job_type = :t", {"t": IMPORT_JOB}
    )
    assert jobs[0] == 1
    [leaked] = await owner_sql(
        db_urls[1],
        "SELECT count(*) FROM idempotency_keys WHERE row_to_json(idempotency_keys)::text LIKE :t",
        {"t": f"%{TOKEN}%"},
    )
    assert leaked[0] == 0


async def test_the_import_form_lists_a_repositorys_branches(
    git_users: tuple[Users, str],
    db_urls: tuple[str, str],
) -> None:
    """17 §4 (E6): the branch picker. The Git host's API is a stand-in (no network in tests)."""
    users, _ = git_users
    seen: list[httpx.Request] = []

    def github(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/repos/acme/hrms":
            return httpx.Response(200, json={"default_branch": "develop"})
        if request.url.path == "/repos/acme/hrms/branches":
            return httpx.Response(200, json=[{"name": "main"}, {"name": "develop"}])
        return httpx.Response(404)

    users.app.state.git_api_transport = httpx.MockTransport(github)
    user = await users.register("branches@import.test", "Branch Co")
    url = f"/api/v1/orgs/{user.org_id}/git/branches"
    body = {"url": "https://github.com/acme/hrms.git", "token": TOKEN}
    listed = await user.post(url, json=body)
    assert listed.status_code == 200, listed.text
    assert listed.json() == {
        "provider": "github",
        "default_branch": "develop",
        "branches": ["develop", "main"],
        "truncated": False,
    }
    assert seen[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in str(seen[0].url)

    # Someone outside the organization learns nothing; refused URLs and hosts say why.
    outsider = await users.register("else@import.test", "Else Co")
    assert (await outsider.post(url, json=body)).status_code == 404
    plain = await user.post(url, json={"url": "http://github.com/acme/hrms"})
    assert (plain.status_code, plain.json()["code"]) == (422, "git_url_rejected")
    missing = await user.post(url, json={"url": "https://github.com/acme/gone"})
    assert missing.status_code == 422
    assert "give a token that can read it" in missing.json()["detail"]
    [leaked] = await owner_sql(
        db_urls[1],
        "SELECT count(*) FROM audit_logs WHERE details::text LIKE :t",
        {"t": f"%{TOKEN}%"},
    )
    assert leaked[0] == 0

    # It calls out for the person, so it is rate limited.
    users.app.state.branch_limiter = TokenBucketLimiter(1, per_seconds=60)
    assert (await user.post(url, json=body)).status_code == 200
    limited = await user.post(url, json=body)
    assert (limited.status_code, limited.json()["code"]) == (429, "rate_limited")
