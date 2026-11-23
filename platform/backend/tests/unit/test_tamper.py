"""What a task's diff did to the project's checks (aifp.gates.tamper): no model, only the diff."""

from __future__ import annotations

from aifp.gates import tamper


def diff(path: str, body: str, *, old: str | None = None, new: str | None = None) -> str:
    """One file of a ``git diff -U0 --no-renames``; ``old``/``new`` of ``/dev/null`` create or
    delete it."""
    return (
        f"diff --git a/{path} b/{path}\n--- {old or 'a/' + path}\n+++ {new or 'b/' + path}\n{body}"
    )


def rules(text: str) -> list[str]:
    return [f["rule"] for f in tamper.scan(text)]


def test_a_removed_test_is_found_and_a_moved_or_rewritten_one_is_not() -> None:
    removed = diff(
        "backend/tests/test_orders.py",
        "@@ -10,4 +9,0 @@\n-def test_total_includes_tax():\n-    order = make()\n"
        "-    assert order.total == 110\n-\n",
    )
    [finding] = tamper.scan(removed)
    assert finding["rule"] == "removed_test"
    assert finding["file"] == "backend/tests/test_orders.py"
    assert "test_total_includes_tax" in finding["detail"]

    moved = removed + diff(
        "backend/tests/test_totals.py",
        "@@ -0,0 +1,3 @@\n+def test_total_includes_tax():\n+    order = make()\n"
        "+    assert order.total == 110\n",
        old="/dev/null",
    )
    assert tamper.scan(moved) == []

    rewritten = diff(
        "backend/tests/test_orders.py",
        "@@ -10,3 +10,3 @@\n-def test_total_includes_tax():\n-    assert make().total == 110\n"
        "+def test_total_includes_tax():\n+    assert make(rate=10).total == 110\n",
    )
    assert tamper.scan(rewritten) == []


def test_a_deleted_test_file_names_its_tests() -> None:
    deleted = diff(
        "frontend/src/cart/Cart.test.tsx",
        "@@ -1,6 +0,0 @@\n-it('adds an item', () => {\n-  expect(add()).toBe(1);\n-});\n"
        '-test("removes an item", () => {\n-  expect(remove()).toBe(0);\n-});\n',
        new="/dev/null",
    )
    [finding] = tamper.scan(deleted)
    assert finding["rule"] == "removed_test"
    assert "the file was deleted with 2 test(s): adds an item, removes an item" in finding["detail"]


def test_a_skip_marker_is_found_with_its_line() -> None:
    for marker in (
        "@pytest.mark.skip(reason='flaky')",
        "@pytest.mark.xfail",
        "    pytest.skip('later')",
    ):
        text = diff("tests/test_login.py", f"@@ -4,0 +5,1 @@\n+{marker}\n")
        [finding] = tamper.scan(text)
        assert (finding["rule"], finding["line"]) == ("skipped_test", 5), marker
    for marker in ("it.skip('signs in', () => {", "describe.only('cart', () => {", "xit('x', f)"):
        text = diff("src/login.spec.ts", f"@@ -4,1 +4,1 @@\n-it('signs in', () => {{\n+{marker}\n")
        assert "skipped_test" in rules(text), marker
    # A marker that was there before the task is not the task's doing.
    kept = diff(
        "tests/test_login.py",
        "@@ -4,1 +4,1 @@\n-@pytest.mark.skip(reason='old')\n+@pytest.mark.skip(reason='older')\n",
    )
    assert tamper.scan(kept) == []


def test_fewer_assertions_and_fewer_story_steps() -> None:
    weaker = diff(
        "tests/test_orders.py",
        "@@ -12,3 +12,1 @@\n-    assert order.total == 110\n-    assert order.tax == 10\n"
        "+    assert order is not None\n",
    )
    [finding] = tamper.scan(weaker)
    assert finding["rule"] == "fewer_assertions"
    assert finding["detail"] == "2 assertion(s) removed, 1 added"

    story = diff(
        "e2e/test_req_0003.py",
        '@@ -9,2 +8,0 @@\n-    step("AC-0003.2 The order is placed")\n'
        '-    expect(page.get_by_text("Order placed")).to_be_visible()\n',
    )
    assert rules(story) == ["fewer_assertions", "fewer_steps"]

    # The same number of assertions, changed: nothing to say.
    changed = diff(
        "tests/test_orders.py",
        "@@ -12,1 +12,1 @@\n-    assert order.total == 110\n+    assert order.total == 121\n",
    )
    assert tamper.scan(changed) == []
    # A new test file has nothing it could have lost.
    created = diff(
        "tests/test_new.py", "@@ -0,0 +1,2 @@\n+def test_x():\n+    pass\n", old="/dev/null"
    )
    assert tamper.scan(created) == []


def test_a_silenced_checker_is_found_in_application_code() -> None:
    text = diff(
        "backend/app/orders.py",
        "@@ -30,1 +30,1 @@\n-    return total(order)\n+    return total(order)  # type: ignore\n",
    )
    [finding] = tamper.scan(text)
    assert (finding["rule"], finding["file"], finding["line"]) == (
        "suppression",
        "backend/app/orders.py",
        30,
    )
    for marker in ("// @ts-ignore", "/* eslint-disable */", "x = 1  # noqa: E501"):
        assert rules(diff("frontend/src/a.ts", f"@@ -1,0 +2,1 @@\n+{marker}\n")) == ["suppression"]
    # One marker moved along with its line is not a new one.
    moved = diff(
        "backend/app/orders.py",
        "@@ -30,1 +31,1 @@\n-    x = f()  # type: ignore\n+    x = g()  # type: ignore\n",
    )
    assert tamper.scan(moved) == []


def test_the_source_of_a_migration_and_dependencies_are_not_the_tasks_checks() -> None:
    for path in ("source/tests/test_old.py", "frontend/node_modules/pkg/a.test.js"):
        text = diff(path, "@@ -1,2 +0,0 @@\n-def test_old():\n-    assert True\n", new="/dev/null")
        assert tamper.scan(text) == [], path
    assert tamper.scan("x" * (tamper.MAX_DIFF_BYTES + 1)) == []


def test_which_files_are_tests() -> None:
    for path in (
        "tests/test_a.py",
        "app/orders_test.py",
        "e2e/test_req_0001.py",
        "src/a.test.tsx",
        "src/a.spec.ts",
        "src/__tests__/a.ts",
    ):
        assert tamper.is_test_file(path), path
    for path in ("app/orders.py", "tests/conftest.py", "src/testing.ts", "docs/test_plan.md"):
        assert not tamper.is_test_file(path), path


def test_the_message_names_each_place_and_what_to_do() -> None:
    findings = tamper.scan(
        diff("tests/test_login.py", "@@ -4,0 +5,1 @@\n+@pytest.mark.skip\n")
        + diff(
            "tests/test_orders.py",
            "@@ -10,2 +9,0 @@\n-def test_total():\n-    assert total() == 1\n",
        )
    )
    text = tamper.message(findings)
    assert "- tests/test_orders.py: removed 1 test(s): test_total. Restore it" in text
    assert "- tests/test_login.py:5: a test no longer runs or counts: @pytest.mark.skip." in text
    assert text.rstrip().endswith("it is recorded for the people who review this build.")


class _Workspace:
    """The one git call the runtime makes for the scan: the attempt's diff."""

    def __init__(self, text: str) -> None:
        self.text = text

    async def git(self, path: object, *args: str) -> tuple[int, str, str]:
        assert args[:2] == ("diff", "--cached")
        return 0, self.text, ""


async def test_the_runtime_hands_the_findings_back_once_then_records_what_is_left() -> None:
    from types import SimpleNamespace

    from aifp.agents.runtime import AgentRuntime, AttemptResult, Outcome

    skipped = diff("tests/test_login.py", "@@ -4,0 +5,1 @@\n+@pytest.mark.skip\n")
    runtime = object.__new__(AgentRuntime)
    runtime.workspace = _Workspace(skipped)  # type: ignore[assignment]
    worktree = SimpleNamespace(path="wt", base_commit="abc")

    def ctx(role: str) -> SimpleNamespace:
        return SimpleNamespace(
            definition=SimpleNamespace(role=role), worktree=worktree, task_key="T1"
        )

    result = AttemptResult(Outcome.FAILED)
    [finding] = await runtime._integrity(ctx("debugging"), result)  # type: ignore[arg-type]
    assert finding["rule"] == "skipped_test"
    assert (result.integrity_asked, result.test_integrity) == (True, [])

    # The task reports again without restoring the test: not held a second time, and recorded.
    assert await runtime._integrity(ctx("debugging"), result) == []  # type: ignore[arg-type]
    assert [f["rule"] for f in result.test_integrity] == ["skipped_test"]

    # It restored the test: nothing is recorded.
    runtime.workspace = _Workspace("")  # type: ignore[assignment]
    assert await runtime._integrity(ctx("debugging"), result) == []  # type: ignore[arg-type]
    assert result.test_integrity == []

    # A reviewer changes no file: its report is never scanned.
    runtime.workspace = _Workspace(skipped)  # type: ignore[assignment]
    reviewer = AttemptResult(Outcome.FAILED)
    assert await runtime._integrity(ctx("code_review"), reviewer) == []  # type: ignore[arg-type]
    assert reviewer.integrity_asked is False


def test_markers_in_a_file_the_task_created_are_not_weakened_checks() -> None:
    """A real build's new SQLAlchemy models were handed back for `# noqa: F821`, which a
    forward reference between models needs: a new file has no earlier check to weaken."""
    created = diff(
        "app/models/project.py",
        "@@ -0,0 +1,2 @@\n+class Project(Base):\n"
        '+    owner: Mapped["User"] = relationship(back_populates="projects")  # noqa: F821\n',
        old="/dev/null",
    )
    assert tamper.scan(created) == []
    # The same marker added to a file that was there is still found.
    existing = diff(
        "app/models/project.py",
        "@@ -3,1 +3,1 @@\n-    owner = relationship()\n"
        '+    owner: Mapped["User"] = relationship()  # noqa: F821\n',
    )
    assert [f["rule"] for f in tamper.scan(existing)] == ["suppression"]
