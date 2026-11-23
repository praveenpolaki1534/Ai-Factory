"""Fuzzing the document parsers (11 §11 "upload fuzzing", 09 SC-26; P8 slice 11).

Uploaded documents are untrusted. Whatever bytes or text arrive, a parser must end with chunks
within the limits or a typed refusal, and quickly; never an unexpected exception, a hang or a
chunk past the size limit.

- text extraction (:func:`aifp.documents.extract.extract`): Markdown, CSV, JSON and YAML
  (OpenAPI included), SQL, plain text and source, from arbitrary text and from text shaped like
  each format;
- PDF, DOCX and XLSX (:mod:`aifp.documents.binary`): valid documents with bytes flipped, cut,
  inserted or repeated, run through the child's entry point in-process (fast), and a sample
  through the isolated child process itself;
- upload sniffing (:func:`aifp.documents.sniff.identify`): arbitrary bytes under arbitrary names.

``AIFP_FUZZ_PROFILE=nightly`` runs many more examples (11 §11 runs fuzzing nightly); the default
profile keeps the PR suite quick.
"""

from __future__ import annotations

import asyncio
import os
import string
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aifp.documents import binary, sniff
from aifp.documents.binary import BinaryExtractError
from aifp.documents.extract import MAX_CHARS, MAX_CHUNKS, extract
from tests.unit.test_binary_extract import docx_bytes, pdf_bytes, xlsx_bytes

settings.register_profile(
    "ci", max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.register_profile(
    "nightly", max_examples=4000, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
FUZZ = settings.get_profile(os.environ.get("AIFP_FUZZ_PROFILE", "ci"))
KINDS = {"text", "heading", "table", "code", "image", "api_operation", "schema_entity"}
TEXT_SECONDS = 5.0  # one text document, any shape (a real one is milliseconds)
BINARY_SECONDS = 20.0  # one PDF/DOCX/XLSX in-process; the child is killed at TIMEOUT_S
BINARY_ERRORS = {"corrupt", "encrypted", "too_large"}

# --- text ----------------------------------------------------------------------------------------

FORMATS = [
    ("text/markdown", "md"),
    ("text/csv", "csv"),
    ("application/json", "json"),
    ("application/yaml", "yaml"),
    ("text/plain", "sql"),
    ("text/plain", "txt"),
    ("text/plain", "py"),
]
characters = st.characters(exclude_categories=["Cs"])
any_text = st.text(characters, max_size=4000)
pieces = st.sampled_from(
    [
        "# ", "## ", "######", "```", "~~~", "|", "| a | b |", "|---|---|", "\n", "\r\n", "\r",
        ",", '"', '""', ";", "{", "}", "[", "]", ":", "- ", "  ", "&a ", "*a", "!!python/object",
        "openapi: 3.0.0\n", "swagger: '2.0'\n", "paths:\n", "  /x:\n", "    get:\n",
        '{"openapi": "3.0.0", "paths": ', "components:\n  schemas:\n",
        "CREATE TABLE t (", "create or replace temp table if not exists ", ");", "\x00", "\ufeff",
        "x" * 5000,
    ]
)  # fmt: skip
shaped_text = st.lists(st.one_of(pieces, st.text(characters, max_size=40)), max_size=200).map(
    "".join
)


def assert_chunks(chunks: list[Any]) -> None:
    assert len(chunks) <= MAX_CHUNKS
    for chunk in chunks:
        assert chunk.kind in KINDS
        assert isinstance(chunk.content, str)
        assert len(chunk.content) <= MAX_CHARS


@FUZZ
@given(st.sampled_from(FORMATS), st.one_of(any_text, shaped_text))
def test_text_extraction_ends_with_chunks_for_any_text(fmt: tuple[str, str], text: str) -> None:
    media_type, extension = fmt
    started = time.perf_counter()
    chunks = extract(media_type, extension, text)
    assert time.perf_counter() - started < TEXT_SECONDS
    assert_chunks(chunks)


yaml_values = st.recursive(
    st.one_of(
        st.none(), st.booleans(), st.integers(), st.floats(), st.text(characters, max_size=30)
    ),
    lambda inner: st.one_of(
        st.lists(inner, max_size=4),
        st.dictionaries(st.text(characters, max_size=10), inner, max_size=4),
    ),
    max_leaves=30,
)


@FUZZ
@given(
    st.dictionaries(
        st.sampled_from(["/a", "/b/{id}", "", "~", "x" * 300]), yaml_values, max_size=4
    ),
    st.dictionaries(st.text(characters, max_size=12), yaml_values, max_size=4),
    st.sampled_from(["json", "yaml"]),
)
def test_openapi_documents_of_any_shape_are_chunked(
    paths: dict[str, Any], schemas: dict[str, Any], dialect: str
) -> None:
    import json

    import yaml

    spec = {"openapi": "3.0.0", "info": {"title": "Fuzz"}, "paths": paths,
            "components": {"schemas": schemas}}  # fmt: skip
    text = json.dumps(spec) if dialect == "json" else yaml.safe_dump(spec)
    chunks = extract(f"application/{dialect}", dialect, text)
    assert_chunks(chunks)


def test_recursive_and_aliased_yaml_is_chunked() -> None:
    """YAML anchors: a self-referencing node and a 'billion laughs' of aliases."""
    recursive = "openapi: 3.0.0\npaths:\n  /a:\n    get: &loop\n      x: *loop\n"
    laughs = (
        "openapi: 3.0.0\na: &a [x, x, x, x, x, x, x, x, x]\n"
        + "".join(
            f"{chr(98 + i)}: &{chr(98 + i)} [{', '.join([f'*{chr(97 + i)}'] * 9)}]\n"
            for i in range(8)
        )
        + "paths:\n  /a:\n    get: {summary: *i}\n"
    )
    for text in (recursive, laughs):
        started = time.perf_counter()
        assert_chunks(extract("application/yaml", "yaml", text))
        assert time.perf_counter() - started < TEXT_SECONDS


# --- PDF, DOCX, XLSX -----------------------------------------------------------------------------

SEEDS = {
    "pdf": pdf_bytes(["Hello world", "Second page\nwith two lines"]),
    "docx": docx_bytes(),
    "xlsx": xlsx_bytes(rows=30),
}


@st.composite
def mutated(draw: st.DrawFn, kind: str) -> bytes:
    """A valid document of ``kind`` with a few bytes flipped, cut, inserted or repeated."""
    data = bytearray(SEEDS[kind])
    for _ in range(draw(st.integers(1, 6))):
        if not data:
            break
        at = draw(st.integers(0, len(data) - 1))
        action = draw(st.sampled_from(["flip", "cut", "insert", "repeat", "truncate"]))
        if action == "flip":
            data[at] ^= draw(st.integers(1, 255))
        elif action == "cut":
            del data[at : at + draw(st.integers(1, 64))]
        elif action == "insert":
            data[at:at] = draw(st.binary(min_size=1, max_size=64))
        elif action == "repeat":
            data[at:at] = data[at : at + draw(st.integers(1, 256))] * draw(st.integers(2, 20))
        else:
            del data[at:]
    return bytes(data)


def parse_in_process(kind: str, data: bytes) -> dict[str, Any]:
    started = time.perf_counter()
    result = binary.parse(kind, data)
    assert time.perf_counter() - started < BINARY_SECONDS
    return result


def assert_parsed(result: dict[str, Any]) -> None:
    if "error" in result:
        assert result["error"]["code"] in BINARY_ERRORS, result
        assert isinstance(result["error"]["detail"], str)
        return
    assert isinstance(result["chunks"], list)
    assert len(result["chunks"]) <= MAX_CHUNKS
    for chunk in result["chunks"]:
        assert chunk["kind"] in KINDS
        assert len(chunk["content"]) <= MAX_CHARS


@FUZZ
@given(st.sampled_from(sorted(SEEDS)).flatmap(lambda k: st.tuples(st.just(k), mutated(k))))
def test_damaged_office_and_pdf_documents_parse_or_are_refused(case: tuple[str, bytes]) -> None:
    kind, data = case
    assert_parsed(parse_in_process(kind, data))


@FUZZ
@given(st.sampled_from(sorted(SEEDS)), st.binary(max_size=4096))
def test_arbitrary_bytes_as_a_document_are_refused(kind: str, data: bytes) -> None:
    assert_parsed(parse_in_process(kind, data))


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(sorted(SEEDS)).flatmap(lambda k: st.tuples(st.just(k), mutated(k))))
def test_the_isolated_child_answers_with_chunks_or_a_typed_error(case: tuple[str, bytes]) -> None:
    kind, data = case
    media = {v: k for k, v in binary.KINDS.items()}[kind]
    outcome: binary.Extracted | BinaryExtractError
    try:
        outcome = asyncio.run(binary.extract_isolated(media, data, timeout_s=60.0))
    except BinaryExtractError as exc:
        outcome = exc
    if isinstance(outcome, BinaryExtractError):
        assert outcome.code in BINARY_ERRORS | {"timeout"}, (outcome.code, outcome.detail)
    else:
        assert all(len(c.content) <= MAX_CHARS for c in outcome.chunks)


# --- sniffing ------------------------------------------------------------------------------------

names = st.one_of(
    st.sampled_from(["a.pdf", "a.md", "a.txt", "a.docx", "a.xlsx", "a.zip", "a.png", "a.jpg",
                     "a.csv", "a.json", "a.py", "noext", ".hidden", "a.PDF", "a.tar.gz"]),
    st.text(string.ascii_letters + string.digits + "._- /\\:", max_size=40),
)  # fmt: skip
headers = st.sampled_from([b"", b"%PDF-1.7\n", b"PK\x03\x04", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff",
                           b"GIF89a", b"RIFF\x00\x00\x00\x00WEBP", b"\xef\xbb\xbf"])  # fmt: skip


@FUZZ
@given(headers, st.binary(max_size=4096), names)
def test_sniffing_any_upload_ends_in_a_type_or_a_rejection(
    head: bytes, body: bytes, name: str
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "upload"
        path.write_bytes(head + body)
        found = sniff.identify(path, name)
    assert isinstance(found, sniff.Sniffed | sniff.Rejection)
    if isinstance(found, sniff.Rejection):
        assert found.reason in set(sniff.RejectReason)


# --- what fuzzing found, pinned down -------------------------------------------------------------


def test_a_long_csv_header_and_row_stay_within_a_chunk() -> None:
    """Found: a 5000-character row, or a long header repeated with a long row, passed MAX_CHARS."""
    for text in (
        "x" * 5000,
        "h" * 3000 + "\n" + "r" * 3000 + "\n" + "s" * 10,
        "a,b\n" + "y" * 9000,
    ):
        assert_chunks(extract("text/csv", "csv", text))


def test_yaml_aliases_that_expand_without_end_are_text() -> None:
    """Found: nine aliases per level made rendering the operations exponential (a hang)."""
    laughs = (
        "openapi: 3.0.0\na: &a [x, x, x, x, x, x, x, x, x]\n"
        + "".join(
            f"{chr(98 + i)}: &{chr(98 + i)} [{', '.join([f'*{chr(97 + i)}'] * 9)}]\n"
            for i in range(12)
        )
        + "paths:\n  /a:\n    get: {summary: *m}\n"
    )
    started = time.perf_counter()
    chunks = extract("application/yaml", "yaml", laughs)
    assert time.perf_counter() - started < 2.0
    assert [c.kind for c in chunks] == ["code"]
    small = "openapi: 3.0.0\npaths:\n  /a:\n    get: &op {summary: Read}\n  /b:\n    get: *op\n"
    assert [c.kind for c in extract("application/yaml", "yaml", small)] == ["api_operation"] * 2


def test_a_parser_that_raises_reports_the_document_as_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Found: pypdf's LimitReachedError escaped, so the child died instead of saying 'corrupt'."""
    from pypdf.errors import LimitReachedError

    def raises(_data: bytes) -> dict[str, Any]:
        raise LimitReachedError("Declared size 650 exceeds allowed limit of 72!")

    monkeypatch.setitem(binary._PARSERS, "pdf", raises)
    assert binary.parse("pdf", b"%PDF-1.3") == {
        "error": {"code": "corrupt", "detail": "the PDF cannot be read: LimitReachedError"}
    }


def test_a_heading_longer_than_a_chunk_is_kept_whole_as_text() -> None:
    """Found by the fuzz test above: a 5000-character heading became a heading chunk longer than
    MAX_CHARS. The heading path now holds a clipped title, and the text is kept in chunks."""
    from aifp.documents.extract import MAX_TITLE, markdown

    title = "x" * 5000
    chunks = markdown(f"# {title}\n")
    assert all(len(c.content) <= MAX_CHARS for c in chunks)
    assert "".join(c.content for c in chunks if c.kind == "text") == title
    assert all(len(c.heading_path[-1]) <= MAX_TITLE for c in chunks if c.heading_path)
