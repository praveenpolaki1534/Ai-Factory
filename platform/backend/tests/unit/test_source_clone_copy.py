"""Copying a Git clone into the project repository (Git import, P5): regular files are copied,
``.git/`` stays out, and an entry the system cannot inspect is skipped like a symbolic link.

Found importing full-stack-fastapi-template on Windows: its ``.agents/skills/`` holds symbolic
links that the clone, run on Linux in the sandbox, wrote into the Windows workspace. Windows
refuses them (WinError 1920) instead of reporting links, and the whole import failed."""

from __future__ import annotations

from pathlib import Path

import pytest

from aifp.sources.service import _copy_clone

UNREADABLE = "fastapi"


def test_an_entry_the_system_refuses_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone, target = tmp_path / "import", tmp_path / "repo"
    (clone / ".git").mkdir(parents=True)
    (clone / ".git" / "HEAD").write_text("ref: refs/heads/master\n")
    (clone / "backend" / "app").mkdir(parents=True)
    (clone / "backend" / "app" / "main.py").write_text("app = None\n")
    (clone / ".agents" / "skills").mkdir(parents=True)
    (clone / ".agents" / "skills" / UNREADABLE).write_text("a link Windows cannot read")
    target.mkdir()

    real = Path.is_symlink

    def is_symlink(self: Path) -> bool:
        if self.name == UNREADABLE:
            raise OSError(22, "The file cannot be accessed by the system")
        return real(self)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    written, skipped = _copy_clone(clone, target)

    assert (written, skipped) == (1, 1)
    assert (target / "backend" / "app" / "main.py").read_text() == "app = None\n"
    assert not (target / ".git").exists()
    assert not (target / ".agents" / "skills" / UNREADABLE).exists()
