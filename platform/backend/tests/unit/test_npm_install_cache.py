"""The npm install through the organisation's dependency cache (``node.NPM_INSTALL``), run with
``sh`` and a stand-in for npm that counts its installs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from aifp.adapters.node import NPM_INSTALL, NodeBackend, npm_install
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
    assert ReactViteAdapter().install_cmd(tmp_path) == NodeBackend().install_cmd(tmp_path)
    (tmp_path / "package-lock.json").write_text("{}")
    assert npm_install(tmp_path)[4:] == ["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"]
