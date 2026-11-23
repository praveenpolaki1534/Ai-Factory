"""The release report (G-17): the verdict's rules, what each section says, and that it never
claims more than the evidence (:mod:`aifp.exports.release_report`); what the final checkpoint
gathers and writes for it (:mod:`aifp.orchestrator.release`); and its place in the export's
``delivery/`` folder."""

from __future__ import annotations

import json
import shutil
import stat
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from aifp.exports import appdocs, delivery, release_report
from aifp.exports.delivery import DeliveryInputs
from aifp.gates.runner import GateOutcome
from aifp.orchestrator import release
from aifp.workspace.service import WorkspaceError, WorkspaceService

COMMIT = "c0ffee" + "0" * 34


def gate(name: str, status: str = "pass", **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "gate_type": name,
        "status": status,
        "reason": None,
        "blockers": [],
        "metrics": {},
    }
    return {**base, **extra}


CARD = {
    "overall": 9.1,
    "areas": [
        {
            "label": "Security",
            "score": 9,
            "checks": [
                {"label": "Rate limits", "status": "pass"},
                {"label": "CORS", "status": "warn", "detail": "any origin in development"},
            ],
        }
    ],
}
CLEAN_SECURITY = gate(
    "security",
    metrics={"audits": [{"tool": "pip-audit", "ran": True, "reason": None}], "scanners": []},
)


def facts(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "project": "Academy LMS",
        "run_no": 7,
        "commit": COMMIT,
        "date": "2026-11-23T10:15:00+00:00",
        "checkpoint_passed": True,
        "gates": [gate("compile"), gate("unit_tests"), gate("e2e_tests"), CLEAN_SECURITY],
        "story_proof": {"verified": ["US-001", "US-002"], "failing": []},
        "story_proof_checkpoint": "final",
        "stories_in_scope": ["US-001", "US-002"],
        "review_findings": [],
        "test_integrity": [],
        "scorecard": CARD,
        "target": 8.5,
        "env_check": {
            "covered": True,
            "stack": "Python with pydantic-settings",
            "settings_file": "app/core/config.py",
            "example_file": ".env.example",
            "variables": 31,
            "missing": [],
        },
        "migration": {"status": "pass", "reason": None, "source": "the final checkpoint"},
        "dependencies_added": None,
        "documents": [
            {"path": "docs/API.md", "written": True, "source": "the FastAPI routers"},
            {"path": "docs/DATA_MODEL.md", "written": False, "reason": "no SQLAlchemy model"},
        ],
    }
    return {**base, **changes}


# --- the verdict ------------------------------------------------------------------------------


def test_ready_only_when_the_checkpoint_passed_and_nothing_is_open() -> None:
    report = release_report.build(facts())
    assert report["verdict"] == {
        "status": "ready",
        "label": "Ready",
        "rule": "The final checkpoint passed and nothing that was checked is open.",
        "blocking": [],
        "open_items": [],
    }
    assert (report["commit"], report["run_no"], report["date"][:10]) == (COMMIT, 7, "2026-11-23")


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"gates": [gate("compile"), gate("e2e_tests", "warn", reason="2 story tests failing")]},
         "the e2e_tests gate passed with warnings"),
        ({"story_proof": {"verified": ["US-001"], "failing": ["US-002"]}},
         "1 user story(ies) not verified"),
        ({"story_proof": {"verified": ["US-001"], "failing": []}},
         "1 user story(ies) never run in a browser"),
        ({"story_proof": None}, "2 user story(ies) never run in a browser"),
        ({"review_findings": [{"severity": "warning", "blocking": False, "file": "a.py",
                               "summary": "N+1 query"}]},
         "1 review finding(s) listed for the owners"),
        ({"test_integrity": [{"task": "T-3", "findings": ["tests/test_a.py: removed 2 tests"]}]},
         "1 task(s) weakened or removed tests"),
        ({"scorecard": {**CARD, "overall": 7.9}},
         "the readiness score 7.9 is under the target 8.5"),
        ({"scorecard": None}, "the readiness scorecard could not be computed"),
        ({"env_check": {"covered": True, "example_file": ".env.example", "variables": 3,
                        "missing": ["SMTP_HOST"], "settings_file": "app/config.py"}},
         "1 settings variable(s) missing from .env.example"),
    ],
)  # fmt: skip
def test_anything_open_makes_it_ready_with_open_items(changes: dict[str, Any], says: str) -> None:
    report = release_report.build(facts(**changes))
    assert report["verdict"]["status"] == "ready_with_open_items"
    assert report["verdict"]["label"] == "Ready with open items"
    assert says in report["verdict"]["open_items"]
    assert report["verdict"]["blocking"] == []


def test_a_softened_dependency_advisory_and_a_code_warning_are_open_items() -> None:
    security = gate(
        "security",
        "warn",
        reason="1 dependency advisory(ies) of high or critical severity; listed for review",
        blockers=[
            {
                "source": "dependency_audit",
                "tool": "npm audit",
                "package": "lodash",
                "advisory": "GHSA-1",
                "vulnerability_severity": "high",
                "summary": "lodash <4.17.21 is affected by GHSA-1 (high)",
            }
        ],
        metrics={
            "audits": [{"tool": "npm audit", "ran": True}],
            "code_warnings": [
                {"source": "code_check", "file": "Dockerfile", "line": 9, "rules": ["x"],
                 "summary": "The API runs as one process"}
            ],
            "dependency_warnings": [
                {"source": "dependency_audit", "tool": "pip-audit", "package": "jinja2",
                 "advisory": "PYSEC-2", "summary": "jinja2 3.1.2 is affected by PYSEC-2"},
                {"source": "code_check", "file": "Dockerfile", "line": 9, "rules": ["x"],
                 "summary": "The API runs as one process"},
            ],
        },
    )  # fmt: skip
    report = release_report.build(facts(gates=[gate("compile"), security]))
    assert report["verdict"]["status"] == "ready_with_open_items"
    assert (
        "1 dependency advisory(ies) of high or critical severity" in report["verdict"]["open_items"]
    )
    assert "1 security finding(s) in the code" in report["verdict"]["open_items"]
    assert [(a["package"], a["severity"]) for a in report["security"]["advisories"]] == [
        ("jinja2", "unknown"),
        ("lodash", "high"),
    ]
    assert len(report["security"]["findings"]) == 1  # the same warning listed twice is one


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"checkpoint_passed": False,
          "gates": [gate("unit_tests", "fail", blockers=[{"summary": "test_total failed"}])]},
         "the unit_tests gate failed"),
        ({"checkpoint_passed": False, "gates": [gate("compile", "error", reason="sandbox")]},
         "the compile gate could not run"),
        ({"checkpoint_passed": False, "gates": [gate("backend_start", "not_run", reason="x")]},
         "mandatory gates did not run: backend_start"),
        ({"review_findings": [{"severity": "error", "blocking": True, "file": "a.py",
                               "summary": "IDOR"}]},
         "1 blocking review finding(s) are open"),
    ],
)  # fmt: skip
def test_a_failed_checkpoint_or_a_blocking_finding_is_not_ready(
    changes: dict[str, Any], says: str
) -> None:
    report = release_report.build(facts(**changes))
    assert report["verdict"]["status"] == "not_ready"
    assert report["verdict"]["label"] == "Not ready"
    assert says in report["verdict"]["blocking"]


def test_a_failed_checkpoint_is_never_ready_even_when_every_gate_listed_passed() -> None:
    report = release_report.build(facts(checkpoint_passed=False))
    assert report["verdict"]["status"] == "not_ready"
    assert report["verdict"]["blocking"] == ["the final checkpoint did not pass"]


# --- never more than the evidence ---------------------------------------------------------------


def test_a_gate_says_what_it_established_and_nothing_when_it_did_not_run() -> None:
    report = release_report.build(
        facts(
            gates=[
                gate("unit_tests", metrics={"reused_from": "x"}),
                gate("e2e_tests", "not_run", reason="the runner has no browser image"),
                gate("accessibility", "warn", reason="3 violations listed"),
            ]
        )
    )
    by_gate = {g["gate"]: g for g in report["gates"]}
    assert by_gate["unit_tests"]["proved"] == (
        "the unit tests pass (evidence of an earlier checkpoint on the same code)"
    )
    assert by_gate["e2e_tests"]["proved"] == (
        "nothing: it did not run (the runner has no browser image)"
    )
    assert by_gate["accessibility"]["proved"] == "passed with warnings: 3 violations listed"


def test_what_was_not_checked_is_always_listed_and_never_counted_as_passed() -> None:
    report = release_report.build(
        facts(
            gates=[gate("compile"), gate("security", metrics={"audits": [
                {"tool": "pip-audit", "ran": False, "reason": "no advisory database"}],
                "scanners": [{"tool": "semgrep", "ran": False, "reason": "no scanner image"}]})],
            env_check={"covered": False, "reason": "no pydantic-settings class"},
            migration=None,
        )
    )  # fmt: skip
    listed = {item["what"]: item["reason"] for item in report["not_checked"]}
    assert listed["unit_tests gate"] == "not part of this run's final checkpoint"
    assert listed["performance gate"] == "not part of this run's final checkpoint"
    assert "compile gate" not in listed  # it ran
    assert listed["dependency audit (pip-audit)"] == "no advisory database"
    assert listed["scanner (semgrep)"] == "no scanner image"
    assert listed["settings against .env.example"] == "no pydantic-settings class"
    assert listed["database migrations"] == "no migration gate ran in this run"
    assert "does not record" in listed["new dependencies"]
    assert listed["docs/DATA_MODEL.md"] == "no SQLAlchemy model"
    assert "docs/API.md" not in listed  # it was written
    # Stories with no proof are not "verified" by a passing checkpoint.
    unproven = release_report.build(facts(story_proof=None))
    assert unproven["stories"]["verified"] == []
    assert [s["story"] for s in unproven["stories"]["not_run"]] == ["US-001", "US-002"]
    assert (
        "no checkpoint of this run ran the stories" in unproven["stories"]["not_run"][0]["reason"]
    )


def test_review_findings_are_listed_worst_first_and_counted_by_severity() -> None:
    report = release_report.build(
        facts(
            review_findings=[
                {"severity": "warning", "blocking": False, "file": "b.py", "summary": "naming"},
                {"severity": "error", "blocking": False, "file": "a.py", "line": 3,
                 "category": "security", "summary": "missing owner check", "task": "T-9"},
            ]
        )
    )  # fmt: skip
    assert report["review_findings"]["by_severity"] == {"error": 1, "warning": 1}
    assert [f["file"] for f in report["review_findings"]["items"]] == ["a.py", "b.py"]


# --- the Markdown ---------------------------------------------------------------------------------


def test_the_markdown_is_rendered_from_the_json_alone_and_states_the_rule() -> None:
    report = release_report.build(
        facts(
            story_proof={"verified": ["US-001"], "failing": ["US-002"]},
            review_findings=[
                {"severity": "error", "blocking": False, "category": "security", "file": "a.py",
                 "line": 3, "summary": "missing owner check"}
            ],
            test_integrity=[{"task": "T-3", "findings": ["tests/test_a.py: removed 2 test(s)"]}],
        )
    )  # fmt: skip
    text = release_report.markdown(json.loads(json.dumps(report)))  # the stored twin renders it
    assert text.startswith("# Release report\n")
    assert f"- Commit: `{COMMIT[:12]}`" in text
    assert "- Run: #7" in text
    assert "- Date: 2026-11-23" in text
    assert (
        "**Verdict: Ready with open items.** The final checkpoint passed; the items below are "
        "open." in text
    )
    assert "| unit_tests | PASS | the unit tests pass |" in text
    assert "- Verified in a browser (1): US-001" in text
    assert "  - US-002: its browser test did not pass at the last check" in text
    assert "- **error** (security, `a.py:3`): missing owner check" in text
    assert "- Task `T-3`:\n  - tests/test_a.py: removed 2 test(s)" in text
    assert "Score 9.1 / 10, target 8.5 (met); 0 failing check(s), 1 warning(s)." in text
    assert "Every one of the 31 variable(s) `app/core/config.py` reads is listed" in text
    assert "The migration gate: **PASS** (the final checkpoint)" in text
    assert "## What was not checked" in text
    assert "- performance gate: not part of this run's final checkpoint" in text
    assert "no model wrote it" in text
    assert release_report.markdown(report) == text  # deterministic
    assert "version 12" in release_report.markdown({**report, "version_no": 12})


# --- what the checkpoint gathers ----------------------------------------------------------------


def task(key: str, **values: Any) -> dict[str, Any]:
    base = {
        "key": key,
        "title": key,
        "role": "backend_dev",
        "status": "completed",
        "cause": "plan",
        "requirement_keys": [],
        "summary": "",
        "mandatory": True,
    }
    return {**base, **values}


def test_release_notes_list_finished_features_fixes_and_what_is_open() -> None:
    requirements: dict[str, dict[str, Any]] = {
        "US-001": {"title": "Sign in", "description": "People sign in.", "parent": None},
        "AC-001.1": {"title": "wrong password", "description": "", "parent": "US-001"},
        "US-002": {"title": "Checkout", "description": "People pay.", "parent": None},
    }
    features, fixes, open_items = release.notes_from(
        [
            task("auth-api", requirement_keys=["US-001"]),
            task("auth-ui", requirement_keys=["AC-001.1"], role="frontend_dev"),
            task("checkout-api", requirement_keys=["US-002"]),
            task("checkout-ui", requirement_keys=["US-002"], status="failed"),
            task("debug-1", role="debugging", cause="debug", summary="Fixed the total."),
            task("optional", status="failed", mandatory=False),
        ],
        requirements,
        {
            "sprint-1": {"status": "failed", "reason": "unit_tests: 2 failing"},
            # Passed with a story failure listed for review (softened after its debug cycles).
            "sprint-2": {"status": "passed", "stories": {"verified": [], "failing": ["US-002"]}},
            # Being fixed: what its last failed check saw is not this commit's verdict.
            "final": {"status": "running", "stories": {"verified": [], "failing": ["US-001"]}},
        },
    )
    assert features == [("US-001 Sign in", "People sign in.")]  # US-002 has an unfinished task
    assert fixes == ["Fixed the total."]
    assert open_items == [
        "Task not completed (failed): checkout-ui",
        "Checkpoint sprint-1 failed: unit_tests: 2 failing",
        "Story US-002 is not verified: its browser test did not pass at the last check",
    ]
    # A run whose tasks name no requirement lists what its building tasks did.
    plain, _, _ = release.notes_from(
        [task("orders", title="Orders API", summary="CRUD."), task("review", role="code_review")],
        {},
        {},
    )
    assert plain == [("Orders API", "CRUD.")]


def test_review_findings_come_from_each_reviews_latest_result() -> None:
    failing = SimpleNamespace(
        status="fail",
        task_key="review-1",
        result={
            "blockers": [{"id": "F1", "severity": "error", "file": "a.py", "summary": "IDOR"}],
            "metrics": {
                "non_blocking": [
                    {"severity": "warning", "file": "b.py", "summary": "naming"},
                    {"severity": "info", "file": "c.py", "summary": "nit"},
                ]
            },
        },
    )
    softened = SimpleNamespace(
        status="warn",
        task_key="review-2",
        result={"blockers": [{"severity": "error", "file": "d.py", "summary": "left"}]},
    )
    found = release.review_findings([failing, softened])
    assert [(f["file"], f["blocking"], f["task"]) for f in found] == [
        ("a.py", True, "review-1"),
        ("b.py", False, "review-1"),  # the info finding is not an open item
        ("d.py", False, "review-2"),  # recorded for the owners after the fix rounds: not blocking
    ]


def test_the_story_proof_is_the_final_checks_else_the_latest_earlier_checkpoints() -> None:
    states: dict[str, dict[str, Any]] = {
        "sprint-1": {"stories": {"verified": ["US-001"], "failing": []}},
        "sprint-2": {"stories": {"verified": ["US-001", "US-002"], "failing": []}},
        "final": {"status": "running"},
    }
    order = ["sprint-1", "sprint-2", "final"]
    own = {"verified": ["US-003"], "failing": []}
    assert release.story_facts(own, states, order) == (own, "final")
    assert release.story_facts(None, states, order) == (states["sprint-2"]["stories"], "sprint-2")
    assert release.story_facts(None, {"final": {}}, order) == (None, None)


def test_a_gate_outcome_is_read_with_its_softened_status_and_blockers() -> None:
    outcome = GateOutcome("security", "warn", blockers=[{"summary": "x"}], reason="listed")
    assert release.outcome_view(outcome) == {
        "gate_type": "security",
        "status": "warn",
        "reason": "listed",
        "blockers": [{"summary": "x"}],
        "metrics": {},
    }


# --- what is written, kept and removed ----------------------------------------------------------

MODELS = b'class A(Base):\n    __tablename__ = "a"\n    id = Column(Integer, primary_key=True)\n'


def test_documents_are_written_where_they_can_be_and_never_as_placeholders() -> None:
    write, remove, done = release.plan_documents({"app/models.py": MODELS}, (3, "## Run 3\n"))
    assert sorted(write) == ["docs/DATA_MODEL.md", "docs/RELEASE_NOTES.md"]
    assert remove == []
    by_path = {d["path"]: d for d in done.documents}
    assert by_path["docs/DATA_MODEL.md"]["written"] is True
    assert by_path["docs/API.md"]["written"] is False
    assert "no FastAPI routes were found" in by_path["docs/API.md"]["reason"]
    assert done.env_check is not None
    assert done.env_check["covered"] is False


def test_someone_elses_file_is_kept_and_the_platforms_own_stale_ones_are_removed() -> None:
    own = (appdocs.MARKER + "\n\n# API reference\n").encode()
    files = {
        "app/models.py": MODELS,
        "docs/API.md": own,  # generated before; the routes are gone now
        "docs/DATA_MODEL.md": b"# Our data model\n\nWritten by the team.\n",
    }
    write, remove, done = release.plan_documents(files, (3, "## Run 3\n"))
    assert sorted(write) == ["docs/RELEASE_NOTES.md"]
    assert remove == ["docs/API.md"]
    by_path = {d["path"]: d for d in done.documents}
    assert by_path["docs/DATA_MODEL.md"]["written"] is False
    assert "did not generate" in by_path["docs/DATA_MODEL.md"]["reason"]


def _force_remove(function: Any, path: str, _: Any) -> None:
    Path(path).chmod(stat.S_IWRITE)
    function(path)


@pytest.fixture
def workspace() -> Iterator[WorkspaceService]:
    root = Path(tempfile.mkdtemp(prefix="aifp-ws-"))  # short: git worktrees on Windows
    try:
        yield WorkspaceService(root)
    finally:
        shutil.rmtree(root, onexc=_force_remove)


async def test_generated_documents_are_one_commit_and_only_their_own_paths(
    workspace: WorkspaceService,
) -> None:
    org, project = uuid4(), uuid4()
    await workspace.ensure_repo(org, project)
    base = await workspace.ensure_run_branch(org, project, 1)
    docs = {"docs/API.md": b"# API\n", "docs/RELEASE_NOTES.md": b"# Notes\n"}
    first = await workspace.commit_generated(org, project, 1, docs, message="docs: generated")
    assert first is not None
    assert first != base
    tree = {f.path for f in await workspace.tree(org, project, first)}
    assert {"docs/API.md", "docs/RELEASE_NOTES.md"} <= tree
    # The same content again: no commit (the documents are deterministic).
    assert (
        await workspace.commit_generated(org, project, 1, docs, message="docs: generated") is None
    )
    # A document that is no longer produced goes; removing what is not there is nothing.
    second = await workspace.commit_generated(
        org, project, 1, {}, remove=["docs/API.md", "docs/DATA_MODEL.md"], message="docs: generated"
    )
    assert second is not None
    assert "docs/API.md" not in {f.path for f in await workspace.tree(org, project, second)}
    assert (
        await workspace.commit_generated(
            org, project, 1, {}, remove=["docs/DATA_MODEL.md"], message="docs: generated"
        )
        is None
    )
    for path in (
        "README.md",
        "app/main.py",
        ".ai-factory/RULES.md",
        "docs/other.md",
        "delivery/RELEASE_REPORT.md",
    ):
        with pytest.raises(WorkspaceError):
            await workspace.commit_generated(org, project, 1, {path: b"x"}, message="docs: x")
    # The tree hash is the commit's files: equal for equal trees (G-18).
    assert await workspace.tree_of(workspace.repo_dir(org, project), second) is not None
    assert await workspace.tree_of(workspace.repo_dir(org, project), "f" * 40) is None


class Store:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def exists(self, key: str) -> bool:
        return key in self.objects

    async def read_head(self, key: str, max_bytes: int) -> bytes:
        return self.objects[key][:max_bytes]


async def test_the_stored_report_is_found_by_commit_and_a_broken_one_is_none() -> None:
    org, project, store = uuid4(), uuid4(), Store()
    assert await release.stored(store, org, project, COMMIT) is None  # type: ignore[arg-type]
    report = release_report.build(facts())
    store.objects[release.key_for(org, project, COMMIT)] = json.dumps(report).encode()
    assert await release.stored(store, org, project, COMMIT) == report  # type: ignore[arg-type]
    store.objects[release.key_for(org, project, COMMIT)] = b"{not json"
    assert await release.stored(store, org, project, COMMIT) is None  # type: ignore[arg-type]
    assert release.key_for(org, project, COMMIT).endswith(f"release-reports/{COMMIT}.json")


# --- the export's delivery folder -----------------------------------------------------------------


def test_the_delivery_folder_carries_the_report_and_its_json_twin_with_the_version() -> None:
    report = release_report.build(
        facts(story_proof={"verified": ["US-001"], "failing": ["US-002"]})
    )
    skipped: list[delivery.Skipped] = []
    files = dict(
        delivery.text_files(
            DeliveryInputs(run_no=7, release_report=report),
            version_no=12,
            commit=COMMIT,
            root="delivery",
            included=[],
            skipped=skipped,
        )
    )
    assert skipped == []
    text = files["delivery/RELEASE_REPORT.md"].decode()
    assert "**Verdict: Ready with open items.**" in text
    assert "- Run: #7, version 12" in text
    twin = json.loads(files["delivery/RELEASE_REPORT.json"])
    assert (twin["version_no"], twin["verdict"]["status"]) == (12, "ready_with_open_items")
    readme = files["delivery/README.md"].decode()
    assert (
        "`RELEASE_REPORT.md`: what the final check established (verdict: Ready with open items)"
        in readme
    )


def test_a_version_without_a_final_check_has_no_report_and_the_readme_says_so() -> None:
    files = dict(
        delivery.text_files(
            DeliveryInputs(run_no=7),
            version_no=3,
            commit=COMMIT,
            root="delivery",
            included=[],
            skipped=[],
        )
    )
    assert "delivery/RELEASE_REPORT.md" not in files
    assert "No release report is on record for this version" in files["delivery/README.md"].decode()


# --- best effort: the checkpoint never fails for them ---------------------------------------------


def broken_sessions() -> Any:
    msg = "the database is away"
    raise OSError(msg)


async def test_documents_that_cannot_be_generated_say_why_and_nothing_is_raised() -> None:
    done = await release.write_documents(broken_sessions, None, uuid4(), uuid4())  # type: ignore[arg-type]
    assert done.commit is None
    assert [d["path"] for d in done.documents] == [
        "docs/API.md",
        "docs/DATA_MODEL.md",
        "docs/RELEASE_NOTES.md",
    ]
    assert all(d["written"] is False and "OSError" in d["reason"] for d in done.documents)


async def test_a_report_that_cannot_be_built_is_none_and_nothing_is_raised() -> None:
    report = await release.record(
        broken_sessions,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,
        uuid4(),
        uuid4(),
        head=COMMIT,
        outcomes=[GateOutcome("compile", "pass")],
        passed=True,
        story_proof=None,
        generated=None,
    )
    assert report is None
