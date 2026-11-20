"""``accessibility`` and ``performance``: the built web app measured in a real browser.

The gate runner (:meth:`aifp.gates.runner.GateRunner._web_audit`) serves the app the way
``e2e_tests`` does (the web app built, the backend started on a new migrated database serving that
build, the administrator seeded) and has the runner's browser companion audit it
(``sandbox_runner.audit``): it signs in, follows the links of the app's navigation and, on every
main page, runs axe-core and measures the load. One audit feeds both gates.

``accessibility`` groups axe-core's violations by rule and impact, with the pages, the selectors of
a few elements at fault and the rule's help URL. Only the impacts in ``blocking`` (``critical`` by
default, :data:`DEFAULT_BLOCKING_IMPACTS`, ``AIFP_GATE_ACCESSIBILITY_BLOCKING``) fail the gate;
``serious`` and below are warnings. At a build's checkpoints the gate is advisory
(:data:`aifp.orchestrator.checkpoints.OPTIONAL_GATES`): nothing blocks there and a critical
violation is a warning too; a test run that asks for the audit blocks.

``performance`` reports per page the navigation timing (TTFB, DOMContentLoaded, load), the largest
contentful paint, the cumulative layout shift and the JS and CSS transferred, against the budgets
below. It is warn-first: a page over budget is a warning, never a failure.

A gate that cannot measure anything (no web app, no browser, a backend that does not serve the
build) is ``not_run`` with its reason, and these two gates never fail a checkpoint by not running.

Their names are not among the gate types the database stores (``quality_gate_results`` checks
them, and this slice adds no migration), so their results are kept in the run's summary
(:meth:`aifp.gates.runner.GateRunner._keep_in_summary`, under :data:`SUMMARY_KEY`) and served with
the others by ``GET /projects/{id}/gates``; their commands are recorded without a gate type.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

ACCESSIBILITY = "accessibility"
PERFORMANCE = "performance"
GATES = (ACCESSIBILITY, PERFORMANCE)
# The run summary key their results are kept under, newest last.
SUMMARY_KEY = "web_gates"
MAX_KEPT = 40

IMPACTS = ("critical", "serious", "moderate", "minor")
DEFAULT_BLOCKING_IMPACTS = frozenset({"critical"})
MAX_PAGES = 10  # main routes audited after the sign-in page
MAX_RESULTS_BYTES = 8 * 1024 * 1024
MAX_RULES = 25  # violation groups listed in the metrics
MAX_EXAMPLES = 5  # elements quoted per group
MAX_BLOCKERS = 12

# Performance budgets: a page above one is a warning. Core Web Vitals' "good" limits for LCP, CLS
# and TTFB; the others are what a small application's main screen should manage on a local server.
TTFB_BUDGET_MS = 800
DOM_CONTENT_LOADED_BUDGET_MS = 2500
LOAD_BUDGET_MS = 4000
LCP_BUDGET_MS = 2500
CLS_BUDGET = 0.1
JS_BUDGET_BYTES = 512 * 1024
CSS_BUDGET_BYTES = 128 * 1024
BUDGETS: dict[str, float] = {
    "ttfb_ms": TTFB_BUDGET_MS,
    "dom_content_loaded_ms": DOM_CONTENT_LOADED_BUDGET_MS,
    "load_ms": LOAD_BUDGET_MS,
    "lcp_ms": LCP_BUDGET_MS,
    "cls": CLS_BUDGET,
    "js_bytes": JS_BUDGET_BYTES,
    "css_bytes": CSS_BUDGET_BYTES,
}
LABELS = {
    "ttfb_ms": "time to first byte",
    "dom_content_loaded_ms": "DOMContentLoaded",
    "load_ms": "load",
    "lcp_ms": "largest contentful paint",
    "cls": "cumulative layout shift",
    "js_bytes": "JavaScript transferred",
    "css_bytes": "CSS transferred",
}

Verdict = tuple[
    Literal["pass", "warn", "fail", "not_run"], list[dict[str, Any]], dict[str, Any], str
]


def blocking_impacts(values: Iterable[str]) -> frozenset[str]:
    """The impacts that fail ``accessibility``, from a setting: known impacts only."""
    return frozenset(v.strip().lower() for v in values if v.strip().lower() in IMPACTS)


def read_results(folder: Path) -> dict[str, Any] | None:
    """The companion's ``results.json``; None when it did not finish."""
    path = folder / "results.json"
    if not path.is_file() or path.stat().st_size > MAX_RESULTS_BYTES:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("pages"), list):
        return None
    data["pages"] = [p for p in data["pages"] if isinstance(p, dict)]
    return data


def _pages(results: dict[str, Any]) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = results.get("pages") or []
    return pages


def _sign_in_note(results: dict[str, Any]) -> str:
    if results.get("signed_in"):
        return ""
    why = str(results.get("sign_in_error") or "not signed in")[:200]
    return f"; the signed-in pages were not reached ({why})"


def _failed_pages(pages: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"path": str(p.get("path")), "error": str(p.get("error"))[:300]}
        for p in pages
        if p.get("error")
    ]


def judge_accessibility(results: dict[str, Any], *, blocking: frozenset[str]) -> Verdict:
    """Status, blockers, metrics and reason from the audit's results: violations grouped by rule
    and impact. Only the impacts in ``blocking`` fail; an empty set makes the gate advisory."""
    pages = _pages(results)
    audited = [p for p in pages if not p.get("error") and p.get("axe_version")]
    failed = _failed_pages(pages)
    if not audited:
        why = failed[0]["error"] if failed else "the audit opened no page"
        return "not_run", [], {"pages": 0, "pages_failed": failed}, f"no page was audited: {why}"
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for page in audited:
        path = str(page.get("path") or "/")
        for violation in page.get("violations") or []:
            if not isinstance(violation, dict):
                continue
            impact = str(violation.get("impact") or "minor").lower()
            impact = impact if impact in IMPACTS else "minor"
            rule = str(violation.get("id") or "unknown")[:80]
            group = groups.setdefault(
                (rule, impact),
                {
                    "rule": rule,
                    "impact": impact,
                    "help": str(violation.get("help") or "")[:200],
                    "help_url": str(violation.get("help_url") or "")[:300],
                    "pages": [],
                    "elements": 0,
                    "examples": [],
                },
            )
            if path not in group["pages"]:
                group["pages"].append(path)
            group["elements"] += int(violation.get("count") or 0)
            for node in violation.get("nodes") or []:
                if isinstance(node, dict) and len(group["examples"]) < MAX_EXAMPLES:
                    group["examples"].append(
                        {
                            "page": path,
                            "selector": str(node.get("target") or "")[:300],
                            "summary": str(node.get("summary") or "")[:400],
                        }
                    )
    ordered = sorted(
        groups.values(), key=lambda g: (IMPACTS.index(g["impact"]), -g["elements"], g["rule"])
    )
    by_impact = {i: sum(1 for g in ordered if g["impact"] == i) for i in IMPACTS}
    blocking_groups = [g for g in ordered if g["impact"] in blocking]
    blockers = [_violation_blocker(g, g["impact"] in blocking) for g in ordered[:MAX_BLOCKERS]]
    metrics = {
        "pages": len(audited),
        "page_list": [str(p.get("path")) for p in audited],
        "pages_source": results.get("pages_source"),
        "signed_in": bool(results.get("signed_in")),
        "axe_version": audited[0].get("axe_version"),
        "violations": len(ordered),
        "elements": sum(g["elements"] for g in ordered),
        "by_impact": by_impact,
        "blocking_impacts": sorted(blocking, key=IMPACTS.index),
        "rules": ordered[:MAX_RULES],
        "pages_failed": failed,
    }
    note = _sign_in_note(results)
    counted = ", ".join(f"{n} {i}" for i, n in by_impact.items() if n)
    if blocking_groups:
        reason = f"{len(blocking_groups)} blocking accessibility rule(s) violated ({counted})"
        return "fail", blockers, metrics, reason + note
    if ordered:
        advisory = "" if blocking else "; not blocking here"
        reason = f"{len(ordered)} accessibility rule(s) violated ({counted}){advisory}"
        return "warn", blockers, metrics, reason + note
    if failed or note:
        reason = f"no violation on {len(audited)} page(s)"
        if failed:
            reason += f"; {len(failed)} page(s) could not be audited"
        return "warn", [], metrics, reason + note
    return "pass", [], metrics, f"no violation on {len(audited)} page(s)"


def _violation_blocker(group: dict[str, Any], blocks: bool) -> dict[str, Any]:
    pages = group["pages"]
    where = ", ".join(pages[:3]) + (f" and {len(pages) - 3} more" if len(pages) > 3 else "")
    lines = [
        f"{e['page']}  {e['selector']}" + (f"\n    {e['summary']}" if e["summary"] else "")
        for e in group["examples"]
    ]
    if group["help_url"]:
        lines.append(f"Help: {group['help_url']}")
    return {
        "id": f"a11y-{group['rule']}-{group['impact']}"[:120],
        "severity": "error" if blocks else "warning",
        "rule": group["rule"],
        "impact": group["impact"],
        "summary": (
            f"{group['impact']} {group['rule']}: {group['help']} "
            f"({group['elements']} element(s) on {where})"
        )[:300],
        "excerpt": "\n".join(lines)[:2000],
        "help_url": group["help_url"],
    }


def judge_performance(results: dict[str, Any]) -> Verdict:
    """Status, blockers, metrics and reason: each page's timings against :data:`BUDGETS`. Warn
    first: a page over a budget is a warning, never a failure."""
    pages = _pages(results)
    measured = [p for p in pages if isinstance(p.get("timing"), dict)]
    failed = _failed_pages(pages)
    if not measured:
        why = failed[0]["error"] if failed else "the audit opened no page"
        return "not_run", [], {"pages": [], "pages_failed": failed}, f"no page was measured: {why}"
    rows: list[dict[str, Any]] = []
    over: list[tuple[str, str, float, float]] = []  # page, metric, value, budget
    worst: dict[str, dict[str, Any]] = {}
    for page in measured:
        path = str(page.get("path") or "/")
        timing: dict[str, Any] = page["timing"]
        row: dict[str, Any] = {"path": path, "over": []}
        for metric, budget in BUDGETS.items():
            value = timing.get(metric)
            if isinstance(value, bool) or not isinstance(value, int | float):
                row[metric] = None
                continue
            row[metric] = value
            if metric not in worst or value > worst[metric]["value"]:
                worst[metric] = {"value": value, "path": path}
            if value > budget:
                row["over"].append(metric)
                over.append((path, metric, float(value), budget))
        for extra in ("js_files", "css_files"):
            if isinstance(timing.get(extra), int):
                row[extra] = timing[extra]
        rows.append(row)
    blockers = [
        {
            "id": f"perf-{n}",
            "severity": "warning",
            "metric": metric,
            "summary": (
                f"{path}: {LABELS[metric]} {_shown(metric, value)} is over the budget of "
                f"{_shown(metric, budget)}"
            )[:300],
            "page": path,
        }
        for n, (path, metric, value, budget) in enumerate(over[:MAX_BLOCKERS], start=1)
    ]
    metrics = {
        "pages": rows,
        "worst": worst,
        "budgets": BUDGETS,
        "over_budget": len(over),
        "pages_failed": failed,
        "signed_in": bool(results.get("signed_in")),
    }
    note = _sign_in_note(results)
    if over:
        slow = len({p for p, *_ in over})
        reason = f"{len(over)} measurement(s) over budget on {slow} of {len(rows)} page(s)"
        return "warn", blockers, metrics, reason + note
    if failed or note:
        reason = f"{len(rows)} page(s) within budget"
        if failed:
            reason += f"; {len(failed)} page(s) could not be measured"
        return "warn", [], metrics, reason + note
    return "pass", [], metrics, f"{len(rows)} page(s) within budget"


def _shown(metric: str, value: float) -> str:
    if metric == "cls":
        return f"{value:.3f}"
    if metric.endswith("_bytes"):
        return f"{value / 1024:.0f} KiB"
    return f"{value:.0f} ms"
