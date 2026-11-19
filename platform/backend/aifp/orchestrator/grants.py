"""Debug-task grants (08 §B5, 04 §4.2 ``debugging``): what a debugging task may change.

``grants = suspected_paths(result) | code.related(result.affected_files)``:

1. **Suspects:** the files the failing gates' evidence names, at the gated commit: a blocker's
   ``file``/``path``, the file of its ``test_id``, and paths in its summary and excerpt (stack
   frames match by suffix, ``/workspace/app/items.py`` → ``app/items.py``).
2. **Neighbours,** most linked first: what the suspects import, read from git at the gated
   commit (the index may not have caught up with the last merge); naming-convention test pairs,
   both ways; and what imports the suspects, from the run's code index when it has one.
3. **Bounds:** only paths the plan owns (the union of its tasks' owned paths), never protected or
   secret files, at most :data:`MAX_GRANTS`, suspects first.

When the evidence names no file (a compile error without a path, a start-up failure), the grants
stay the plan's owned paths, as before. A failing end-to-end test (:data:`WHOLE_APP_GATES`) adds
the plan's owned paths after the suspects: its test file imports nothing of the application.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from aifp.gates.runner import GateOutcome
from aifp.indexing import related
from aifp.indexing.extract import MAX_PARSE_BYTES, analyse
from aifp.indexing.graph import Resolver, file_edges, name_tests
from aifp.indexing.mentions import match, paths_in
from aifp.workspace.paths import covered, is_protected, is_secret
from aifp.workspace.service import WorkspaceService, run_branch

MAX_GRANTS = 30
# Gates whose evidence names a test file but whose cause can be anywhere in the application.
WHOLE_APP_GATES = frozenset({"e2e_tests"})


def _named(blocker: dict[str, Any]) -> list[str]:
    names = [blocker[k] for k in ("file", "path") if isinstance(blocker.get(k), str)]
    test_id = blocker.get("test_id")
    if isinstance(test_id, str) and test_id:
        names.append(test_id.split("::", 1)[0])
    for key in ("summary", "excerpt"):
        value = blocker.get(key)
        if isinstance(value, str):
            names += paths_in(value)
    return names


def suspects(failed: Sequence[GateOutcome], files: set[str]) -> list[str]:
    """The files the failing gates name, in the order they are named."""
    found: dict[str, None] = {}
    for outcome in failed:
        for blocker in outcome.blockers:
            for name in _named(blocker):
                hit = match(name, files)
                if hit is not None and not is_secret(hit):
                    found.setdefault(hit)
    return list(found)


async def debug_grants(
    session: AsyncSession,
    workspace: WorkspaceService,
    *,
    org_id: UUID,
    project_id: UUID,
    run_no: int,
    head: str,
    failed: Sequence[GateOutcome],
    owned: Sequence[str],
) -> tuple[list[str], list[str]]:
    """``(grants, suspects)`` for a debugging task on a failure at ``head``."""
    tree = {f.path: f for f in await workspace.tree(org_id, project_id, head)}
    files = set(tree)
    named = suspects(failed, files)
    if not named:
        return list(owned), []
    readable = [tree[p] for p in named if tree[p].size <= MAX_PARSE_BYTES]
    blobs = await workspace.read_blobs(org_id, project_id, [f.blob for f in readable])

    def imported() -> Counter[str]:
        resolver = Resolver(files)
        links: Counter[str] = Counter()
        for entry in readable:
            data = blobs.get(entry.blob)
            facts = analyse(entry.path, data) if data is not None else None
            if facts is not None and facts.language:
                for edge in file_edges(resolver, entry.path, facts.language, facts.imports):
                    if edge.dst is not None:
                        links[edge.dst] += 1
        for edge in name_tests(files):
            if edge.src in named and edge.dst is not None:
                links[edge.dst] += 1
            if edge.dst in named:
                links[edge.src] += 1
        return links

    links = await asyncio.to_thread(imported)
    links.update(await related.index_neighbours(session, project_id, run_branch(run_no), named))
    neighbours = [
        path
        for path, _ in sorted(links.items(), key=lambda item: (-item[1], item[0]))
        if path in files and path not in named
    ]

    def allowed(path: str) -> bool:
        return (not owned or covered(path, tuple(owned))) and not is_protected(path)

    grants = [path for path in [*named, *neighbours] if allowed(path)][:MAX_GRANTS]
    # An end-to-end test drives the whole application through a browser: the test file it names
    # imports nothing of the app, so the screen or endpoint at fault is never a neighbour. The
    # fix may be anywhere the plan owns (the test itself stays first).
    if any(o.gate_type in WHOLE_APP_GATES for o in failed) and owned:
        return list(dict.fromkeys([*grants, *owned])), named
    return (grants or list(owned)), named
