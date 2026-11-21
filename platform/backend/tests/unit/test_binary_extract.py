"""PDF, DOCX and XLSX extraction (E4.1) through the isolated child process: structure, pages,
limits, and the refusals (corrupt, encrypted, too slow)."""

from __future__ import annotations

import io
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter

from aifp.documents import binary
from aifp.documents.binary import DOCX, PDF, XLSX, BinaryExtractError, extract_isolated


def pdf_bytes(pages: list[str], password: str | None = None) -> bytes:
    """A small PDF with one line of Helvetica text per page (built by hand: no extra packages)."""
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=300, height=200)
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 20 150 Td ({escaped}) Tj ET".encode("latin-1")
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        content = DecodedStreamObject()
        content.set_data(stream)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
        )
        page[NameObject("/Contents")] = writer._add_object(content)
    if password is not None:
        writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_bytes() -> bytes:
    document = Document()
    document.add_heading("Shop PRD", level=1)
    document.add_heading("Goals", level=2)
    document.add_paragraph("Sell things online.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Method", "Path"
    table.cell(1, 0).text, table.cell(1, 1).text = "GET", "/items"
    document.add_heading("Risks", level=2)
    document.add_paragraph("None yet.")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def xlsx_bytes(rows: int = 120) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Items"
    sheet.append(["name", "qty"])
    for i in range(rows):
        sheet.append([f"item{i}", i])
    workbook.create_sheet("Empty")
    notes = workbook.create_sheet("Notes")
    notes.append(["only a header"])
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


async def test_pdf_pages() -> None:
    result = await extract_isolated(PDF, pdf_bytes(["Sell things online.", "Second page text."]))
    assert result.page_count == 2
    assert [(c.kind, c.content, c.page) for c in result.chunks] == [
        ("text", "Sell things online.", 1),
        ("text", "Second page text.", 2),
    ]
    assert result.char_count == len("Sell things online.") + len("Second page text.")
    # A page without text (a scan) yields nothing, but the page still counts.
    empty = await extract_isolated(PDF, pdf_bytes([""]))
    assert (empty.page_count, empty.chunks) == (1, [])


async def test_docx_structure() -> None:
    result = await extract_isolated(DOCX, docx_bytes())
    assert [(c.kind, c.heading_path, c.content.split("\n")[0]) for c in result.chunks] == [
        ("text", ("Shop PRD", "Goals"), "Sell things online."),
        ("table", ("Shop PRD", "Goals"), "| Method | Path |"),
        ("text", ("Shop PRD", "Risks"), "None yet."),
    ]
    assert result.page_count is None


async def test_xlsx_sheets() -> None:
    result = await extract_isolated(XLSX, xlsx_bytes())
    items = [c for c in result.chunks if c.heading_path == ("Items",)]
    assert [c.metadata["rows"] for c in items] == [[2, 51], [52, 101], [102, 121]]
    assert all(c.kind == "table" and c.content.startswith("name | qty\n") for c in items)
    assert items[-1].content.endswith("item119 | 119")
    notes = [c for c in result.chunks if c.heading_path == ("Notes",)]
    assert [c.content for c in notes] == ["only a header"]
    assert not [c for c in result.chunks if c.heading_path == ("Empty",)]


async def test_refusals(monkeypatch: pytest.MonkeyPatch) -> None:
    for media, data in ((PDF, b"%PDF-1.7 garbage"), (DOCX, b"PK\x03\x04 nope"), (XLSX, b"nope")):
        with pytest.raises(BinaryExtractError) as caught:
            await extract_isolated(media, data)
        assert caught.value.code == "corrupt"
    with pytest.raises(BinaryExtractError) as caught:
        await extract_isolated(PDF, pdf_bytes(["secret"], password="pw"))
    assert caught.value.code == "encrypted"
    with pytest.raises(BinaryExtractError) as caught:
        await extract_isolated("image/png", b"x")
    assert caught.value.code == "unsupported"
    # A parser that does not finish in time is killed.
    with pytest.raises(BinaryExtractError) as caught:
        await extract_isolated(XLSX, xlsx_bytes(), timeout_s=0.01)
    assert caught.value.code == "extraction_timeout"
    assert binary.can_extract(PDF)
    assert not binary.can_extract("text/markdown")


def test_the_parser_reads_and_writes_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The parser sandbox's command (P10 slice 15): the document and the answer as files, since
    its commands have no stdin and the runner keeps at most 1 MiB of their output."""
    monkeypatch.setattr(binary, "limit_resources", lambda: False)  # not on the test process
    (tmp_path / "input.bin").write_bytes(docx_bytes())
    out = tmp_path / "result.json"
    assert binary.main(["binary", "docx", "--in", str(tmp_path / "input.bin"),
                        "--out", str(out)]) == 0  # fmt: skip
    assert binary.decode(out.read_bytes()).chunks[0].content.startswith("Sell things online.")
    assert binary.main(["binary", "docx", "--in", "x"]) == 2  # both files, or neither
    assert binary.main(["binary", "exe"]) == 2


async def test_a_parser_runner_takes_the_place_of_the_child_process() -> None:
    seen: list[tuple[str, int]] = []

    class Runner:
        async def run(
            self, kind: str, data: bytes, *, org_id: UUID, project_id: UUID, timeout_s: float
        ) -> bytes:
            seen.append((kind, len(data)))
            return binary.json.dumps(binary.parse(kind, data)).encode()

    data = xlsx_bytes(rows=3)
    with pytest.raises(ValueError, match="organization and project"):
        await extract_isolated(XLSX, data, runner=Runner())
    result = await extract_isolated(XLSX, data, runner=Runner(), org_id=uuid4(), project_id=uuid4())
    assert seen == [("xlsx", len(data))]
    assert result.chunks[0].heading_path == ("Items",)


def test_the_sandboxed_parser_needs_the_runner() -> None:
    from aifp.core.settings import Settings

    with pytest.raises(ValueError, match="AIFP_DOCUMENT_PARSER=sandbox"):
        Settings(document_parser="sandbox", sandbox_backend="none")  # type: ignore[call-arg]
