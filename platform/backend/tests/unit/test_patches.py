"""Structured diffs from ``git diff`` text (13 §2.15): statuses, counts, hunks and limits."""

from __future__ import annotations

from aifp.workspace.patches import parse

DIFF = """\
diff --git a/app/items.py b/app/items.py
new file mode 100644
index 0000000..3b18e51
--- /dev/null
+++ b/app/items.py
@@ -0,0 +1,2 @@
+ITEMS: list[str] = []
+print(ITEMS)
diff --git a/app/main.py b/app/main.py
index 1111111..2222222 100644
--- a/app/main.py
+++ b/app/main.py
@@ -1,3 +1,3 @@ def app():
 import os
-DEBUG = True
+DEBUG = False
 run()
@@ -10 +10,2 @@
-x = 1
+x = 2
+y = 3
\\ No newline at end of file
diff --git a/old.txt b/old.txt
deleted file mode 100644
index 3333333..0000000
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye
diff --git a/docs/a.md b/docs/b.md
similarity index 90%
rename from docs/a.md
rename to docs/b.md
index 4444444..5555555 100644
--- a/docs/a.md
+++ b/docs/b.md
@@ -1 +1 @@
-# A
+# B
diff --git a/logo.png b/logo.png
new file mode 100644
index 0000000..6666666
Binary files /dev/null and b/logo.png differ
diff --git "a/caf\\303\\251.txt" "b/caf\\303\\251.txt"
new file mode 100644
index 0000000..7777777
--- /dev/null
+++ "b/caf\\303\\251.txt"
@@ -0,0 +1 @@
+ok
"""


def test_statuses_counts_and_hunks() -> None:
    diff = parse(DIFF)
    by_path = {f.path: f for f in diff.files}
    assert list(by_path) == ["app/items.py", "app/main.py", "old.txt", "docs/b.md", "logo.png",
                             "café.txt"]  # fmt: skip
    assert {p: f.status for p, f in by_path.items()} == {
        "app/items.py": "added", "app/main.py": "modified", "old.txt": "deleted",
        "docs/b.md": "renamed", "logo.png": "added", "café.txt": "added",
    }  # fmt: skip
    assert by_path["docs/b.md"].old_path == "docs/a.md"
    assert by_path["app/main.py"].old_path is None
    assert by_path["logo.png"].binary
    assert not by_path["logo.png"].hunks
    main = by_path["app/main.py"]
    assert (main.additions, main.deletions) == (3, 2)
    first, second = main.hunks
    assert (first.old_start, first.old_lines, first.new_start, first.new_lines) == (1, 3, 1, 3)
    assert [(line.op, line.text) for line in first.lines] == [
        (" ", "import os"), ("-", "DEBUG = True"), ("+", "DEBUG = False"), (" ", "run()"),
    ]  # fmt: skip
    assert (second.old_start, second.old_lines, second.new_lines) == (10, 1, 2)
    assert len(second.lines) == 3  # the "no newline" marker is not a line
    assert (diff.files_changed, diff.insertions, diff.deletions) == (6, 7, 4)
    assert not diff.truncated


def test_one_path_either_side_of_a_rename() -> None:
    assert [f.path for f in parse(DIFF, path="docs/a.md").files] == ["docs/b.md"]
    assert [f.path for f in parse(DIFF, path="app/main.py").files] == ["app/main.py"]
    assert parse(DIFF, path="nope.py").files == []


def test_limits_and_cut_off_input() -> None:
    limited = parse(DIFF, max_files=2)
    assert [f.path for f in limited.files] == ["app/items.py", "app/main.py"]
    assert (limited.files_changed, limited.truncated) == (6, True)
    cut = parse(DIFF[: DIFF.index("diff --git a/old.txt") + 40], cut=True)
    assert [f.path for f in cut.files] == ["app/items.py", "app/main.py", "old.txt"]
    assert cut.truncated
    assert parse("").files == []
