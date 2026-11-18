"""The impact of a plan on existing code (15 §17): what its tasks' owned paths reach in the code
index, the files that import them, the tests that cover them, and the risk with its reasons."""

from __future__ import annotations

from aifp.indexing.impact import IndexedFile, compute

FILES = [
    IndexedFile("app/main.py", False),
    IndexedFile("app/notes.py", False),
    IndexedFile("app/auth/deps.py", False),
    IndexedFile("app/reports.py", False),
    IndexedFile("tests/test_notes.py", True),
    IndexedFile("tests/test_auth.py", True),
]
IMPORTS = [
    ("app/main.py", "app/notes.py"),
    ("app/reports.py", "app/notes.py"),
    ("tests/test_notes.py", "app/notes.py"),
    ("tests/test_auth.py", "app/auth/deps.py"),
    ("app/notes.py", "app/auth/deps.py"),
]


def test_a_plan_reaches_the_files_it_owns_their_importers_and_their_tests() -> None:
    tasks = [
        {"key": "impact", "task_type": "impact_analysis",
         "owned_paths": ["docs/architecture/impact-modernization.md"]},
        {"key": "refactor-notes", "task_type": "implement_backend",
         "owned_paths": ["app/notes.py", "app/notes/**"]},
        {"key": "notes-tests", "task_type": "generate_tests",
         "owned_paths": ["tests/test_notes*.py"]},
    ]  # fmt: skip
    impact = compute(FILES, IMPORTS, tasks)
    assert impact["existing"] == ["app/notes.py", "tests/test_notes.py"]
    # Globs that cover no file yet are where the run adds files.
    assert impact["new_places"] == ["docs/architecture/impact-modernization.md", "app/notes/**"]
    assert impact["dependents"] == ["app/main.py", "app/reports.py"]
    assert impact["tests"] == ["tests/test_notes.py"]
    assert (impact["database"], impact["sensitive"]) == (False, [])
    assert impact["risk"] == {"level": "low", "factors": []}
    assert impact["by_task"] == [
        {"task": "impact", "existing": 0, "new": ["docs/architecture/impact-modernization.md"]},
        {"task": "refactor-notes", "existing": 1, "new": ["app/notes/**"]},
        {"task": "notes-tests", "existing": 1, "new": []},
    ]


def test_risk_rises_with_auth_code_migrations_and_no_tests() -> None:
    tasks = [
        {"key": "auth", "task_type": "implement_backend", "owned_paths": ["app/auth/**"]},
        {"key": "index", "task_type": "implement_db_migration",
         "owned_paths": ["migrations/versions/**"]},
    ]  # fmt: skip
    # No test of its own: the notes tests still reach the auth code through app/notes.py.
    files = [f for f in FILES if f.path != "tests/test_auth.py"]
    imports = [edge for edge in IMPORTS if edge[0] != "tests/test_auth.py"]
    impact = compute(files, imports, tasks)
    assert impact["existing"] == ["app/auth/deps.py"]
    assert impact["sensitive"] == ["app/auth/deps.py"]
    assert impact["dependents"] == ["app/notes.py"]
    assert impact["tests"] == ["tests/test_notes.py"]
    assert impact["database"] is True
    assert impact["risk"] == {
        "level": "medium",
        "factors": [
            "changes the database migrations",
            "touches authentication, permission or payment code",
        ],
    }
    # Without that path the code is untested too, and the plan is high risk.
    untested = [edge for edge in imports if edge[0] != "tests/test_notes.py"]
    risk = compute(files, untested, tasks)["risk"]
    assert (risk["level"], risk["factors"][-1]) == ("high", "no test covers the changed files")


def test_authors_are_not_authentication() -> None:
    files = [IndexedFile("app/authors.py", False), IndexedFile("tests/test_authors.py", True)]
    impact = compute(files, [("tests/test_authors.py", "app/authors.py")],
                     [{"key": "a", "task_type": "implement_backend",
                       "owned_paths": ["app/authors.py"]}])  # fmt: skip
    assert impact["sensitive"] == []
    assert impact["risk"]["level"] == "low"
