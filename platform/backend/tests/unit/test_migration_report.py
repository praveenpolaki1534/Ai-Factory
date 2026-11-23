"""The migration report (15 §12) from what a run recorded: the laravel-mini AppModel, its
matrix and golden cases, requirements with their impl_status, gate results and test runs."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aifp.analysis.extract import analyse
from aifp.migration import compat, golden, plan, snapshot
from aifp.migration.report import ReportInputs, build

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def _inputs(run_status: str, gates: dict[str, dict[str, Any]]) -> ReportInputs:
    result = analyse(FIXTURES / "laravel-mini")
    model, stack = result["app_model"], str(result["stack"])
    model["source"]["commit"] = "0123456789abcdef0123456789abcdef01234567"
    matrix = compat.classify(model, stack)
    assert matrix is not None
    specs = plan.requirements(model, matrix)
    requirements = [
        {"req_key": f"REQ-{n:04d}", "title": s.title, "priority": s.priority,
         "module_key": s.module_key, "element": s.element_id,
         "impl_status": "partial" if s.element_id == "EP-comment-store" else "implemented"}
        for n, s in enumerate(specs, 1)
    ]  # fmt: skip
    started = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
    job = {
        "id": "job", "run_id": "run", "project_id": "project",
        "source_stack": {"backend": "laravel@11"}, "target_stack": {}, "strategy": "complete",
        "scope": "all", "preservation": "strict", "data_migration": "none",
        "test_requirements": {}, "stage": "done" if run_status == "completed" else "fix_loop",
        "mapping_summary": {}, "modules_total": 3, "modules_done": 3,
        "equivalence_summary": {}, "error": None, "run_no": 4, "run_status": run_status,
        "started_at": started, "run_completed_at": datetime(2026, 11, 18, 9, 42, tzinfo=UTC),
        "failure_reason": None,
    }  # fmt: skip
    return ReportInputs(
        job=job,
        model=model,
        matrix=matrix,
        golden=golden.cases(model),
        gates=gates,
        requirements=requirements,
        cost_usd=3.4567,
        tests=[
            {
                "suite": "unit",
                "framework": "pytest",
                "status": "passed",
                "total": 41,
                "passed": 41,
                "failed": 0,
                "skipped": 0,
                "errored": 0,
            }
        ],
        generated_at=datetime(2026, 11, 18, 10, 0, tzinfo=UTC),
    )


def _gate(status: str, **metrics: Any) -> dict[str, Any]:
    return {"status": status, "scope": "final", "reason": None, "metrics": metrics,
            "blockers": [], "commit_sha": "c" * 40, "at": "2026-11-18T09:40:00+00:00"}  # fmt: skip


def test_a_completed_migration_reports_every_section() -> None:
    cases = [
        {"case_id": "GC-post-store-anonymous", "equal": False, "status": 201,
         "difference": "status 201, expected 401", "kind": "anonymous", "class": "critical"},
    ]  # fmt: skip
    body, markdown = build(
        _inputs(
            "completed",
            {
                "requirements_coverage": _gate("pass"),
                "equivalence": _gate(
                    "fail", equal=13, different=1, critical_equal=11, runtime_cases=0, cases=cases
                ),
                "unit_tests": _gate("pass"),
            },
        )
    )
    assert body["kind"] == "final"
    summary = body["summary"]
    assert summary["gates"]["equivalence"] == "fail"
    assert summary["impl_status"]["implemented"] == 17  # 16 elements and the login screen
    assert summary["impl_status"]["partial"] == 1
    assert (summary["cost_usd"], summary["duration_s"]) == (3.4567, 42 * 60)
    eq = body["equivalence"]
    assert eq["differences"] == [
        {"case_id": "GC-post-store-anonymous",
         "statement": "POST /api/posts without signing in answers 401",
         "difference": "status 201, expected 401", "class": "critical"},
    ]  # fmt: skip
    store = next(e for e in eq["per_endpoint"] if e["endpoint_id"] == "EP-post-store")
    assert (store["label"], store["cases"], store["critical"]) == ("POST /api/posts", 2, 2)
    # Every construct the migration cannot carry over as it is has an entry: the scheduled job
    # and runtime equivalence (laravel-mini has no manual element and no gap).
    categories = {x["element"]: x["category"] for x in body["limitations"]}
    assert categories["equivalence"] == "runtime_only"
    assert categories["JOB-send-post-digest"] == "external"
    assert any("1 requirement is not implemented" in n for n in body["next_steps"])
    for heading in ("## 1. Summary", "## 2. Scope and inputs", "## 3. AppModel coverage",
                    "## 4. Compatibility matrix", "## 5. Equivalence results",
                    "## 6. Database migration", "## 7. Known differences", "## 8. Limitations",
                    "## 9. Security and review", "## 10. Tests",
                    "## 11. Manual steps and runbook", "## 12. Next steps",
                    "## Appendix: compatibility matrix"):  # fmt: skip
        assert heading in markdown
    assert "Runtime equivalence is not proven" in markdown
    assert "| `DB_PASSWORD` | yes |" in markdown  # secrets are named, never valued
    assert "- `security`: not run" in markdown
    assert "Model cost: $3.46; duration 42 min" in markdown


def test_a_report_before_the_final_checkpoint_says_what_has_not_run() -> None:
    body, markdown = build(_inputs("running", {}))
    assert body["kind"] == "progress"
    assert body["equivalence"]["status"] == "not_run"
    assert "the final checkpoint has not replayed the cases yet" in markdown
    assert "No gate has run yet." in markdown
    assert body["next_steps"][0].startswith("The migration is at stage 'fix_loop'")


SEEDED = [
    {
        "table": "users",
        "columns": ["id", "email", "password"],
        "key": ["id"],
        "total": 1,
        "rows": [{"id": 1, "email": "admin@example.test", "password": "$2y$12$hash"}],
        "truncated": False,
    },
    {"table": "comments", "columns": ["id"], "key": ["id"], "total": 0, "rows": [],
     "truncated": False},
    {"table": "posts", "columns": ["id"], "key": ["id"], "total": 1200,
     "rows": [{"id": n} for n in range(1, 1001)], "truncated": True},
]  # fmt: skip


def test_the_report_says_whether_the_seed_data_was_captured() -> None:
    """P6 slice 8: the snapshot's tables and row counts in section 6, never its rows."""
    seed = snapshot.summary(SEEDED)
    assert seed == {
        "status": "captured",
        "snapshot_id": snapshot.snapshot_id(SEEDED),
        "tables": 3,
        "rows": 1201,
        "row_counts": {"users": 1, "comments": 0, "posts": 1200},
        "truncated": ["posts"],
    }
    assert seed["snapshot_id"].startswith("snap_")
    assert snapshot.snapshot_id(list(SEEDED)) == seed["snapshot_id"]  # content-addressed
    changed = [{**SEEDED[0], "total": 2}, *SEEDED[1:]]
    assert snapshot.snapshot_id(changed) != seed["snapshot_id"]
    inputs = _inputs("completed", {})
    inputs.seed = seed
    body, markdown = build(inputs)
    assert body["database"]["seed"] == seed
    assert (
        f"- Seed data: The source's seed data was captured as `{seed['snapshot_id']}`: 3 tables, "
        "1201 rows (`posts` 1200, `users` 1). Read only in part: `posts`." in markdown
    )
    assert "$2y$12$hash" not in markdown  # the rows stay in the artifact
    inputs.seed = snapshot.summary(None, "the seeder failed: no such table")
    assert (
        "- Seed data: The source's seed data was not captured: the seeder failed: "
        "no such table." in build(inputs)[1]
    )
    inputs.seed = None
    assert "- Seed data: The source's seed data was not captured." in build(inputs)[1]


def test_the_report_says_how_the_seed_data_fared_in_the_target() -> None:
    """P6 slice 9: the copy the `equivalence` gate loaded and verified (15 §5.6 step 4)."""
    loaded: dict[str, Any] = {
        "snapshot_id": "snap_1", "tables": 2, "rows": 2, "verified": True, "error": None,
        "missing_tables": [], "sequences": {"users": 1, "posts": 1},
        "per_table": {
            "posts": {"carried": 1, "target_rows": 1, "checksum_equal": True, "orphans": 0,
                      "missing_columns": []},
            "users": {"carried": 1, "target_rows": 1, "checksum_equal": True, "orphans": 0,
                      "missing_columns": []},
        },
    }  # fmt: skip
    body, markdown = build(_inputs("completed", {"equivalence": _gate("pass", data=loaded)}))
    assert body["database"]["verification"] == loaded
    assert (
        "- Seed data in the target: 2 rows in 2 tables loaded and verified: row counts and "
        "checksums equal, no orphan rows (`posts` 1 of 1, `users` 1 of 1)." in markdown
    )
    posts = {**loaded["per_table"]["posts"], "checksum_equal": False}
    wrong = {**loaded, "verified": False, "per_table": {**loaded["per_table"], "posts": posts}}
    markdown = build(_inputs("completed", {"equivalence": _gate("fail", data=wrong)}))[1]
    assert "- Seed data in the target: loaded with differences in `posts`" in markdown
    failed = {**loaded, "verified": False, "error": "IntegrityError: NOT NULL slug"}
    markdown = build(_inputs("completed", {"equivalence": _gate("fail", data=failed)}))[1]
    assert "- Seed data in the target: not loaded: IntegrityError: NOT NULL slug." in markdown
    markdown = build(_inputs("completed", {}))[1]
    assert (
        "- Seed data in the target: not verified (the equivalence gate has not loaded" in markdown
    )
