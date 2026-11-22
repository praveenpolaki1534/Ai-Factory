"""Text extraction and segmentation of uploaded documents (03 §8.1 step 3, 14 §6.1 step 1).

:func:`extract` turns a text document into :class:`Chunk` records that keep its structure and
where each piece came from (``metadata.lines``), so requirements can cite their source:

- **Markdown:** sections follow the headings (``heading_path``); fenced code blocks are ``code``
  chunks, pipe tables are ``table`` chunks, prose is ``text``. A heading with nothing under it
  (no content and no subsections) is a ``heading`` chunk, so no section disappears.
- **CSV:** ``table`` chunks of rows, each repeating the header row.
- **JSON / YAML:** an OpenAPI or Swagger document becomes one ``api_operation`` chunk per
  operation (method, path, operation id, summary and the operation's own text) and one
  ``schema_entity`` chunk per component schema. Other JSON/YAML is ``code``.
- **SQL:** one ``schema_entity`` chunk per ``CREATE TABLE``; the rest is ``code``.
- **Source files:** ``code`` chunks. **Anything else that is text:** ``text`` paragraphs.

Chunks hold at most :data:`MAX_CHARS` characters; larger blocks are split at line boundaries.
PDF, DOCX and XLSX are handled by :mod:`aifp.documents.binary`, in a separate process; images
need vision and are not built. :func:`can_extract` says whether a document is text handled
here. Pure functions, no I/O.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import yaml

Kind = Literal["text", "heading", "table", "code", "image", "api_operation", "schema_entity"]

MAX_CHARS = 4000
MAX_CHUNKS = 5000
# A heading's title in a chunk's heading path, and a heading chunk's content, at most this long.
MAX_TITLE = 300
CSV_ROWS = 50
STRUCTURED_MAX_BYTES = 2 * 1024 * 1024  # JSON/YAML larger than this is not parsed, only split
MAX_NODES = 200_000  # a parsed JSON/YAML document larger than this, aliases followed, is text
TEXT_MEDIA = frozenset({"application/json", "application/yaml", "application/x-yaml"})
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```+|~~~+)\s*([\w+-]*)")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_CREATE_TABLE = re.compile(
    r"create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?table\s+(?:if\s+not\s+exists\s+)?"
    r"([`\"\[\]\w.]+)",
    re.IGNORECASE,
)
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


@dataclass(frozen=True, slots=True)
class Chunk:
    kind: Kind
    content: str
    heading_path: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    page: int | None = None  # paged formats (PDF)


def can_extract(media_type: str) -> bool:
    return media_type.startswith("text/") or media_type in TEXT_MEDIA


def _split(lines: list[str], first_line: int, limit: int = MAX_CHARS) -> list[tuple[str, int, int]]:
    """Pieces of at most ``limit`` characters, cut at line ends: (text, first line, last line).
    A single line longer than the limit is cut inside the line."""
    pieces: list[tuple[str, int, int]] = []
    current: list[str] = []
    size = 0
    start = first_line
    for offset, line in enumerate(lines):
        number = first_line + offset
        while len(line) > limit:  # a line that alone is too long
            if current:
                pieces.append(("\n".join(current), start, number - 1))
                current, size = [], 0
            pieces.append((line[:limit], number, number))
            line = line[limit:]
            start = number
        if current and size + len(line) + 1 > limit:
            pieces.append(("\n".join(current), start, number - 1))
            current, size = [], 0
        if not current:
            start = number
        current.append(line)
        size += len(line) + 1
    if current:
        pieces.append(("\n".join(current), start, first_line + len(lines) - 1))
    return [(text, a, b) for text, a, b in pieces if text.strip()]


def _block(
    kind: Kind,
    lines: list[str],
    first_line: int,
    path: tuple[str, ...] = (),
    **metadata: Any,
) -> list[Chunk]:
    return [
        Chunk(kind, text, path, {**metadata, "lines": [a, b]})
        for text, a, b in _split(lines, first_line)
    ]


def _title(title: str) -> str:
    return title if len(title) <= MAX_TITLE else title[: MAX_TITLE - 1].rstrip() + "…"


def _paragraphs(lines: list[str], first_line: int, path: tuple[str, ...]) -> list[Chunk]:
    """Prose as ``text`` chunks: whole paragraphs packed up to the size limit."""
    chunks: list[Chunk] = []
    group: list[str] = []
    start = first_line
    paragraph: list[str] = []
    paragraph_start = first_line

    def flush_group(end: int) -> None:
        nonlocal group
        if any(line.strip() for line in group):
            while group and not group[-1].strip():
                group.pop()
                end -= 1
            chunks.extend(_block("text", group, start, path))
        group = []

    def close_paragraph(end: int) -> None:
        nonlocal paragraph, group, start
        if not paragraph:
            return
        size = sum(len(line) + 1 for line in group) + sum(len(line) + 1 for line in paragraph)
        if group and size > MAX_CHARS:
            flush_group(paragraph_start - 1)
        if not group:
            start = paragraph_start
        else:
            group.append("")
        group.extend(paragraph)
        paragraph = []

    for offset, line in enumerate(lines):
        number = first_line + offset
        if line.strip():
            if not paragraph:
                paragraph_start = number
            paragraph.append(line)
        else:
            close_paragraph(number - 1)
    close_paragraph(first_line + len(lines) - 1)
    flush_group(first_line + len(lines) - 1)
    return chunks


def markdown(text: str) -> list[Chunk]:
    lines = text.split("\n")
    chunks: list[Chunk] = []
    path: list[tuple[int, str]] = []
    prose: list[str] = []
    prose_start = 1
    section_has_content = True
    heading_line = 0

    def titles() -> tuple[str, ...]:
        return tuple(title for _, title in path)

    def flush_prose() -> None:
        nonlocal prose, section_has_content
        found = _paragraphs(prose, prose_start, titles())
        if found:
            section_has_content = True
            chunks.extend(found)
        prose = []

    def close_section(next_level: int | None = None) -> None:
        flush_prose()
        parent = next_level is not None and bool(path) and next_level > path[-1][0]
        if not section_has_content and path and not parent:
            chunks.append(
                Chunk("heading", path[-1][1], titles(), {"lines": [heading_line, heading_line]})
            )

    i = 0
    while i < len(lines):
        line = lines[i]
        number = i + 1
        fence = _FENCE.match(line)
        if fence:
            flush_prose()
            marker = fence.group(1)
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith(marker[:3]):
                j += 1
            body = lines[i : min(j + 1, len(lines))]
            found = _block("code", body, number, titles(), language=fence.group(2) or None)
            chunks.extend(found)
            section_has_content = section_has_content or bool(found)
            i = j + 1
            continue
        heading = _HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            close_section(level)
            while path and path[-1][0] >= level:
                path.pop()
            title = heading.group(2).strip() or "(untitled)"
            path.append((level, _title(title)))
            section_has_content, heading_line = False, number
            if len(title) > MAX_TITLE:
                # Prose set as a heading: its whole text is kept as text chunks under it (each
                # within MAX_CHARS), while the heading path holds the clipped title.
                chunks.extend(_paragraphs([title], number, titles()))
                section_has_content = True
            i += 1
            prose_start = i + 1
            continue
        if _TABLE_ROW.match(line):
            flush_prose()
            j = i
            while j < len(lines) and _TABLE_ROW.match(lines[j]):
                j += 1
            found = _block("table", lines[i:j], number, titles())
            chunks.extend(found)
            section_has_content = section_has_content or bool(found)
            i = j
            prose_start = i + 1
            continue
        if not prose:
            prose_start = number
        prose.append(line)
        i += 1
    close_section()
    return chunks


def csv_table(text: str) -> list[Chunk]:
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:
        return plain(text)
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        return []
    header, body = rows[0], rows[1:]

    def render(row: list[str]) -> str:
        return " | ".join(cell.strip() for cell in row)

    if not body:
        return [
            Chunk("table", render(header)[:MAX_CHARS], (), {"rows": [0, 0], "columns": len(header)})
        ]
    # The header repeats in every chunk, so a very long one is cut; a row gets the room it leaves,
    # and no chunk passes MAX_CHARS (found by fuzzing, P8 slice 11).
    head = render(header)[: MAX_CHARS // 4]
    room = MAX_CHARS - len(head) - 1
    chunks: list[Chunk] = []
    group: list[str] = []
    first = 1
    size = 0
    for index, row in enumerate(body, start=1):
        line = render(row)[:room]
        if group and (len(group) >= CSV_ROWS or size + len(line) > room):
            chunks.append(_csv_chunk(head, group, first, len(header)))
            group, size, first = [], 0, index
        group.append(line)
        size += len(line) + 1
    chunks.append(_csv_chunk(head, group, first, len(header)))
    return chunks


def _csv_chunk(header: str, rows: list[str], first: int, columns: int) -> Chunk:
    return Chunk(
        "table",
        "\n".join([header, *rows]),
        (),
        {"rows": [first, first + len(rows) - 1], "columns": columns},
    )


def _dump(value: Any) -> str:
    return yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=100).strip()


def openapi(spec: dict[str, Any]) -> list[Chunk]:
    """One chunk per operation and per component schema of an OpenAPI/Swagger document."""
    title = str((spec.get("info") or {}).get("title") or "API")
    chunks: list[Chunk] = []
    paths = spec.get("paths")
    for route, item in paths.items() if isinstance(paths, dict) else ():
        if not isinstance(item, dict):
            continue
        for method in _METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            head = f"{method.upper()} {route}"
            summary = str(operation.get("summary") or operation.get("description") or "").strip()
            body = _dump({method: operation})
            content = "\n".join([head + (f": {summary.splitlines()[0]}" if summary else ""), body])
            for part, _, _ in _split(content.split("\n"), 1):
                chunks.append(
                    Chunk(
                        "api_operation",
                        part,
                        (title, "paths"),
                        {
                            "method": method.upper(),
                            "path": str(route),
                            "operation_id": operation.get("operationId"),
                        },
                    )
                )
    components = spec.get("components")
    schemas = (components.get("schemas") if isinstance(components, dict) else None) or spec.get(
        "definitions"
    )
    for name, schema in schemas.items() if isinstance(schemas, dict) else ():
        content = f"Schema {name}\n{_dump(schema)}"
        for part, _, _ in _split(content.split("\n"), 1):
            chunks.append(Chunk("schema_entity", part, (title, "schemas"), {"entity": str(name)}))
    return chunks


def _expands_beyond(value: Any, limit: int) -> bool:
    """Whether ``value`` has more than ``limit`` nodes once every reference is followed.

    YAML aliases load as shared objects, so a few hundred bytes can stand for billions of nodes
    that rendering the operations would expand (found by fuzzing, P8 slice 11); a node that
    contains itself never ends. Both are counted here without expanding anything, and the
    document is then treated as text."""
    pending: list[Any] = [value]
    seen = 0
    while pending:
        node = pending.pop()
        seen += 1
        if seen > limit:
            return True
        if isinstance(node, dict):
            pending.extend(node.keys())
            pending.extend(node.values())
        elif isinstance(node, list | tuple | set):
            pending.extend(node)
    return False


def structured(text: str, *, is_json: bool) -> list[Chunk]:
    """JSON or YAML: OpenAPI by structure, otherwise the text as ``code``."""
    language = "json" if is_json else "yaml"
    if len(text.encode("utf-8")) <= STRUCTURED_MAX_BYTES:
        try:
            data = json.loads(text) if is_json else yaml.safe_load(text)
        except (ValueError, yaml.YAMLError, RecursionError):
            data = None
        if data is not None and _expands_beyond(data, MAX_NODES):
            data = None  # YAML aliases that expand without end ("billion laughs"), or a cycle
        if isinstance(data, dict) and ("openapi" in data or "swagger" in data):
            found = openapi(data)
            if found:
                return found
    return _block("code", text.split("\n"), 1, language=language)


def sql(text: str) -> list[Chunk]:
    """``CREATE TABLE`` statements as ``schema_entity`` chunks, everything between as ``code``."""
    lines = text.split("\n")
    chunks: list[Chunk] = []
    rest: list[str] = []
    rest_start = 1
    i = 0
    while i < len(lines):
        match = _CREATE_TABLE.search(lines[i])
        if match is None:
            if not rest:
                rest_start = i + 1
            rest.append(lines[i])
            i += 1
            continue
        chunks.extend(_block("code", rest, rest_start, language="sql"))
        rest = []
        j = i
        while j < len(lines) - 1 and ";" not in lines[j]:
            j += 1
        entity = match.group(1).strip('`"[]')
        chunks.extend(_block("schema_entity", lines[i : j + 1], i + 1, entity=entity))
        i = j + 1
    chunks.extend(_block("code", rest, rest_start, language="sql"))
    return chunks


def plain(text: str) -> list[Chunk]:
    return _paragraphs(text.split("\n"), 1, ())


def extract(media_type: str, extension: str | None, text: str) -> list[Chunk]:
    """The document's chunks in reading order (at most :data:`MAX_CHUNKS`)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    ext = (extension or "").lower().lstrip(".")
    if media_type == "text/markdown" or ext in {"md", "markdown"}:
        chunks = markdown(text)
    elif media_type == "text/csv" or ext == "csv":
        chunks = csv_table(text)
    elif media_type == "application/json" or ext == "json":
        chunks = structured(text, is_json=True)
    elif media_type in {"application/yaml", "application/x-yaml"} or ext in {"yaml", "yml"}:
        chunks = structured(text, is_json=False)
    elif ext == "sql":
        chunks = sql(text)
    elif ext in {"", "txt", "text", "rst", "log"} or (media_type == "text/plain" and not ext):
        chunks = plain(text)
    else:
        chunks = _block("code", text.split("\n"), 1, language=ext or None)
    return chunks[:MAX_CHUNKS]
