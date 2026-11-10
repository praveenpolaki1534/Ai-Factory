"""Requirement markers on tests and the coverage rules (08 §B4)."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from aifp.gates.markers import keys_for, markers_in, scan
from aifp.requirements.coverage import Row, _status, gate_status

TESTS = """import pytest

pytestmark = pytest.mark.req("REQ-0009")


@pytest.mark.req("REQ-0001", "AC-0001.2")
def test_add() -> None:
    pass


@pytest.mark.parametrize("n", [1, 2])
@pytest.mark.req("not a key")
def test_many(n: int) -> None:
    pass


@pytest.mark.req("US-0003")
class TestCart:
    @pytest.mark.req("REQ-0002")
    async def test_total(self) -> None:
        pass

    def helper(self) -> None:
        pass


def helper() -> None:
    pass
"""


def test_markers() -> None:
    found = markers_in("tests/test_cart.py", TESTS)
    assert found == {
        "tests.test_cart::test_add": ["REQ-0009", "REQ-0001", "AC-0001.2"],
        "tests.test_cart::test_many": ["REQ-0009"],  # an invalid key is ignored
        "tests.test_cart.TestCart::test_total": ["REQ-0009", "US-0003", "REQ-0002"],
    }
    assert keys_for("tests.test_cart::test_many[2]", found) == ["REQ-0009"]  # parametrised
    assert keys_for("tests.test_cart::test_other", found) == []
    assert markers_in("tests/test_broken.py", "def (:\n") == {}


def test_scan_reads_only_test_files(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "node_modules" / "x" / "tests").mkdir(parents=True)
    marked = 'import pytest\n\n@pytest.mark.req("REQ-0001")\ndef test_a() -> None:\n    pass\n'
    (tmp_path / "tests" / "test_a.py").write_text(marked, encoding="utf-8")
    (tmp_path / "app" / "main.py").write_text(marked, encoding="utf-8")
    (tmp_path / "node_modules" / "x" / "tests" / "test_v.py").write_text(marked, encoding="utf-8")
    assert scan(tmp_path) == {"tests.test_a::test_a": ["REQ-0001"]}


def test_impl_status_rules() -> None:
    done: list[tuple[str, str | None]] = [("completed", None)]
    assert _status(done, 2, 2) == "implemented"
    assert _status(done, 2, 1) == "partial"  # a linked test did not pass
    assert _status(done, 0, 0) == "partial"  # code without a test is not verified
    assert _status([], 2, 2) == "not_implemented"  # tests alone prove nothing was built
    assert _status([("running", None)], 0, 0) == "not_implemented"
    assert _status([("completed", None), ("blocked", None)], 1, 1) == "blocked"
    assert _status([("waiting", "human_input")], 0, 0) == "needs_human_input"
    assert _status([("waiting", "approval")], 0, 0) == "not_implemented"


def row(priority: str, status: str) -> Row:
    return Row(uuid4(), "REQ-0001", "t", priority, status, (), 0, 0)


def test_gate_status_rules() -> None:
    assert gate_status([]) == "not_run"
    assert gate_status([row("must", "implemented"), row("could", "partial")]) == "pass"
    assert gate_status([row("must", "partial")]) == "fail"
    assert gate_status([row("must", "implemented"), row("should", "partial")]) == "warn"
    assert gate_status([row("could", "not_implemented")]) == "warn"
    assert gate_status([row("must", "blocked"), row("should", "implemented")]) == "fail"
