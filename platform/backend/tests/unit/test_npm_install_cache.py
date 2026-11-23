"""The npm install through the organisation's dependency cache (``node.NPM_INSTALL``), run with
``sh`` and a stand-in for npm that counts its installs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from aifp.adapters.node import (
    NPM_HARDENED,
    NPM_INSTALL,
    SCRIPT_PACKAGES,
    NodeBackend,
    npm_install,
)
from aifp.adapters.react_vite import ReactViteAdapter

TOOLS = ("sh", "sha256sum", "tar", "mktemp", "find", "xargs")
pytestmark = pytest.mark.skipif(
    any(shutil.which(t) is None for t in TOOLS), reason="needs a POSIX shell and coreutils"
)
# Installs one package and counts the installs in ../installs; fails when ../fail exists.
FAKE_NPM = (
    "[ -e ../fail ] && exit 3; echo x >> ../installs; "
    "mkdir -p node_modules/left-pad && echo 'module.exports = 1' > node_modules/left-pad/index.js"
)


def install(project: Path, *, cache: bool = True) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "npm_config_cache"}
    if cache:
        env["npm_config_cache"] = "../cache/npm"  # relative: GNU tar reads `C:` as a host
    return subprocess.run(
        ["sh", "-c", NPM_INSTALL, "npm-install", "sh", "-c", FAKE_NPM],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def installs(root: Path) -> int:
    counted = root / "installs"
    return len(counted.read_text().splitlines()) if counted.is_file() else 0


def empty(directory: Path) -> None:
    shutil.rmtree(directory)
    directory.mkdir()  # as a sandbox's in-memory node_modules: there, and empty


def test_an_unchanged_manifest_is_restored_without_npm(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    (project / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^1"}}))
    first = install(project)
    assert first.returncode == 0, first.stderr
    assert installs(tmp_path) == 1
    [tree] = (tmp_path / "cache" / "node-trees").glob("*.tar")

    empty(project / "node_modules")
    again = install(project)
    assert again.returncode == 0, again.stderr
    assert "restored from the dependency cache" in again.stdout
    assert installs(tmp_path) == 1  # npm did not run
    assert (project / "node_modules" / "left-pad" / "index.js").is_file()

    # A changed manifest is another tree: npm installs it, and it is kept too.
    (project / "package.json").write_text(json.dumps({"dependencies": {"left-pad": "^2"}}))
    empty(project / "node_modules")
    assert install(project).returncode == 0
    assert installs(tmp_path) == 2
    assert len(list(tree.parent.glob("*.tar"))) == 2
    # A node_modules that is not empty is npm's to update, never unpacked over.
    assert install(project).returncode == 0
    assert installs(tmp_path) == 3


def test_a_failed_install_fails_and_keeps_no_tree(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    (project / "package.json").write_text("{}")
    (tmp_path / "fail").write_text("")
    failed = install(project)
    assert failed.returncode == 3
    assert list((tmp_path / "cache" / "node-trees").glob("*")) == []


def test_a_broken_tree_is_replaced_by_an_install(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    (project / "package.json").write_text("{}")
    assert install(project).returncode == 0
    [tree] = (tmp_path / "cache" / "node-trees").glob("*.tar")
    tree.write_bytes(b"not a tar file")
    empty(project / "node_modules")
    assert install(project).returncode == 0
    assert installs(tmp_path) == 2
    assert (project / "node_modules" / "left-pad" / "index.js").is_file()


def test_without_a_cache_it_is_the_plain_command(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    (project / "package.json").write_text("{}")
    for _ in range(2):
        assert install(project, cache=False).returncode == 0
    assert installs(tmp_path) == 2
    assert not (tmp_path / "cache").exists()


def test_the_node_adapters_install_through_it(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{}")
    plain = ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"]
    assert npm_install(tmp_path) == ["sh", "-c", NPM_INSTALL, "npm-install", *plain]
    assert NodeBackend().install_cmd(tmp_path) == npm_install(tmp_path)
    (tmp_path / "package-lock.json").write_text("{}")
    # A lockfile is installed as it is written: `npm ci`.
    assert npm_install(tmp_path)[4:] == ["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"]


def workspace(tmp_path: Path, patterns: list[str]) -> tuple[Path, Path]:
    """full-stack-fastapi-template's layout: a root naming its workspaces, a frontend member."""
    top = tmp_path / "ws"
    member = top / "frontend"
    member.mkdir(parents=True)
    (top / ".git").mkdir()
    (top / "package.json").write_text(json.dumps({"private": True, "workspaces": patterns}))
    (member / "package.json").write_text(json.dumps({"devDependencies": {"typescript": "^6"}}))
    return top, member


def install_member(member: Path) -> subprocess.CompletedProcess[str]:
    script = npm_install(member)[2]
    env = {k: v for k, v in os.environ.items() if k != "npm_config_cache"}
    env["npm_config_cache"] = "../cache/npm"  # from the workspace root, after its `cd`
    return subprocess.run(
        ["sh", "-c", script, "npm-install", "sh", "-c", FAKE_NPM],
        cwd=member, env=env, capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip


def test_a_workspace_member_installs_and_is_kept_at_the_workspace_root(tmp_path: Path) -> None:
    """Found on full-stack-fastapi-template: npm installs a member's packages at the workspace
    root, but the cache kept the member's own node_modules, so every task after the baseline
    restored a tree without ``tsc``."""
    top, member = workspace(tmp_path, ["frontend", "packages/*"])
    argv = npm_install(member)
    assert argv[4:] == ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"]
    assert argv[2].startswith("\ncd .. || exit 1")
    assert "cat package.json frontend/package.json packages/*/package.json " in argv[2]

    first = install_member(member)
    assert first.returncode == 0, first.stderr
    assert (top / "node_modules" / "left-pad" / "index.js").is_file()  # at the root
    assert installs(tmp_path) == 1
    # A new task's worktree: an empty root node_modules, restored from the cache without npm.
    empty(top / "node_modules")
    again = install_member(member)
    assert again.returncode == 0, again.stderr
    assert "restored from the dependency cache" in again.stdout
    assert (top / "node_modules" / "left-pad" / "index.js").is_file()
    assert installs(tmp_path) == 1
    # A member's changed manifest is another tree.
    (member / "package.json").write_text(json.dumps({"devDependencies": {"vite": "^7"}}))
    empty(top / "node_modules")
    assert install_member(member).returncode == 0
    assert installs(tmp_path) == 2


def test_a_workspace_pattern_the_shell_must_not_see_installs_without_the_cache(
    tmp_path: Path,
) -> None:
    _, member = workspace(tmp_path, ["frontend", "packages/$(touch pwned)"])
    argv = npm_install(member)
    assert argv[2] == 'cd .. || exit 1; exec "$@"'
    assert "pwned" not in " ".join(argv)


def test_a_project_outside_any_workspace_is_unchanged(tmp_path: Path) -> None:
    _, member = workspace(tmp_path, ["packages/*"])  # frontend is not one of its workspaces
    assert npm_install(member)[2] == NPM_INSTALL
    nested = tmp_path / "outside" / "app"
    nested.mkdir(parents=True)
    (tmp_path / "outside" / ".git").mkdir()
    assert npm_install(nested)[2] == NPM_INSTALL


# --- lifecycle scripts (G-20) --------------------------------------------------------------------

# Stands in for npm: records each call in ../calls, and an install makes a tree with esbuild.
RECORDING_NPM = (
    'echo "$*" >> ../calls; case "$1" in install|ci) mkdir -p node_modules/esbuild '
    "node_modules/left-pad;; esac"
)


def hardened(project: Path, *npm: str, keep: tuple[str, ...] = SCRIPT_PACKAGES) -> list[str]:
    bin_dir = project.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "npm"
    fake.write_text(f"#!/bin/sh\n{RECORDING_NPM}\n", encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir.as_posix()}{os.pathsep}{os.environ['PATH']}"}
    env.pop("npm_config_cache", None)
    done = subprocess.run(
        ["sh", "-c", NPM_HARDENED, "npm-hardened", *keep, "--", "sh", str(fake.as_posix()), *npm],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    calls = project.parent / "calls"
    return calls.read_text().splitlines() if calls.is_file() else []


def test_the_frontend_installs_without_lifecycle_scripts(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text("{}")
    plain = ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"]
    command = ReactViteAdapter().install_cmd(tmp_path)
    assert command == [
        "sh", "-c", NPM_INSTALL, "npm-install",
        "sh", "-c", NPM_HARDENED, "npm-hardened", "esbuild", "--", *plain,
    ]  # fmt: skip
    assert ReactViteAdapter.ignore_install_scripts
    # A backend's packages may need their scripts (Prisma's client, native modules): unchanged.
    assert not NodeBackend.ignore_install_scripts
    assert "--ignore-scripts" not in " ".join(NodeBackend().install_cmd(tmp_path) or [])
    (tmp_path / "package-lock.json").write_text("{}")
    assert (ReactViteAdapter().install_cmd(tmp_path) or [])[-5:] == [
        "npm", "ci", "--prefer-offline", "--no-audit", "--no-fund",
    ]  # fmt: skip


def test_the_operator_can_turn_the_hardening_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aifp.core.settings import get_settings

    (tmp_path / "package.json").write_text("{}")
    monkeypatch.setenv("AIFP_NPM_IGNORE_SCRIPTS", "false")
    get_settings.cache_clear()
    try:
        assert ReactViteAdapter().install_cmd(tmp_path) == npm_install(tmp_path)
    finally:
        monkeypatch.delenv("AIFP_NPM_IGNORE_SCRIPTS")
        get_settings.cache_clear()


def test_scripts_are_off_for_the_install_and_run_only_for_the_named_packages(
    tmp_path: Path,
) -> None:
    project = tmp_path / "app"
    project.mkdir()
    calls = hardened(project, "ci", "--no-audit")
    assert calls == ["ci --no-audit --ignore-scripts", "rebuild esbuild"]


def test_a_named_package_that_is_not_in_the_tree_is_not_rebuilt(tmp_path: Path) -> None:
    project = tmp_path / "app"
    project.mkdir()
    # Only what the install put in node_modules is rebuilt: nothing else is ever named to npm.
    calls = hardened(project, "install", keep=("esbuild", "prisma"))
    assert calls == ["install --ignore-scripts", "rebuild esbuild"]
    (tmp_path / "calls").unlink()
    assert hardened(project, "install", keep=("prisma",)) == ["install --ignore-scripts"]
