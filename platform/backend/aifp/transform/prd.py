"""The product requirements document of a dossier, rendered from its items (18 §4.7, T4).

The PRD is not written by a model as prose. Every sentence of substance is an item a person
could approve, reject or edit; this module arranges those items into the document a client
expects, so the PRD always says what was decided and never drifts from it:

- a **rejected** item is left out everywhere;
- a **deferred** item is listed under the optional future, whatever its class was;
- each requirement shows its class, its decision, what it rests on and the item it came from.

The four classes are the document's backbone (18 §4.7): what exists and must be preserved, what
the migration needs, the improvements chosen, and the optional future.

:func:`requirement_sources` picks the items a requirement is written for; the requirements
writer (:mod:`aifp.agents.transform_prd`) words them and adds acceptance criteria.
:func:`phases` groups the requirements into development phases: the migration first, always.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from aifp.transform import model, strategies
from aifp.transform.render import BASIS_LABEL, CLASS_LABEL
from aifp.transform.store import Dossier, Item

# The kinds of items a requirement is written for, when a person has not rejected them.
SOURCE_KINDS = frozenset(
    {"research_finding", "security_risk", "control", "process_redesign", "opportunity",
     "decision", "architecture", "roadmap_entry",
     # What an earlier section already states as a need: the target's security requirements,
     # and what the business analysis found missing.
     "requirement"}
)  # fmt: skip
PRIORITIES = ("must", "should", "could")
MAX_SOURCES = 60
CLASS_ORDER = ("existing", "mandatory", "improvement", "future")
CLASS_HEADING = {
    "existing": "Existing functionality (to be preserved)",
    "mandatory": "Mandatory for the migration",
    "improvement": "Recommended improvements",
    "future": "Optional future innovations",
}
HORIZON_LABEL = {"0-1": "Year 0 to 1", "1-3": "Years 1 to 3", "3-5": "Years 3 to 5",
                 "5-10": "Years 5 to 10"}  # fmt: skip


def effective_class(item: Item) -> str:
    """The class an item counts as in the PRD: a deferred item is optional future."""
    return "future" if item.status == "deferred" else item.item_class


def live(items: Sequence[Item]) -> list[Item]:
    """The items the PRD speaks of: everything a person has not rejected."""
    return [i for i in items if i.status != "rejected"]


def requirement_sources(items: Sequence[Item], strategy: str | None) -> list[Item]:
    """The items a requirement is written for: recommendations, risks, controls and decisions
    a person has not rejected, and of the architecture options only the chosen strategy's (or
    every option's while none is chosen). Existing behaviour needs no writer: it is listed from
    the facts."""
    chosen: list[Item] = []
    for item in live(items):
        if item.kind not in SOURCE_KINDS or item.item_class == "existing":
            continue
        if item.kind == "control" and item.data.get("status") == "met":
            continue
        if item.kind == "architecture" and strategy and item.data.get("strategy") != strategy:
            continue
        if item.kind == "roadmap_entry" and item.data.get("horizon") != "0-1":
            continue  # a scenario is not a requirement
        if item.kind == "opportunity" and item.data.get("verdict") == "keep_internal":
            continue
        chosen.append(item)
    return chosen[:MAX_SOURCES]


def phases(requirements: Sequence[Item]) -> list[dict[str, Any]]:
    """The requirements in development phases. Phase 1 is the migration: everything existing
    and everything mandatory, whatever a writer suggested. Improvements follow in the phases
    they were given (2 and up); the optional future is not phased."""
    grouped: dict[int, list[Item]] = {}
    for item in requirements:
        cls = effective_class(item)
        if cls == "future":
            continue
        if cls in {"existing", "mandatory"}:
            number = 1
        else:
            wanted = item.data.get("phase")
            number = max(2, min(9, int(wanted))) if isinstance(wanted, int) else 2
        grouped.setdefault(number, []).append(item)
    names = {1: "Migration: preserve what exists, meet what the migration needs"}
    out = []
    for position, number in enumerate(sorted(grouped), start=1):
        out.append(
            {
                "phase": position,
                "name": names.get(number, f"Improvements, round {position - 1}"),
                "requirements": [i.key for i in grouped[number]],
                "must": sum(1 for i in grouped[number] if i.data.get("priority") == "must"),
            }
        )
    return out


# --- rendering ---------------------------------------------------------------------------------


def _by_kind(items: Sequence[Item], *kinds: str) -> list[Item]:
    return [i for i in items if i.kind in kinds]


def _line(item: Item) -> str:
    marks = [item.status]
    if item.basis == "assumption":
        marks.append("assumption")
    return f"- **{item.key}** {item.title} _({'; '.join(marks)})_"


def _listing(items: Sequence[Item], empty: str) -> list[str]:
    return [_line(i) for i in items] or [f"_{empty}_"]


def _body(item: Item, limit: int = 1800) -> str:
    text = item.body_md.strip()
    return text if len(text) <= limit else text[:limit].rsplit("\n", 1)[0] + "\n\n_[shortened]_"


def _requirement(item: Item) -> list[str]:
    criteria = [str(c) for c in item.data.get("acceptance") or []]
    source = item.data.get("source")
    facts = [
        f"Priority: {item.data.get('priority') or 'should'}",
        f"Decision: {item.status}",
        f"Rests on: {BASIS_LABEL.get(item.basis, item.basis)}",
    ]
    if source:
        facts.append(f"From: {source}")
    lines = [f"#### {item.key} · {item.title}", "", "_" + " · ".join(facts) + "_"]
    if item.body_md.strip():
        lines += ["", item.body_md.strip()]
    if criteria:
        lines += ["", "Acceptance criteria:", *[f"- {c}" for c in criteria]]
    return [*lines, ""]


def _selected(dossier: Dossier, items: Sequence[Item]) -> tuple[str | None, str]:
    """The strategy the PRD is written for and how it was chosen."""
    if dossier.selected_strategy:
        return dossier.selected_strategy, "chosen by the client"
    recommended = next((i for i in items if i.kind == "recommendation"), None)
    if recommended is not None and recommended.data.get("strategy"):
        return str(recommended.data["strategy"]), "recommended, not yet chosen"
    return None, "none chosen yet"


def render(dossier: Dossier, items: Sequence[Item], *, project: str) -> str:
    """The PRD of a dossier version as Markdown, in the sections of 18 §7."""
    shown = live(items)
    by_key = {i.key: i for i in shown}
    requirements = [i for i in shown if i.section == "requirements"]
    strategy_id, how = _selected(dossier, shown)
    catalog = strategies.by_id()
    strategy = catalog.get(strategy_id) if strategy_id else None
    purpose = by_key.get("RE-PURPOSE")
    out: list[str] = [
        f"# Product requirements: {project}",
        "",
        f"Dossier version {dossier.version} · {dossier.status.replace('_', ' ')} · commit "
        f"`{dossier.commit_sha[:12]}`",
        "",
        "This document is assembled from the dossier's items. Each statement carries the key "
        "of the item it comes from; an item a reviewer rejected is not here, and a deferred "
        "one is under the optional future. Statements marked _assumption_ rest on no code, "
        "source or client statement.",
        "",
        "## 1. Executive summary and product vision",
        "",
        _body(purpose) if purpose else "_The application's purpose was not written._",
        "",
        f"**Strategy ({how}):** " + (strategy.name if strategy else "none"),
    ]
    if strategy is not None:
        out += ["", strategy.summary, "", f"How it is carried out: {strategy.executed_as}"]
        if strategy.limits:
            out += ["", f"_{strategy.limits}_"]
    counts = {c: sum(1 for i in requirements if effective_class(i) == c) for c in CLASS_ORDER}
    out += [
        "",
        "| Requirements | Count |",
        "|---|---|",
        *[f"| {CLASS_HEADING[c]} | {counts[c]} |" for c in CLASS_ORDER],
        "",
        "## 2. Existing application",
        "",
        *_listing(
            _by_kind(shown, "overview", "module", "data_model", "integration",
                     "background_work", "ui", "api"),
            "Nothing was read from the code.",
        ),
        "",
        "### Technical debt, risks and what could not be read",
        "",
        *_listing(_by_kind([i for i in shown if i.section == "reverse_engineering"],
                           "technical_debt", "security_risk", "gap", "complexity"),
                  "None found."),
        "",
        "## 3. Current business requirements",
        "",
        *_listing([i for i in shown if i.section == "business_analysis"
                   and i.kind == "requirement"], "None were written."),
        "",
        "## 4. Business logic and workflows",
        "",
        "### Rules the application enforces",
        "",
        *_listing(_by_kind(shown, "business_rule"), "None were read."),
        "",
        "### Workflows as they are",
        "",
        *_listing(_by_kind(shown, "workflow", "journey"), "None were written."),
        "",
        "## 5. User roles and permissions",
        "",
        *_listing(_by_kind(shown, "access"), "No access rules were read."),
        "",
        "## 6. Proposed simplification and automation",
        "",
    ]  # fmt: skip
    redesigns = _by_kind(shown, "process_redesign")
    if redesigns:
        out += ["| Workflow | Steps today | Proposed | By hand today | Proposed | Decision |",
                "|---|---|---|---|---|---|"]  # fmt: skip
        for item in redesigns:
            before, after = item.data.get("before") or {}, item.data.get("after") or {}
            out.append(
                f"| {item.key} {item.title} | {before.get('steps', '-')} | "
                f"{after.get('steps', '-')} | {before.get('manual', '-')} | "
                f"{after.get('manual', '-')} | {item.status} |"
            )
    else:
        out.append("_No process redesign was proposed._")
    out += [
        "",
        *_listing([i for i in _by_kind(shown, "research_finding")
                   if i.data.get("topic") in {"automation", "ai"}],
                  "No automation or AI finding."),
        "",
        "## 7. Recommended architecture and technology stack",
        "",
    ]  # fmt: skip
    target = by_key.get("AR-TARGET")
    if target is not None:
        out += [_body(target), ""]
    options = [i for i in _by_kind(shown, "architecture")
               if not strategy_id or i.data.get("strategy") == strategy_id]  # fmt: skip
    for item in options:
        out += [f"### {item.title} ({item.key})", "", _body(item), ""]
    out += ["### Decisions", "", *_listing(_by_kind(shown, "decision"), "None were recorded."), ""]
    out += [
        "## 8. Database and API requirements",
        "",
        *_listing(_by_kind(shown, "data_model", "api", "personal_data"),
                  "The data model was not read."),
        "",
        "The migrated application keeps every endpoint's method, path, status codes and payload "
        "fields, and every table's data, unless a requirement below changes one. The "
        "equivalence gate and the data check hold it to that.",
        "",
        "## 9. Security and compliance",
        "",
        *_listing([i for i in shown if i.section == "compliance"], "This section was not written."),
        "",
        "## 10. Services and monetization",
        "",
        *_listing(_by_kind(shown, "extraction_verdict", "opportunity"),
                  "No module was assessed and no opportunity was proposed."),
        "",
        "## 11. Requirements",
        "",
    ]  # fmt: skip
    for cls in CLASS_ORDER:
        group = [i for i in requirements if effective_class(i) == cls]
        out += [f"### {CLASS_HEADING[cls]}", ""]
        if not group:
            out += ["_None._", ""]
        for item in group:
            out += _requirement(item)
    out += [
        "## 12. Migration strategy and data migration",
        "",
        (f"**{strategy.name}.** {strategy.executed_as}" if strategy
         else "_No strategy is chosen yet._"),
        "",
        "Data: the source's schema is converted and its seed data carried into the target in a "
        "sandbox; row counts, a checksum per table and foreign keys are verified. A production "
        "data migration is delivered as scripts and a runbook, never run by the platform "
        "against a client's production database.",
        "",
        "## 13. Acceptance criteria and traceability",
        "",
        "| Requirement | Class | Priority | From | Rests on | Decision |",
        "|---|---|---|---|---|---|",
        *[
            f"| {i.key} {i.title[:70]} | {CLASS_LABEL.get(effective_class(i), effective_class(i))} "
            f"| {i.data.get('priority') or 'should'} | {i.data.get('source') or '-'} | "
            f"{BASIS_LABEL.get(i.basis, i.basis)} | {i.status} |"
            for i in requirements
        ],
        "",
        "## 14. Development phases",
        "",
    ]  # fmt: skip
    planned = phases(requirements)
    if not planned:
        out.append("_No requirement is phased yet._")
    for phase in planned:
        out += [
            f"### Phase {phase['phase']}: {phase['name']}",
            "",
            f"{len(phase['requirements'])} requirements ({phase['must']} must): "
            + ", ".join(phase["requirements"]),
            "",
        ]
    out += [
        "## 15. Testing, deployment and rollback",
        "",
        "- **Behaviour:** golden cases recorded on the running source are replayed on the "
        "target (the equivalence gate); every critical case must be equal.",
        "- **Data:** the carried data is verified table by table.",
        "- **Interface:** where the interface is kept, each page is measured against the source's.",
        "- **Improvements:** each is built as its own run, held to the migrated version: a test "
        "that passed before must still pass.",
        "- **Rollback:** every validated state is a version the project can be restored to; a "
        "cut-over runbook comes with the delivery.",
        "",
        "## 16. Long-term product roadmap",
        "",
    ]
    entries = _by_kind(shown, "roadmap_entry")
    if not entries:
        out.append("_No roadmap was written._")
    for horizon, label in HORIZON_LABEL.items():
        group = [i for i in entries if i.data.get("horizon") == horizon]
        if not group:
            continue
        note = "" if horizon == "0-1" else " (scenarios, not commitments)"
        out += [f"### {label}{note}", "", *[_line(i) for i in group], ""]
    return "\n".join(out).rstrip() + "\n"


def summary(dossier: Dossier, items: Sequence[Item]) -> dict[str, Any]:
    """The PRD's figures for the page: requirements by class and priority, and the phases."""
    shown = live(items)
    requirements = [i for i in shown if i.section == "requirements"]
    strategy_id, how = _selected(dossier, shown)
    by_class: Mapping[str, int] = {
        c: sum(1 for i in requirements if effective_class(i) == c) for c in CLASS_ORDER
    }
    return {
        "requirements": len(requirements),
        "by_class": dict(by_class),
        "by_priority": {
            p: sum(1 for i in requirements if (i.data.get("priority") or "should") == p)
            for p in PRIORITIES
        },
        "undecided": sum(1 for i in requirements if i.status == "proposed"),
        "strategy": strategy_id,
        "strategy_basis": how,
        "phases": phases(requirements),
        "verified": sum(1 for i in requirements if i.basis in model.VERIFIED),
    }
