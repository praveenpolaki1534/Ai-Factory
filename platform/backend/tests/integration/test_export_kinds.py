"""The documentation and the test reports of a checkpoint as their own downloads (FR-DEL-03, E9.1,
P9 slice 5): ``docs_zip`` holds the checkpoint's documentation and nothing else (code, internal
context and secret files stay out); ``test_reports`` holds what the gates and test runs recorded
for the commit, with each run's output, put through the same secret scan as source files. Real
PostgreSQL, git and the local object store."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any
from uuid import uuid4

from aifp.core.objectstore import LocalObjectStore
from aifp.exports.service import EXPORT_JOB, export_build
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from tests.integration.conftest import OBJECT_ROOT, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_run_views import base, owner
from tests.integration.test_version_restore import commit

FILES: dict[str, str | None] = {
    "README.md": "# Notes\n\nRun `uvicorn app.main:app`.\n",
    "docs/guide.md": "# Guide\n",
    "docs/diagram.svg": "<svg xmlns='http://www.w3.org/2000/svg'/>\n",
    "openapi.json": '{"openapi": "3.1.0"}\n',
    "app/main.py": "from fastapi import FastAPI\n\napp = FastAPI()\n",
    "app/notes.md": "Notes about the module.\n",
    ".ai-factory/DESCRIPTION.md": "A notes app.\n",
    ".ai-factory/state.json": "{}\n",
    "docs/.env": "SECRET=1\n",
}
KEY = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    "MIIBOgIBAAJBAKj34GkxFhD90vcNLYLInFEX6Ppy1tPf9Cnzj4p4WGeKLs1Pt8Qu\n"
    "-----END RSA PRIVATE KEY-----\n"
)


async def build(w: World, export_id: str) -> dict[str, Any]:
    job = Job(1, w.org, "export", EXPORT_JOB,
              {"export_id": export_id, "project_id": str(w.project)}, 1, 3, 0)  # fmt: skip
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"workspace": w.executor.workspace, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    await export_build(job, ctx)
    done = await owner(w).get(f"{base(w)}/exports/{export_id}")
    result: dict[str, Any] = done.json()
    return result


async def unzip(w: World, export_id: str) -> tuple[str, dict[str, bytes]]:
    download = await owner(w).get(f"{base(w)}/exports/{export_id}/download")
    assert download.status_code == 200, download.text
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    return download.headers["content-disposition"], files


async def exec_row(w: World, sandbox: str, output: str, code: int) -> str:
    exec_id = str(uuid4())
    await owner_sql(
        w.owner_url,
        "INSERT INTO sandbox_execs (id, organization_id, project_id, sandbox_id, origin, argv, "
        "timeout_s, status, exit_code, output_excerpt, gate_type, gate_scope, started_at, "
        "ended_at) VALUES (:id, :o, :p, :s, 'gate', ARRAY['pytest'], 60, 'exited', :code, "
        ":out, 'unit_tests', 'final', now(), now())",
        {"id": exec_id, "o": w.org, "p": w.project, "s": sandbox, "code": code, "out": output},
    )
    return exec_id


async def test_documentation_and_test_reports_are_their_own_downloads(
    world: World,  # noqa: F811
) -> None:
    w = world
    ws = w.executor.workspace
    sha = await commit(ws, w, FILES, "Delivery")
    await ws.tag(w.org, w.project, "aif/cp/1/final", sha, "Run 1 final")
    version = str(uuid4())
    await owner_sql(
        w.owner_url,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha, run_id, label) VALUES (:id, :o, :p, 1, 'run_final', "
        "'aif/cp/1/final', :sha, :r, 'Run 1')",
        {"id": version, "o": w.org, "p": w.project, "sha": sha, "r": w.run_id},
    )
    await owner_sql(
        w.owner_url, "UPDATE projects SET current_version_id = :v WHERE id = :p",
        {"v": version, "p": w.project},
    )  # fmt: skip
    exports = f"{base(w)}/exports"
    assert (await owner(w).post(exports, json={"kind": "migration_report"})).status_code == 422

    # Documentation: README, docs/, Markdown, the API contract and the carried context only.
    created = await owner(w).post(exports, json={"kind": "docs_zip"})
    assert created.status_code == 202, created.text
    docs = await build(w, created.json()["id"])
    assert docs["status"] == "succeeded", docs
    disposition, files = await unzip(w, docs["id"])
    assert disposition.endswith('-v1-docs.zip"') or "-v1-docs.zip" in disposition
    assert set(files) >= {
        "README.md", "docs/guide.md", "docs/diagram.svg", "openapi.json", "app/notes.md",
        ".ai-factory/DESCRIPTION.md", "SECURITY_REPORT.md",
    }  # fmt: skip
    for left_out in ("app/main.py", ".ai-factory/state.json", "docs/.env"):
        assert left_out not in files, left_out

    # Test reports: the commit's gates and test runs, with each run's output.
    sandbox = str(uuid4())
    await owner_sql(
        w.owner_url,
        "INSERT INTO sandbox_environments (id, organization_id, project_id, kind, image, "
        "runner_host, workspace_path, status, expires_at) VALUES (:id, :o, :p, 'gate', 'local', "
        "'local', '/w', 'destroyed', now())",
        {"id": sandbox, "o": w.org, "p": w.project},
    )
    run_exec = await exec_row(w, sandbox, "collected 3 items\nFAILED test_tags\n", 1)
    run_id = str(uuid4())
    await owner_sql(
        w.owner_url,
        "INSERT INTO test_runs (id, organization_id, project_id, run_id, suite_kind, framework, "
        "command, commit_sha, status, exit_code, tests_total, tests_passed, tests_failed, "
        "tests_skipped, tests_errored, duration_ms, exec_id) VALUES (:id, :o, :p, :r, 'unit', "
        "'pytest', ARRAY['pytest', '-q'], :sha, 'failed', 1, 3, 2, 1, 0, 0, 1500, :e)",
        {"id": run_id, "o": w.org, "p": w.project, "r": w.run_id, "sha": sha, "e": run_exec},
    )
    await owner_sql(
        w.owner_url,
        "INSERT INTO test_results (organization_id, project_id, test_run_id, test_id, name, "
        "file_path, status, failure_message) VALUES (:o, :p, :t, "
        "'tests/test_tags.py::test_tags', 'test_tags', 'tests/test_tags.py', 'failed', "
        "'AssertionError: tag kept\nmore')",
        {"o": w.org, "p": w.project, "t": run_id},
    )
    await owner_sql(
        w.owner_url,
        "INSERT INTO quality_gate_results (id, organization_id, project_id, run_id, gate_type, "
        "scope, checkpoint_name, status, blocking, is_mandatory, result, commit_sha) VALUES "
        "(gen_random_uuid(), :o, :p, :r, 'code_review', 'checkpoint', 'final', 'fail', true, true, "
        "CAST(:result AS jsonb), :sha)",
        {"o": w.org, "p": w.project, "r": w.run_id, "sha": sha,
         "result": json.dumps({"blockers": [{"summary": "Tags are never validated"}]})},
    )  # fmt: skip
    created = await owner(w).post(exports, json={"kind": "test_reports"})
    assert created.status_code == 202, created.text
    reports = await build(w, created.json()["id"])
    assert reports["status"] == "succeeded", reports
    disposition, files = await unzip(w, reports["id"])
    assert "-v1-test-reports.zip" in disposition
    assert set(files) == {
        "TEST_REPORT.md", "test-report.json", "output/01-unit.txt", "SECURITY_REPORT.md"
    }  # fmt: skip
    report = json.loads(files["test-report.json"])
    assert report["commit"] == sha
    [gate] = report["gates"]
    assert (gate["gate_type"], gate["status"], gate["blockers"]) == (
        "code_review", "fail", ["Tags are never validated"]
    )  # fmt: skip
    [run] = report["test_runs"]
    assert (run["suite"], run["status"], run["total"], run["failed"]) == ("unit", "failed", 3, 1)
    failure = {"name": "test_tags", "file": "tests/test_tags.py", "status": "failed",
               "message": "AssertionError: tag kept\nmore"}  # fmt: skip
    assert run["failures"] == [failure]
    assert files["output/01-unit.txt"] == b"collected 3 items\nFAILED test_tags\n"
    markdown = files["TEST_REPORT.md"].decode()
    assert "# Test report of v1" in markdown
    assert "- `test_tags`: AssertionError: tag kept" in markdown

    # Test output is scanned like any file: a credential in it blocks the download.
    leaked = await exec_row(w, sandbox, f"debug\n{KEY}", 1)
    await owner_sql(
        w.owner_url,
        "INSERT INTO test_runs (id, organization_id, project_id, run_id, suite_kind, framework, "
        "command, commit_sha, status, exit_code, exec_id) VALUES (gen_random_uuid(), :o, :p, :r, "
        "'api', 'pytest', ARRAY['pytest'], :sha, 'failed', 1, :e)",
        {"o": w.org, "p": w.project, "r": w.run_id, "sha": sha, "e": leaked},
    )
    created = await owner(w).post(exports, json={"kind": "test_reports"})
    assert created.status_code == 202, created.text
    blocked = await build(w, created.json()["id"])
    assert blocked["status"] == "failed"
    assert blocked["error"]["code"] == "export_blocked_secrets"
    assert blocked["error"]["paths"] == ["output/02-api.txt"]
