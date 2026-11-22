"""What an export's ``delivery/`` folder is made of (:mod:`aifp.exports.delivery` renders it).

The worker's ``delivery_sources`` service: given the run that produced the exported version and
the runs it came from (a readiness fix round's parent is the build it raised), it finds

- the phase demo the story tests recorded (:func:`aifp.gates.e2e.stored_demo`): the producing
  run's own, else the nearest ancestor's, since a fix run's final check does not walk the stories
  in a browser again; with the object-store key of every clip and screenshot it names;
- the scorecard of the exported commit (computed now when it never was);
- the release report recorded at the exported commit's final check
  (:func:`aifp.orchestrator.release.stored`), when there is one;
- the readiness loop's state, when it is about this version: one of its rounds scored this
  commit, or it started from one of these runs. The loop keeps only its latest state, so an older
  version's review may be gone; the report then says so.

Nothing is written but a scorecard computed for the first time, as the scorecard API would.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

import structlog

from aifp.core.objectstore import ObjectStore, ObjectStoreError
from aifp.exports.delivery import MEDIA_NAME, DeliveryInputs
from aifp.gates import e2e
from aifp.orchestrator import readiness, release
from aifp.scorecard import service as scorecards
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)


def _names(manifest: Mapping[str, Any]) -> list[str]:
    names: list[Any] = []
    for test in manifest.get("tests") or []:
        if not isinstance(test, Mapping):
            continue
        names += [test.get("video"), test.get("shot")]
        names += [s.get("shot") for s in test.get("steps") or [] if isinstance(s, Mapping)]
    return [n for n in dict.fromkeys(names) if isinstance(n, str) and MEDIA_NAME.match(n)]


def about_version(
    state: Mapping[str, Any] | None, commit: str, run_ids: Sequence[UUID]
) -> Mapping[str, Any] | None:
    """The readiness loop's state when it concerns this version, else None."""
    if not state:
        return None
    ids = {str(r) for r in run_ids}
    rounds = [r for r in state.get("rounds") or [] if isinstance(r, Mapping)]
    if state.get("origin_run_id") in ids or any(
        str(r.get("commit") or "").strip() == commit or r.get("run_id") in ids for r in rounds
    ):
        return state
    return None


async def gather(
    workspace: WorkspaceService,
    store: ObjectStore,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    *,
    runs: Sequence[tuple[UUID, int]],
    target: float,
) -> DeliveryInputs:
    """The demo, scorecard and readiness review of an exported version (see the module)."""
    demo: Mapping[str, Any] | None = None
    demo_run: tuple[UUID, int] | None = None
    for run_id, run_no in runs:
        try:
            demo = await e2e.stored_demo(store, org_id, project_id, run_id)
        except ObjectStoreError:
            demo = None
        if demo is not None:
            demo_run = (run_id, run_no)
            break
    media = (
        {n: e2e.demo_key(org_id, project_id, demo_run[0], n) for n in _names(demo)}
        if demo is not None and demo_run is not None
        else {}
    )
    card: dict[str, Any] | None
    try:
        card = await scorecards.compute(workspace, store, org_id, project_id, commit)
    except (WorkspaceError, ObjectStoreError, ValueError, OSError) as exc:
        log.warning("delivery.scorecard_unavailable", project_id=str(project_id), error=str(exc))
        card = None
    try:
        state = await readiness.load_state(store, org_id, project_id)
    except ObjectStoreError:
        state = None
    return DeliveryInputs(
        run_no=runs[0][1] if runs else None,
        demo_run_no=demo_run[1] if demo_run is not None else None,
        demo=demo,
        media=media,
        scorecard=card,
        readiness=about_version(state, commit, [r for r, _ in runs]),
        target=target,
        release_report=await release.stored(store, org_id, project_id, commit),
    )
