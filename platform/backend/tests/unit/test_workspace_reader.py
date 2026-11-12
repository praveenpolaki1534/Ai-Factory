"""Read-only repository views for the file endpoints (13 §2.15): path hygiene, tree listings,
path search, and where the api may read workspaces at all."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from aifp.core.settings import Environment, Settings
from aifp.workspace.reader import (
    InvalidPathError,
    clean_path,
    is_binary,
    is_sha,
    listing,
    search_paths,
)
from aifp.workspace.service import TreeFile

TREE = [
    TreeFile("README.md", "b1", 10),
    TreeFile("app/__init__.py", "b2", 0),
    TreeFile("app/main.py", "b3", 120),
    TreeFile("app/orders/routes.py", "b4", 300),
    TreeFile("app/orders/models/order.py", "b5", 80),
    TreeFile("tests/test_main.py", "b6", 60),
]


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        (None, ""),
        ("", ""),
        (".", ""),
        ("app", "app"),
        ("app/", "app"),
        ("app/orders/x.py", "app/orders/x.py"),
    ],
)
def test_paths_are_normalised(raw: str | None, clean: str) -> None:
    assert clean_path(raw) == clean


@pytest.mark.parametrize(
    "raw",
    ["/etc/passwd", "../secrets", "app/../../x", "app\\main.py", "a\0b", ".git/config", "app/./x"],
)
def test_paths_that_leave_the_repository_are_refused(raw: str) -> None:
    with pytest.raises(InvalidPathError):
        clean_path(raw)


def test_the_root_lists_directories_first_one_level_deep() -> None:
    root = listing(TREE, "", 1)
    assert [(e.path, e.type) for e in root.entries] == [
        ("app", "dir"),
        ("tests", "dir"),
        ("README.md", "file"),
    ]
    assert (root.found, root.truncated) == (True, False)
    assert root.entries[2].size == 10


def test_a_directory_lists_its_children_to_the_asked_depth() -> None:
    one = listing(TREE, "app", 1)
    assert [(e.path, e.type) for e in one.entries] == [
        ("app/orders", "dir"),
        ("app/__init__.py", "file"),
        ("app/main.py", "file"),
    ]
    two = [e.path for e in listing(TREE, "app", 2).entries]
    assert "app/orders/models" in two
    assert "app/orders/routes.py" in two
    assert "app/orders/models/order.py" not in two  # three levels down
    assert not listing(TREE, "nope", 1).found
    assert not listing(TREE, "app/main.py", 1).found  # a file is not a directory
    assert not listing(TREE, "ap", 1).found  # a prefix of a name is not a directory


def test_path_search_is_case_insensitive_and_limited() -> None:
    hits, more = search_paths(TREE, "MAIN", "", 10)
    assert [h.path for h in hits] == ["app/main.py", "tests/test_main.py"]
    assert not more
    scoped, _ = search_paths(TREE, "main", "app", 10)
    assert [h.path for h in scoped] == ["app/main.py"]
    first, cut = search_paths(TREE, "py", "", 2)
    assert (len(first), cut) == (2, True)


def test_refs_and_binary_detection() -> None:
    assert is_sha("a" * 40)
    assert not is_sha("A" * 40)
    assert not is_sha("main")
    assert is_binary(b"\x89PNG\x00\x00")
    assert not is_binary("café\n".encode())


def settings(**values: object) -> Settings:
    return Settings(
        database_url=SecretStr("postgresql+asyncpg://u:p@127.0.0.1:1/x"),
        session_secret=SecretStr("unit-test-only-not-a-real-secret-0000000"),
        **values,  # type: ignore[arg-type]
    )


def test_the_api_reads_workspaces_only_in_development() -> None:
    assert settings().api_reads_workspaces  # local by default
    assert settings(env=Environment.CI).api_reads_workspaces
    assert not settings(api_workspace_access="none").api_reads_workspaces
    assert settings(api_workspace_access="none").api_workspace_mode == "none"
    # Elsewhere the api has no workspace volume: a worker reads for it.
    staging = settings(env=Environment.STAGING, cookie_secure=True)
    assert (staging.api_reads_workspaces, staging.api_workspace_mode) == (False, "worker")
    assert settings(api_workspace_access="worker").api_workspace_mode == "worker"
    with pytest.raises(ValidationError, match="AIFP_API_WORKSPACE_ACCESS=local is not allowed"):
        settings(env=Environment.STAGING, cookie_secure=True, api_workspace_access="local")
