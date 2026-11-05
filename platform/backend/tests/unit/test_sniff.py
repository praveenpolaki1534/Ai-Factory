"""SC-24/SC-25 upload validation. Hostile fixtures are generated here, never committed (11 §5)."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib
from pathlib import Path

import pytest

from aifp.documents.sniff import (
    ArchiveLimits,
    Category,
    Rejection,
    RejectReason,
    Sniffed,
    identify,
    sanitize_filename,
)


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr
    body = struct.pack(">I", len(ihdr)) + chunk + struct.pack(">I", zlib.crc32(chunk))
    return b"\x89PNG\r\n\x1a\n" + body + b"\x00\x00\x00\x00IEND\xaeB`\x82"


def _zip(entries: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        if symlink is not None:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, "/etc/passwd")
    return buffer.getvalue()


def _accepted(result: Sniffed | Rejection) -> Sniffed:
    assert isinstance(result, Sniffed), result
    return result


def _rejected(result: Sniffed | Rejection, reason: RejectReason) -> Rejection:
    assert isinstance(result, Rejection), result
    assert result.reason is reason, result
    return result


PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"


def test_pdf_accepted_and_extension_must_agree(tmp_path: Path) -> None:
    ok = _accepted(identify(_write(tmp_path, "a.pdf", PDF), "a.pdf"))
    assert (ok.media_type, ok.category) == ("application/pdf", Category.DOCUMENT)
    _rejected(identify(_write(tmp_path, "b.png", PDF), "b.png"), RejectReason.EXTENSION_MISMATCH)


def test_pdf_with_incidental_eocd_bytes_is_not_a_polyglot(tmp_path: Path) -> None:
    data = PDF[:20] + b"stream PK\x05\x06 binary data endstream\n" + PDF[20:]
    _accepted(identify(_write(tmp_path, "c.pdf", data), "c.pdf"))


def test_png_dimensions_and_pixel_limit(tmp_path: Path) -> None:
    ok = _accepted(identify(_write(tmp_path, "s.png", _png(1920, 1080)), "s.png"))
    assert ok.metadata == {"width": 1920, "height": 1080}
    _rejected(
        identify(_write(tmp_path, "huge.png", _png(10_000, 10_000)), "huge.png"),
        RejectReason.IMAGE_TOO_LARGE,
    )


def test_png_zip_polyglot_is_rejected(tmp_path: Path) -> None:
    polyglot = _png(10, 10) + _zip({"payload.js": b"alert(1)"})
    _rejected(identify(_write(tmp_path, "p.png", polyglot), "p.png"), RejectReason.POLYGLOT)


def test_other_image_headers(tmp_path: Path) -> None:
    gif = b"GIF89a" + struct.pack("<HH", 640, 480) + b"\x00" * 20
    assert _accepted(identify(_write(tmp_path, "a.gif", gif), "a.gif")).metadata == {
        "width": 640,
        "height": 480,
    }
    vp8x = (
        b"RIFF"
        + b"\x00" * 4
        + b"WEBPVP8X"
        + b"\x00" * 8
        + (799).to_bytes(3, "little")
        + (599).to_bytes(3, "little")
    )
    assert _accepted(identify(_write(tmp_path, "a.webp", vp8x), "a.webp")).metadata == {
        "width": 800,
        "height": 600,
    }
    sof0 = b"\xff\xc0" + struct.pack(">HBHH", 17, 8, 300, 400) + b"\x00" * 12
    jpeg = b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9 + sof0
    assert _accepted(identify(_write(tmp_path, "a.jpg", jpeg), "a.jpg")).metadata == {
        "width": 400,
        "height": 300,
    }
    _rejected(
        identify(_write(tmp_path, "bad.jpg", b"\xff\xd8\xff"), "bad.jpg"), RejectReason.CORRUPT
    )


def test_text_documents_and_sources(tmp_path: Path) -> None:
    md = _accepted(identify(_write(tmp_path, "PRD.md", "# Shop ✓\n".encode()), "PRD.md"))
    assert (md.media_type, md.category) == ("text/markdown", Category.DOCUMENT)
    py = _accepted(identify(_write(tmp_path, "app.py", b"print('hi')\n"), "app.py"))
    assert py.category is Category.SOURCE
    _rejected(
        identify(_write(tmp_path, "latin.csv", "café;1\n".encode("latin-1")), "latin.csv"),
        RejectReason.NOT_UTF8,
    )
    too_big = _write(tmp_path, "big.py", b"#" * (5 * 1024 * 1024 + 1))
    _rejected(identify(too_big, "big.py"), RejectReason.TOO_LARGE)


@pytest.mark.parametrize(
    ("name", "data", "reason"),
    [
        ("empty.txt", b"", RejectReason.EMPTY),
        ("tool.exe", b"MZ\x90\x00" + b"\x00" * 64, RejectReason.UNSUPPORTED_TYPE),
        ("notes.txt", b"hello\x00world", RejectReason.UNSUPPORTED_TYPE),
        ("image.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", RejectReason.UNSUPPORTED_TYPE),
        ("archive.rar", b"Rar!\x1a\x07\x00" + b"\x00" * 20, RejectReason.UNSUPPORTED_TYPE),
    ],
)
def test_unsupported_and_empty(
    tmp_path: Path, name: str, data: bytes, reason: RejectReason
) -> None:
    _rejected(identify(_write(tmp_path, name, data), name), reason)


def test_safe_zip_reports_metadata(tmp_path: Path) -> None:
    data = _zip({"src/app.py": b"print(1)\n", "README.md": b"# x\n", "vendor/lib.zip": b"PK"})
    ok = _accepted(identify(_write(tmp_path, "src.zip", data), "src.zip"))
    assert ok.category is Category.ARCHIVE
    assert ok.metadata["entries"] == 3
    assert ok.metadata["nested_archives"] == 1


@pytest.mark.parametrize(
    "entry",
    ["../../etc/x", "/etc/passwd", "C:\\Windows\\x.dll", "a/../../b", "docs/CON.txt", "x" * 1100],
)
def test_unsafe_zip_paths(tmp_path: Path, entry: str) -> None:
    data = _zip({entry: b"x"})
    _rejected(identify(_write(tmp_path, "evil.zip", data), "evil.zip"), RejectReason.ARCHIVE_UNSAFE)


def test_zip_symlink_case_collision_and_entry_count(tmp_path: Path) -> None:
    link = _zip({"ok.txt": b"x"}, symlink="link")
    _rejected(identify(_write(tmp_path, "l.zip", link), "l.zip"), RejectReason.ARCHIVE_UNSAFE)
    collide = _zip({"Readme.md": b"a", "README.md": b"b"})
    _rejected(identify(_write(tmp_path, "c.zip", collide), "c.zip"), RejectReason.ARCHIVE_UNSAFE)
    many = _zip({f"f{i}.txt": b"x" for i in range(5)})
    _rejected(
        identify(_write(tmp_path, "m.zip", many), "m.zip", ArchiveLimits(max_entries=3)),
        RejectReason.ARCHIVE_UNSAFE,
    )


def test_zip_bomb_ratio(tmp_path: Path) -> None:
    bomb = _zip({"zeros.bin": b"\x00" * (8 * 1024 * 1024)})  # deflates ~1000:1
    rejection = _rejected(
        identify(_write(tmp_path, "bomb.zip", bomb), "bomb.zip"), RejectReason.ARCHIVE_UNSAFE
    )
    assert "ratio" in rejection.message


def test_office_documents(tmp_path: Path) -> None:
    docx = _zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"})
    ok = _accepted(identify(_write(tmp_path, "spec.docx", docx), "spec.docx"))
    assert ok.media_type.endswith("wordprocessingml.document")
    assert ok.metadata == {}
    _rejected(
        identify(_write(tmp_path, "spec.zip", docx), "spec.zip"), RejectReason.EXTENSION_MISMATCH
    )
    xlsm = _zip(
        {
            "[Content_Types].xml": b"<Types/>",
            "xl/workbook.xml": b"<w/>",
            "xl/vbaProject.bin": b"\x00",
        }
    )
    macro = _accepted(identify(_write(tmp_path, "model.xlsm", xlsm), "model.xlsm"))
    assert macro.metadata == {"macro_present": True}
    _rejected(
        identify(_write(tmp_path, "c.zip", b"PK\x03\x04garbage"), "c.zip"), RejectReason.CORRUPT
    )


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\Spec v2.docx", "Spec v2.docx"),
        ("bad\x00\x07name.txt", "badname.txt"),
        ("  spaced   out.md ", "spaced out.md"),
        ("...", "upload"),
        (None, "upload"),
    ],
)
def test_sanitize_filename(raw: str | None, clean: str) -> None:
    assert sanitize_filename(raw) == clean
