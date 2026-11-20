"""The browser audit's gates, ``accessibility`` and ``performance`` (aifp.gates.webaudit), through
the gate runner with a fake sandbox client: the web app built, the backend serving it started,
one audit for both gates, their results kept in the run's summary and served by the gates API
with the others; ``e2e_tests`` serves the app the same way. And a checkpoint never fails because
the audit could not run, nor (at a build's checkpoints) because of what it found.

The audit script itself runs in the runner's Playwright image (sandbox_runner.audit); the fake
client writes what it would have."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.gates import webaudit
from aifp.gates.runner import GateOutcome, GateRunner
from aifp.orchestrator import service
from aifp.orchestrator.plan import validate
from aifp.sandbox.client import ExecResult, LocalProcessSandbox, ServiceHandle
from aifp.sandbox.service import SandboxService
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_checkpoints import run_checkpoint
from tests.integration.test_gates_runtime import turns
from tests.integration.test_run_views import base, owner
from tests.unit.test_webaudit import BUTTON, CONTRAST, page

PACKAGE = {
    "name": "web",
    "private": True,
    "scripts": {"dev": "vite", "build": "vite build"},
    "devDependencies": {"vite": "^5.0.0", "react": "^18.0.0"},
}
AUDIT = {
    "signed_in": True,
    "sign_in_error": None,
    "pages_source": "navigation",
    "pages": [
        page("/login"),
        page("/", lcp_ms=3900),
        page("/tasks", BUTTON, CONTRAST),
    ],
}
STORY = {
    "file": "e2e/test_sign_in.py", "test": "test_sign_in", "story": "Sign in",
    "title": "Sign in", "status": "pass", "error": None,
    "steps": [{"text": "Signs in", "ok": True, "at_ms": 5, "shot": None}], "duration_ms": 900,
}  # fmt: skip


class FakeBrowser(LocalProcessSandbox):
    """Runs nothing: the build makes a ``dist``, the backend answers, the browser companion
    writes the results it is given (None: the backend has no browser)."""

    host = "fake"

    def __init__(self, audit: dict[str, Any] | None, *, serves: int = 200) -> None:
        self.audit_results = audit
        self.serves = serves
        self.execs: list[list[str]] = []
        self.services: list[dict[str, str]] = []
        self.audits: list[dict[str, Any]] = []
        self.stopped = 0

    async def exec(
        self,
        workdir: Path,
        argv: list[str],
        *,
        cwd: str = ".",
        env: dict[str, str] | None = None,
        timeout_s: int = 900,
        egress: str | None = None,
        image: str | None = None,
    ) -> ExecResult:
        self.execs.append(argv)
        if argv[-1] == "build":
            dist = workdir / cwd / "dist"
            dist.mkdir(parents=True, exist_ok=True)
            (dist / "index.html").write_text("<div id=root></div>", encoding="utf-8")
        return ExecResult("exited", 0, "built in 0.4s\n", "", 400)

    async def start_service(
        self,
        workdir: Path,
        name: str,
        argv: list[str],
        *,
        port: int,
        env: dict[str, str] | None = None,
        cwd: str = ".",
        image: str | None = None,
        config_env: dict[str, str] | None = None,
    ) -> ServiceHandle:
        self.services.append(dict(config_env or {}))
        return ServiceHandle(name=name, port=port)

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        return self.serves if path == "/" else 200

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        return None

    async def stop_service(self, handle: ServiceHandle) -> str:
        self.stopped += 1
        return "INFO: Uvicorn running\nINFO: Shutting down\n"

    async def audit(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        pages: list[str] | None = None,
        max_pages: int = 10,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 600,
    ) -> dict[str, Any] | None:
        self.audits.append({"port": port, "out_dir": out_dir, "admin_email": admin_email})
        if self.audit_results is None:
            return None
        target = workdir / out_dir / "results.json"
        target.write_text(json.dumps(self.audit_results), encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "output_tail": ""}

    async def e2e(
        self,
        workdir: Path,
        image: str | None,
        *,
        port: int,
        out_dir: str,
        tests_dir: str = "e2e",
        record: bool = False,
        stories: list[str] | None = None,
        admin_email: str = "",
        admin_password: str = "",
        timeout_s: int = 900,
    ) -> dict[str, Any] | None:
        (workdir / out_dir / "results.json").write_text(json.dumps([STORY]), encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "output_tail": ""}


def web_app(root: Path) -> Path:
    """A FastAPI backend with a React/Vite web app next to it, and one end-to-end test."""
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app" / "main.py").write_text(
        "from fastapi import FastAPI\n\napp = FastAPI()\n", encoding="utf-8"
    )
    (root / "frontend").mkdir()
    (root / "frontend" / "package.json").write_text(json.dumps(PACKAGE), encoding="utf-8")
    (root / "e2e").mkdir()
    (root / "e2e" / "test_sign_in.py").write_text("STORY = 'Sign in'\n", encoding="utf-8")
    return root


async def run_gates(
    w: World, client: FakeBrowser, root: Path, gates: list[str], **kwargs: Any
) -> dict[str, GateOutcome]:
    runner = GateRunner(w.sessions, SandboxService(w.sessions, client), probe_timeout_s=5)
    outcomes = await runner.run(
        organization_id=w.org,
        project_id=w.project,
        run_id=w.run_id,
        task_id=None,
        gates=gates,
        workdir=root,
        commit_sha="a" * 40,
        scope="final",
        **kwargs,
    )
    return {o.gate_type: o for o in outcomes}


async def test_one_audit_feeds_both_gates_and_they_are_served_with_the_others(
    world: World,  # noqa: F811
    tmp_path: Path,
) -> None:
    w = world
    root = web_app(tmp_path / "app")
    client = FakeBrowser(AUDIT)
    by_gate = await run_gates(w, client, root, ["e2e_tests", "accessibility", "performance"])

    # e2e_tests serves the app as before; the audit serves it once more, for both its gates.
    assert by_gate["e2e_tests"].status == "pass", by_gate["e2e_tests"]
    assert client.execs.count(["npm", "run", "build"]) == 2
    assert len(client.audits) == 1
    assert client.stopped == 2  # every server stopped
    served = client.services[-1]
    assert served["FRONTEND_DIST"] == "frontend/dist"
    assert served["ADMIN_EMAIL"] == client.audits[0]["admin_email"] == "e2e-admin@example.test"
    assert len(served["ADMIN_PASSWORD"]) > 20

    a11y, perf = by_gate["accessibility"], by_gate["performance"]
    # A critical violation blocks where the audit may block (a test run asks for it).
    assert (a11y.status, a11y.blocking) == ("fail", True)
    assert [b["rule"] for b in a11y.blockers] == ["button-name", "color-contrast"]
    assert a11y.metrics["by_impact"]["critical"] == 1
    assert a11y.command[0] == "audit"
    assert (perf.status, perf.blocking) == ("warn", False)
    assert perf.blockers[0]["summary"] == (
        "/: largest contentful paint 3900 ms is over the budget of 2500 ms"
    )
    # Nothing the gates made is left in the work tree.
    assert not (root / "frontend" / "dist").exists()
    assert not list(root.glob(".aifp-audit-*"))
    assert not list(root.glob(".aifp-e2e-*"))

    # Their names are not in the database's gate checks: kept in the run's summary, their
    # commands recorded without a gate type.
    stored = await owner_sql(w.owner_url, "SELECT gate_type FROM quality_gate_results")
    assert sorted(r[0] for r in stored) == ["e2e_tests"]
    [kept] = await owner_sql(
        w.owner_url, "SELECT summary -> 'web_gates' FROM execution_runs WHERE id = :r",
        {"r": w.run_id},
    )  # fmt: skip
    records = kept[0] if isinstance(kept[0], list) else json.loads(kept[0])
    assert [(r["gate_type"], r["status"], r["scope"]) for r in records] == [
        ("accessibility", "fail", "final"),
        ("performance", "warn", "final"),
    ]
    execs = await owner_sql(
        w.owner_url,
        "SELECT gate_type, gate_scope, status FROM sandbox_execs WHERE id = ANY(:ids)",
        {"ids": [str(e) for e in a11y.exec_ids]},
    )
    assert len(execs) == len(a11y.exec_ids) == 2  # the build and the server
    assert {(r[0], r[1]) for r in execs} == {(None, None)}

    # The Delivery page's list has them next to e2e_tests, and their evidence opens.
    listed = await owner(w).get(f"{base(w)}/gates", params={"run_id": str(w.run_id)})
    assert listed.status_code == 200, listed.text
    items = {i["gate_type"]: i for i in listed.json()["items"]}
    assert set(items) == {"accessibility", "e2e_tests", "performance"}
    assert (items["accessibility"]["status"], items["accessibility"]["blockers_count"]) == (
        "fail",
        2,
    )
    assert items["accessibility"]["summary"].startswith("critical button-name")
    detail = await owner(w).get(f"{base(w)}/gates/{items['accessibility']['id']}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["result"]["gate_type"] == "accessibility"
    assert body["result"]["metrics"]["rules"][0]["help_url"].startswith("https://dequeuniversity")
    assert len(body["evidence_exec_ids"]) == 2
    history = await owner(w).get(
        f"{base(w)}/gates", params={"run_id": str(w.run_id), "history": "true", "limit": 2}
    )
    assert [i["gate_type"] for i in history.json()["items"]] == ["performance", "accessibility"]
    older = await owner(w).get(
        f"{base(w)}/gates",
        params={
            "run_id": str(w.run_id),
            "history": "true",
            "cursor": history.json()["next_cursor"],
        },
    )
    assert [i["gate_type"] for i in older.json()["items"]] == ["e2e_tests"]


async def test_at_a_builds_checkpoint_the_audit_only_warns(
    world: World,  # noqa: F811
    tmp_path: Path,
) -> None:
    w = world
    root = web_app(tmp_path / "app")
    by_gate = await run_gates(
        w,
        FakeBrowser(AUDIT),
        root,
        ["accessibility", "performance"],
        advisory=frozenset(webaudit.GATES),
    )
    a11y = by_gate["accessibility"]
    assert (a11y.status, a11y.blocking) == ("warn", False)
    assert a11y.reason is not None
    assert a11y.reason.endswith("not blocking here")
    assert {b["severity"] for b in a11y.blockers} == {"warning"}


async def test_an_audit_that_cannot_run_is_not_run_with_its_reason(
    world: World,  # noqa: F811
    tmp_path: Path,
) -> None:
    w = world
    root = web_app(tmp_path / "app")
    no_browser = await run_gates(w, FakeBrowser(None), root, ["accessibility", "performance"])
    for gate in webaudit.GATES:
        outcome = no_browser[gate]
        assert outcome.status == "not_run"
        assert outcome.reason == "the browser audit needs the sandbox-runner's browser image"
    not_served = await run_gates(
        w, FakeBrowser(AUDIT, serves=404), root, ["accessibility", "performance"]
    )
    reason = not_served["performance"].reason or ""
    assert not_served["performance"].status == "not_run"
    assert reason.startswith("the web app could not be served: the backend does not serve")
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "README.md").write_text("no code", encoding="utf-8")
    nothing = await run_gates(w, FakeBrowser(AUDIT), tmp_path / "api", ["accessibility"])
    assert (nothing["accessibility"].status, nothing["accessibility"].reason) == (
        "not_run",
        "the browser audit needs a backend and a web app",
    )
    no_sandbox = GateRunner(w.sessions, None)
    [outcome] = await no_sandbox.run(
        organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
        gates=["performance"], workdir=root, commit_sha="b" * 40, scope="checkpoint",
    )  # fmt: skip
    assert (outcome.status, outcome.reason) == ("not_run", "no sandbox backend is configured")


async def test_a_checkpoint_never_fails_because_the_audit_could_not_run(
    world: World,  # noqa: F811
) -> None:
    w = world
    graph = {
        "schema_version": 1,
        "tasks": [task("service", owned_paths=["app/**", "tests/**"], gates=[])],
        "checkpoints": [
            {"name": "final", "after": ["service"], "gates": ["accessibility", "performance"]}
        ],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await w.tick()
    w.provider.turns = turns(201)
    assert await w.execute("service") is Outcome.REPORTED
    await w.tick()
    # No sandbox backend at all: both gates are not_run, and the checkpoint still passes.
    final = await run_checkpoint(w, GateRunner(w.sessions, None), "final")
    assert final["status"] == "passed", final
    assert final["gates"] == {"accessibility": "not_run", "performance": "not_run"}
