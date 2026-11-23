"""An attempt's diff, read from git for what needs an approval (G-14) and for where its
dependencies come from (G-20): a real repository, a base commit and the attempt's commit."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from aifp.agents import dependency_check, sensitive_diff
from aifp.orchestrator.approvals import SensitiveContext, task_approval_requests
from aifp.workspace.service import WorkspaceService, Worktree

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

MIGRATION = "backend/migrations/versions/0002_cleanup.py"
ADDITIVE = "backend/migrations/versions/0003_tags.py"
DROPS = (
    "from alembic import op\n\n\n"
    "def upgrade() -> None:\n"
    '    op.drop_column("orders", "legacy_reference")\n\n\n'
    "def downgrade() -> None:\n"
    '    op.drop_table("orders")\n'
)
ADDS = (
    "import sqlalchemy as sa\nfrom alembic import op\n\n\n"
    "def upgrade() -> None:\n"
    '    op.create_table("tags", sa.Column("id", sa.Integer, primary_key=True))\n\n\n'
    "def downgrade() -> None:\n"
    '    op.drop_table("tags")\n'
)


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def commit(repo: Path, files: dict[str, str], message: str) -> str:
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def package(deps: dict[str, str]) -> str:
    return json.dumps({"name": "app", "dependencies": deps}, indent=2) + "\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    return root


async def test_the_attempts_migrations_and_manifests_are_read_at_its_commit(repo: Path) -> None:
    validated = commit(
        repo,
        {"frontend/package.json": package({"react": "^18.3.1", "left-pad": "^1.3.0"})},
        "the validated version",
    )
    base = commit(repo, {"frontend/package.json": package({"react": "^18.3.1"})}, "an earlier task")
    head = commit(
        repo,
        {
            MIGRATION: DROPS,
            ADDITIVE: ADDS,
            "frontend/package.json": package(
                {"react": "^19.0.0", "left-pad": "^1.3.0", "date-fns": "^4.1.0"}
            ),
            "backend/app/models.py": "# op.drop_table('users') is only a comment here\n",
        },
        "the attempt",
    )
    workspace = WorkspaceService(repo.parent)
    worktree = Worktree(path=repo, branch="main", base_commit=base)

    feature = SensitiveContext(validated_commit=validated, asks_upgrades=True)
    migrations, upgrades = await sensitive_diff.findings(workspace, worktree, head, feature)
    assert migrations == [
        {
            "migration": MIGRATION,
            "operations": [
                {"table": "orders", "operation": "drop_column", "column": "legacy_reference"}
            ],
        }
    ]
    assert upgrades == [
        {
            "ecosystem": "npm",
            "name": "left-pad",
            "from": "^1.3.0 (removed, added again)",
            "to": "^1.3.0",
        },
        {"ecosystem": "npm", "name": "react", "from": "^18.3.1", "to": "^19.0.0"},
    ]
    kinds = [
        k for k, _, _ in task_approval_requests(feature, migrations=migrations, upgrades=upgrades)
    ]
    assert kinds == ["destructive_db_change", "dependency_major_upgrade"]

    # A later build of the same project asks about the migration, not about versions.
    build = SensitiveContext(validated_commit=validated, asks_upgrades=False)
    assert await sensitive_diff.findings(workspace, worktree, head, build) == (migrations, [])
    # A feature run on a project with no validated version asks about versions only.
    fresh = SensitiveContext(validated_commit=None, asks_upgrades=True)
    found, bumps = await sensitive_diff.findings(workspace, worktree, head, fresh)
    assert found == []
    assert [c["name"] for c in bumps] == ["react"]

    # What the attempt's manifests bring in new, for the task's result.
    assert await dependency_check.new_dependencies(workspace, worktree, head) == [
        {
            "ecosystem": "npm",
            "name": "date-fns",
            "version": "^4.1.0",
            "manifest": "frontend/package.json",
        },
        {
            "ecosystem": "npm",
            "name": "left-pad",
            "version": "^1.3.0",
            "manifest": "frontend/package.json",
        },
    ]


async def test_a_report_is_refused_for_sources_the_attempt_added(repo: Path) -> None:
    legacy = {"react": "^18.3.1", "legacy": "git+https://example.test/legacy.git"}
    base = commit(
        repo,
        {
            "frontend/package.json": package(legacy),
            "backend/requirements.txt": "fastapi>=0.110\n",
        },
        "base",
    )
    workspace = WorkspaceService(repo.parent)
    worktree = Worktree(path=repo, branch="main", base_commit=base)
    # The attempt's work is in the worktree, not committed yet, when it reports.
    write(
        repo,
        {
            "frontend/package.json": package({**legacy, "x": "file:../x"}),
            "backend/requirements.txt": "fastapi>=0.110\nrequests>=2.32\n-e ./vendor/pkg\n",
            "backend/app/main.py": "print('https://example.test is fine in code')\n",
        },
    )
    changed = ["backend/app/main.py", "backend/requirements.txt", "frontend/package.json"]
    report = {
        "deps_requested": [
            {"ecosystem": "npm", "name": "date-fns", "version_spec": "^4.1.0", "dev": False},
            {
                "ecosystem": "pypi",
                "name": "pkg",
                "version_spec": "git+https://x.test/p",
                "dev": False,
            },
        ]
    }
    refused = await dependency_check.refused(workspace, worktree, changed, report)
    assert [(r.path, r.entry) for r in refused] == [
        ("backend/requirements.txt", "-e ./vendor/pkg"),
        ("frontend/package.json", "x"),  # not `legacy`: the project had it
        ("task.report deps_requested", "pkg"),
    ]
    assert "registry" in dependency_check.message(refused)

    write(
        repo,
        {
            "frontend/package.json": package({**legacy, "x": "^1.0.0"}),
            "backend/requirements.txt": "fastapi>=0.110\nrequests>=2.32\n",
        },
    )
    assert await dependency_check.refused(workspace, worktree, changed, {}) == []
    assert await dependency_check.base_text(workspace, worktree, "frontend/missing.json") is None
