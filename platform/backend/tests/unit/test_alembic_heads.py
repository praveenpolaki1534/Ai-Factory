"""Alembic heads after a merge (:mod:`aifp.workspace.alembic`): two tasks that each add a
migration on the same parent merge without a textual conflict, but leave two heads, and a real
build's checkpoint then failed twice on "Multiple head revisions are present". The merge is
undone and reported as a conflict. Git runs for real in a temporary directory."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from aifp.workspace import alembic
from aifp.workspace.service import WorkspaceService
from tests.unit.test_workspace_tools import ORG, PROJECT, workspace  # noqa: F401 - fixture


def migration(revision: str, down: str | None, *, annotated: bool = True) -> str:
    parent = "None" if down is None else repr(down)
    if annotated:
        return (
            f'"""{revision}."""\n\nrevision: str = {revision!r}\n'
            f"down_revision: str | None = {parent}\n\n\ndef upgrade() -> None:\n    pass\n"
        )
    return f"revision = {revision!r}\ndown_revision = {parent}\n"


def test_the_graph_is_read_without_running_the_files() -> None:
    assert alembic.read_revision(migration("0002", "0001")) == ("0002", ("0001",))
    assert alembic.read_revision(migration("0001", None, annotated=False)) == ("0001", ())
    merge = "revision = 'm1'\ndown_revision = ('0002', '0003')\n"
    assert alembic.read_revision(merge) == ("m1", ("0002", "0003"))
    assert alembic.read_revision("import os\nrevision = os.environ['X']\n") is None
    assert alembic.read_revision("def broken(:\n") is None

    linear = alembic.graph(
        "migrations/versions",
        [("a.py", migration("0001", None)), ("b.py", migration("0002", "0001"))],
    )
    assert (linear.heads, linear.duplicates, linear.broken) == (("0002",), (), False)
    forked = alembic.graph(
        "migrations/versions",
        [
            ("a.py", migration("0001", None)),
            ("b.py", migration("0002", "0001")),
            ("c.py", migration("0002_tags", "0001")),
        ],
    )
    assert forked.heads == ("0002", "0002_tags")
    assert alembic.problems([linear], [forked]) == [
        "migrations/versions has 2 Alembic heads (0002, 0002_tags); each new migration must "
        "revise the latest one"
    ]
    assert alembic.paths([forked]) == ["b.py", "c.py"]
    twice = alembic.graph(
        "migrations/versions",
        [("a.py", migration("0001", None)), ("b.py", migration("0001", None))],
    )
    assert twice.duplicates == ("0001",)
    assert "0001 in more than one file" in alembic.problems([], [twice])[0]
    # Already forked before the merge: not this merge's doing.
    assert alembic.problems([forked], [forked]) == []


def write(root: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


async def test_a_merge_that_leaves_two_heads_is_undone_as_a_conflict(
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    await workspace.ensure_repo(ORG, PROJECT)
    await workspace.ensure_run_branch(ORG, PROJECT, 1)
    run_tree = workspace.run_worktree(ORG, PROJECT, 1)
    write(
        run_tree,
        {
            "alembic.ini": "[alembic]\nscript_location = migrations\n",
            "migrations/versions/0006_orders.py": migration("0006", None),
        },
    )
    await workspace.git(run_tree, "add", "--all")
    await workspace.git(run_tree, "commit", "--quiet", "-m", "The schema so far")

    trees = []
    for key, name in (("tags", "0007_tags.py"), ("notes", "0007_notes.py")):
        tree = await workspace.add_worktree(
            ORG, PROJECT, run_no=1, task_id=uuid4(), task_key=key, attempt=1
        )
        write(tree.path, {f"migrations/versions/{name}": migration(name[:-3], "0006")})
        await workspace.commit_attempt(tree, role="database", title=key, task_id=uuid4(), attempt=1)
        trees.append(tree)
    first = await workspace.merge_attempt(
        ORG, PROJECT, run_no=1, branch=trees[0].branch, title="Tags"
    )
    assert first.merged  # one task alone leaves one head
    second = await workspace.merge_attempt(
        ORG, PROJECT, run_no=1, branch=trees[1].branch, title="Notes"
    )
    assert (second.merged, second.commit) == (False, first.commit)  # the run branch is unchanged
    assert second.conflicts == (
        "migrations/versions/0007_notes.py",
        "migrations/versions/0007_tags.py",
    )
    assert second.reason is not None
    assert "2 Alembic heads (0007_notes, 0007_tags)" in second.reason
    assert await workspace.rev_parse(run_tree, "HEAD") == first.commit
    assert not (run_tree / "migrations" / "versions" / "0007_notes.py").exists()

    # Re-parented onto the latest migration, it merges.
    note = trees[1].path / "migrations" / "versions" / "0007_notes.py"
    note.unlink()
    write(
        trees[1].path,
        {"migrations/versions/0008_notes.py": migration("0008_notes", "0007_tags")},
    )
    await workspace.commit_attempt(
        trees[1], role="integrator", title="notes", task_id=uuid4(), attempt=1
    )
    again = await workspace.merge_attempt(
        ORG, PROJECT, run_no=1, branch=trees[1].branch, title="Notes"
    )
    assert again.merged


async def test_a_project_without_alembic_merges_as_before(
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    await workspace.ensure_run_branch(ORG, PROJECT, 1)
    run_tree = workspace.run_worktree(ORG, PROJECT, 1)
    assert alembic.environments(run_tree) == []
    tree = await workspace.add_worktree(
        ORG, PROJECT, run_no=1, task_id=uuid4(), task_key="items", attempt=1
    )
    # Files that look like migrations, but no alembic.ini: not an Alembic project.
    write(tree.path, {"migrations/versions/a.py": migration("a", None)})
    write(tree.path, {"migrations/versions/b.py": migration("b", None)})
    await workspace.commit_attempt(tree, role="database", title="x", task_id=uuid4(), attempt=1)
    assert (
        await workspace.merge_attempt(ORG, PROJECT, run_no=1, branch=tree.branch, title="x")
    ).merged


def test_every_revision_id_fits_the_version_table() -> None:
    """``alembic_version.version_num`` is varchar(32): a longer id applies its migration and
    then fails to record it (found by running the chain against PostgreSQL)."""
    import re
    from pathlib import Path

    versions = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    too_long = []
    for path in sorted(versions.glob("*.py")):
        match = re.search(r'^revision: str = "([^"]+)"', path.read_text(encoding="utf-8"), re.M)
        assert match, path.name
        if len(match.group(1)) > 32:
            too_long.append(match.group(1))
    assert too_long == []
