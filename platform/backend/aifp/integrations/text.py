"""Provider text as plain text (17 §6): Jira's document format (ADF) and Azure DevOps' HTML
become Markdown-ish lines, and a description's acceptance criteria become a list.

Pulled text is untrusted data (09): it is only read here, never followed; the pull scans it for
prompt injection before anything reaches a requirement.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any

MAX_DESCRIPTION = 20_000
MAX_CRITERIA = 20
MAX_CRITERION = 300

_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*|__)?\s*(acceptance\s+criteria|definition\s+of\s+done|"
    r"criterios\s+de\s+aceptaci[oó]n)\b[\s:*_]*$",
    re.IGNORECASE,
)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)]|\[[ xX]\])\s*(?:\[[ xX]\]\s*)?(.+?)\s*$")
_GHERKIN = re.compile(r"^\s*(given|when|then|and|but)\b", re.IGNORECASE)
_OTHER_HEADING = re.compile(r"^\s*(?:#{1,6}\s+\S|\*\*[^*]+\*\*\s*:?\s*$|[A-Z][\w ]{2,40}:\s*$)")


def clip(value: str, limit: int) -> str:
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def adf_text(node: Any) -> str:
    """Atlassian Document Format as text: paragraphs and headings on their own lines, list items
    as ``- `` bullets, task items as checkboxes."""
    lines: list[str] = []

    def inline(n: Any) -> str:
        if not isinstance(n, dict):
            return ""
        if n.get("type") == "text":
            return str(n.get("text") or "")
        if n.get("type") == "hardBreak":
            return "\n"
        if n.get("type") in {"mention", "emoji"}:
            return str((n.get("attrs") or {}).get("text") or "")
        if n.get("type") == "inlineCard":
            return str((n.get("attrs") or {}).get("url") or "")
        return "".join(inline(c) for c in n.get("content") or [])

    def block(n: Any, depth: int = 0) -> None:
        if not isinstance(n, dict):
            return
        kind = n.get("type")
        children = n.get("content") or []
        if kind == "heading":
            level = int((n.get("attrs") or {}).get("level") or 2)
            lines.append("#" * min(max(level, 1), 6) + " " + inline(n))
        elif kind == "paragraph":
            lines.append(inline(n))
        elif kind in {"bulletList", "orderedList", "taskList"}:
            for item in children:
                prefix = "  " * depth + ("- [ ] " if item.get("type") == "taskItem" else "- ")
                parts = [c for c in item.get("content") or [] if isinstance(c, dict)]
                text_ = " ".join(
                    inline(c)
                    for c in parts
                    if c.get("type") not in {"bulletList", "orderedList", "taskList"}
                )
                if item.get("type") == "taskItem":
                    text_ = inline(item)
                lines.append(prefix + text_.strip())
                for c in parts:
                    if c.get("type") in {"bulletList", "orderedList", "taskList"}:
                        block(c, depth + 1)
        elif kind == "codeBlock":
            lines.append("```\n" + inline(n) + "\n```")
        elif kind == "rule":
            lines.append("---")
        else:
            for c in children:
                block(c, depth)

    if isinstance(node, dict):
        for child in node.get("content") or []:
            block(child)
    elif isinstance(node, str):
        return node
    return "\n".join(lines).strip()


class _Html(HTMLParser):
    BREAKS = frozenset({"p", "div", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.skip += 1
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.out.append("\n## ")
        elif tag in self.BREAKS:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.skip = max(self.skip - 1, 0)
        elif tag in self.BREAKS:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(data)


def html_text(value: str | None) -> str:
    """HTML (Azure DevOps fields) as text with ``- `` bullets and ``## `` headings."""
    if not value:
        return ""
    parser = _Html()
    parser.feed(value)
    parser.close()
    text_ = html.unescape("".join(parser.out)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).rstrip() for line in text_.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def criteria(text_: str) -> list[str]:
    """The acceptance criteria a description lists under an "Acceptance criteria" heading:
    bullets, numbered or checkbox items, or Given/When/Then lines, until the next heading."""
    found: list[str] = []
    inside = False
    for line in text_.splitlines():
        if _HEADING.match(line):
            inside = True
            continue
        if not inside:
            continue
        if not line.strip():
            continue
        bullet = _BULLET.match(line)
        if bullet:
            found.append(bullet.group(1))
        elif _GHERKIN.match(line):
            found.append(line.strip())
        elif _OTHER_HEADING.match(line):
            inside = False
        elif found:
            found[-1] = f"{found[-1]} {line.strip()}"  # a wrapped item
        else:
            found.append(line.strip())
    return unique_criteria(found)


def unique_criteria(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        value = clip(re.sub(r"\s+", " ", item), MAX_CRITERION)
        if value and value.lower() not in seen:
            seen.add(value.lower())
            out.append(value)
        if len(out) >= MAX_CRITERIA:
            break
    return out


_WIKI_HEADING = re.compile(r"^h([1-6])\.\s+(.*)$")
_WIKI_BULLET = re.compile(r"^([*#]+)\s+(.*)$")


def wiki_text(value: str | None) -> str:
    """Jira Data Center's wiki markup as Markdown-ish text: ``h3.`` headings, ``*`` and ``#``
    lists, ``{noformat}`` and ``{code}`` blocks; inline marks are left as they are."""
    if not value:
        return ""
    lines: list[str] = []
    for raw in value.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        heading = _WIKI_HEADING.match(line)
        bullet = _WIKI_BULLET.match(line)
        if heading:
            lines.append("#" * int(heading.group(1)) + " " + heading.group(2))
        elif bullet:
            lines.append("  " * (len(bullet.group(1)) - 1) + "- " + bullet.group(2))
        elif line.strip() in {"{noformat}", "{code}"} or line.strip().startswith("{code:"):
            lines.append("```")
        else:
            lines.append(line)
    return "\n".join(lines).strip()
