"""P5 suite TS-D, containment (10 P5 exit criteria 4 and 5): hostile archives never reach a
project, and analysing an imported application leaves its baseline exactly as imported.

The archive checks themselves are unit-tested (``tests/unit/test_sniff.py``); here each hostile
archive goes through the real upload route. A ``postinstall`` script that tries to leave its
sandbox is run by a real runner in ``test_gates_on_runner.py``. Real git, PostgreSQL and object
store; no model call."""

from __future__ import annotations

import io
import json
import subprocess
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.analysis import run_analyze
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import SourceRun
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator.service import ANALYZE_JOB
from aifp.orchestrator.tick import tick
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, Users
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    gateway,
    org_with_project,
    verify_all,
)
from tests.integration.test_registry import seed
from tests.integration.test_source_analysis import zipped
from tests.integration.test_usage_analytics import JsonAnswer

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def _zip(build: Any) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as bundle:
        build(bundle)
    return data.getvalue()


def _symlink(bundle: zipfile.ZipFile) -> None:
    bundle.writestr("app/main.py", "x = 1\n")
    link = zipfile.ZipInfo("app/secrets")
    link.external_attr = 0o120777 << 16  # a symbolic link to the host's files
    bundle.writestr(link, "/etc")


def _bomb(bundle: zipfile.ZipFile) -> None:
    bundle.writestr("app/main.py", "x = 1\n")
    bundle.writestr("data/zeros.bin", b"\x00" * (8 * 1024 * 1024))  # deflates about 1000:1


def _collision(bundle: zipfile.ZipFile) -> None:
    # Two names one case-insensitive filesystem cannot hold apart.
    bundle.writestr("app/Config.py", "a = 1\n")
    bundle.writestr("app/config.py", "a = 2\n")


def _encrypted() -> bytes:
    """An archive whose entry is marked encrypted, so its content cannot be checked. Python's
    zipfile does not write encrypted entries, so the flag is set in both headers afterwards."""
    data = bytearray(_zip(lambda bundle: bundle.writestr("app/main.py", "x = 1\n")))
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = data.find(signature)
        assert at >= 0
        data[at + offset] |= 0x1  # general purpose bit 0: encrypted
    assert zipfile.ZipFile(io.BytesIO(bytes(data))).infolist()[0].flag_bits & 0x1
    return bytes(data)


async def test_hostile_archives_never_reach_a_project(users: Users) -> None:
    user, project = await org_with_project(users, "hostile@sources.test")
    base = f"/api/v1/projects/{project}"
    upload = f"{base}/repository/upload"
    for name, data in (
        ("symlink", _zip(_symlink)),
        ("bomb", _zip(_bomb)),
        ("collision", _zip(_collision)),
        ("encrypted", _encrypted()),
    ):
        refused = await user.post(upload, files={"file": (f"{name}.zip", data, "application/zip")})
        assert (refused.status_code, refused.json()["code"]) == (422, "upload_rejected"), name
    # Nothing was stored, recorded or queued.
    assert (await user.get(f"{base}/sources")).json() == {"items": []}
    assert (await user.get(f"{base}/versions")).json()["items"] == []


class WritesIntoItsCheckout:
    """A gate runner standing in for one that installs and builds the source: it writes what an
    install and a build leave behind into the directory it is given, and lists the routes."""

    def __init__(self) -> None:
        self.workdirs: list[Path] = []

    async def run_source(self, *, workdir: Path, **_: object) -> SourceRun:
        self.workdirs.append(workdir)
        (workdir / "vendor" / "pkg").mkdir(parents=True)
        (workdir / "vendor" / "pkg" / "a.php").write_text("<?php\n", encoding="utf-8")
        (workdir / "bin").mkdir()
        (workdir / "bin" / "app.dll").write_bytes(b"MZ")
        (workdir / "routes" / "api.php").write_text("<?php // changed by a build\n", "utf-8")
        routes = [{"method": "GET|HEAD", "uri": "api/posts", "action": "PostController@index"}]
        return SourceRun(routes=json.dumps(routes), tool="artisan route:list")


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=True)
    return done.stdout.decode().strip()


async def test_analysing_an_application_leaves_its_baseline_as_imported(
    users: Users,
    system_url: str,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    """Exit criterion 5: the baseline commit, the branches and the working tree are the same after
    a full analysis, including the source's own session, whose installs and builds go to a
    checkout outside the repository's history that is removed afterwards."""
    await seed(system_url)
    await verify_all(db_urls[1])
    users.app.state.workspace = workspace
    gates = WritesIntoItsCheckout()
    context = JobContext(
        app_sessions=app_sessions,
        services={
            "workspace": workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            "llm_gateway": gateway(app_sessions, {"claude-haiku-5-5": JsonAnswer()}),
            "gates": gates,
        },
    )
    user, project = await org_with_project(users, "baseline@sources.test")
    base = f"/api/v1/projects/{project}"
    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    assert accepted.status_code == 202, accepted.text
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), context)
    source = (await user.get(f"{base}/sources/{accepted.json()['id']}")).json()
    assert source["status"] == "imported", source

    repo = workspace.repo_dir(user.org_id, project)
    before = {
        "refs": _git(repo, "show-ref"),
        "worktrees": _git(repo, "worktree", "list", "--porcelain"),
        "status": _git(repo, "status", "--porcelain"),
    }
    assert source["resolved_commit_sha"] in before["refs"]

    started = await user.post(f"{base}/analyze", json={"include_repository": True})
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "running"
    await run_analyze(Job(7, user.org_id, "agents", ANALYZE_JOB, {"run_id": str(run_id)}, 1, 5, 0),
                      context)  # fmt: skip
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await tick(s, run_id)
    run: dict[str, Any] = (await user.get(f"{base}/runs/{run_id}")).json()
    assert run["status"] == "completed", run["summary"]
    listing = run["summary"]["analysis"]["repository"]["introspection"]
    assert listing["status"] == "checked"  # the source's session ran, and wrote into its checkout

    # The source ran on a checkout of the baseline commit, outside the repository, now removed.
    [checkout] = gates.workdirs
    assert checkout.name.startswith("_record-")
    assert not checkout.exists()
    assert _git(repo, "show-ref") == before["refs"]  # the baseline commit and every branch
    assert _git(repo, "worktree", "list", "--porcelain") == before["worktrees"]
    assert _git(repo, "status", "--porcelain") == before["status"]
    assert _git(repo, "rev-parse", "aif/baseline^{commit}") == source["resolved_commit_sha"]
