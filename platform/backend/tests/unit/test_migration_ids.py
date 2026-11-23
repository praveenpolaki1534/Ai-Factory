"""Every migration's revision id fits ``alembic_version.version_num`` (varchar 32): a longer
one is only refused when the upgrade records it, after its DDL ran (found in E12)."""

from __future__ import annotations

import re
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
REVISION = re.compile(r'^revision: str = "([^"]+)"', re.MULTILINE)
DOWN = re.compile(r'^down_revision: str \| None = "([^"]+)"', re.MULTILINE)


def test_revision_ids_fit_alembics_column() -> None:
    found = {}
    for path in sorted(VERSIONS.glob("*.py")):
        match = REVISION.search(path.read_text("utf-8"))
        assert match, f"{path.name} names no revision"
        found[path.name] = match.group(1)
    assert found, "no migrations found"
    too_long = {name: rev for name, rev in found.items() if len(rev) > 32}
    assert too_long == {}


def test_the_chain_has_one_head() -> None:
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in VERSIONS.glob("*.py"):
        text = path.read_text("utf-8")
        revision = REVISION.search(text)
        if revision:
            revisions.add(revision.group(1))
        down = DOWN.search(text)
        if down:
            parents.add(down.group(1))
    assert len(revisions - parents) == 1, sorted(revisions - parents)
