"""The release report (G-17): what the final checkpoint of a run established, in one place.

Deterministic: no model writes a word of it. :func:`build` turns the facts the platform already
holds (the final checkpoint's gate results, the story proof of the browser tests, the reviewers'
findings, the weakened-test scan, the security gate's advisories, the readiness scorecard, the
environment check, the migration gate) into one JSON document, and :func:`markdown` renders
that document as ``RELEASE_REPORT.md``. The export's ``delivery/`` folder carries both.

**The verdict never claims more than the evidence.** It is computed by the rules below and the
report prints the rule that decided it:

- ``not_ready`` ("Not ready") when the final checkpoint did not pass: a gate failed or could not
  run (``error``), a mandatory gate did not run, or a review still has a blocking finding.
- ``ready_with_open_items`` ("Ready with open items") when it passed and something is open: a
  gate ended as a warning, a user story is not verified in a browser (failing, or never run), a
  review or security finding is still listed, a test was weakened, a dependency has a high or
  critical advisory, the readiness score is under its target or has failing checks or could not
  be computed, or a settings variable is missing from ``.env.example``. (A dependency audit that
  could not run already makes the security gate a warning, which is an open item.)
- ``ready`` ("Ready") only when it passed and nothing above is open.

A gate that was not part of the final checkpoint is never counted as passed: it is listed under
"What was not checked", which every report has. "Ready" therefore means "everything that was
checked passed and nothing that was found is open", and the list beside it says what that
leaves out.

This module is pure (no I/O, no clock): the worker gathers the facts
(:mod:`aifp.orchestrator.release`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

SCHEMA_VERSION = 1
MD_NAME = "RELEASE_REPORT.md"
JSON_NAME = "RELEASE_REPORT.json"
MAX_LISTED = 50
LABELS = {
    "ready": "Ready",
    "ready_with_open_items": "Ready with open items",
    "not_ready": "Not ready",
}
# What a passing gate established. A gate missing here says only that it passed.
PROVES = {
    "install": "the dependencies install from the manifests in the repository",
    "compile": "the code compiles (imports resolve, types and syntax check)",
    "db_migration": "the migrations apply to an empty database, the last one reverts and "
    "applies again",
    "unit_tests": "the unit tests pass",
    "backend_start": "the backend starts and answers its health check",
    "api_tests": "the API tests pass against the started backend",
    "integration_tests": "the integration tests pass",
    "regression_tests": "no test that passed before the run fails now",
    "frontend_start": "the web app's development server starts",
    "build": "the web app builds for production",
    "runtime": "the backend stays healthy in production mode with a clean log",
    "api_contract": "every API call the web app makes has a route in the backend",
    "equivalence": "the migrated application answers the recorded cases as the source did",
    "visual_parity": "the migrated screens match the source's",
    "e2e_tests": "the user stories work in a browser",
    "accessibility": "the audited pages have no blocking accessibility violation",
    "performance": "the audited pages meet the performance budget",
    "security": "no credential or unsafe pattern was found in the code",
    "code_review": "the reviews have no blocking finding",
    "requirements_coverage": "every requirement in scope has an implementation and a test",
}
# Every gate the platform has: the ones a final checkpoint did not ask for are "not checked".
ALL_GATES = tuple(PROVES)
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_BLOCKING_ADVISORY = frozenset({"critical", "high"})


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _one_line(text: Any, limit: int = 300) -> str:
    return " ".join(str(text or "").split())[:limit]


def _gate(outcome: Mapping[str, Any]) -> dict[str, Any]:
    """One final gate as the report states it: its status and what that established."""
    name = str(outcome.get("gate_type"))
    status = str(outcome.get("status"))
    reason = _one_line(outcome.get("reason"))
    blockers = [b for b in outcome.get("blockers") or [] if isinstance(b, Mapping)]
    metrics = _mapping(outcome.get("metrics"))
    if status == "pass":
        proved = PROVES.get(name, "the gate passed")
        if metrics.get("reused_from"):
            proved += " (evidence of an earlier checkpoint on the same code)"
    elif status == "warn":
        proved = "passed with warnings" + (f": {reason}" if reason else "")
    elif status == "not_run":
        proved = "nothing: it did not run" + (f" ({reason})" if reason else "")
    elif status == "error":
        proved = "nothing: it could not run" + (f" ({reason})" if reason else "")
    else:
        first = _one_line(blockers[0].get("summary")) if blockers else reason
        proved = "nothing: it failed" + (f" ({first})" if first else "")
    return {
        "gate": name,
        "status": status,
        "proved": proved,
        "blockers": len(blockers) if status == "fail" else 0,
        "reused": bool(metrics.get("reused_from")),
    }


def _stories(facts: Mapping[str, Any]) -> dict[str, Any]:
    """Verified, not verified and not run, with why. ``proof`` is the latest checkpoint's story
    proof (``{verified, failing, not_run?}``); stories in scope that no test names were never
    run."""
    proof = facts.get("story_proof") if isinstance(facts.get("story_proof"), Mapping) else None
    scope = sorted({str(s) for s in facts.get("stories_in_scope") or []})
    verified = sorted({str(s) for s in (proof or {}).get("verified") or []})
    failing = sorted({str(s) for s in (proof or {}).get("failing") or []})
    seen = {*verified, *failing}
    untested = [s for s in scope if s not in seen]
    if proof is None:
        why = "no checkpoint of this run ran the stories in a browser"
    elif proof.get("not_run"):
        why = _one_line(proof.get("not_run"))
    else:
        why = "no browser test names the story"
    return {
        "source": facts.get("story_proof_checkpoint"),
        "verified": verified,
        "not_verified": [
            {"story": s, "reason": "its browser test did not pass at the last check"}
            for s in failing
        ],
        "not_run": [{"story": s, "reason": why} for s in untested],
        "reason": why if (proof is None or proof.get("not_run")) else None,
    }


def _findings(items: Any) -> list[dict[str, Any]]:
    """Review findings, worst first, in the shape the reviewers persist them."""
    listed = [dict(i) for i in items or [] if isinstance(i, Mapping)]
    listed.sort(
        key=lambda f: (
            _SEVERITY_ORDER.get(str(f.get("severity")), 9),
            not f.get("blocking"),
            str(f.get("file")),
            int(f.get("line") or 0),
        )
    )
    return [
        {
            "severity": str(f.get("severity") or "warning"),
            "blocking": bool(f.get("blocking")),
            "category": str(f.get("category") or ""),
            "file": str(f.get("file") or ""),
            "line": f.get("line"),
            "summary": _one_line(f.get("summary")),
            "task": f.get("task"),
        }
        for f in listed[:MAX_LISTED]
    ]


def _by_severity(findings: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[str(finding["severity"])] = counts.get(str(finding["severity"]), 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: _SEVERITY_ORDER.get(kv[0], 9)))


def _security(outcome: Mapping[str, Any] | None) -> dict[str, Any]:
    """The security gate at the final checkpoint: its code findings, the dependency advisories
    it lists (also the ones a build's checkpoint turned into a warning), and what did not run."""
    if outcome is None:
        return {"ran": False, "findings": [], "advisories": [], "not_run": []}
    metrics = _mapping(outcome.get("metrics"))
    blockers = [b for b in outcome.get("blockers") or [] if isinstance(b, Mapping)]
    warned: list[Mapping[str, Any]] = []
    for key in ("code_warnings", "scanner_warnings", "dependency_warnings"):
        warned += [w for w in metrics.get(key) or [] if isinstance(w, Mapping)]
    advisories: dict[tuple[str, str], dict[str, Any]] = {}
    findings: dict[tuple[str, Any, str], dict[str, Any]] = {}
    for item, blocking in [*((b, True) for b in blockers), *((w, False) for w in warned)]:
        if item.get("source") == "dependency_audit":
            advisories.setdefault(
                (str(item.get("package")), str(item.get("advisory"))),
                {
                    "package": str(item.get("package") or ""),
                    "advisory": str(item.get("advisory") or ""),
                    "severity": str(item.get("vulnerability_severity") or "unknown"),
                    "tool": str(item.get("tool") or ""),
                    "summary": _one_line(item.get("summary")),
                },
            )
        else:
            rules = item.get("rules") if isinstance(item.get("rules"), list) else []
            place = (str(item.get("file")), item.get("line"), str(rules[0] if rules else ""))
            findings.setdefault(
                place,
                {
                    "severity": "error" if blocking else "warning",
                    "blocking": blocking,
                    "source": str(item.get("source") or ""),
                    "file": str(item.get("file") or ""),
                    "line": item.get("line"),
                    "summary": _one_line(item.get("summary")),
                },
            )
    not_run = [
        {"what": f"dependency audit ({a.get('tool')})", "reason": _one_line(a.get("reason"))}
        for a in metrics.get("audits") or []
        if isinstance(a, Mapping) and not a.get("ran")
    ] + [
        {"what": f"scanner ({s.get('tool')})", "reason": _one_line(s.get("reason"))}
        for s in metrics.get("scanners") or []
        if isinstance(s, Mapping) and not s.get("ran")
    ]
    audits = [a for a in metrics.get("audits") or [] if isinstance(a, Mapping)]
    return {
        "ran": True,
        "status": str(outcome.get("status")),
        "findings": sorted(
            findings.values(), key=lambda f: (not f["blocking"], f["file"], f["line"] or 0)
        )[:MAX_LISTED],
        "advisories": sorted(advisories.values(), key=lambda a: (a["package"], a["advisory"]))[
            :MAX_LISTED
        ],
        "audited": any(a.get("ran") for a in audits),
        "not_run": not_run,
    }


def _readiness(card: Mapping[str, Any] | None, target: float) -> dict[str, Any]:
    if not card:
        return {"scored": False, "target": target, "failing": [], "warnings": 0}
    failing: list[dict[str, Any]] = []
    warnings = 0
    for area in card.get("areas") or []:
        if not isinstance(area, Mapping):
            continue
        for check in area.get("checks") or []:
            if not isinstance(check, Mapping):
                continue
            if check.get("status") == "warn":
                warnings += 1
            elif check.get("status") == "fail":
                failing.append(
                    {
                        "area": str(area.get("label") or ""),
                        "check": _one_line(check.get("label")),
                        "detail": _one_line(check.get("detail")),
                    }
                )
    overall = card.get("overall")
    return {
        "scored": True,
        "score": overall,
        "target": target,
        "met": isinstance(overall, int | float) and float(overall) >= target,
        "failing": failing[:MAX_LISTED],
        "warnings": warnings,
    }


def build(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The release report as data. ``facts`` (every key optional but the first four):

    ``project``, ``run_no``, ``commit``, ``date`` (ISO); ``version_no``; ``checkpoint_passed``
    (the checkpoint's own verdict: no gate failed and no mandatory one was missing);
    ``gates`` (the final outcomes: ``gate_type, status, reason, blockers, metrics``);
    ``story_proof`` + ``story_proof_checkpoint`` and ``stories_in_scope``; ``review_findings``
    (``severity, blocking, category, file, line, summary, task``); ``test_integrity``
    (``task, findings``); ``scorecard`` + ``target``; ``env_check``; ``migration``
    (``status, reason, source``); ``dependencies_added`` (None when not recorded); ``documents``
    (``path, written, reason, source``)."""
    outcomes = [o for o in facts.get("gates") or [] if isinstance(o, Mapping)]
    gates = [_gate(o) for o in outcomes]
    stories = _stories(facts)
    reviews = _findings(facts.get("review_findings"))
    security = _security(next((o for o in outcomes if o.get("gate_type") == "security"), None))
    integrity = [
        {
            "task": str(t.get("task") or ""),
            "findings": [_one_line(f, 400) for f in (t.get("findings") or [])[:20]],
        }
        for t in facts.get("test_integrity") or []
        if isinstance(t, Mapping) and t.get("findings")
    ]
    target = float(facts.get("target") or 8.5)
    readiness = _readiness(facts.get("scorecard"), target)
    env = dict(facts["env_check"]) if isinstance(facts.get("env_check"), Mapping) else None
    migration = dict(facts["migration"]) if isinstance(facts.get("migration"), Mapping) else None
    documents = [dict(d) for d in facts.get("documents") or [] if isinstance(d, Mapping)]

    # --- not ready: the checkpoint's own evidence says no -------------------------------------
    blocking: list[str] = []
    for gate in gates:
        if gate["status"] == "fail":
            blocking.append(f"the {gate['gate']} gate failed")
        elif gate["status"] == "error":
            blocking.append(f"the {gate['gate']} gate could not run")
    if not facts.get("checkpoint_passed", False) and not blocking:
        missing = [g["gate"] for g in gates if g["status"] == "not_run"]
        blocking.append(
            "mandatory gates did not run: " + ", ".join(missing)
            if missing
            else "the final checkpoint did not pass"
        )
    blocking_reviews = sum(1 for f in reviews if f["blocking"])
    if blocking_reviews:
        blocking.append(f"{blocking_reviews} blocking review finding(s) are open")

    # --- open items: passed, with something left -----------------------------------------------
    open_items: list[str] = []
    for gate in gates:
        if gate["status"] == "warn":
            open_items.append(f"the {gate['gate']} gate passed with warnings")
    if stories["not_verified"]:
        open_items.append(f"{len(stories['not_verified'])} user story(ies) not verified")
    if stories["not_run"]:
        open_items.append(f"{len(stories['not_run'])} user story(ies) never run in a browser")
    listed = [f for f in reviews if not f["blocking"] and f["severity"] in {"error", "warning"}]
    if listed:
        open_items.append(f"{len(listed)} review finding(s) listed for the owners")
    if security["findings"]:
        open_items.append(f"{len(security['findings'])} security finding(s) in the code")
    high = [a for a in security["advisories"] if a["severity"] in _BLOCKING_ADVISORY]
    if high:
        open_items.append(f"{len(high)} dependency advisory(ies) of high or critical severity")
    if integrity:
        open_items.append(f"{len(integrity)} task(s) weakened or removed tests")
    if not readiness["scored"]:
        open_items.append("the readiness scorecard could not be computed")
    else:
        if not readiness["met"]:
            open_items.append(
                f"the readiness score {readiness['score']} is under the target {target}"
            )
        if readiness["failing"]:
            open_items.append(f"{len(readiness['failing'])} readiness check(s) failing")
    if env and env.get("covered") and env.get("missing"):
        open_items.append(
            f"{len(env['missing'])} settings variable(s) missing from "
            f"{env.get('example_file') or '.env.example'}"
        )

    # --- what was not checked (informational; never counted as passed) --------------------------
    ran = {g["gate"] for g in gates}
    not_checked = [
        {"what": f"{g['gate']} gate", "reason": g["proved"].removeprefix("nothing: ")}
        for g in gates
        if g["status"] in {"not_run", "error"}
    ]
    not_checked += [
        {"what": f"{name} gate", "reason": "not part of this run's final checkpoint"}
        for name in ALL_GATES
        if name not in ran and name != "install"
    ]
    not_checked += security["not_run"]
    if security["ran"] and not security["audited"] and not security["not_run"]:
        not_checked.append(
            {"what": "dependency advisories", "reason": "the stack has no dependency audit"}
        )
    if not security["ran"]:
        not_checked.append(
            {"what": "secrets, unsafe code and dependencies", "reason": "no security gate ran"}
        )
    if env is None or not env.get("covered"):
        why = (env or {}).get("reason") or "the environment check did not run"
        not_checked.append({"what": "settings against .env.example", "reason": _one_line(why)})
    if migration is None or migration.get("status") in {None, "not_run"}:
        why = (migration or {}).get("reason") or "no migration gate ran in this run"
        not_checked.append({"what": "database migrations", "reason": _one_line(why)})
    if facts.get("dependencies_added") is None:
        not_checked.append(
            {
                "what": "new dependencies",
                "reason": "the platform does not record which dependencies a run added",
            }
        )
    not_checked += [
        {"what": str(d.get("path")), "reason": _one_line(d.get("reason"))}
        for d in documents
        if not d.get("written")
    ]

    status = "not_ready" if blocking else "ready_with_open_items" if open_items else "ready"
    rule = {
        "not_ready": "The final checkpoint did not pass, or a blocking finding is open.",
        "ready_with_open_items": "The final checkpoint passed; the items below are open.",
        "ready": "The final checkpoint passed and nothing that was checked is open.",
    }[status]
    return {
        "schema_version": SCHEMA_VERSION,
        "project": str(facts.get("project") or ""),
        "run_no": facts.get("run_no"),
        "version_no": facts.get("version_no"),
        "commit": str(facts.get("commit") or ""),
        "date": str(facts.get("date") or ""),
        "verdict": {
            "status": status,
            "label": LABELS[status],
            "rule": rule,
            "blocking": blocking,
            "open_items": open_items,
        },
        "gates": gates,
        "stories": stories,
        "review_findings": {"by_severity": _by_severity(reviews), "items": reviews},
        "security": security,
        "test_integrity": integrity,
        "readiness": readiness,
        "environment": env,
        "migration": migration,
        "dependencies_added": facts.get("dependencies_added"),
        "documents": documents,
        "not_checked": not_checked,
    }


def _where(item: Mapping[str, Any]) -> str:
    file = str(item.get("file") or "")
    if not file:
        return ""
    return f"`{file}:{item['line']}`" if item.get("line") else f"`{file}`"


def markdown(report: Mapping[str, Any]) -> str:
    """``RELEASE_REPORT.md``, from :func:`build`'s document and nothing else."""
    verdict = report.get("verdict") or {}
    version = report.get("version_no")
    lines = [
        "# Release report",
        "",
        f"- Project: {_one_line(report.get('project')) or '-'}",
        f"- Run: #{report.get('run_no')}" + (f", version {version}" if version else ""),
        f"- Commit: `{str(report.get('commit'))[:12]}`",
        f"- Date: {str(report.get('date'))[:10]}",
        "",
        f"**Verdict: {verdict.get('label')}.** {verdict.get('rule')}",
        "",
    ]
    for title, key in (("Why not ready", "blocking"), ("Open items", "open_items")):
        items = verdict.get(key) or []
        if items:
            lines += [f"{title}:", "", *[f"- {i}" for i in items], ""]
    lines += [
        "This report is computed from the platform's records of the final checkpoint; no model "
        'wrote it. It never counts a check that did not run: see "What was not checked".',
        "",
        "## Gates at the final checkpoint",
        "",
    ]
    gates = report.get("gates") or []
    if not gates:
        lines += ["No gate ran at the final checkpoint.", ""]
    else:
        lines += ["| Gate | Status | What it established |", "|---|---|---|"]
        for gate in gates:
            proved = str(gate.get("proved")).replace("|", "\\|")
            lines.append(f"| {gate.get('gate')} | {str(gate.get('status')).upper()} | {proved} |")
        lines.append("")

    stories = report.get("stories") or {}
    lines += ["## User stories", ""]
    if stories.get("source"):
        lines += [f"From the browser tests of checkpoint `{stories['source']}`.", ""]
    verified = stories.get("verified") or []
    lines.append(f"- Verified in a browser ({len(verified)}): " + (", ".join(verified) or "none"))
    for label, key in (("Not verified", "not_verified"), ("Not run", "not_run")):
        items = stories.get(key) or []
        lines.append(f"- {label} ({len(items)})" + (":" if items else ": none"))
        lines += [f"  - {i.get('story')}: {i.get('reason')}" for i in items[:MAX_LISTED]]
    if stories.get("reason") and not (stories.get("not_run") or verified):
        lines.append(f"- Note: {stories['reason']}")
    lines.append("")

    reviews = report.get("review_findings") or {}
    items = reviews.get("items") or []
    lines += ["## Open review findings", ""]
    if not items:
        lines += ["None on record.", ""]
    else:
        counts = ", ".join(f"{n} {s}" for s, n in (reviews.get("by_severity") or {}).items())
        lines += [f"By severity: {counts}.", ""]
        for f in items:
            mark = "blocking, " if f.get("blocking") else ""
            category = f"{f.get('category')}, " if f.get("category") else ""
            lines.append(
                f"- **{f.get('severity')}** ({mark}{category}{_where(f) or 'no file'}): "
                f"{f.get('summary')}"
            )
        lines.append("")

    security = report.get("security") or {}
    lines += ["## Security", ""]
    if not security.get("ran"):
        lines += ["No security gate ran at the final checkpoint.", ""]
    else:
        found = security.get("findings") or []
        lines.append(f"- Findings in the code ({len(found)})" + (":" if found else ": none"))
        for f in found:
            mark = "blocking" if f.get("blocking") else "warning"
            lines.append(f"  - {mark}, {_where(f) or 'no file'}: {f.get('summary')}")
        advisories = security.get("advisories") or []
        lines.append(
            f"- Dependency advisories ({len(advisories)})" + (":" if advisories else ": none")
        )
        lines += [f"  - {a.get('severity')}: {a.get('summary')}" for a in advisories]
        if not security.get("audited"):
            lines.append("- The dependency audit did not run: dependencies were not checked.")
        lines.append("")

    integrity = report.get("test_integrity") or []
    lines += ["## Test integrity", ""]
    if not integrity:
        lines += ["No task of this run weakened or removed a test.", ""]
    else:
        for task in integrity:
            lines.append(f"- Task `{task.get('task')}`:")
            lines += [f"  - {f}" for f in task.get("findings") or []]
        lines.append("")

    readiness = report.get("readiness") or {}
    lines += ["## Production readiness", ""]
    if not readiness.get("scored"):
        lines += ["The scorecard of this commit could not be computed.", ""]
    else:
        met = "met" if readiness.get("met") else "not met"
        lines.append(
            f"Score {readiness.get('score')} / 10, target {readiness.get('target')} ({met}); "
            f"{len(readiness.get('failing') or [])} failing check(s), "
            f"{readiness.get('warnings')} warning(s)."
        )
        lines.append("")
        for check in readiness.get("failing") or []:
            detail = f": {check.get('detail')}" if check.get("detail") else ""
            lines.append(f"- **FAIL** {check.get('area')}: {check.get('check')}{detail}")
        if readiness.get("failing"):
            lines.append("")

    env = report.get("environment")
    lines += ["## Environment and configuration", ""]
    if not env or not env.get("covered"):
        lines += ["Not checked for this stack (see below).", ""]
    else:
        example = env.get("example_file")
        missing = env.get("missing") or []
        if example is None:
            lines.append(
                f"`{env.get('settings_file')}` reads {env.get('variables')} variable(s) and the "
                "repository has no `.env.example` beside it."
            )
        elif missing:
            lines.append(
                f"{len(missing)} of the {env.get('variables')} variable(s) "
                f"`{env.get('settings_file')}` reads are missing from `{example}`: "
                + ", ".join(f"`{m}`" for m in missing)
                + "."
            )
        else:
            lines.append(
                f"Every one of the {env.get('variables')} variable(s) "
                f"`{env.get('settings_file')}` reads is listed in `{example}`."
            )
        lines += ["", f"Covered: {env.get('stack')}.", ""]

    migration = report.get("migration")
    lines += ["## Database migrations", ""]
    if not migration or migration.get("status") in {None, "not_run"}:
        lines += ["Not checked (see below).", ""]
    else:
        source = f" ({migration.get('source')})" if migration.get("source") else ""
        reason = f": {_one_line(migration.get('reason'))}" if migration.get("reason") else ""
        lines += [f"The migration gate: **{str(migration.get('status')).upper()}**{source}{reason}"]
        lines.append("")

    added = report.get("dependencies_added")
    if added is not None:
        lines += ["## New dependencies", ""]
        lines += [f"- {d}" for d in added] or ["None."]
        lines.append("")

    documents = [d for d in report.get("documents") or [] if d.get("written")]
    if documents:
        lines += ["## Generated documentation", ""]
        lines += [f"- `{d.get('path')}`: from {d.get('source')}" for d in documents]
        lines.append("")

    lines += ["## What was not checked", ""]
    for item in report.get("not_checked") or []:
        lines.append(f"- {item.get('what')}: {item.get('reason')}")
    if not report.get("not_checked"):
        lines.append("Nothing the platform can check was left out.")
    return "\n".join(lines).rstrip() + "\n"
