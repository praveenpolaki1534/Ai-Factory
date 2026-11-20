"""The export-rebuild check unpacks only plain relative files (P9 slice 6)."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from aifp.gates.runner import GateOutcome
from aifp.orchestrator.rebuild import UnsafeArchiveError, summary, unpack

pytestmark = pytest.mark.unit


def zipped(tmp_path: Path, entries: list[tuple[zipfile.ZipInfo | str, bytes]]) -> Path:
    archive = tmp_path / "export.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for info, data in entries:
            out.writestr(info, data)
    return archive


def test_plain_files_are_unpacked(tmp_path: Path) -> None:
    archive = zipped(tmp_path, [("app/main.py", b"x = 1\n"), ("README.md", b"# App\n")])
    assert unpack(archive, tmp_path / "out") == 2
    assert (tmp_path / "out" / "app" / "main.py").read_bytes() == b"x = 1\n"


@pytest.mark.parametrize("name", ["../escape.py", "/etc/passwd", "a/../../b.py", "C:/x.py"])
def test_paths_outside_the_directory_are_refused(tmp_path: Path, name: str) -> None:
    archive = zipped(tmp_path, [(name, b"x")])
    with pytest.raises(UnsafeArchiveError):
        unpack(archive, tmp_path / "out")
    assert not (tmp_path / "escape.py").exists()


def test_links_are_refused(tmp_path: Path) -> None:
    link = zipfile.ZipInfo("app/link")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive = zipped(tmp_path, [(link, b"/etc/passwd")])
    with pytest.raises(UnsafeArchiveError, match="is a link"):
        unpack(archive, tmp_path / "out")


def test_the_summary_reads_the_gates_that_applied() -> None:
    def gate(kind: str, status: str) -> GateOutcome:
        return GateOutcome(gate_type=kind, status=status)  # type: ignore[arg-type]

    assert summary([gate("compile", "pass"), gate("frontend_start", "not_run")]) == (
        "passed", None
    )  # fmt: skip
    assert summary([gate("compile", "pass"), gate("backend_start", "fail")])[0] == "failed"
    assert summary([gate("compile", "error")])[0] == "failed"
    assert summary([gate("frontend_start", "not_run")])[0] == "not_run"
