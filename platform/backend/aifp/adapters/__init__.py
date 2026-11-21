"""Technology adapters (08 Part E): how the engine builds, tests and starts a stack without
knowing it. Gates ask the adapters for fixed commands.

A project has at most one **backend** stack, at the root of the worktree (:func:`detect`), and
at most one **frontend** stack, at the root or in a conventional directory (:func:`frontend`).
A backend in a subdirectory is not detected yet, except a .NET web project under a solution at
the root (:mod:`aifp.adapters.aspnetcore`): its commands still start at the root.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aifp.adapters.aspnetcore import AspNetCoreAdapter
from aifp.adapters.base import TechnologyAdapter
from aifp.adapters.express import ExpressAdapter
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.flask import FlaskAdapter
from aifp.adapters.laravel import LaravelAdapter
from aifp.adapters.nestjs import NestAdapter
from aifp.adapters.nextjs import NextAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.adapters.spring_boot import SpringBootAdapter
from aifp.workspace.paths import FRONTEND_DIRS

# The first match wins: a NestJS project also depends on express. Laravel's and ASP.NET Core's
# detections are strict (``artisan`` and ``laravel/framework``; a web SDK project file), so they
# go first.
BACKENDS: tuple[TechnologyAdapter, ...] = (
    LaravelAdapter(),
    AspNetCoreAdapter(),
    SpringBootAdapter(),
    FlaskAdapter(),
    FastAPIAdapter(),
    NestAdapter(),
    ExpressAdapter(),
)
FRONTENDS: tuple[TechnologyAdapter, ...] = (ReactViteAdapter(), NextAdapter())
ADAPTERS: tuple[TechnologyAdapter, ...] = (*BACKENDS, *FRONTENDS)


@dataclass(frozen=True, slots=True)
class Stack:
    """An adapter and the directory it applies to, relative to the worktree (``.`` = root)."""

    adapter: TechnologyAdapter
    root: str = "."

    def path(self, workdir: Path) -> Path:
        return workdir if self.root == "." else workdir / self.root


def detect(root: Path) -> TechnologyAdapter | None:
    """The backend adapter whose detection matches the worktree root (08 §E2)."""
    return next((a for a in BACKENDS if a.detect(root)), None)


def frontend(root: Path) -> Stack | None:
    """The frontend stack of the worktree: at the root, else in ``frontend/``, ``web/``…"""
    for directory in FRONTEND_DIRS:
        candidate = root if directory == "." else root / directory
        if not candidate.is_dir():
            continue
        adapter = next((a for a in FRONTENDS if a.detect(candidate)), None)
        if adapter is not None:
            return Stack(adapter, directory)
    return None


def exec_commands(root: Path) -> frozenset[str]:
    """The exec allowlist of the detected stacks; every adapter's before a stack exists."""
    found = [a for a in (detect(root), getattr(frontend(root), "adapter", None)) if a is not None]
    if found:
        return frozenset().union(*(a.exec_commands for a in found))
    return frozenset().union(*(a.exec_commands for a in ADAPTERS))
