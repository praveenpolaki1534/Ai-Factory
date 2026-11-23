"""Exports through the API and the worker job (13 §2.23, 09 SC-44): a validated checkpoint
becomes a scanned ZIP. Scripted agents and local gates; no real model is called."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.exports import delivery
from aifp.exports.service import EXPORT_JOB, export_build
from aifp.gates import e2e
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import delivery as orchestrator_delivery
from aifp.orchestrator import readiness
from aifp.scorecard import service as scorecard_service
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import plan_with_final, run_final_gates
from tests.integration.test_gates_runtime import gates_on, turns
from tests.integration.test_run_views import base, member, owner


async def build(w: World, export_id: str) -> None:
    """Run the queued export job the way the worker would."""
    job = Job(
        1,
        w.org,
        "export",
        EXPORT_JOB,
        {"export_id": export_id, "project_id": str(w.project)},
        1,
        3,
        0,
    )
    ctx = JobContext(
        app_sessions=w.sessions,
        services={
            "workspace": w.executor.workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            "readiness_reports": scorecard_service.report_files,  # as the worker gives it
            "delivery_sources": orchestrator_delivery.gather,
        },
    )
    await export_build(job, ctx)


async def test_a_checkpoint_is_exported_as_a_scanned_zip(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    exports = f"{base(w)}/exports"
    early = await owner(w).post(exports, json={})
    assert early.status_code == 409, early.text  # no validated checkpoint yet
    assert (await owner(w).get(f"{base(w)}/export")).status_code == 404

    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    viewer = await member(w, users, "viewer@exports.test", "viewer")
    assert (await viewer.post(exports, json={})).status_code == 403
    assert (await owner(w).post(exports, json={"kind": "git_push"})).status_code == 422
    unknown = await owner(w).post(exports, json={"version_id": str(uuid4())})
    assert unknown.status_code == 422

    created = await owner(w).post(exports, json={})
    assert created.status_code == 202, created.text
    job = created.json()
    assert (job["kind"], job["status"], job["version_id"]) == (
        "source_zip", "queued", state["version_id"],
    )  # fmt: skip
    assert job["commit_sha"] == state["commit"]
    assert created.headers["location"].endswith(f"/exports/{job['id']}")
    again = await owner(w).post(exports, json={})
    assert (again.status_code, again.json()["id"]) == (200, job["id"])  # one job in progress
    queued = await owner_sql(
        w.owner_url, "SELECT queue, dedupe_key FROM jobs WHERE job_type = 'export_build'"
    )
    assert [tuple(q) for q in queued] == [("export", job["id"])]
    not_ready = await viewer.get(f"{exports}/{job['id']}/download")
    assert (not_ready.status_code, not_ready.json()["code"]) == (409, "export_not_ready")

    await build(w, job["id"])
    done = (await viewer.get(f"{exports}/{job['id']}")).json()
    assert done["status"] == "succeeded"
    assert done["size_bytes"] > 0
    assert done["download_expires_at"] is not None
    scan = done["secret_scan"]
    assert (scan["blocked"], scan["findings_count"], scan["findings"]) == (False, 0, [])
    assert scan["files_exported"] >= 3
    listed = (await viewer.get(exports)).json()["items"]
    assert [e["id"] for e in listed] == [job["id"]]
    assert (await viewer.get(f"{base(w)}/export")).json()["id"] == job["id"]

    download = await viewer.get(f"{exports}/{job['id']}/download")
    assert download.status_code == 200, download.text
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert hashlib.sha256(download.content).hexdigest() == done["sha256"]
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = set(archive.namelist())
        report = archive.read("SECURITY_REPORT.md").decode()
        description = archive.read(".ai-factory/DESCRIPTION.md").decode()
        readiness = archive.read("READINESS_REPORT.md").decode()
        card = json.loads(archive.read("reports/readiness-scorecard.json"))
    assert {"app/main.py", "tests/test_main.py", "SECURITY_REPORT.md"} <= names
    # The production readiness of the exported commit travels with it (04 §10.8).
    assert readiness.startswith("# Production readiness")
    assert f"**{card['overall']} / 10** (the target before delivery is 8.5)" in readiness
    assert card["commit"] == state["commit"]
    assert ".ai-factory/plans/1-plan.md" in names
    assert description.startswith("# ")
    assert f"commit `{state['commit']}`" in report
    assert not any(n.startswith((".git/", "__pycache__/")) or "/__pycache__/" in n for n in names)
    audits = await owner_sql(
        w.owner_url,
        "SELECT action FROM audit_logs WHERE action LIKE 'export.%' ORDER BY id",
    )
    assert [a[0] for a in audits] == ["export.create", "export.download"]
    events = await owner_sql(
        w.owner_url,
        "SELECT payload->>'to' FROM run_events WHERE type = 'export.status_changed' ORDER BY id",
    )
    assert [e[0] for e in events] == ["queued", "running", "succeeded"]

    # Without the tests and the context files, as the options ask.
    lean = await owner(w).post(
        exports,
        json={"options": {"include_tests": False, "include_ai_factory_context": False}},
    )
    assert lean.status_code == 202, lean.text
    await build(w, lean.json()["id"])
    lean_zip = await viewer.get(f"{exports}/{lean.json()['id']}/download")
    with zipfile.ZipFile(io.BytesIO(lean_zip.content)) as archive:
        lean_names = set(archive.namelist())
    assert "app/main.py" in lean_names
    assert not any(n.startswith(("tests/", ".ai-factory/")) for n in lean_names)
    excluded = (await viewer.get(f"{exports}/{lean.json()['id']}")).json()["excluded_paths"]
    assert "tests/test_main.py" in excluded

    # After the link's lifetime the export reads as expired and the download is gone.
    await owner_sql(
        w.owner_url,
        "UPDATE export_jobs SET download_expires_at = now() - interval '1 minute' WHERE id = :id",
        {"id": UUID(job["id"])},
    )
    assert (await viewer.get(f"{exports}/{job['id']}")).json()["status"] == "expired"
    assert (await viewer.get(f"{exports}/{job['id']}/download")).status_code == 410

    stranger = await users.register("stranger@exports.test", "Elsewhere")
    for path in ("/exports", f"/exports/{job['id']}", f"/exports/{job['id']}/download", "/export"):
        assert (await stranger.get(f"{base(w)}{path}")).status_code == 404


# What platform-built code holds: a development database URL and a test fixture's password.
DEV_CONFIG = 'DATABASE_URL = "postgresql://shop:shop@localhost:5432/shop"\n'
FIXTURES = 'DEFAULT_PASSWORD = "Fixture-Pass-42"\n'
REASON = "Development defaults and test fixtures; the app reads real values from the environment."


def with_look_alikes() -> list[Any]:
    """The service of :func:`turns`, plus files that only look like they hold credentials."""
    writes, [(tool, report)] = turns(201)
    extra = {"app/config.py": DEV_CONFIG, "tests/fixtures.py": FIXTURES}
    return [
        [*writes, *(("fs.write_new", {"path": p, "content": c}) for p, c in extra.items())],
        [(tool, {**report, "changed_files": [*report["changed_files"], *extra]})],
    ]


async def test_a_maintainer_overrides_findings_that_are_not_credentials(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    """09 SC-44 point 3: the scan blocks look-alikes until a maintainer overrides them with a
    justification, for the content reviewed; an issued credential has no override."""
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    exports = f"{base(w)}/exports"
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = with_look_alikes()
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    first = (await owner(w).post(exports, json={"options": {"include_reports": False}})).json()
    await build(w, first["id"])
    blocked = (await owner(w).get(f"{exports}/{first['id']}")).json()
    assert (blocked["status"], blocked["error"]["code"]) == ("failed", "export_blocked_secrets")
    assert "a maintainer can review them" in blocked["error"]["message"]
    scan = blocked["secret_scan"]
    assert (scan["blocked"], scan["hard_block"], scan["findings_count"]) == (True, False, 2)
    by_path = {f["path"]: f for f in scan["findings"]}
    assert by_path["app/config.py"]["lines"] == [[1, "url_credentials"]]
    assert by_path["tests/fixtures.py"]["lines"] == [[1, "credential_assignment"]]
    assert by_path["tests/fixtures.py"]["test"] is True
    assert by_path["tests/fixtures.py"]["sha256"] == hashlib.sha256(FIXTURES.encode()).hexdigest()
    assert "Fixture-Pass-42" not in str(blocked)
    assert (await owner(w).get(f"{exports}/{first['id']}/download")).status_code == 409

    # Only a maintainer overrides, with a justification.
    override = {"override": {"export_id": first["id"], "justification": REASON}}
    editor = await member(w, users, "editor@exports.test", "editor")
    assert (await editor.post(exports, json=override)).status_code == 403
    short = {"override": {"export_id": first["id"], "justification": "fine"}}
    assert (await owner(w).post(exports, json=short)).status_code == 422
    elsewhere = {"version_id": str(uuid4()), **override}
    assert (await owner(w).post(exports, json=elsewhere)).status_code == 422

    created = await owner(w).post(exports, json=override)
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["version_id"] == blocked["version_id"]
    assert job["options"]["include_reports"] is False  # the blocked export's options
    assert job["options"]["override"]["files"] == {
        p: f["sha256"] for p, f in by_path.items()
    }  # fmt: skip
    await build(w, job["id"])
    done = (await owner(w).get(f"{exports}/{job['id']}")).json()
    assert done["status"] == "succeeded", done["error"]
    assert (done["secret_scan"]["overridden_count"], done["secret_scan"]["blocked"]) == (2, False)
    download = await owner(w).get(f"{exports}/{job['id']}/download")
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert archive.read("tests/fixtures.py").decode() == FIXTURES
        assert archive.read("app/config.py").decode() == DEV_CONFIG
        report = archive.read("SECURITY_REPORT.md").decode()
    assert "- Findings a maintainer reviewed and overrode: 2" in report
    assert f"> {REASON}" in report
    audits = await owner_sql(
        w.owner_url,
        "SELECT action, details->>'count', details->>'blocked_export_id' FROM audit_logs "
        "WHERE action = 'export.override_findings'",
    )
    assert [tuple(a) for a in audits] == [("export.override_findings", "2", first["id"])]

    # Nothing to override on an export that was not blocked; none for an issued credential.
    again = {"override": {"export_id": job["id"], "justification": REASON}}
    refused = await owner(w).post(exports, json=again)
    assert (refused.status_code, refused.json()["code"]) == (409, "invalid_state_transition")
    await owner_sql(
        w.owner_url,
        "UPDATE export_jobs SET secret_scan = jsonb_set(secret_scan, '{hard_block}', 'true') "
        "WHERE id = :id",
        {"id": UUID(first["id"])},
    )
    hard = await owner(w).post(exports, json=override)
    assert (hard.status_code, hard.json()["code"]) == (409, "export_blocked_secrets")


CLIP = bytes(range(256)) * 8  # 2 048 bytes standing in for a video
LONG_CLIP = bytes(range(256)) * 40  # 10 240 bytes: over the limit the test sets


async def test_the_export_carries_the_delivery_proof(
    world: World,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``delivery/``: the phase demo of the run that produced the version and its readiness
    report; a clip past the size limit is skipped and the README says so."""
    w = world
    gates_on(w)
    assert w.executor.gates is not None
    exports = f"{base(w)}/exports"
    await plan_with_final(w, task_gates=["compile"])
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    state = await run_final_gates(w, w.executor.gates)
    assert state["status"] == "passed"
    await w.tick()

    store = LocalObjectStore(OBJECT_ROOT)
    (tmp_path / "001.webm").write_bytes(CLIP)
    (tmp_path / "001-01.png").write_bytes(b"\x89PNG\r\n\x1a\n\0one")
    (tmp_path / "002.webm").write_bytes(LONG_CLIP)
    results: list[dict[str, Any]] = [
        {
            "story": "REQ-0001",
            "test": "test_create_item",
            "title": "REQ-0001 Create an item",
            "status": "pass",
            "steps": [{"text": "AC-0001.1 It is listed", "ok": True, "shot": "001-01.png"}],
            "video": "001.webm",
        },
        {
            "story": "REQ-0002",
            "test": "test_list_items",
            "title": "REQ-0002 List the items",
            "status": "pass",
            "steps": [],
            "video": "002.webm",
        },
    ]
    meta = {"commit": state["commit"], "status": "pass", "recorded_at": "2026-11-20T09:00:00Z"}
    await e2e.store_demo(store, w.org, w.project, w.run_id, tmp_path, results, meta)
    review = {
        "target": 8.5,
        "max_rounds": 1,
        "origin": "run",
        "origin_run_id": str(w.run_id),
        "status": "exhausted",
        "reason": "7.9 after 1 fix round; the target is 8.5",
        "round": 1,
        "rounds": [
            {"round": 0, "run_id": str(w.run_id), "run_no": 1, "version_no": 1,
             "commit": state["commit"], "score": 7.9},
        ],
    }  # fmt: skip
    await readiness._save_state(store, w.org, w.project, review)
    monkeypatch.setattr(delivery, "MAX_MEDIA_FILE_BYTES", 4096)

    created = await owner(w).post(exports, json={})
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["options"]["include_delivery"] is True  # on by default
    await build(w, job["id"])
    done = (await owner(w).get(f"{exports}/{job['id']}")).json()
    assert done["status"] == "succeeded", done["error"]
    summary = done["secret_scan"]["delivery"]
    assert (summary["included"], summary["videos"], summary["screenshots"]) == (True, 1, 1)
    assert [s["path"] for s in summary["skipped"]] == ["delivery/demos/002-req-0002.webm"]
    assert summary["demo_run_no"] == 1

    download = await owner(w).get(f"{exports}/{job['id']}/download")
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = set(archive.namelist())
        readme = archive.read("delivery/README.md").decode()
        report = archive.read("delivery/READINESS.md").decode()
        card = json.loads(archive.read("delivery/readiness/scorecard.json"))
        loop = json.loads(archive.read("delivery/readiness/review.json"))
        clip = archive.read("delivery/demos/001-req-0001.webm")
    assert {
        "delivery/demos/001-req-0001/step-01.png",
        "app/main.py",
        "SECURITY_REPORT.md",
    } <= names
    assert "delivery/demos/002-req-0002.webm" not in names
    assert clip == CLIP
    assert "built by run #1" in readme
    assert "- REQ-0001: REQ-0001 Create an item (passed): video `demos/001-req-0001.webm`" in readme
    assert "`delivery/demos/002-req-0002.webm`: 10 KB, over the 4 KB one file may add" in readme
    assert f"- **Score: {card['overall']} / 10**" in report
    assert "Status: **exhausted** (7.9 after 1 fix round; the target is 8.5)" in report
    assert "| 0 | #1 | 1 | 7.9 |" in report
    assert any(m in report for m in ("- **PASS**", "- **WARN**", "- **FAIL**"))
    assert loop["origin_run_id"] == str(w.run_id)

    # Without the folder, as the option asks.
    lean = await owner(w).post(exports, json={"options": {"include_delivery": False}})
    assert lean.status_code == 202, lean.text
    await build(w, lean.json()["id"])
    lean_zip = await owner(w).get(f"{exports}/{lean.json()['id']}/download")
    with zipfile.ZipFile(io.BytesIO(lean_zip.content)) as archive:
        assert not any(n.startswith("delivery/") for n in archive.namelist())
