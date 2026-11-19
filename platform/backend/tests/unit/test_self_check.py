"""The readiness self-check's pure parts (aifp.scorecard.selfcheck) and the planner's choice of
the starter kit for a product whose stack nobody chose (aifp.agents.planner)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aifp.agents.planner import api_only
from aifp.scorecard import selfcheck
from aifp.scorecard.selfcheck import Changed

DIFF = """diff --git a/app/new.py b/app/new.py
new file mode 100644
--- /dev/null
+++ b/app/new.py
@@ -0,0 +1,3 @@
+a
+b
+c
diff --git a/app/old.py b/app/old.py
--- a/app/old.py
+++ b/app/old.py
@@ -4,0 +5,2 @@ def x():
+added
+added
@@ -10 +12 @@
-was
+now
diff --git a/app/gone.py b/app/gone.py
deleted file mode 100644
--- a/app/gone.py
+++ /dev/null
@@ -1,2 +0,0 @@
-x
-y
"""


def test_the_diff_gives_each_files_new_lines() -> None:
    changed = selfcheck.parse_diff(DIFF)
    assert changed == {
        "app/new.py": Changed(created=True, lines=frozenset({1, 2, 3})),
        "app/old.py": Changed(created=False, lines=frozenset({5, 6, 12})),
    }  # a deleted file has nothing left to fix


def check(
    id_: str, status: str, *evidence: tuple[str, int | None], weight: int = 2
) -> dict[str, Any]:
    return {
        "id": id_,
        "label": f"Check {id_}",
        "weight": weight,
        "status": status,
        "detail": f"Detail of {id_}",
        "fix": f"Fix {id_}",
        "evidence": [{"file": f, "line": line} for f, line in evidence],
    }


CARD = {
    "areas": [
        {
            "key": "security",
            "label": "Security",
            "checks": [
                # One place on the task's lines, one in code it did not touch.
                check("xss", "fail", ("app/old.py", 5), ("app/other.py", 3), weight=3),
                check("secrets", "pass", ("app/old.py", 6)),
            ],
        },
        {
            "key": "delivery",
            "label": "DevOps and delivery",
            "checks": [check("ci", "fail"), check("compression", "warn", ("nginx.conf", None))],
        },
        {
            "key": "quality",
            "label": "Code quality",
            "checks": [
                check("file_size", "warn", ("app/new.py", None)),  # a file the task created
                check("no_print", "warn", ("app/old.py", 40)),  # a line it did not change
            ],
        },
    ]
}
CHANGED = selfcheck.parse_diff(DIFF)


def test_a_task_gets_the_findings_on_its_own_lines() -> None:
    found = selfcheck.task_findings(CARD, CHANGED, "backend_dev")
    assert [c["id"] for _, c in found] == ["xss", "file_size"]
    xss = found[0][1]
    assert xss["evidence"] == [{"file": "app/old.py", "line": 5}]  # not app/other.py


def test_the_delivery_role_also_gets_the_projects_missing_delivery_pieces() -> None:
    found = selfcheck.task_findings(CARD, CHANGED, "devops")
    assert [c["id"] for _, c in found] == ["xss", "ci", "compression", "file_size"]
    assert selfcheck.task_findings({"areas": []}, CHANGED, "devops") == []


def test_the_worktree_is_read_without_dependencies_builds_or_secrets(tmp_path: Path) -> None:
    for relative, content in {
        "app/main.py": "print('hi')\n",
        "frontend/src/App.tsx": "export {};\n",
        "frontend/node_modules/react/index.js": "module.exports = {};\n",
        "frontend/dist/app.js": "built\n",
        ".env": "SECRET_KEY=real\n",
        ".git": "gitdir: elsewhere\n",
    }.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    assert set(selfcheck.read_tree(tmp_path)) == {"app/main.py", "frontend/src/App.tsx"}


def test_the_message_says_what_how_and_where() -> None:
    text = selfcheck.message(selfcheck.task_findings(CARD, CHANGED, "backend_dev"))
    assert text.startswith("Before this task is done")
    assert "call task.report again" in text
    assert "1. Security, Check xss (failing): Detail of xss" in text
    assert "   Fix: Fix xss" in text
    assert "   Where: app/old.py:5" in text
    assert "2. Code quality, Check file_size (to improve)" in text


@pytest.mark.parametrize(
    ("description", "prompt", "expected"),
    [
        ("A REST API for notes, consumed by our mobile app.", None, True),
        ("Notes service", "Build it API-only, no frontend.", True),
        ("A headless content service", None, True),
        ("A learning platform where students sign in and take quizzes.", None, False),
        ("An API and an admin dashboard for orders.", None, False),
        ("Task board for small teams", None, False),  # a product people use: screens
        (None, None, False),
    ],
)
def test_a_request_is_api_only_when_it_says_so_or_names_no_screen(
    description: str | None, prompt: str | None, expected: bool
) -> None:
    assert api_only(description, prompt) is expected
