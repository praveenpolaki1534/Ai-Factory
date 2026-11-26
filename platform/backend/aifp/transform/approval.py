"""What a person approves when they submit a dossier, and what is built from it (18 §4.9).

Nothing here calls a model.

- :func:`blockers`: why a version cannot be submitted yet (a section still being written or
  stale, no strategy chosen, one this platform cannot execute, a requirement or a screen change
  nobody decided on).
- :func:`details`: the approval's payload. Its hash covers the strategy, every approved item's
  content, the requirements document and the screen changes that stand, so an approval is of
  exactly what was shown.
- :func:`migration`: what the migration is asked for when it starts from the approved dossier.
- :func:`known_differences`: the endpoints a person accepted may answer differently, each tied
  to the approved item that says why. The equivalence gate reports them and does not fail on
  them (:func:`aifp.gates.equivalence.waive`).
- :func:`steps` and :func:`feature_brief`: the work after the migration. The migration preserves
  what exists; every approved requirement that is not existing behaviour is built afterwards,
  phase by phase, as a feature run held to the migrated version.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from aifp.transform import model, prd, prototype, strategies
from aifp.transform.store import Dossier, Item

DEFAULT_STRATEGY = "direct"
MAX_LISTED = 400
MAX_DIFFERENCES = 40
MAX_ENDPOINTS = 20
MAX_BRIEF_CHARS = 9000
# The most requirements one follow-up feature run is given.
MAX_STEP = 10
ENDPOINT = re.compile(r"^[A-Za-z0-9_.:{}/ \-]{1,200}$")
# The kinds a person must decide on before submitting: what will be built and what is shown.
DECIDED_KINDS = frozenset({"requirement", "screen_change"})


def strategy_of(dossier: Dossier) -> str | None:
    """The strategy the version is executed with. A dossier that compared no strategies is a
    direct migration; one that did needs a person's choice."""
    if dossier.selected_strategy:
        return dossier.selected_strategy
    return None if "strategy" in dossier.sections else DEFAULT_STRATEGY


def undecided(items: Sequence[Item]) -> list[Item]:
    """Requirements and screen changes still ``proposed``. Existing behaviour needs no decision:
    the migration preserves it whatever is decided."""
    return [
        i
        for i in items
        if i.kind in DECIDED_KINDS and i.status == "proposed" and i.item_class != "existing"
    ]


def blockers(dossier: Dossier, items: Sequence[Item]) -> list[str]:
    """Why this version cannot be submitted for approval; empty when it can."""
    found: list[str] = []
    if dossier.status == "draft":
        found.append("The study is still being written.")
    elif dossier.status != "in_review":
        found.append(f"This version is {dossier.status}.")
    unready = [
        model.BY_KEY[k].title
        for k, state in dossier.sections.items()
        if k in model.BY_KEY and (state or {}).get("status") != "ready"
    ]
    if unready and dossier.status == "in_review":
        found.append("Not written: " + ", ".join(unready) + ".")
    stale = [
        model.BY_KEY[k].title
        for k, state in dossier.sections.items()
        if k in model.BY_KEY and (state or {}).get("stale")
    ]
    if stale:
        found.append(
            "Changed since they were written: " + ", ".join(stale) + ". Write them again first."
        )
    chosen = strategy_of(dossier)
    if chosen is None:
        found.append("No strategy is chosen: approve one of the strategies.")
    else:
        strategy = strategies.by_id().get(chosen)
        if strategy is None:
            found.append(f"The chosen strategy ({chosen}) is not one this platform knows.")
        elif strategy.executable == "no":
            limits = strategy.limits or ""
            found.append(
                f"{strategy.name} cannot be started on this platform yet. {limits}".strip()
            )
    waiting = undecided(items)
    if waiting:
        shown = ", ".join(i.key for i in waiting[:8]) + (", …" if len(waiting) > 8 else "")
        found.append(
            f"{len(waiting)} requirement{'s' if len(waiting) != 1 else ''} or screen "
            f"change{'s' if len(waiting) != 1 else ''} not decided on: {shown}."
        )
    return found


def clean_endpoints(
    raw: Sequence[Any], facts: Mapping[str, Any] | None
) -> tuple[list[str], list[str]]:
    """Endpoint ids from what a person typed (an id, or ``METHOD /path``), checked against the
    application's endpoints when its facts are at hand. Returns the ids and what matched none."""
    endpoints = ((facts or {}).get("app_model") or {}).get("endpoints") or []
    by_id = {str(e.get("id")): str(e.get("id")) for e in endpoints if e.get("id")}
    by_route = {
        f"{str(e.get('method') or '').upper()} {e.get('path')}": str(e.get("id"))
        for e in endpoints
        if e.get("id")
    }
    known: list[str] = []
    unknown: list[str] = []
    for value in raw[:MAX_ENDPOINTS]:
        text = " ".join(str(value).split())
        if not text or not ENDPOINT.fullmatch(text):
            unknown.append(text[:80])
            continue
        method, _, path = text.partition(" ")
        found = by_id.get(text) or by_route.get(f"{method.upper()} {path}".strip())
        if found is None and not endpoints:
            found = text  # no detailed model to check against: taken as stated
        if found is None:
            unknown.append(text[:80])
        elif found not in known:
            known.append(found)
    return known, unknown


def known_differences(items: Sequence[Item]) -> list[dict[str, Any]]:
    """The approved items that accept a different answer from named endpoints."""
    out: list[dict[str, Any]] = []
    for item in items:
        endpoints = [str(e) for e in item.data.get("accepts_difference") or [] if e]
        if item.status == "approved" and endpoints:
            out.append({"item": item.key, "title": item.title, "endpoints": endpoints})
    return out[:MAX_DIFFERENCES]


def approved_requirements(items: Sequence[Item]) -> list[Item]:
    return [i for i in items if i.kind == "requirement" and i.status == "approved"]


def steps(items: Sequence[Item]) -> list[dict[str, Any]]:
    """The feature runs that follow the migration, in the requirements document's phase order:
    each holds the approved requirements of its phase that are not existing behaviour."""
    wanted = [i for i in approved_requirements(items) if prd.effective_class(i) != "existing"]
    by_key = {i.key: i for i in wanted}
    out: list[dict[str, Any]] = []
    for phase in prd.phases(wanted):
        keys = [k for k in phase["requirements"] if k in by_key]
        if not keys:
            continue
        mandatory = all(prd.effective_class(by_key[k]) == "mandatory" for k in keys)
        name = "What the migration must also meet" if mandatory else phase["name"]
        # What must be built first; a step is one feature run, so it stays a size one run can
        # plan, build and check (a live study gave a single step of 45 requirements).
        keys.sort(key=lambda k: prd.PRIORITIES.index(by_key[k].data.get("priority"))
                  if by_key[k].data.get("priority") in prd.PRIORITIES else 1)  # fmt: skip
        parts = [keys[n : n + MAX_STEP] for n in range(0, len(keys), MAX_STEP)]
        for number, part in enumerate(parts, start=1):
            out.append(
                {
                    "step": len(out) + 1,
                    "name": name if len(parts) == 1 else f"{name} ({number} of {len(parts)})",
                    "requirements": part,
                    "must": sum(1 for k in part if by_key[k].data.get("priority") == "must"),
                }
            )
    return out


def feature_brief(dossier: Dossier, step: Mapping[str, Any], items: Sequence[Item]) -> str:
    """What a follow-up feature run is asked to build: the step's approved requirements with
    their acceptance criteria and the screen changes approved for them."""
    by_key = {i.key: i for i in items}
    keys = [str(k) for k in step["requirements"]]
    changes = [
        i
        for i in items
        if i.kind == "screen_change" and i.status == "approved" and i.data.get("source") in keys
    ]
    lines = [
        f"{step['name']} (transformation dossier v{dossier.version}, step {step['step']}).",
        "",
        "Build these approved requirements on the migrated application. Everything else it "
        "does stays as it is.",
        "",
    ]
    for key in keys:
        item = by_key.get(key)
        if item is None:
            continue
        priority = str(item.data.get("priority") or "should")
        lines.append(f"- {key} ({priority}): {item.title}")
        body = " ".join(item.body_md.split())
        if body:
            lines.append(f"  {body[:500]}")
        for accept in (item.data.get("acceptance") or [])[:5]:
            lines.append(f"  - Accepted when: {' '.join(str(accept).split())[:240]}")
    if changes:
        lines += ["", "Approved screen changes:"]
        lines += [f"- {c.key} (for {c.data.get('source')}): {c.title}" for c in changes[:30]]
    return "\n".join(lines)[:MAX_BRIEF_CHARS]


def migration(dossier: Dossier, items: Sequence[Item]) -> dict[str, Any]:
    """What ``POST …/migrate`` is asked for when it starts from this dossier."""
    chosen = strategy_of(dossier) or DEFAULT_STRATEGY
    strategy = strategies.by_id().get(chosen) or strategies.by_id()[DEFAULT_STRATEGY]
    asked = dict(strategy.migrate)
    return {
        "strategy": asked.get("strategy", "complete"),
        "preservation": asked.get("preservation", "strict"),
        "ui_mode": (asked.get("ui") or {}).get("mode", "same"),
        "dossier": {
            "id": str(dossier.id),
            "version": dossier.version,
            "strategy": strategy.id,
            "known_differences": known_differences(items),
        },
    }


def details(dossier: Dossier, items: Sequence[Item], *, project: str) -> dict[str, Any]:
    """The approval's payload: what the person approving sees, and what the hash covers."""
    chosen = strategy_of(dossier) or DEFAULT_STRATEGY
    strategy = strategies.by_id().get(chosen)
    approved = [i for i in items if i.status == "approved"]
    requirements = [i for i in items if i.kind == "requirement" and i.status != "rejected"]
    standing = prototype.counted([i for i in items if i.kind == "screen_change"])
    by_class = {
        c: sum(1 for i in requirements if prd.effective_class(i) == c) for c in prd.CLASS_ORDER
    }
    by_status: dict[str, int] = {}
    for i in items:
        by_status[i.status] = by_status.get(i.status, 0) + 1
    return {
        "dossier_id": str(dossier.id),
        "version": dossier.version,
        "depth": dossier.depth,
        "commit_sha": dossier.commit_sha,
        "strategy": {
            "id": chosen,
            "name": strategy.name if strategy else chosen,
            "executed_as": strategy.executed_as if strategy else "",
            "limits": strategy.limits if strategy else None,
        },
        "migration": {k: v for k, v in migration(dossier, items).items() if k != "dossier"},
        "items": by_status,
        "requirements": by_class,
        "steps": steps(items),
        "known_differences": known_differences(items),
        "screen_changes": [c.key for c in standing][:MAX_LISTED],
        "approved": [
            {"key": i.key, "revision": i.revision, "sha": i.content_hash()[:16]}
            for i in approved[:MAX_LISTED]
        ],
        "prd_sha256": model.digest(prd.render(dossier, items, project=project)),
    }


def approval_markdown(dossier: Dossier, items: Sequence[Item], *, project: str) -> str:
    """The record of the approval for the delivery folder."""
    data = details(dossier, items, project=project)
    when = dossier.approved_at.date().isoformat() if dossier.approved_at else "not approved"
    lines = [
        f"# Transformation approval: {project}",
        "",
        f"- Dossier version: {dossier.version} ({dossier.depth}), of commit "
        f"`{dossier.commit_sha[:12]}`",
        f"- Status: {dossier.status}; approved: {when}",
        f"- Strategy: {data['strategy']['name']}",
        f"- Executed as: {data['strategy']['executed_as']}",
    ]
    if data["strategy"]["limits"]:
        lines.append(f"- Not built by this platform: {data['strategy']['limits']}")
    lines += ["", "## Requirements", ""]
    lines += [f"- {prd.CLASS_HEADING[c]}: {n}" for c, n in data["requirements"].items()]
    lines += ["", "## After the migration", ""]
    if data["steps"]:
        for step in data["steps"]:
            lines.append(f"{step['step']}. {step['name']}: " + ", ".join(step["requirements"]))
    else:
        lines.append("Nothing: the migration preserves the application as it is.")
    lines += ["", "## Known differences", ""]
    if data["known_differences"]:
        for difference in data["known_differences"]:
            lines.append(
                f"- {difference['item']} {difference['title']}: "
                + ", ".join(difference["endpoints"])
            )
    else:
        lines.append("None approved: every recorded answer must be the same after the migration.")
    return "\n".join(lines).rstrip() + "\n"
