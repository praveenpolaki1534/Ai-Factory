"""Dependencies come from the package registry only (G-20): what an attempt adds to a manifest
is read before anything is installed, and what an install brings in new is kept."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

from aifp.adapters import Stack, manifests
from aifp.adapters.manifests import (
    new_packages,
    plausible_name,
    refused_request,
    refused_sources,
)
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.sandbox.service import SandboxRef, SandboxService
from aifp.tools.exec_tools import ExecAccess


def package(deps: dict[str, str], **more: Any) -> str:
    return json.dumps({"name": "app", "dependencies": deps, **more}, indent=2)


def entries(found: list[manifests.Refusal]) -> list[str]:
    return [r.entry for r in found]


# --- npm ----------------------------------------------------------------------------------------


def test_npm_entries_that_are_not_registry_versions_are_refused() -> None:
    text = package(
        {
            "react": "^18.3.1",
            "left-pad": "latest",
            "aliased": "npm:lodash@^4.17.21",
            "shared": "workspace:*",
            "from-url": "https://example.test/pkg-1.0.0.tgz",
            "from-git": "git+https://example.test/org/pkg.git#v1",
            "from-ssh": "git@example.test:org/pkg.git",
            "from-github": "github:org/pkg",
            "shorthand": "org/pkg#main",
            "from-file": "file:../local-pkg",
            "linked": "link:./vendor/pkg",
            "relative": "./vendor/pkg",
        },
        devDependencies={"@types/node": "^22.9.0", "Bad Name": "1.0.0"},
        overrides={"minimist": "https://example.test/minimist.tgz"},
    )
    assert entries(refused_sources("frontend/package.json", text, None)) == [
        "Bad Name",
        "from-file",
        "from-git",
        "from-github",
        "from-ssh",
        "from-url",
        "linked",
        "minimist",
        "relative",
        "shorthand",
    ]
    assert refused_sources("frontend/package.json", package({"react": "^18.3.1"}), None) == []


def test_only_what_the_attempt_added_or_changed_is_judged() -> None:
    # An imported application had a git dependency: it is not this attempt's.
    before = package({"legacy": "git+https://example.test/legacy.git", "react": "^18.3.1"})
    kept = package({"legacy": "git+https://example.test/legacy.git", "react": "^19.0.0"})
    assert refused_sources("package.json", kept, before) == []
    moved = package({"legacy": "git+https://example.test/elsewhere.git", "react": "^18.3.1"})
    assert entries(refused_sources("package.json", moved, before)) == ["legacy"]
    added = package({"legacy": "git+https://example.test/legacy.git", "x": "file:../x"})
    assert entries(refused_sources("package.json", added, before)) == ["x"]


def test_a_lockfile_resolved_outside_the_registry_is_refused() -> None:
    lock = json.dumps(
        {
            "packages": {
                "node_modules/react": {
                    "version": "18.3.1",
                    "resolved": "https://registry.npmjs.org/react/-/react-18.3.1.tgz",
                },
                "node_modules/evil": {
                    "version": "1.0.0",
                    "resolved": "https://example.test/evil-1.0.0.tgz",
                },
                "packages/shared": {"version": "0.1.0"},
            }
        }
    )
    assert entries(refused_sources("frontend/package-lock.json", lock, None)) == [
        "https://example.test/evil-1.0.0.tgz"
    ]
    assert refused_sources("frontend/package-lock.json", lock, lock) == []


def test_names_the_registries_accept() -> None:
    for name in ("react", "@tanstack/react-query", "left-pad", "lodash.debounce", "x_y"):
        assert plausible_name("npm", name), name
    for name in ("React", "../etc", "a b", "@scope", "https://x", "", "a" * 215, ".hidden"):
        assert not plausible_name("npm", name), name
    for name in ("fastapi", "SQLAlchemy", "ruamel.yaml", "typing_extensions", "a"):
        assert plausible_name("pip", name), name
    for name in ("-e", "pkg/", "a b", "pkg;", "", "_private"):
        assert not plausible_name("pip", name), name


# --- pip ----------------------------------------------------------------------------------------


def test_requirements_lines_that_are_not_registry_packages_are_refused() -> None:
    text = """# web
fastapi>=0.110
uvicorn[standard]>=0.29  # server
psycopg[binary]>=3.1 ; python_version >= "3.11"
-r base.txt
-c constraints.txt
--pre
bcrypt==4.1.3 --hash=sha256:abc
git+https://example.test/org/pkg.git@v1#egg=pkg
https://example.test/pkg-1.0-py3-none-any.whl
pkg @ https://example.test/pkg-1.0.tar.gz
-e ./vendor/pkg
--editable=git+https://example.test/x.git
./vendor/other
--index-url https://example.test/simple
--extra-index-url=https://example.test/simple
--find-links ./wheels
--trusted-host example.test
"""
    refused = refused_sources("backend/requirements.txt", text, None)
    assert entries(refused) == sorted(
        [
            "git+https://example.test/org/pkg.git@v1#egg=pkg",
            "https://example.test/pkg-1.0-py3-none-any.whl",
            "pkg @ https://example.test/pkg-1.0.tar.gz",
            "-e ./vendor/pkg",
            "--editable=git+https://example.test/x.git",
            "./vendor/other",
            "--index-url https://example.test/simple",
            "--extra-index-url=https://example.test/simple",
            "--find-links ./wheels",
            "--trusted-host example.test",
        ]
    )
    # The same lines that were there before the attempt are not its doing.
    assert refused_sources("backend/requirements.txt", text, text) == []
    assert refused_sources("backend/requirements.txt", text + "requests>=2.32\n", text) == []


def test_the_starter_kits_manifests_are_all_registry_packages() -> None:
    kit = Path(__file__).resolve().parents[3] / "kits" / "fastapi-react"
    for relative in ("requirements.txt", "pyproject.toml", "frontend/package.json"):
        text = (kit / relative).read_text(encoding="utf-8")
        assert refused_sources(relative, text, None) == [], relative
    names = {
        p["name"]
        for p in new_packages("requirements.txt", (kit / "requirements.txt").read_text(), None)
    }
    assert {"fastapi", "sqlalchemy", "bcrypt"} <= names


def test_pyproject_sources_outside_the_index_are_refused() -> None:
    text = """
[project]
name = "app"
dependencies = [
  "fastapi>=0.115",
  "pkg @ git+https://example.test/org/pkg.git",
  "local @ file:///srv/local",
]

[tool.poetry.dependencies]
python = "^3.12"
celery = "^5.4"
forked = { git = "https://example.test/forked.git", rev = "main" }
vendored = { path = "../vendored" }

[tool.uv.sources]
fastapi = { git = "https://example.test/fastapi.git" }

[[tool.uv.index]]
url = "https://example.test/simple"
"""
    refused = refused_sources("backend/pyproject.toml", text, None)
    assert len(refused) == 6
    reasons = " ".join(r.reason for r in refused)
    assert "direct reference" in reasons or "URL or repository" in reasons
    assert "another package index" in reasons
    assert "source override" in reasons
    clean = '[project]\nname = "app"\ndependencies = ["fastapi>=0.115", "pydantic>=2.7"]\n'
    assert refused_sources("backend/pyproject.toml", clean, None) == []
    assert refused_sources("backend/pyproject.toml", text, text) == []


# --- the report's requests, and the record -------------------------------------------------------


def test_a_reports_dependency_requests_name_registry_packages() -> None:
    assert refused_request("npm", "date-fns", "^4.1.0") is None
    assert refused_request("pypi", "httpx", ">=0.27") is None
    assert refused_request("npm", "date-fns", "git+https://example.test/x.git") is not None
    assert refused_request("npm", "../x", "1.0.0") is not None
    assert refused_request("pypi", "pkg", "@ https://example.test/pkg.whl") is not None
    assert refused_request("pypi", "bad name", ">=1") is not None
    assert refused_request("maven", "org.x:lib", "1.0") is None  # not judged here


def test_the_packages_a_manifest_names_that_the_base_did_not() -> None:
    before = package({"react": "^18.3.1"})
    now = package({"react": "^19.0.0", "date-fns": "^4.1.0"}, devDependencies={"vitest": "^2.1.5"})
    assert new_packages("frontend/package.json", now, before) == [
        {"ecosystem": "npm", "name": "date-fns", "version": "^4.1.0"},
        {"ecosystem": "npm", "name": "vitest", "version": "^2.1.5"},
    ]
    assert [p["name"] for p in new_packages("frontend/package.json", now, None)] == [
        "date-fns",
        "react",
        "vitest",
    ]
    assert new_packages("README.md", "x", None) == []


def test_the_message_names_each_entry_and_what_to_write_instead() -> None:
    refused = refused_sources("package.json", package({"x": "file:../x"}), None)
    text = manifests.message(refused)
    assert "package.json: x:" in text
    assert "registry" in text


# --- before the platform installs ----------------------------------------------------------------


class Sandboxes:
    """The sandbox service's half of an install: records the commands and the reports."""

    def __init__(self) -> None:
        self.client = SimpleNamespace(egress=True)
        self.commands: list[list[str]] = []
        self.reports: list[dict[str, Any]] = []

    async def exec(self, ref: SandboxRef, argv: list[str], **kwargs: Any) -> tuple[Any, Any]:
        self.commands.append(argv)
        result = SimpleNamespace(status="exited", exit_code=0, output_tail="", duration_ms=1)
        return uuid4(), result

    async def add_report(self, ref: SandboxRef, exec_id: Any, report: dict[str, Any]) -> None:
        self.reports.append(report)


def access(root: Path, base: dict[str, str], sandboxes: Sandboxes) -> ExecAccess:
    async def base_text(path: str) -> str | None:
        return base.get(path)

    return ExecAccess(
        sandboxes=cast(SandboxService, sandboxes),
        store=None,
        organization_id=uuid4(),
        project_id=uuid4(),
        run_id=None,
        task_id=None,
        agent_execution_id=None,
        workdir=root,
        base_text=base_text,
    )


FRONTEND = {"react": "^18.3.1", "vite": "^5.4.11"}


async def test_an_install_is_refused_when_the_attempt_added_a_source_outside_the_registry(
    tmp_path: Path,
) -> None:
    (tmp_path / "package.json").write_text(package({**FRONTEND, "x": "git+https://example.test/x"}))
    sandboxes = Sandboxes()
    acc = access(tmp_path, {"package.json": package(FRONTEND)}, sandboxes)
    assert isinstance(acc.stacks()[0].adapter, ReactViteAdapter)
    [failed] = await acc.ensure_dependencies(cast(SandboxRef, None))
    assert failed["status"] == "refused"
    assert failed["refused"] == [
        {
            "path": "package.json",
            "entry": "x",
            "reason": "`git+https://example.test/x` is not a registry version (a URL, git or path)",
        }
    ]
    assert "registry" in failed["output"]
    assert sandboxes.commands == []  # npm never ran
    # Not asked again until the manifest changes; once it names the registry, it installs.
    assert await acc.ensure_dependencies(cast(SandboxRef, None)) == []
    assert sandboxes.commands == []
    (tmp_path / "package.json").write_text(package({**FRONTEND, "x": "^1.0.0"}))
    assert await acc.ensure_dependencies(cast(SandboxRef, None)) == []
    assert len(sandboxes.commands) == 1
    # What the install brought in new is kept on its evidence row.
    assert sandboxes.reports == [
        {
            "kind": "new_dependencies",
            "packages": [{"ecosystem": "npm", "name": "x", "version": "^1.0.0"}],
        }
    ]


async def test_what_the_project_already_had_is_installed_as_before(tmp_path: Path) -> None:
    legacy = package({**FRONTEND, "legacy": "git+https://example.test/legacy.git"})
    (tmp_path / "package.json").write_text(legacy)
    sandboxes = Sandboxes()
    acc = access(tmp_path, {"package.json": legacy}, sandboxes)
    assert await acc.ensure_dependencies(cast(SandboxRef, None)) == []
    assert len(sandboxes.commands) == 1
    assert sandboxes.reports == []  # nothing new
    # In a frontend directory the manifest is compared with the same path at the base.
    web = tmp_path / "sub"
    (web / "frontend").mkdir(parents=True)
    (web / "frontend" / "package.json").write_text(package({**FRONTEND, "x": "file:../x"}))
    nested = access(web, {}, Sandboxes())
    stack = Stack(ReactViteAdapter(), "frontend")
    refused, new = await nested.manifest_changes(stack)
    assert [(r.path, r.entry) for r in refused] == [("frontend/package.json", "x")]
    assert {p["name"] for p in new} == {"react", "vite", "x"}
