"""Technology adapters (08 Part E): how the engine builds, tests and starts a stack without
knowing it. ``detect`` picks the adapter for a worktree; gates ask it for fixed commands."""

from __future__ import annotations

from pathlib import Path

from aifp.adapters.base import TechnologyAdapter
from aifp.adapters.fastapi import FastAPIAdapter

ADAPTERS: tuple[TechnologyAdapter, ...] = (FastAPIAdapter(),)


def detect(root: Path) -> TechnologyAdapter | None:
    """The first adapter whose detection matches the worktree (08 §E2)."""
    return next((a for a in ADAPTERS if a.detect(root)), None)


def exec_commands(root: Path) -> frozenset[str]:
    """The detected adapter's exec allowlist; every adapter's before a stack exists (scaffold)."""
    adapter = detect(root)
    if adapter is not None:
        return adapter.exec_commands
    return frozenset().union(*(a.exec_commands for a in ADAPTERS))
