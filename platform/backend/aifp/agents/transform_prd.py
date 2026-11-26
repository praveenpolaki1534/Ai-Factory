"""The requirements section of a transformation dossier: the PRD's requirements (18 §4.7, T4).

**Existing behaviour** is listed from the facts, with no model: one requirement per module with
its use cases, and one per rule the application enforces. Each is a ``must`` whose acceptance is
the migration's own proof (the equivalence gate, an allow-and-refuse test). A module or rule a
person rejected is not carried.

**Everything else** is worded by the requirements analyst, one structured answer over the
recommendations, risks, controls and decisions a person has not rejected
(:func:`aifp.transform.prd.requirement_sources`):

- a requirement names the item it comes from, or it is dropped; its **class is that item's**,
  never the writer's (a deferred item's requirement is optional future);
- it carries acceptance criteria a tester could run; one without any is marked as such;
- its phase is 1 when it is needed for the migration, whatever the writer suggested.

The PRD document itself is assembled from the items (:mod:`aifp.transform.prd`), so it always
says what was decided.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aifp.agents.transform import (
    EVIDENCE_SCHEMA,
    STRINGS,
    SectionJob,
    allowed_for,
    assign_keys,
    finish_drafts,
    listed,
    obj,
    strings,
    text_of,
    writer,
)
from aifp.transform import model, prd, render
from aifp.transform.model import Draft
from aifp.transform.store import Item

MAX_RULES = 80
MAX_PER_SOURCE = 3
MAX_CRITERIA = 6
PARITY = "Every use case answers as the source application does: the same statuses and fields."
ACCESS = "The same people are allowed, and the same people refused."

REQUIREMENTS_INSTRUCTIONS = """Section: product requirements.

The requirements for what already exists are written by the platform from the code. Write the
requirements for what CHANGES: one or more for each source item listed below (recommendations,
risks, controls, decisions). Name the source item's key in "source".

For each requirement:
- statement: what the application must do or be, in one sentence a developer can build and a
  tester can check. Not how to build it.
- kind: "functional" or "non_functional".
- priority: "must", "should" or "could", for this client.
- acceptance: two to four criteria, each observable on the running application or in a test.
  "Given ..., when ..., then ..." is welcome. No criterion that cannot be checked.
- phase: 1 if the migration cannot be delivered without it; otherwise 2 or later, earlier for
  what gives the most value for the least effort.

Then non_functional: the qualities the migrated application must have that no source item
states (response time, availability, accessibility, observability, data retention), ONLY where
the dossier or the client gives a basis for the figure. A target with no basis is an
assumption: give it an assumption entry and say what would confirm it.

Do not write a requirement for a source item that is not listed. Do not restate existing
behaviour."""

REQUIREMENTS_SCHEMA = obj(
    {
        "requirements": listed(
            {"source": {"type": "string"}, "statement": {"type": "string"},
             "kind": {"type": "string", "enum": ["functional", "non_functional"]},
             "priority": {"type": "string", "enum": list(prd.PRIORITIES)},
             "acceptance": STRINGS, "phase": {"type": "integer"}}
        ),
        "non_functional": listed(
            {"statement": {"type": "string"}, "measure": {"type": "string"},
             "priority": {"type": "string", "enum": list(prd.PRIORITIES)},
             "acceptance": STRINGS, "based_on": STRINGS, "evidence": EVIDENCE_SCHEMA}
        ),
    }
)  # fmt: skip


def existing_requirements(job: SectionJob) -> list[Draft]:
    """What the application does today as requirements the migration must keep, from the
    reverse-engineering items a person has not rejected."""
    upstream = [i for i in job.upstream_items() if i.status != "rejected"]
    drafts: list[Draft] = []
    modules = [i for i in upstream if i.kind == "module"]
    for module in modules:
        name = module.title.removeprefix("Module: ").split(" (")[0]
        count = int(module.data.get("use_cases") or module.data.get("count") or 0)
        drafts.append(
            Draft(
                key=model.slug_key("RQ", "EX", name), kind="requirement",
                title=f"Keep what {name} does today"
                + (f" ({count} use cases)" if count else ""),
                body_md=module.body_md, origin="deterministic", confidence=1.0,
                data={"priority": "must", "source": module.key, "requirement_kind": "functional",
                      "acceptance": [PARITY, ACCESS], "phase": 1},
                depends_on=[module.key],
            )
        )  # fmt: skip
    rules = [i for i in upstream if i.kind == "business_rule"][:MAX_RULES]
    for rule in rules:
        suffix = rule.key.split("-", 1)[1]
        how = (
            "A test shows who is allowed and who is refused."
            if rule.data.get("rule_kind") == "authorization"
            else "A test shows an input the rule accepts and one it refuses."
            if rule.data.get("rule_kind") == "validation"
            else "A test shows the rule holding, and what happens when it is broken."
        )
        drafts.append(
            Draft(
                key=model.slug_key("RQ", "RULE", *suffix.split("-")), kind="requirement",
                title=f"Keep the rule: {rule.title}"[:300], body_md=rule.body_md[:2000],
                origin="deterministic", confidence=rule.confidence,
                data={"priority": "must", "source": rule.key, "requirement_kind": "functional",
                      "acceptance": [how], "phase": 1},
                depends_on=[rule.key],
            )
        )  # fmt: skip
    if not modules and not rules:
        overview = next((i for i in upstream if i.kind == "overview"), None)
        drafts.append(
            Draft(
                key="RQ-EX-application", kind="requirement",
                title="Keep what the application does today",
                body_md="The platform has no detailed model of this stack, so existing behaviour "
                        "is one requirement: every declared endpoint and table is kept.",
                origin="deterministic", confidence=0.6,
                data={"priority": "must", "source": overview.key if overview else None,
                      "requirement_kind": "functional", "acceptance": [PARITY], "phase": 1},
                depends_on=[overview.key] if overview else [],
            )
        )  # fmt: skip
    return drafts


def source_listing(sources: list[Item]) -> str:
    """The items requirements are written for, each with its class as the PRD will use it."""
    lines = []
    for item in sources:
        cls = prd.effective_class(item)
        lines.append(
            f"- {item.key} [{item.kind}; {cls}; {item.status}] {item.title}\n"
            f"  {' '.join(item.body_md.split())[:500]}"
        )
    return "\n".join(lines)


def chosen_strategy(job: SectionJob) -> str | None:
    """The strategy requirements are written for: the one chosen, else the one recommended."""
    if job.dossier.selected_strategy:
        return job.dossier.selected_strategy
    for item in job.upstream_items():
        if item.kind == "recommendation" and item.status != "rejected":
            return str(item.data.get("start_instead") or item.data.get("strategy") or "") or None
    return None


@writer("requirements")
async def requirements(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    existing = existing_requirements(job)
    strategy = chosen_strategy(job)
    job.written_for = strategy
    sources = prd.requirement_sources(upstream, strategy)
    written: list[Draft] = []
    if job.gateway is None:
        job.notes.append("no model gateway: only existing behaviour is listed as requirements")
    elif not sources:
        job.notes.append("no recommendation, risk or decision to write a requirement for")
    else:
        answer = await job.ask(
            instructions=REQUIREMENTS_INSTRUCTIONS,
            material=[("source_items", source_listing(sources)),
                      ("earlier_sections", render.brief(
                          [i for i in upstream if i.kind in {"purpose", "workflow", "question"}],
                          max_chars=8_000))],
            schema=REQUIREMENTS_SCHEMA,
            name="requirements",
        )  # fmt: skip
        written = _written(job, answer, {i.key: i for i in sources})
    job.notes.append(
        f"requirements are written for the strategy: {strategy or 'none chosen or recommended'}"
    )
    checked = finish_drafts([*existing, *written], allowed_for(job), upstream, job.notes)
    return checked


def _written(
    job: SectionJob, answer: Mapping[str, Any], sources: Mapping[str, Item]
) -> list[Draft]:
    per_source: dict[str, int] = {}
    kept: list[tuple[Mapping[str, Any], Item | None]] = []
    for entry in answer.get("requirements") or []:
        key = text_of(entry.get("source"), 80)
        source = sources.get(key)
        if source is None:
            job.notes.append(f"a requirement for {key!r} was dropped: it names no listed item")
            continue
        if not text_of(entry.get("statement")):
            continue
        per_source[key] = per_source.get(key, 0) + 1
        if per_source[key] <= MAX_PER_SOURCE:
            kept.append((entry, source))
    kept += [(e, None) for e in answer.get("non_functional") or [] if text_of(e.get("statement"))]
    titles = [text_of(entry.get("statement"), 300) for entry, _ in kept]
    drafts: list[Draft] = []
    for key, title, (entry, source) in zip(
        assign_keys("RQ", titles, job.current, job.taken), titles, kept, strict=True
    ):
        criteria = strings(entry.get("acceptance"), MAX_CRITERIA)
        priority = entry.get("priority") if entry.get("priority") in prd.PRIORITIES else "should"
        data: dict[str, Any] = {"priority": priority, "acceptance": criteria}
        if not criteria:
            data["no_acceptance"] = True
            job.notes.append(f"{key}: no acceptance criterion was given")
        if source is not None:
            # The class is the source item's, as a person left it: never the writer's.
            cls = prd.effective_class(source)
            wanted = entry.get("phase")
            data |= {
                "source": source.key,
                "requirement_kind": entry.get("kind") or "functional",
                "phase": 1 if cls == "mandatory" else max(2, int(wanted))
                if isinstance(wanted, int) else 2,
            }  # fmt: skip
            drafts.append(
                Draft(key=key, kind="requirement", title=title, data=data,
                      item_class=cls,  # type: ignore[arg-type]
                      depends_on=[source.key])
            )  # fmt: skip
        else:
            measure = text_of(entry.get("measure"), 600)
            data |= {"requirement_kind": "non_functional", "phase": 2, "measure": measure}
            drafts.append(
                Draft(key=key, kind="requirement", title=title,
                      body_md=f"**Measure:** {measure}" if measure else "", data=data,
                      evidence=list(entry.get("evidence") or []), item_class="improvement",
                      depends_on=strings(entry.get("based_on")))
            )  # fmt: skip
    return drafts
