"""Phases of a sensible size: a proposal's release (phase) never holds more than
:data:`MAX_PHASE_FEATURES` features.

The scope analyst (:mod:`aifp.agents.scope`) plans the releases around the core journey, but a
large product gives a phase far more features than one build can carry well: a phase is built as
one run, sprint after sprint, and every sprint ends at a checkpoint, so its size is the run's
length and the size of what a person reviews at once. When the proposal is stored
(:func:`aifp.requirements.scope.store`), a phase over the cap becomes consecutive phases:

- **Order.** A phase's features are taken in the order a team builds them: the foundation first
  (the modules others stand on: accounts, sign-in, roles, organisations, profiles), then the
  features the documents ask for (selected by default) before the ones the platform only offers,
  then by priority (must, should, could), the core modules before the ones that read across them
  (dashboards, reports, notifications, audit, administration), each in the analyst's module order,
  then the proposal's own order. The first :data:`MAX_PHASE_FEATURES` stay in the phase, the next
  ones form the phase after it, and so on: what is built later never comes first.
- **Renumbering.** Every later phase moves up by the phases inserted before it, and a module's
  starting phase with it, so a feature still never comes before its module. A feature is never
  split: it is one item, in one phase.
- **Limit.** Phases are numbered up to :data:`MAX_RELEASE` (a stored constraint): a product that
  needs more phases than that keeps the rest in the last one, where a person can move them.

A person's own choices after the proposal (selecting more features, moving them between phases)
are not capped: the scope page shows each phase's count against the cap instead.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

MAX_PHASE_FEATURES = 25
MAX_RELEASE = 9
PRIORITY_RANK = {"must": 0, "should": 1, "could": 2, "wont": 3}
FOUNDATION_MODULES = re.compile(
    r"auth|account|user|identity|login|sign.?in|role|permission|access|tenant|organi[sz]ation|"
    r"team|member|profile|onboard"
)
CROSS_MODULES = re.compile(
    r"report|analytic|dashboard|insight|audit|notif|export|admin|setting|search|integration"
)


def module_rank(key: str, name: str = "") -> int:
    """0: a foundation module; 1: a core module; 2: one that reads across the others."""
    words = f"{key} {name}".lower()
    if FOUNDATION_MODULES.search(words):
        return 0
    if CROSS_MODULES.search(words):
        return 2
    return 1


@dataclass(frozen=True, slots=True)
class PhaseFeature:
    """What the split needs of a proposed feature."""

    index: int  # its place in the proposal
    release: int
    module_key: str
    priority: str
    selected: bool


@dataclass(frozen=True, slots=True)
class PhaseSplit:
    release_of: dict[int, int]  # feature index -> its phase
    # A phase of the proposal -> the phases inserted after it when it was split.
    extra: dict[int, int]

    def start_of(self, release: int) -> int:
        """Where a phase of the proposal (and a module that started in it) starts now."""
        shift = sum(n for r, n in self.extra.items() if r < release)
        return min(MAX_RELEASE, release + shift)


def build_order(
    features: Iterable[PhaseFeature], modules: Sequence[Mapping[str, object]]
) -> list[PhaseFeature]:
    """The order a phase's features are built in (see the module's docstring)."""
    index = {str(m.get("key")): i for i, m in enumerate(modules) if isinstance(m, Mapping)}
    names = {str(m.get("key")): str(m.get("name") or "") for m in modules if isinstance(m, Mapping)}

    def key(f: PhaseFeature) -> tuple[int, int, int, int, int, int]:
        rank = module_rank(f.module_key, names.get(f.module_key, ""))
        return (
            0 if rank == 0 else 1,
            0 if f.selected else 1,
            PRIORITY_RANK.get(f.priority, 1),
            rank,
            index.get(f.module_key, len(index)),
            f.index,
        )

    return sorted(features, key=key)


def split(
    features: Sequence[PhaseFeature],
    modules: Sequence[Mapping[str, object]],
    *,
    cap: int = MAX_PHASE_FEATURES,
) -> PhaseSplit:
    """Each feature's phase, with no phase over ``cap`` (see the module's docstring)."""
    by_release: dict[int, list[PhaseFeature]] = {}
    for feature in features:
        by_release.setdefault(feature.release, []).append(feature)
    release_of: dict[int, int] = {}
    extra: dict[int, int] = {}
    shift = 0
    for release in sorted(by_release):
        ordered = build_order(by_release[release], modules)
        for n, start in enumerate(range(0, len(ordered), cap)):
            number = min(MAX_RELEASE, release + shift + n)
            for feature in ordered[start : start + cap]:
                release_of[feature.index] = number
        added = (len(ordered) - 1) // cap
        if added:
            extra[release] = added
        shift += added
    return PhaseSplit(release_of=release_of, extra=extra)
