"""The migration report (15 §12): what was migrated, how well, and what is left to do.

Built from what the run recorded, without a model call:

- the migration job and its run: the pair, the person's choices, stage, status and duration;
- the AppModel and the compatibility matrix (the run's ``source_analysis`` report);
- the requirements the migration wrote, one per element, with the ``impl_status`` the final
  ``requirements_coverage`` gate derived from passing tests (08 §B4), never from what an agent
  said;
- the latest result of every gate on the run, and the golden cases with their verdicts;
- the model cost and the test runs.

:func:`gather` reads; :func:`build` writes the JSON body and the Markdown, sections 1-12 of 15
§12. A section whose evidence does not exist yet says so instead of being left out: a gate that
has not run, runtime equivalence (static cases when the source could not be recorded), data that was
not migrated. Every unmapped or manual construct and every gap is listed (M3 exit criterion 5).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.objectstore import ObjectStore
from aifp.migration import golden as golden_cases
from aifp.migration import snapshot

REPORT_JOB = "migration_report"  # the worker job that stores the final report
MAX_ARTIFACT_BYTES = 32 * 1024 * 1024
TOP_DIFFERENCES = 20
LOW_CONFIDENCE = 0.7
IMPL_STATUSES = ("implemented", "partial", "not_implemented", "blocked", "needs_human_input")
GATE_ORDER = ("install", "compile", "db_migration", "unit_tests", "backend_start", "build",
              "frontend_start", "api_contract", "equivalence", "visual_parity",
              "requirements_coverage",
              "security", "code_review")  # fmt: skip
STACK_NAMES = {"laravel": "Laravel", "aspnetcore": "ASP.NET Core", "express": "Express",
               "flask": "Flask", "spring": "Spring Boot"}  # fmt: skip
ELEMENT_KINDS = {"EP": "endpoint", "ENT": "entity", "POL": "policy", "AUTH": "sign-in scheme",
                 "JOB": "job", "SCH": "schema", "GAP": "gap"}  # fmt: skip


@dataclass
class ReportInputs:
    job: dict[str, Any]
    model: dict[str, Any] | None
    matrix: dict[str, Any] | None
    golden: list[dict[str, Any]]
    gates: dict[str, dict[str, Any]]
    requirements: list[dict[str, Any]]
    cost_usd: float
    tests: list[dict[str, Any]]
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    seed: dict[str, Any] | None = None  # the snapshot's summary (aifp.migration.snapshot)


async def _artifact(row: Any, store: ObjectStore | None) -> str | None:
    if row is None:
        return None
    if row.inline_content is not None:
        return str(row.inline_content)
    if store is None or row.object_key is None:
        return None
    return (await store.read_head(row.object_key, MAX_ARTIFACT_BYTES)).decode("utf-8")


async def gather(
    session: AsyncSession, job_id: UUID, store: ObjectStore | None
) -> ReportInputs | None:
    """What the report says, read in the caller's tenant transaction; None for no such job."""
    job = (
        (
            await session.execute(
                text(
                    "SELECT j.id, j.run_id, j.project_id, j.source_stack, j.target_stack, "
                    "j.strategy, j.scope, j.preservation, j.data_migration, j.test_requirements, "
                    "j.stage, j.mapping_summary, j.modules_total, j.modules_done, "
                    "j.app_model_artifact_id, j.equivalence_summary, j.error, j.created_at, "
                    "j.completed_at, r.run_no, r.status AS run_status, r.started_at, "
                    "r.completed_at AS run_completed_at, r.failure_reason, "
                    "r.summary AS run_summary FROM migration_jobs j "
                    "JOIN execution_runs r ON r.id = j.run_id WHERE j.id = :id"
                ),
                {"id": job_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if job is None:
        return None
    run_id = job["run_id"]
    analysis = (
        await session.execute(
            text("SELECT inline_content, object_key FROM task_artifacts WHERE id = :id"),
            {"id": job["app_model_artifact_id"]},
        )
    ).one_or_none()
    body = await _artifact(analysis, store)
    report = json.loads(body) if body else {}
    cases_row = (
        await session.execute(
            text(
                "SELECT inline_content, object_key FROM task_artifacts WHERE run_id = :r "
                "AND type = 'golden_cases' ORDER BY created_at DESC LIMIT 1"
            ),
            {"r": run_id},
        )
    ).one_or_none()
    cases_text = await _artifact(cases_row, store)
    seed = await session.scalar(
        text(
            "SELECT metadata FROM task_artifacts WHERE run_id = :r AND type = :kind "
            "AND name = :name ORDER BY created_at DESC LIMIT 1"
        ),
        {"r": run_id, "kind": snapshot.ARTIFACT_KIND, "name": snapshot.ARTIFACT_NAME},
    )
    gates: dict[str, dict[str, Any]] = {}
    for row in await session.execute(
        text(
            "SELECT DISTINCT ON (gate_type) gate_type, status, scope, result, commit_sha, "
            "created_at FROM quality_gate_results WHERE run_id = :r "
            "ORDER BY gate_type, (scope = 'final') DESC, created_at DESC"
        ),
        {"r": run_id},
    ):
        result = row.result or {}
        gates[row.gate_type] = {
            "status": row.status,
            "scope": row.scope,
            "reason": result.get("reason"),
            "metrics": result.get("metrics") or {},
            "blockers": [b.get("summary") for b in result.get("blockers") or []][:10],
            "commit_sha": row.commit_sha,
            "at": row.created_at.isoformat(),
        }
    requirements = []
    for row in await session.execute(
        text(
            "SELECT req_key, title, priority, module_key, impl_status, source_refs "
            "FROM project_requirements WHERE project_id = :p "
            "AND source_refs @> CAST(:code AS jsonb) ORDER BY req_key"
        ),
        {"p": job["project_id"], "code": json.dumps([{"kind": "code"}])},
    ):
        element = next(
            (r.get("element") for r in row.source_refs or [] if r.get("kind") == "code"), None
        )
        requirements.append(
            {
                "req_key": row.req_key,
                "title": row.title,
                "priority": row.priority,
                "module_key": row.module_key,
                "impl_status": row.impl_status,
                "element": element,
            }
        )
    cost = await session.scalar(
        text("SELECT COALESCE(SUM(cost_usd), 0) FROM model_usage WHERE run_id = :r"),
        {"r": run_id},
    )
    tests = [
        dict(row._mapping)
        for row in await session.execute(
            text(
                "SELECT DISTINCT ON (suite_kind, framework) suite_kind AS suite, framework, "
                "status, tests_total AS total, tests_passed AS passed, tests_failed AS failed, "
                "tests_skipped AS skipped, tests_errored AS errored FROM test_runs "
                "WHERE run_id = :r ORDER BY suite_kind, framework, created_at DESC"
            ),
            {"r": run_id},
        )
    ]
    return ReportInputs(
        job=dict(job),
        model=report.get("app_model"),
        matrix=report.get("compatibility"),
        golden=golden_cases.from_jsonl(cases_text) if cases_text else [],
        gates=gates,
        requirements=requirements,
        cost_usd=float(cost or 0),
        tests=tests,
        seed=dict(seed) if isinstance(seed, dict) else None,
    )


# --- the report ---------------------------------------------------------------------------------


def _verification(data: Any) -> str:
    """The copy of the seed data in the target, as the `equivalence` gate verified it (15 §5.6
    step 4, P6 slice 9)."""
    if not isinstance(data, dict):
        return "not verified (the equivalence gate has not loaded it yet)."
    if data.get("error"):
        return f"not loaded: {data['error']}."
    tables = data.get("per_table") or {}
    counts = ", ".join(
        f"`{name}` {t.get('target_rows')} of {t.get('carried')}" for name, t in tables.items()
    )
    if data.get("verified"):
        return (
            f"{data.get('rows', 0)} rows in {len(tables)} tables loaded and verified: row counts "
            f"and checksums equal, no orphan rows ({counts or 'no tables'})."
        )
    wrong = sorted(
        name
        for name, t in tables.items()
        if t.get("target_rows") != t.get("carried")
        or t.get("checksum_equal") is False
        or t.get("orphans")
        or t.get("missing_columns")
    ) + list(data.get("missing_tables") or [])
    return "loaded with differences in " + ", ".join(f"`{n}`" for n in wrong) + f" ({counts})."


def _kind_of(element_id: str | None) -> str:
    prefix = str(element_id or "").split("-", 1)[0]
    return ELEMENT_KINDS.get(prefix, "other")


def _cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return out


def _duration(job: dict[str, Any]) -> int | None:
    start, end = job.get("started_at"), job.get("run_completed_at")
    return round((end - start).total_seconds()) if start and end else None


def _equivalence(inputs: ReportInputs) -> dict[str, Any]:
    gate = inputs.gates.get("equivalence")
    verdicts = {c["case_id"]: c for c in (gate or {}).get("metrics", {}).get("cases") or []}
    endpoints: dict[str, dict[str, Any]] = {}
    for case in inputs.golden:
        entry = endpoints.setdefault(case["endpoint_id"], {
            "endpoint_id": case["endpoint_id"], "cases": 0, "replayed": 0, "equal": 0,
            "critical": 0, "critical_equal": 0, "label": "",
        })  # fmt: skip
        if case["kind"] == "route" and not entry["label"]:
            entry["label"] = f"{case['request']['method']} {case['request']['path']}"
        if str(case["endpoint_id"]).startswith("AUTH-"):
            entry["label"] = f"Account endpoints ({case['endpoint_id']})"
        verdict = verdicts.get(case["case_id"]) or {}
        entry["cases"] += 1
        entry["replayed"] += 1 if verdict.get("equal") is not None else 0
        entry["equal"] += 1 if verdict.get("equal") else 0
        if case["class"] == "critical":
            entry["critical"] += 1
            entry["critical_equal"] += 1 if verdict.get("equal") else 0
    recorded = sum(1 for c in inputs.golden if c.get("origin", "static") != "static")
    differences = [
        {"case_id": c["case_id"], "statement": c["statement"],
         "difference": verdicts[c["case_id"]].get("difference"), "class": c["class"]}
        for c in inputs.golden
        if verdicts.get(c["case_id"], {}).get("equal") is False
    ]  # fmt: skip
    differences.sort(key=lambda d: d["class"] != "critical")
    metrics = (gate or {}).get("metrics") or {}
    return {
        "status": (gate or {}).get("status", "not_run"),
        "reason": (gate or {}).get("reason")
        or (None if gate else "the final checkpoint has not replayed the cases yet"),
        "origin": "static"
        if not recorded
        else "recorded"
        if recorded == len(inputs.golden)
        else "mixed",
        "recorded_cases": recorded,
        "cases_total": len(inputs.golden),
        "equal": metrics.get("equal"),
        "different": metrics.get("different"),
        "critical_total": sum(1 for c in inputs.golden if c["class"] == "critical"),
        "critical_equal": metrics.get("critical_equal"),
        "runtime_cases": metrics.get("runtime_cases", recorded),
        "per_endpoint": list(endpoints.values()),
        "differences": differences[:TOP_DIFFERENCES],
    }


def _limitations(inputs: ReportInputs, impl: dict[str, str]) -> list[dict[str, Any]]:
    """15 §11: one entry per construct the migration cannot carry over as it is."""
    out: list[dict[str, Any]] = []
    for row in (inputs.matrix or {}).get("rows") or []:
        if row.get("mapping_status") not in {"manual", "unsupported"}:
            continue
        element = str(row["element_id"])
        out.append({
            "element": element, "name": row.get("name"),
            "category": "gap" if row.get("kind") == "gap" else row.get("mapping_status"),
            "impact": row.get("notes") or row.get("target_construct"),
            "alternative": row.get("target_construct"),
            "impl_status": impl.get(element, "not_implemented"),
            "owner": "human",
        })  # fmt: skip
    for gap in (inputs.model or {}).get("known_gaps") or []:
        ref = str(gap.get("element_ref"))
        if any(e["name"] == ref for e in out):
            continue
        out.append({
            "element": ref, "name": ref, "category": "gap", "impact": gap.get("reason"),
            "alternative": "Reviewed by a person against the source",
            "impl_status": "needs_human_input", "owner": "human",
        })  # fmt: skip
    if inputs.golden and _equivalence(inputs)["runtime_cases"] == 0:
        out.append({
            "element": "equivalence", "name": "Runtime equivalence",
            "category": "runtime_only",
            "impact": "No request was recorded on the running source application (the reason "
                      "is in the migration's equivalence summary); the golden cases come from "
                      "its code.",
            "alternative": "Static golden cases and contract tests",
            "impl_status": "partial", "owner": "agent",
        })  # fmt: skip
    for job in (inputs.model or {}).get("jobs") or []:
        out.append({
            "element": job["id"], "name": job.get("name"), "category": "external",
            "impact": "Background work runs on the target's worker; queues and schedules are "
                      "verified by tests, not on a running queue.",
            "alternative": "Worker tasks with the same timing",
            "impl_status": impl.get(job["id"], "not_implemented"), "owner": "agent",
        })  # fmt: skip
    return out


def build(inputs: ReportInputs) -> tuple[dict[str, Any], str]:
    """The report as JSON (sections 1-12) and as Markdown."""
    job, model, matrix = inputs.job, inputs.model or {}, inputs.matrix or {}
    finished = job["run_status"] in {"completed", "failed", "cancelled"}
    stack = str((job.get("source_stack") or {}).get("backend") or model.get("source", {})
                .get("stack") or "")  # fmt: skip
    source_name = STACK_NAMES.get(stack.split("@", 1)[0], stack.split("@", 1)[0] or "the source")
    impl = {str(r["element"]): str(r["impl_status"]) for r in inputs.requirements if r["element"]}
    totals = {s: sum(1 for r in inputs.requirements if r["impl_status"] == s)
              for s in IMPL_STATUSES}  # fmt: skip
    verdicts = {g: inputs.gates[g]["status"] for g in GATE_ORDER if g in inputs.gates}
    verdicts.update({g: v["status"] for g, v in inputs.gates.items() if g not in verdicts})
    by_kind: dict[str, dict[str, int]] = {}
    for r in inputs.requirements:
        counts = by_kind.setdefault(_kind_of(r["element"]), dict.fromkeys(IMPL_STATUSES, 0))
        counts[r["impl_status"]] = counts.get(r["impl_status"], 0) + 1
    elements = [
        (e, kind)
        for kind in ("endpoints", "entities", "schemas", "policies", "jobs", "auth_schemes")
        for e in model.get(kind) or []
    ]
    low = [
        {"id": e["id"], "kind": kind.rstrip("s"),
         "confidence": (e.get("provenance") or {}).get("confidence"),
         "refs": (e.get("provenance") or {}).get("source_refs") or []}
        for e, kind in elements
        if ((e.get("provenance") or {}).get("confidence") or 1) < LOW_CONFIDENCE
    ]  # fmt: skip
    equivalence = _equivalence(inputs)
    limitations = _limitations(inputs, impl)
    db_gate = inputs.gates.get("db_migration")
    config = model.get("config") or []
    open_items = [r for r in inputs.requirements if r["impl_status"] != "implemented"]
    next_steps: list[str] = []
    if not finished:
        next_steps.append(f"The migration is at stage '{job['stage']}' (run #{job['run_no']}, "
                          f"{job['run_status'].replace('_', ' ')}).")  # fmt: skip
    if open_items:
        are = "requirement is" if len(open_items) == 1 else "requirements are"
        next_steps.append(f"{len(open_items)} {are} not implemented with passing tests yet: "
                          + ", ".join(r["req_key"] for r in open_items[:15])
                          + ("…" if len(open_items) > 15 else "") + ".")  # fmt: skip
    if equivalence["differences"]:
        next_steps.append(f"{equivalence['different']} golden cases answer differently from "
                          "the source (section 5).")  # fmt: skip
    manual = [x for x in limitations if x["owner"] == "human"]
    if manual:
        next_steps.append(f"{len(manual)} constructs need a person's decision (section 8).")
    if equivalence["runtime_cases"] == 0 and inputs.golden:
        next_steps.append(
            "Record golden cases on the running source (15 §5.8): planning does it when the "
            "source installs, migrates and starts in its sandbox."
        )
    failed = [g for g, s in verdicts.items() if s == "fail"]
    if failed:
        next_steps.append("Failing gates: " + ", ".join(failed) + ".")
    body: dict[str, Any] = {
        "kind": "final" if finished else "progress",
        "generated_at": inputs.generated_at.isoformat(),
        "summary": {
            "pair": matrix.get("pair") or f"{stack} -> fastapi+react",
            "source": stack,
            "target": "FastAPI + React + PostgreSQL",
            "strategy": job["strategy"],
            "scope": job["scope"],
            "run_no": job["run_no"],
            "run_status": job["run_status"],
            "stage": job["stage"],
            "failure_reason": job.get("failure_reason"),
            "gates": verdicts,
            "impl_status": totals,
            "requirements": len(inputs.requirements),
            "modules": {"total": job["modules_total"], "done": job["modules_done"]},
            "cost_usd": round(inputs.cost_usd, 4),
            "duration_s": _duration(job),
        },
        "scope": {
            "source_stack": stack,
            "source_commit": (model.get("source") or {}).get("commit"),
            "preservation": job["preservation"],
            "data_migration": job["data_migration"],
            "critical_endpoints": (job.get("test_requirements") or {}).get("critical_endpoints")
            or [],
        },
        "coverage": {
            "elements": (model.get("coverage") or {}),
            "by_kind": by_kind,
            "low_confidence": low,
            "known_gaps": model.get("known_gaps") or [],
        },
        "compatibility": {
            "pair": matrix.get("pair"),
            "summary": matrix.get("summary") or {},
            "rows": matrix.get("rows") or [],
        },
        "equivalence": equivalence,
        "database": {
            "db_migration": db_gate,
            "data_migration": job["data_migration"],
            "verification": ((inputs.gates.get("equivalence") or {}).get("metrics") or {}).get(
                "data"
            )
            or "not_run",
            "seed": inputs.seed,
        },
        # Approved with the transformation dossier and seen at the last replay (18 §4.9).
        "known_differences": list(
            (job.get("equivalence_summary") or {}).get("known_differences") or []
        ),
        "limitations": limitations,
        "security_review": {g: inputs.gates.get(g) for g in ("security", "code_review")},
        "tests": inputs.tests,
        "runbook": {
            "environment": [
                {"key": c["key"], "secret": c.get("secret", False), "default": c.get("default")}
                for c in config
            ],
        },
        "next_steps": next_steps,
    }
    return body, _markdown(body, source_name)


def _gate_line(name: str, gate: dict[str, Any] | None) -> str:
    if gate is None:
        return f"- `{name}`: not run"
    reason = f" ({gate['reason']})" if gate.get("reason") else ""
    return f"- `{name}`: **{gate['status']}**{reason}"


def _markdown(body: dict[str, Any], source_name: str) -> str:
    s, eq = body["summary"], body["equivalence"]
    lines = [
        f"# Migration report: {source_name} to FastAPI + React",
        "",
        f"Run #{s['run_no']} · {s['run_status'].replace('_', ' ')} · stage `{s['stage']}` · "
        f"{'final' if body['kind'] == 'final' else 'progress'} report generated "
        f"{body['generated_at'][:19].replace('T', ' ')} UTC",
        "",
        "## 1. Summary",
        "",
        f"- Pair: `{s['pair']}`; strategy `{s['strategy']}`; scope `{json.dumps(s['scope'])}`",
        f"- Modules migrated: {s['modules']['done']} of {s['modules']['total']}",
        f"- Requirements: {s['requirements']} ("
        + ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in s["impl_status"].items() if n)
        + ")",
        f"- Model cost: ${s['cost_usd']:.2f}"
        + (f"; duration {s['duration_s'] // 60} min" if s.get("duration_s") else ""),
    ]
    if s.get("failure_reason"):
        lines.append(f"- The run ended with `{s['failure_reason']}`")
    lines += ["", "Gates:", ""]
    lines += [f"- `{g}`: **{v}**" for g, v in s["gates"].items()] or ["- No gate has run yet."]
    scope = body["scope"]
    lines += [
        "", "## 2. Scope and inputs", "",
        f"- Source: {scope['source_stack']} at commit `{scope['source_commit'] or 'unknown'}`",
        f"- Preservation: `{scope['preservation']}`; data migration: `{scope['data_migration']}`",
        "- Critical endpoints: "
        + (", ".join(scope["critical_endpoints"]) or "none named (sign-in and routes are "
           "critical by default)"),
        "", "## 3. AppModel coverage", "",
    ]  # fmt: skip
    by_kind = body["coverage"]["by_kind"]
    if by_kind:
        lines += _table(
            ["Element", *[k.replace("_", " ") for k in IMPL_STATUSES]],
            [[kind, *[counts.get(k, 0) for k in IMPL_STATUSES]] for kind, counts in
             sorted(by_kind.items())],
        )  # fmt: skip
    else:
        lines.append("No requirements were written for this migration yet.")
    low = body["coverage"]["low_confidence"]
    lines += ["", f"Low-confidence elements: {len(low)}"]
    lines += [f"- `{e['id']}` ({e['kind']}, {e['confidence']}): {', '.join(e['refs'][:2])}"
              for e in low[:20]]  # fmt: skip
    gaps = body["coverage"]["known_gaps"]
    lines += ["", f"Known gaps: {len(gaps)}"]
    lines += [f"- `{g.get('element_ref')}`: {g.get('reason')}" for g in gaps]
    compat = body["compatibility"]
    summary = compat["summary"]
    lines += [
        "", "## 4. Compatibility matrix", "",
        f"{summary.get('elements', 0)} elements: {summary.get('direct', 0)} direct, "
        f"{summary.get('adapted', 0)} adapted, {summary.get('manual', 0)} manual, "
        f"{summary.get('unsupported', 0)} unsupported; {summary.get('high_risk', 0)} high risk. "
        "The full table is in the appendix.",
        "", "## 5. Equivalence results", "",
    ]  # fmt: skip
    if eq["cases_total"] == 0:
        lines.append("No golden cases were planned.")
    else:
        lines.append(
            f"Gate `equivalence`: **{eq['status']}**"
            + (f" ({eq['reason']})" if eq.get("reason") else "")
        )
        if eq["equal"] is not None:
            lines.append(
                f"\n{eq['equal']} of {eq['cases_total']} cases equal; critical "
                f"{eq['critical_equal']} of {eq['critical_total']}; runtime cases "
                f"{eq['runtime_cases']}."
            )
        if eq["runtime_cases"] == 0:
            lines.append(
                "\nAll cases are static (from the source's code): every endpoint below is "
                "checked statically only. Runtime equivalence is not proven."
            )
        lines += [""]
        lines += _table(
            ["Endpoint", "Cases", "Equal", "Critical equal"],
            [[e["label"] or e["endpoint_id"], e["cases"],
              e["equal"] if e["replayed"] else "not replayed",
              f"{e['critical_equal']} of {e['critical']}" if e["replayed"] else "-"]
             for e in eq["per_endpoint"]],
        )  # fmt: skip
        if eq["differences"]:
            lines += ["", "Differences:", ""]
            lines += [f"- `{d['case_id']}` ({d['class']}): {d['statement']}: {d['difference']}"
                      for d in eq["differences"]]  # fmt: skip
    database = body["database"]
    lines += [
        "", "## 6. Database migration", "",
        _gate_line("db_migration", database["db_migration"]),
        f"- Data migration: `{database['data_migration']}`. "
        + ("No source data was migrated or verified (row counts and checksums need a dump or "
           "the source's seed data)." if database["data_migration"] in {"none", "schema_only"}
           else ""),
        f"- Seed data: {snapshot.describe(database.get('seed'))}",
        f"- Seed data in the target: {_verification(database.get('verification'))}",
        "", "## 7. Known differences", "",
        *(
            [
                f"- {d.get('statement') or d.get('case_id')}: {d.get('difference')} "
                f"(approved with {d.get('item')}: {d.get('title')})"
                for d in body["known_differences"]
            ]
            or ["None approved."]
        ),
        "", "## 8. Limitations", "",
    ]  # fmt: skip
    if body["limitations"]:
        lines += _table(
            ["Element", "Category", "Impact", "Alternative", "Status", "Owner"],
            [[x["name"] or x["element"], x["category"], x["impact"], x["alternative"],
              x["impl_status"], x["owner"]] for x in body["limitations"]],
        )  # fmt: skip
    else:
        lines.append("None.")
    lines += ["", "## 9. Security and review", ""]
    lines += [_gate_line(g, v) for g, v in body["security_review"].items()]
    lines += ["", "## 10. Tests", ""]
    if body["tests"]:
        lines += _table(
            ["Suite", "Framework", "Status", "Total", "Passed", "Failed", "Skipped"],
            [[t["suite"], t["framework"], t["status"], t["total"], t["passed"], t["failed"],
              t["skipped"]] for t in body["tests"]],
        )  # fmt: skip
    else:
        lines.append("No test run has been recorded yet.")
    lines += [
        "", "## 11. Manual steps and runbook", "",
        "1. Set the environment variables below (secrets from your vault, never in the "
        "repository).",
        "2. Apply the database migrations: `alembic upgrade head`.",
        "3. Start the API (`uvicorn app.main:app`) and build the React app (`npm run build` in "
        "`frontend/`), or `docker compose up`.",
        "4. Sign in with an existing account: existing password hashes keep working.",
        "5. Before switching traffic, replay the golden cases against the deployed target.",
        "",
    ]  # fmt: skip
    environment = body["runbook"]["environment"]
    if environment:
        lines += _table(
            ["Variable", "Secret", "Default"],
            [[f"`{e['key']}`", "yes" if e["secret"] else "no", e["default"] or ""]
             for e in environment],
        )  # fmt: skip
    lines += ["", "## 12. Next steps", ""]
    lines += [f"- {n}" for n in body["next_steps"]] or ["- Nothing left open."]
    rows = compat["rows"]
    if rows:
        lines += ["", "## Appendix: compatibility matrix", ""]
        lines += _table(
            ["Element", "Kind", "Mapping", "Rule", "Target", "Risk"],
            [[r.get("name") or r.get("element_id"), r.get("kind"), r.get("mapping_status"),
              r.get("rule_id"), r.get("target_construct"), r.get("risk")] for r in rows],
        )  # fmt: skip
    return "\n".join(lines) + "\n"
