"""The prototype section of a transformation dossier (18 §4.8, T5).

The application's screens **as they are** come from its code model with no model
(:func:`aifp.transform.prototype.current`). The designer (role ``uiux``) is asked for one thing
only: which of those screens the dossier's requirements and process redesigns change, as
operations on them (add or remove a field, a column, an action, a screen; a note where the
system now does something for the person).

Each operation becomes a ``screen_change`` item, so every visible change is something a person
approves or rejects, and the prototype is drawn from the changes that stand:

- a change names the item it serves (a requirement, a redesign), or it is dropped: no screen
  changes without a reason a person can read;
- its operation is checked (:func:`aifp.transform.prototype.clean_operation`): a known kind, on
  a screen that exists; a made-up screen or operation is dropped and noted;
- its class is its source item's, so a change for a deferred item is optional future and is
  left out of the prototype until someone takes it up.

No code is written and nothing is built: the prototype is the spec, drawn on request.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aifp.agents.transform import (
    STRINGS,
    SectionJob,
    allowed_for,
    assign_keys,
    finish_drafts,
    listed,
    obj,
    text_of,
    writer,
)
from aifp.transform import prd, prototype
from aifp.transform.model import Draft
from aifp.transform.store import Item

MAX_SOURCES = 40
MAX_CHANGES = 60
# The kinds of items that can change what a person sees.
UI_SOURCE_KINDS = frozenset({"process_redesign", "requirement"})

PROTOTYPE_INSTRUCTIONS = """Section: prototype.

The application's screens, as read from its code, are listed below with their ids. Say how the
source items change them. Each change is ONE operation and names the source item it serves:

- add_field / remove_field: a field of a form or detail screen (screen id, the field).
- add_column / remove_column: a column of a list screen.
- add_action / remove_action: a button of a screen (screen id, the label).
- note: a short sentence shown on a screen where the system now does something the person used
  to do ("The digest is sent for you when you save").
- add_screen: a new screen, with its title, its pattern (list, form, detail, dashboard or page)
  and what it shows. Only when no existing screen can carry the change.
- remove_screen: a screen a simplified workflow no longer needs.

Rules:
- Change a screen only for a source item. No change "to modernise" without one: the look is
  chosen separately, as a style.
- Use the screen ids given. Do not invent one, except through add_screen.
- A source item that changes nothing a person sees gets no change. Most security and
  architecture items change nothing on screen.
- Fill only the fields the operation uses; leave the others empty."""

FIELD = {"name": {"type": "string"}, "label": {"type": "string"},
         "type": {"type": "string", "enum": [*prototype.FIELD_TYPES, ""]},
         "required": {"type": "boolean"}}  # fmt: skip
PROTOTYPE_SCHEMA = obj(
    {
        "changes": listed(
            {"item": {"type": "string"}, "summary": {"type": "string"},
             "op": {"type": "string", "enum": list(prototype.OPERATIONS)},
             "screen": {"type": "string"}, "field": obj(FIELD), "name": {"type": "string"},
             "label": {"type": "string"}, "text": {"type": "string"},
             "new_screen": obj(
                 {"title": {"type": "string"},
                  "pattern": {"type": "string", "enum": [*prototype.PATTERNS, ""]},
                  "fields": listed(FIELD), "columns": listed(FIELD), "actions": STRINGS,
                  "stats": STRINGS, "text": {"type": "string"}}
             )}
        )
    }
)  # fmt: skip


def screen_listing(base: Mapping[str, Any]) -> str:
    """The screens a designer may change: id, title, pattern and what each shows."""
    lines = []
    for screen in base["screens"]:
        names = [f["name"] for f in screen.get("fields") or screen.get("columns") or []]
        lines.append(
            f"- {screen['id']} [{screen['pattern']}] {screen['title']}"
            + (f": {', '.join(names)}" if names else "")
            + (f"; actions: {', '.join(screen['actions'])}" if screen.get("actions") else "")
        )
    return "\n".join(lines) or "No screen could be read from the code."


def ui_sources(job: SectionJob) -> list[Item]:
    """The items a screen may change for: process redesigns, and the requirements written for
    what changes (existing behaviour changes nothing on screen)."""
    found = [
        i
        for i in job.upstream_items()
        if i.status != "rejected"
        and i.kind in UI_SOURCE_KINDS
        and i.item_class != "existing"
        and (i.kind != "requirement" or i.section == "requirements")
    ]
    return found[:MAX_SOURCES]


def describe(operation: Mapping[str, Any], titles: Mapping[str, str]) -> str:
    """An operation in a sentence a reviewer reads."""
    op = operation["op"]
    if op == "add_screen":
        screen = operation["screen"]
        return f"Adds a new {screen['pattern']} screen, **{screen['title']}**."
    where = titles.get(str(operation.get("screen")), str(operation.get("screen")))
    if op == "remove_screen":
        return f"Removes the screen **{where}**."
    if op in {"add_field", "add_column"}:
        what = "field" if op == "add_field" else "column"
        return f"Adds the {what} **{operation['field']['label']}** to **{where}**."
    if op in {"remove_field", "remove_column"}:
        what = "field" if op == "remove_field" else "column"
        return f"Removes the {what} **{operation['name']}** from **{where}**."
    if op == "add_action":
        return f"Adds the action **{operation['label']}** to **{where}**."
    if op == "remove_action":
        return f"Removes the action **{operation['label']}** from **{where}**."
    return f"On **{where}**: {operation['text']}"


def overview_item(base: Mapping[str, Any]) -> Draft:
    rows = [
        f"| {s['title']} | {s['pattern']} | {s.get('module') or '-'} |" for s in base["screens"]
    ]
    approximate = bool(base.get("approximate"))
    body = "\n".join(["| Screen | Pattern | Module |", "|---|---|---|", *rows])
    if approximate:
        body += (
            "\n\nThe platform has no detailed model of this stack: the screens are the declared "
            "routes grouped by their first path segment, with placeholder columns."
        )
    body += (
        "\n\nRead from the code: a list, a form and a detail screen per module from its "
        "endpoints and input rules, and the pages its templates render. Sample values are made "
        "up; no row of the application's data is used."
    )
    return Draft(
        key="UI-PROTOTYPE", kind="prototype",
        title=f"The application's {len(base['screens'])} screens as they are",
        body_md=body, data={"screens": len(base["screens"]), "approximate": approximate},
        evidence=[{"class": "assumption", "ref": "derived by the platform from the code model"}],
        confidence=0.6 if approximate else 0.85, origin="deterministic",
    )  # fmt: skip


@writer("prototype")
async def prototype_section(job: SectionJob) -> list[Draft]:
    base = prototype.current(job.facts)
    overview = overview_item(base)
    sources = ui_sources(job)
    if job.gateway is None or not sources or not base["screens"]:
        job.notes.append(
            "no model gateway" if job.gateway is None
            else "nothing in the dossier changes a screen" if not sources
            else "no screen could be read from the code"
        )  # fmt: skip
        return [overview]
    listing = "\n".join(
        f"- {i.key} [{i.kind}; {prd.effective_class(i)}] {i.title}\n"
        f"  {' '.join(i.body_md.split())[:400]}"
        for i in sources
    )
    answer = await job.ask(
        instructions=PROTOTYPE_INSTRUCTIONS,
        material=[("screens", screen_listing(base)), ("source_items", listing)],
        schema=PROTOTYPE_SCHEMA,
        name="prototype_spec",
    )
    by_key = {i.key: i for i in sources}
    known = [s["id"] for s in base["screens"]]
    titles = {s["id"]: s["title"] for s in base["screens"]}
    kept: list[tuple[str, Mapping[str, Any], Item]] = []
    for entry in (answer.get("changes") or [])[:MAX_CHANGES]:
        source = by_key.get(text_of(entry.get("item"), 80))
        if source is None:
            job.notes.append(
                f"a screen change for {text_of(entry.get('item'), 80)!r} was dropped: it "
                "serves no listed item"
            )
            continue
        raw: dict[str, Any] = {**entry, "screen": entry.get("screen")}
        if entry.get("op") == "add_screen":
            raw["screen"] = entry.get("new_screen") or {}
        operation = prototype.clean_operation(raw, known)
        if operation is None:
            job.notes.append(
                f"a screen change for {source.key} was dropped: "
                f"{text_of(entry.get('op'), 30)!r} on {text_of(entry.get('screen'), 60)!r} is "
                "not an operation on a screen the application has"
            )
            continue
        if operation["op"] == "add_screen":
            # A later change may be made on the screen this one adds.
            known.append(operation["screen"]["id"])
            titles[operation["screen"]["id"]] = operation["screen"]["title"]
        summary = text_of(entry.get("summary"), 200) or describe(operation, titles)
        kept.append((summary, operation, source))
    titles_for_keys = [summary for summary, _, _ in kept]
    drafts: list[Draft] = []
    for key, (summary, applied, source) in zip(
        assign_keys("UI", titles_for_keys, job.current, job.taken), kept, strict=True
    ):
        screen_id = applied["screen"]["id"] if applied["op"] == "add_screen" else applied["screen"]
        drafts.append(
            Draft(key=key, kind="screen_change", title=summary,
                  body_md=f"{describe(applied, titles)}\n\nFor: {source.key} {source.title}",
                  data={"operation": dict(applied), "source": source.key, "screen": screen_id},
                  item_class=prd.effective_class(source),  # type: ignore[arg-type]
                  depends_on=[source.key])
        )  # fmt: skip
    checked = finish_drafts(drafts, allowed_for(job), job.upstream_items(), job.notes)
    return [overview, *checked]
