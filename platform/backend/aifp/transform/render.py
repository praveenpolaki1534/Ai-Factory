"""A dossier's items as text: for the next section's writer, and as Markdown for people.

- :func:`brief` gives a writer the items of the sections it reads, short and with what a person
  decided. Rejected items are left out (a person said they are wrong) and edited ones are
  marked as the client's wording, which a writer must not contradict.
- :func:`section_markdown` and :func:`dossier_markdown` are the document a person downloads or
  finds in the export: every item with its class, decision and evidence, the basis spelled out.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from aifp.transform import model
from aifp.transform.store import Dossier, Item

BASIS_LABEL = {
    "code": "verified in the code",
    "runtime": "verified on the running application",
    "web": "from a cited source",
    "client": "stated by the client",
    "assumption": "assumption",
}
CLASS_LABEL = {
    "existing": "Existing",
    "mandatory": "Needed for the migration",
    "improvement": "Recommended improvement",
    "future": "Optional future",
}


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def brief(items: Sequence[Item], *, max_chars: int = 24_000, body_chars: int = 500) -> str:
    """The items a writer builds on, one block each: key, kind, decision, basis, title, text."""
    lines: list[str] = []
    size = 0
    left = 0
    for item in items:
        if item.status == "rejected":
            continue
        marks = [item.kind, item.status, BASIS_LABEL.get(item.basis, item.basis)]
        if item.origin == "person":
            marks.append("the client's own wording")
        entry = f"- {item.key} [{'; '.join(marks)}] {item.title}"
        body = _one_line(item.body_md, body_chars)
        if body:
            entry += f"\n  {body}"
        answer = item.data.get("answer")
        if item.kind == "question" and answer:
            entry += f"\n  Answer from the client: {_one_line(str(answer), 400)}"
        if size + len(entry) > max_chars:
            left += 1
            continue
        lines.append(entry)
        size += len(entry) + 1
    if left:
        lines.append(f"- and {left} more items, left out for length")
    return "\n".join(lines)


def evidence_lines(evidence: Sequence[Mapping[str, Any]]) -> list[str]:
    lines: list[str] = []
    for entry in evidence:
        kind = str(entry.get("class"))
        ref = str(entry.get("ref") or "")
        if kind == "web":
            title = entry.get("title") or entry.get("url") or ref
            line = f"- Source: [{title}]({entry.get('url')})"
            if entry.get("retrieved_at"):
                line += f", read {str(entry['retrieved_at'])[:10]}"
            if entry.get("quote"):
                line += f'\n  > "{_one_line(str(entry["quote"]), 300)}"'
        elif kind == "code":
            line = f"- Code: `{ref}`"
        elif kind == "runtime":
            line = f"- Running application: {ref}"
        elif kind == "client":
            line = f"- Client: {ref}"
        else:
            line = f"- Assumption: {ref}"
        if entry.get("via"):
            line += f" (through {entry['via']})"
        lines.append(line)
    return lines


def item_markdown(item: Item) -> str:
    head = f"### {item.key} · {item.title}"
    facts = [
        CLASS_LABEL.get(item.item_class, item.item_class),
        item.status.capitalize(),
        f"Basis: {BASIS_LABEL.get(item.basis, item.basis)}",
    ]
    if item.confidence is not None:
        facts.append(f"Confidence {item.confidence:.0%}")
    if item.stale:
        facts.append("Stale: written before a later change")
    lines = [head, "", "_" + " · ".join(facts) + "_"]
    if item.body_md.strip():
        lines += ["", item.body_md.strip()]
    figures = model.unsupported_figures(item.data, item.evidence)
    if figures:
        lines += ["", "Figures here are assumptions, not sourced: " + ", ".join(figures) + "."]
    if item.note:
        lines += ["", f"Reviewer's note: {item.note}"]
    lines += ["", *evidence_lines(item.evidence)]
    return "\n".join(lines)


def section_markdown(section: str, items: Sequence[Item]) -> str:
    meta = model.BY_KEY[section]
    lines = [f"## {meta.title}", "", meta.summary, ""]
    if not items:
        lines.append("_Nothing was written for this section._")
    for item in items:
        lines += [item_markdown(item), ""]
    return "\n".join(lines).rstrip() + "\n"


def dossier_markdown(dossier: Dossier, items: Sequence[Item], *, project: str) -> str:
    by_section: dict[str, list[Item]] = {}
    for item in items:
        by_section.setdefault(item.section, []).append(item)
    lines = [
        f"# Transformation dossier: {project}",
        "",
        f"Version {dossier.version} · {dossier.status.replace('_', ' ')} · "
        f"depth {dossier.depth} · commit `{dossier.commit_sha[:12]}`",
        "",
        'Every statement below names what it rests on. "Verified" means it was read from the '
        "code or seen on the running application. A figure without a cited source or the "
        "client's own statement is an assumption.",
        "",
    ]
    for key in model.ORDER:
        if key in dossier.sections:
            lines += [section_markdown(key, by_section.get(key, [])), ""]
    return "\n".join(lines).rstrip() + "\n"
