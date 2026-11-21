"""Starter kits (``platform/kits/<key>/``): the working foundation a new application starts from.

A kit is what a team's boilerplate is: authentication, users and roles, the database and its
migrations, the layout shell and the design system, tests and the deployment files, already
working together. The platform copies it into a new project as the plan's first task (no model
call: no tokens, nothing left to chance), the usual gates check it, and the feature tasks build
on its conventions (modules and screens register themselves, so parallel tasks never edit a
shared file).

:func:`render` fills the kit's placeholders (``__APP_NAME__`` and the rest, listed in each
kit's ``kit.yaml``) from :class:`Variables`. :func:`select` keeps one part of a kit (``PARTS``)
for an application that takes only that part.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

KITS_ROOT = Path(__file__).resolve().parents[3] / "kits"  # platform/kits
MANIFEST = "kit.yaml"
SKIPPED_PARTS = frozenset({"__pycache__", "node_modules", ".pytest_cache", "dist", ".venv"})
DEFAULT_ROLES = ("admin", "member")
MAX_ROLES = 8
# What the sign-in page says beside the form when the product names nothing better.
DEFAULT_HIGHLIGHTS = (
    "Secure sign-in with roles and permissions",
    "Works on desktop, tablet and phone",
    "Clear dashboards and reports",
)
MAX_HIGHLIGHTS = 3
FASTAPI_REACT = "fastapi-react"


@dataclass(frozen=True, slots=True)
class Part:
    """Some of a kit's files: those under ``include`` (path prefixes), minus ``exclude``."""

    include: tuple[str, ...]
    exclude: tuple[str, ...]


# ``frontend``: the React app's design system for an application whose backend is not the kit's
# (a migration ports another stack's API to FastAPI): the build setup, the components and their
# tests, the styles, the sign-in layout and the theme helpers. Left out is what is wired to the
# kit's own API: its client, the session context and the pages that use it, the account and admin
# features, the app shell that shows them, the entry point and routes, the test helpers that log
# in through it, the style gallery and the frontend's own container files.
PARTS: dict[str, Part] = {
    "frontend": Part(
        include=("frontend/",),
        exclude=(
            "frontend/src/api/",
            "frontend/src/auth/AuthContext.tsx",
            "frontend/src/auth/LoginPage.tsx",
            "frontend/src/auth/LoginPage.test.tsx",
            "frontend/src/auth/RegisterPage.tsx",
            "frontend/src/auth/RequireAuth.tsx",
            "frontend/src/auth/AuthLayout.test.tsx",
            "frontend/src/features/",
            "frontend/src/app/feature.ts",
            "frontend/src/app/features.ts",
            "frontend/src/app/features.test.ts",
            "frontend/src/layout/",
            "frontend/src/App.tsx",
            "frontend/src/main.tsx",
            "frontend/src/test/",
            "frontend/src/gallery/",
            "frontend/gallery.html",
            "frontend/Dockerfile",
            "frontend/nginx.conf",
            "frontend/.dockerignore",
        ),
    ),
}


@dataclass(frozen=True, slots=True)
class Kit:
    key: str
    version: int
    name: str
    provides: str
    root: Path


@dataclass(frozen=True, slots=True)
class Variables:
    app_name: str
    app_slug: str
    tagline: str
    roles: tuple[str, ...]  # admin first
    logo_path: str = "/logo.svg"  # under frontend/public (aifp.brand.look writes the logo)
    default_mode: str = "system"  # light, dark or system: the theme's default appearance
    highlights: tuple[str, ...] = DEFAULT_HIGHLIGHTS  # the sign-in page's lines

    @property
    def default_role(self) -> str:
        """The role a person who signs up gets: the last one, as roles are listed from the most
        to the least privileged (admin, instructor, student)."""
        return self.roles[-1]

    def replacements(self) -> dict[str, str]:
        quoted = ", ".join(f'"{r}"' for r in self.roles)
        return {
            "__APP_NAME__": self.app_name,
            "__APP_SLUG__": self.app_slug,
            "__APP_TAGLINE__": self.tagline,
            "__ROLES_PY__": f"({quoted},)" if len(self.roles) == 1 else f"({quoted})",
            "__ROLES_TS__": "[" + ", ".join(f"'{r}'" for r in self.roles) + "]",
            "__DEFAULT_ROLE__": self.default_role,
            "__APP_LOGO__": self.logo_path,
            "__DEFAULT_MODE__": self.default_mode,
            "__APP_HIGHLIGHTS__": "[" + ", ".join(f"'{h}'" for h in self.highlights) + "]",
        }


def load(key: str, root: Path = KITS_ROOT) -> Kit | None:
    """The kit called ``key``, or None when the platform has no such kit."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", key):
        return None
    folder = root / key
    manifest = folder / MANIFEST
    if not manifest.is_file():
        return None
    data: dict[str, Any] = yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
    return Kit(
        key=key,
        version=int(data.get("version") or 1),
        name=str(data.get("name") or key),
        provides=str(data.get("provides") or "").strip(),
        root=folder,
    )


def for_stack(stack: Mapping[str, Any] | None, *, screens: bool = False) -> str | None:
    """The kit for a project's chosen technology: FastAPI with React and PostgreSQL (the
    platform's default stack), or nothing (the planner scaffolds from scratch, as before). A
    stack that names no frontend gets the kit only when the product has ``screens`` (a release
    of an approved scope): a backend-only service never gets a React app it did not ask for."""

    def name(layer: str, field: str) -> str | None:
        entry = (stack or {}).get(layer)
        if not isinstance(entry, Mapping):
            return None
        value = entry.get(field)
        return str(value).lower() if value else None

    backend = name("backend", "framework")
    frontend = name("frontend", "framework")
    database = name("database", "engine")
    if backend not in (None, "fastapi"):
        return None
    if frontend != "react" and not (frontend is None and screens):
        return None
    if database not in (None, "postgresql", "postgres"):
        return None
    return FASTAPI_REACT


def _line(value: object, limit: int) -> str:
    """One line of plain text, safe in TOML, HTML and code strings."""
    text = " ".join(str(value or "").split())
    return re.sub(r"[\"'<>\\`$]", "", text)[:limit].strip()


def _slug(value: str, separator: str, limit: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", separator, value.lower()).strip(separator)
    return slug[:limit].strip(separator)


def variables(
    name: str,
    tagline: object = "",
    roles: Iterable[object] = (),
    *,
    logo_path: str = "/logo.svg",
    default_mode: str = "system",
    highlights: Iterable[object] = (),
) -> Variables:
    """The kit's values for a project: its name, a slug, one line about it, its roles in
    snake_case with ``admin`` first (a role whose name says admin is the admin role), where its
    logo is, which appearance it starts in and what its sign-in page says beside the form."""
    if not re.fullmatch(r"/logo\.(svg|png|jpg|webp)", logo_path):
        logo_path = "/logo.svg"
    if default_mode not in ("light", "dark", "system"):
        default_mode = "system"
    lines = tuple(line for line in (_line(h, 60) for h in highlights) if line)[:MAX_HIGHLIGHTS]
    app_name = _line(name, 80) or "Application"
    found: list[str] = ["admin"]
    for role in roles:
        key = _slug(str(role), "_", 40)
        if key and "admin" not in key and key not in found and key[0].isalpha():
            found.append(key)
    if len(found) == 1:
        found = list(DEFAULT_ROLES)
    return Variables(
        app_name=app_name,
        app_slug=_slug(app_name, "-", 40) or "app",
        tagline=_line(tagline, 200) or app_name,
        roles=tuple(found[:MAX_ROLES]),
        logo_path=logo_path,
        default_mode=default_mode,
        highlights=lines or DEFAULT_HIGHLIGHTS,
    )


def render(kit: Kit, values: Variables) -> dict[str, bytes]:
    """The kit's files (``kit.yaml`` aside) by POSIX path, placeholders filled in text files."""
    swaps = values.replacements()
    files: dict[str, bytes] = {}
    for path in sorted(kit.root.rglob("*")):
        if not path.is_file() or SKIPPED_PARTS & set(path.parts):
            continue
        relative = path.relative_to(kit.root).as_posix()
        if relative == MANIFEST:
            continue
        data = path.read_bytes()
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            files[relative] = data  # binary (an icon): as it is
            continue
        for placeholder, value in swaps.items():
            content = content.replace(placeholder, value)
        files[relative] = content.encode("utf-8")
    return files


def select(files: Mapping[str, bytes], part: str | None) -> dict[str, bytes] | None:
    """The rendered ``files`` of one part of the kit (all of them when ``part`` is None); None
    when the platform has no such part."""
    if part is None:
        return dict(files)
    chosen = PARTS.get(part)
    if chosen is None:
        return None
    return {
        path: data
        for path, data in files.items()
        if path.startswith(chosen.include) and not path.startswith(chosen.exclude)
    }


def write(target: Path, files: Mapping[str, bytes]) -> list[str]:
    """Write the rendered files under ``target``; returns their paths. Files that already exist
    are left alone (a project that already has them keeps its own)."""
    written: list[str] = []
    for relative, data in files.items():
        destination = target / relative
        if destination.exists():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        written.append(relative)
    return sorted(written)
