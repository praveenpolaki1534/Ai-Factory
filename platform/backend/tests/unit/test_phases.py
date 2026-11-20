"""Phases of a sensible size (aifp.requirements.phases): a proposed phase over the cap becomes
consecutive phases in build order, and the later ones move up."""

from __future__ import annotations

from typing import Any

from aifp.requirements import phases
from aifp.requirements.phases import MAX_PHASE_FEATURES, MAX_RELEASE, PhaseFeature
from aifp.requirements.scope import capped

MODULES: list[dict[str, Any]] = [
    {"key": "boards", "name": "Boards", "release": 1},
    {"key": "reports", "name": "Reports", "release": 2},
    {"key": "accounts", "name": "Accounts", "release": 1},
    {"key": "billing", "name": "Billing", "release": 3},
]


def features(release: int, count: int, module: str = "boards", start: int = 0) -> list[Any]:
    return [
        PhaseFeature(index=start + i, release=release, module_key=module, priority="must",
                     selected=True)
        for i in range(count)
    ]  # fmt: skip


def test_a_phase_over_the_cap_becomes_consecutive_phases_and_later_ones_move_up() -> None:
    big = features(1, 60)
    later = features(2, 10, "reports", start=60) + features(3, 4, "billing", start=70)
    split = phases.split([*big, *later], MODULES)
    numbers = [split.release_of[f.index] for f in big]
    assert numbers == [1] * 25 + [2] * 25 + [3] * 10  # in order, never more than the cap
    assert {split.release_of[f.index] for f in later[:10]} == {4}
    assert {split.release_of[f.index] for f in later[10:]} == {5}
    assert split.extra == {1: 2}
    assert [split.start_of(r) for r in (1, 2, 3)] == [1, 4, 5]  # where each module now starts


def test_the_foundation_and_the_documents_features_come_first() -> None:
    mixed = [
        PhaseFeature(0, 1, "boards", "must", True),
        PhaseFeature(1, 1, "reports", "must", True),
        PhaseFeature(2, 1, "boards", "could", False),  # only offered by the platform
        PhaseFeature(3, 1, "accounts", "should", True),  # the foundation
        PhaseFeature(4, 1, "boards", "should", True),
    ]
    split = phases.split(mixed, MODULES, cap=2)
    assert split.release_of == {3: 1, 0: 1, 1: 2, 4: 2, 2: 3}
    ordered = [f.index for f in phases.build_order(mixed, MODULES)]
    assert ordered == [3, 0, 1, 4, 2]  # then by priority, the core before reports


def test_phases_within_the_cap_keep_their_numbers() -> None:
    small = features(1, MAX_PHASE_FEATURES) + features(3, 3, start=100)  # a gap stays a gap
    split = phases.split(small, MODULES)
    assert set(split.release_of.values()) == {1, 3}
    assert split.extra == {}
    assert split.start_of(2) == 2


def test_more_phases_than_allowed_keep_the_rest_in_the_last_one() -> None:
    huge = features(1, MAX_PHASE_FEATURES * (MAX_RELEASE + 2))
    split = phases.split(huge, MODULES)
    numbers = [split.release_of[f.index] for f in huge]
    assert max(numbers) == MAX_RELEASE
    assert numbers.count(MAX_RELEASE) == MAX_PHASE_FEATURES * 3
    assert numbers == sorted(numbers)


def feature(title: str, module: str, tier: str = "prd", release: int | None = None) -> Any:
    return {"module": module, "title": title, "tier": tier, "priority": "must",
            "release": release}  # fmt: skip


def test_a_stored_proposal_is_capped_with_the_defaults_applied() -> None:
    proposal = [feature(f"Board {n}", "boards", release=1) for n in range(30)]
    proposal += [feature("Sign in", "accounts")]  # no release given: prd must -> phase 1
    proposal += [feature("Revenue report", "reports", tier="standard", release=2)]
    chosen, modules = capped(proposal, MODULES)
    phase_of = {f["title"]: release for f, _, release in chosen}
    assert phase_of["Sign in"] == 1  # the foundation stays in the first phase
    assert sum(1 for r in phase_of.values() if r == 1) == MAX_PHASE_FEATURES
    assert sum(1 for r in phase_of.values() if r == 2) == 31 - MAX_PHASE_FEATURES
    assert phase_of["Revenue report"] == 3
    assert {f["title"]: selected for f, selected, _ in chosen}["Revenue report"] is False
    assert [m["release"] for m in modules] == [1, 3, 1, 4]
    assert [m["release"] for m in MODULES] == [1, 2, 1, 3]  # the input is left as it was
