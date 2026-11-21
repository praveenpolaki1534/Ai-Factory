"""Extraction of PDF, DOCX and XLSX documents (03 §8.1 step 3, E4.1).

Parsers of untrusted binary formats can hang, exhaust memory or crash the interpreter, so they
never run inside the worker. :func:`extract_isolated` runs the parser apart from it (09 SC-26):

- **a child process** (the default): ``python -I -m aifp.documents.binary <kind>`` gets the bytes
  on stdin and answers JSON on stdout, killed at the time limit, with a minimal environment (no
  platform secrets);
- **or a parser sandbox** (``AIFP_DOCUMENT_PARSER=sandbox``, P10 slice 15): a
  :class:`ParserRunner` (the worker's, :mod:`aifp.sandbox.parser`) runs the same module in the
  ``aifp/parser`` image through the sandbox-runner, with no network, a read-only root and never
  root (09 SC-28), the document and the answer as files.

Either way the parser limits itself where the platform can (Linux, :func:`limit_resources`):
``RLIMIT_CPU`` 60 s, ``RLIMIT_AS`` 1 GiB, ``RLIMIT_FSIZE`` 256 MiB, besides the 120 s wall clock.

- **PDF** (``pypdf``): text per page, split into paragraphs; each chunk carries its page.
  Encrypted files that an empty password does not open are refused. Pages without a text layer
  (scans) yield nothing; OCR and vision descriptions are not built.
- **DOCX** (``python-docx``): the body in order. ``Heading N`` styles become the heading path,
  tables become pipe tables, the rest is prose; the result goes through the Markdown segmenter.
- **XLSX** (``openpyxl``, read-only, cached values): one group of ``table`` chunks per sheet,
  each repeating the header row; the sheet name is the heading path.

Limits: :data:`MAX_PAGES` pages, :data:`MAX_ROWS` rows per sheet, :data:`MAX_SHEETS` sheets,
:data:`MAX_OUTPUT_CHARS` characters in total; what is cut is reported in ``truncated``.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import io
import json
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from aifp.documents.extract import MAX_CHARS, MAX_CHUNKS, Chunk, Kind, markdown, plain

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
KINDS = {PDF: "pdf", DOCX: "docx", XLSX: "xlsx"}

MAX_PAGES = 2000
MAX_SHEETS = 50
MAX_ROWS = 20_000
MAX_COLUMNS = 200
MAX_OUTPUT_CHARS = 8_000_000
SHEET_ROWS_PER_CHUNK = 50
TIMEOUT_S = 120.0
CPU_LIMIT_S = 60
MEMORY_LIMIT_BYTES = 1024 * 1024 * 1024
FILE_LIMIT_BYTES = 256 * 1024 * 1024
_CHILD_ENV = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG", "LC_ALL")


class BinaryExtractError(Exception):
    """The document cannot be extracted; ``code`` goes into ``project_documents.error``."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code, self.detail = code, detail


@dataclass(frozen=True, slots=True)
class Extracted:
    chunks: list[Chunk]
    page_count: int | None
    char_count: int
    truncated: str | None = None


def can_extract(media_type: str) -> bool:
    return media_type in KINDS


# --- parsers (run in the child process) ---------------------------------------------------------


def _pdf(data: bytes) -> dict[str, Any]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            return {"error": {"code": "encrypted", "detail": "the PDF is password-protected"}}
        total = len(reader.pages)
    except (PyPdfError, ValueError, KeyError, OSError) as exc:  # LimitReachedError too
        return {
            "error": {"code": "corrupt", "detail": f"the PDF cannot be read: {type(exc).__name__}"}
        }
    chunks: list[dict[str, Any]] = []
    for number, page in enumerate(reader.pages[:MAX_PAGES], start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        for chunk in plain(text.replace("\x00", "")):
            chunks.append(
                {
                    "kind": chunk.kind,
                    "content": chunk.content,
                    "heading_path": [],
                    "metadata": {"page": number},
                    "page": number,
                }
            )
    truncated = f"only the first {MAX_PAGES} of {total} pages" if total > MAX_PAGES else None
    return {"chunks": chunks, "pages": total, "truncated": truncated}


def _docx(data: bytes) -> dict[str, Any]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:
        return {
            "error": {"code": "corrupt", "detail": f"the DOCX cannot be read: {type(exc).__name__}"}
        }
    lines: list[str] = []
    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                lines.append("")
                continue
            style = (block.style.name if block.style is not None else "") or ""
            if style.startswith("Heading ") and style[8:].strip().isdigit():
                level = min(6, max(1, int(style[8:])))
                lines += ["", "#" * level + " " + text.replace("\n", " "), ""]
            elif style == "Title":
                lines += ["", "# " + text.replace("\n", " "), ""]
            else:
                lines += [text.replace("#", "\\#", 1) if text.startswith("#") else text, ""]
        elif isinstance(block, Table):
            lines.append("")
            for row in block.rows[:MAX_ROWS]:
                cells = [c.text.strip().replace("\n", " ").replace("|", "/") for c in row.cells]
                lines.append("| " + " | ".join(cells[:MAX_COLUMNS]) + " |")
            lines.append("")
    chunks: list[dict[str, Any]] = [
        {
            "kind": c.kind,
            "content": c.content,
            "heading_path": list(c.heading_path),
            "metadata": {},
            "page": None,
        }
        for c in markdown("\n".join(lines))
    ]
    return {"chunks": chunks, "pages": None, "truncated": None}


def _cells(row: tuple[Any, ...]) -> str:
    cells = ["" if v is None else " ".join(str(v).split()) for v in row[:MAX_COLUMNS]]
    while cells and not cells[-1]:
        cells.pop()
    return " | ".join(cells)[:MAX_CHARS]


def _sheet(title: str, rows: Iterable[tuple[Any, ...]]) -> tuple[list[dict[str, Any]], str | None]:
    """One sheet as ``table`` chunks that repeat the header row, and what was cut."""
    chunks: list[dict[str, Any]] = []
    header: str | None = None
    group: list[str] = []
    first = last = size = 0
    note: str | None = None

    def table(lines: list[str], a: int, b: int) -> dict[str, Any]:
        return {
            "kind": "table",
            "content": chr(10).join(lines),
            "heading_path": [title],
            "metadata": {"sheet": title, "rows": [a, b]},
            "page": None,
        }

    for number, row in enumerate(rows, start=1):
        if number > MAX_ROWS:
            note = f"sheet {title}: only the first {MAX_ROWS} rows"
            break
        line = _cells(row)
        if not line:
            continue
        if header is None:
            header = line
            continue
        if group and (
            len(group) >= SHEET_ROWS_PER_CHUNK or size + len(line) > MAX_CHARS - len(header)
        ):
            chunks.append(table([header, *group], first, last))
            group, size = [], 0
        if not group:
            first = number
        group.append(line)
        last = number
        size += len(line) + 1
    if header is not None and group:
        chunks.append(table([header, *group], first, last))
    elif header is not None and not chunks:
        chunks.append(table([header], 1, 1))
    return chunks, note


def _xlsx(data: bytes) -> dict[str, Any]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        return {
            "error": {"code": "corrupt", "detail": f"the XLSX cannot be read: {type(exc).__name__}"}
        }
    chunks: list[dict[str, Any]] = []
    cut: list[str] = []
    sheets = workbook.worksheets
    if len(sheets) > MAX_SHEETS:
        cut.append(f"only the first {MAX_SHEETS} of {len(sheets)} sheets")

    for sheet in sheets[:MAX_SHEETS]:
        found, note = _sheet(sheet.title, sheet.iter_rows(values_only=True))
        chunks += found
        if note:
            cut.append(note)
    workbook.close()
    return {"chunks": chunks, "pages": None, "truncated": "; ".join(cut) or None}


_PARSERS = {"pdf": _pdf, "docx": _docx, "xlsx": _xlsx}


def _limit(result: dict[str, Any]) -> dict[str, Any]:
    chunks = result.get("chunks")
    if not isinstance(chunks, list):
        return result
    kept: list[dict[str, Any]] = []
    total = 0
    for chunk in chunks[:MAX_CHUNKS]:
        total += len(chunk["content"])
        if total > MAX_OUTPUT_CHARS:
            break
        kept.append(chunk)
    if len(kept) < len(chunks):
        note = f"only the first {len(kept)} of {len(chunks)} chunks"
        result["truncated"] = "; ".join(x for x in (result.get("truncated"), note) if x)
    result["chunks"] = kept
    return result


def parse(kind: str, data: bytes) -> dict[str, Any]:
    """What the child answers for ``data`` of ``kind``: chunks within the limits, or an error."""
    try:
        return _limit(_PARSERS[kind](data))
    except MemoryError:
        return {"error": {"code": "too_large", "detail": "the document needs too much memory"}}
    except Exception as exc:
        # A damaged document can make a parser raise anything (fuzzing found pypdf's
        # LimitReachedError, P8 slice 11): it is unreadable, said as such, not a crashed child.
        return {
            "error": {
                "code": "corrupt",
                "detail": f"the {kind.upper()} cannot be read: {type(exc).__name__}",
            }
        }


def limit_resources() -> bool:
    """09 SC-26's limits on this process, where the platform has them (not on Windows). Returns
    whether they were set."""
    try:
        resource: Any = importlib.import_module("resource")  # POSIX only
    except ImportError:
        return False
    for limit, value in (
        (resource.RLIMIT_CPU, CPU_LIMIT_S),
        (resource.RLIMIT_AS, MEMORY_LIMIT_BYTES),
        (resource.RLIMIT_FSIZE, FILE_LIMIT_BYTES),
    ):
        _, hard = resource.getrlimit(limit)
        capped = value if hard == resource.RLIM_INFINITY else min(value, hard)
        resource.setrlimit(limit, (capped, capped))
    return True


def main(argv: list[str]) -> int:
    """The parser: ``<kind>`` with the bytes on stdin and JSON on stdout, or
    ``<kind> --in FILE --out FILE`` (the parser sandbox, whose commands have no stdin and whose
    output the runner caps at 1 MiB)."""
    kind = argv[1] if len(argv) > 1 else ""
    if kind not in _PARSERS:
        return 2
    files = dict(zip(argv[2::2], argv[3::2], strict=False))
    if argv[2:] and set(files) != {"--in", "--out"}:
        return 2
    limit_resources()
    data = Path(files["--in"]).read_bytes() if files else sys.stdin.buffer.read()
    answer = json.dumps(parse(kind, data)).encode("utf-8")
    if files:
        Path(files["--out"]).write_bytes(answer)
    else:
        sys.stdout.buffer.write(answer)
    return 0


class ParserRunner(Protocol):
    """Runs the parser somewhere other than the worker (the parser sandbox): returns its JSON
    answer, or raises :class:`BinaryExtractError` (or a transient error the job retries)."""

    async def run(
        self, kind: str, data: bytes, *, org_id: UUID, project_id: UUID, timeout_s: float
    ) -> bytes: ...


# --- the worker's side ---------------------------------------------------------------------------


async def extract_isolated(
    media_type: str,
    data: bytes,
    timeout_s: float = TIMEOUT_S,
    *,
    runner: ParserRunner | None = None,
    org_id: UUID | None = None,
    project_id: UUID | None = None,
) -> Extracted:
    kind = KINDS.get(media_type)
    if kind is None:
        raise BinaryExtractError("unsupported", f"no extractor for {media_type}")
    if runner is not None:
        if org_id is None or project_id is None:
            msg = "the parser sandbox needs the document's organization and project"
            raise ValueError(msg)
        out = await runner.run(
            kind, data, org_id=org_id, project_id=project_id, timeout_s=timeout_s
        )
    else:
        out = await _in_child(kind, data, timeout_s)
    return decode(out)


async def _in_child(kind: str, data: bytes, timeout_s: float) -> bytes:
    env = {k: v for k, v in os.environ.items() if k in _CHILD_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-m",
        "aifp.documents.binary",
        kind,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(data), timeout_s)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise BinaryExtractError(
            "extraction_timeout", f"extraction took longer than {int(timeout_s)} s"
        ) from None
    if process.returncode != 0 or not out:
        raise BinaryExtractError("extraction_failed", "the extractor ended unexpectedly")
    return out


def decode(out: bytes) -> Extracted:
    """The parser's JSON answer as chunks, or its error."""
    try:
        result = json.loads(out)
    except ValueError as exc:
        raise BinaryExtractError(
            "extraction_failed", "the extractor gave no usable result"
        ) from exc
    if result.get("error"):
        raise BinaryExtractError(str(result["error"]["code"]), str(result["error"]["detail"]))
    chunks = []
    for item in result.get("chunks") or []:
        metadata = dict(item.get("metadata") or {})
        chunk_kind: Kind = item["kind"]
        chunks.append(
            Chunk(
                chunk_kind,
                str(item["content"]),
                tuple(item.get("heading_path") or ()),
                metadata,
                page=item.get("page"),
            )
        )
    return Extracted(
        chunks,
        result.get("pages"),
        sum(len(c.content) for c in chunks),
        result.get("truncated"),
    )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
