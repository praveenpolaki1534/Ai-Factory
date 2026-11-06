"""Agent command policy (09 SC-39), the adapter allowlist and exec output clipping (04 §8.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aifp.adapters import exec_commands
from aifp.sandbox.policy import CommandDeniedError, check
from aifp.tools.exec_tools import HEAD_BYTES, TAIL_BYTES, clip

PYTHON = frozenset({"python", "python3", "pytest", "alembic", "ruff", "mypy"})


@pytest.mark.parametrize(
    "argv",
    [
        ["pytest", "-q", "tests"],
        ["python", "-m", "pytest", "-q", "-k", "items and not slow"],
        ["python", "scripts/seed.py", "--count", "3"],
        ["pytest", "tests/test_auth.py"],  # a path naming a credential topic is not a credential
        ["alembic", "upgrade", "head"],
        ["python", "-m", "compileall", "-q", "app"],
        ["ruff", "check", "app;rm"],  # no shell: metacharacters are inert
    ],
)
def test_allowed(argv: list[str]) -> None:
    check(argv, PYTHON)


@pytest.mark.parametrize(
    ("argv", "reason"),
    [
        ([], "1-64 arguments"),
        (["pytest", *["x"] * 64], "1-64 arguments"),
        (["pytest", "a\x00b"], "printable"),
        (["pytest", ""], "printable"),
        (["/usr/bin/python", "x.py"], "bare command"),
        (["bash", "-lc", "pytest"], "not an allowed command"),
        (["node", "app.js"], "not an allowed command"),
        (["python", "-c", "print(1)"], "inline code"),
        (["python", "--command=x"], "inline code"),
        (["python", "fetch.py", "https://example.com"], "URLs"),
        (["pytest", "--token=abc"], "credential-like"),
        (["python", "app.py", "DB_PASSWORD=x"], "credential-like"),
        (["alembic", "-x", "--api-key", "k"], "credential-like"),
        (["pytest", "-p", "no:cacheprovider"], "credential-like"),  # ported -u/-p/-P/-H rule
        (["python", "-m", "pip", "install", "requests"], "installs"),
    ],
)
def test_denied(argv: list[str], reason: str) -> None:
    with pytest.raises(CommandDeniedError, match=reason):
        check(argv, PYTHON)


def test_always_denied_beats_an_adapter_allowlist() -> None:
    for program in ("git", "docker", "sudo", "sh", "curl"):
        with pytest.raises(CommandDeniedError, match="not an allowed command"):
            check([program, "status"], PYTHON | {program})
    with pytest.raises(CommandDeniedError, match="installs"):
        check(["pip", "install", "x"], PYTHON | {"pip"})


def test_allowlist_follows_the_detected_stack(tmp_path: Path) -> None:
    assert "pytest" in exec_commands(tmp_path)  # no stack yet: every adapter's commands
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_bytes(b"from fastapi import FastAPI\n")
    assert exec_commands(tmp_path) == PYTHON


def test_clip_keeps_head_and_tail_with_a_marker() -> None:
    small = b"ok\n" * 10
    assert clip(small) == small.decode()
    big = b"H" * HEAD_BYTES + b"M" * 100 + b"T" * TAIL_BYTES
    text = clip(big)
    assert text.startswith("H" * HEAD_BYTES + "\n[truncated: 100 bytes omitted")
    assert text.endswith("T" * TAIL_BYTES)
    assert "M" not in text
