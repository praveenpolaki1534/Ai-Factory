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


def test_the_build_and_the_unit_tests_join_only_where_dependencies_can_be_installed() -> None:
    from types import SimpleNamespace

    from aifp.orchestrator.rebuild import rebuild_gates

    with_proxy = SimpleNamespace(client=SimpleNamespace(egress=True))
    without = SimpleNamespace(client=SimpleNamespace(egress=False))
    assert rebuild_gates(with_proxy) == [
        "compile",
        "backend_start",
        "frontend_start",
        "build",
        "unit_tests",
    ]
    assert rebuild_gates(without) == ["compile", "backend_start", "frontend_start"]
    assert rebuild_gates(None) == ["compile", "backend_start", "frontend_start"]
    # A stack without a web app or without tests answers not_run for them, which never fails
    # the check and never passes it alone.
    outcomes = [
        GateOutcome("compile", "pass"),
        GateOutcome("build", "not_run", reason="the project has no frontend"),
        GateOutcome("unit_tests", "not_run", reason="the project has no tests"),
    ]
    assert summary(outcomes) == ("passed", None)
    assert summary(outcomes[1:])[0] == "not_run"
    assert summary([*outcomes, GateOutcome("unit_tests", "fail")])[0] == "failed"
