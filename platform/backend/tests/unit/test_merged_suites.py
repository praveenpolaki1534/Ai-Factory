"""A full-stack project's unit tests run one suite per stack; both suites' results are kept.

Merged into one outcome, the backend's and the frontend's reports were dropped: a migration's
final checkpoint stored no test results at all, and requirement coverage failed with "tests
passed: 0/0" on every requirement although 158 marked tests had passed.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest

from aifp.adapters import base as adapters
from aifp.gates import runner as gates_runner
from aifp.gates.runner import GateOutcome, GateRunner, _merged


def _suite(framework: str, test_id: str, key: str, *, failed: int = 0) -> GateOutcome:
    case = adapters.TestCase(test_id, test_id, "tests/x", "failed" if failed else "passed", 5)
    report = adapters.TestReport(3, 3 - failed, failed, 0, 0, 20, (case,))
    return GateOutcome(
        "unit_tests",
        "fail" if failed else "pass",
        exec_ids=[uuid4()],
        exit_code=1 if failed else 0,
        metrics={"framework": framework, "tests_total": 3, "tests_failed": failed},
        report=report,
        test_exec_id=uuid4(),
        requirement_keys={test_id: [key]},
    )


def test_merging_keeps_each_suite_its_counts_and_its_requirement_markers() -> None:
    back = _suite("pytest", "tests.test_auth::test_login", "REQ-0002")
    front = _suite("vitest", "src/Login.test.tsx::shows the form", "REQ-0001", failed=1)
    merged = _merged("unit_tests", [back, front])
    assert merged.status == "fail"
    assert merged.suites == [back, front]
    assert merged.metrics == {"tests_total": 6, "tests_failed": 1, "framework": "pytest+vitest"}
    assert merged.requirement_keys == {
        "tests.test_auth::test_login": ["REQ-0002"],
        "src/Login.test.tsx::shows the form": ["REQ-0001"],
    }
    assert _merged("unit_tests", [back]) is back  # one stack: its own outcome, as before


async def test_a_merged_test_gate_stores_one_test_run_per_suite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored: list[GateOutcome] = []
    linked: list[Any] = []

    async def insert_test_run(_: Any, __: Any, ___: str, suite: GateOutcome) -> UUID:
        stored.append(suite)
        return uuid4()

    class Session:
        async def execute(self, _: Any, params: dict[str, Any] | None = None) -> None:
            if params and "test_run" in params:
                linked.append(params["test_run"])

    @contextlib.asynccontextmanager
    async def sessions() -> AsyncIterator[Session]:
        yield Session()

    @contextlib.asynccontextmanager
    async def no_tenant(*_: Any, **__: Any) -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(gates_runner, "_insert_test_run", insert_test_run)
    monkeypatch.setattr(gates_runner, "tenant_transaction", no_tenant)
    back = _suite("pytest", "tests.test_posts::test_create", "REQ-0006")
    front = _suite("vitest", "src/Posts.test.tsx::lists posts", "REQ-0004")
    merged = _merged("unit_tests", [back, front])
    runner = GateRunner(sessions, None)  # type: ignore[arg-type]
    await runner._persist(None, uuid4(), uuid4(), uuid4(), None, "final", 1, "a" * 40, merged)
    assert stored == [back, front]  # both suites' tests count toward requirement coverage
    assert len(linked) == 1  # one gate result, linked to the first run
    assert linked[0] is not None
