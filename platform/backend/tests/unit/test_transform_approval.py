"""What stands between a dossier and its approval, and what the approval starts (18 T6)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from aifp.gates import equivalence
from aifp.migration.golden import Verdict
from aifp.transform import approval, strategies
from aifp.transform.store import Dossier, Item

NOW = datetime(2026, 11, 26, tzinfo=UTC)
SECTIONS = ("reverse_engineering", "strategy", "requirements", "prototype")


def dossier(**changes: Any) -> Dossier:
    base: dict[str, Any] = {
        "id": uuid4(), "organization_id": uuid4(), "project_id": uuid4(), "run_id": uuid4(),
        "version": 2, "parent_version": 1, "status": "in_review", "depth": "standard",
        "commit_sha": "a" * 40, "context": {},
        "sections": {k: {"status": "ready"} for k in SECTIONS},
        "selected_strategy": "modernization", "approval_id": None, "approved_by": None,
        "approved_at": None, "created_by": None, "created_at": NOW, "updated_at": NOW,
    }  # fmt: skip
    return Dossier(**{**base, **changes})


def item(key: str, kind: str = "requirement", **changes: Any) -> Item:
    base: dict[str, Any] = {
        "id": uuid4(), "dossier_id": uuid4(), "key": key, "revision": 1, "is_current": True,
        "section": "requirements", "kind": kind, "item_class": "improvement",
        "title": f"Title of {key}", "body_md": "Body.", "data": {}, "evidence": [],
        "confidence": 0.8, "origin": "model", "status": "approved", "stale": False,
        "depends_on": [], "position": 0, "note": None, "edited_by": None, "decided_by": None,
        "decided_at": None, "created_at": NOW, "updated_at": NOW,
    }  # fmt: skip
    return Item(**{**base, **changes})


def test_a_version_is_submitted_only_when_everything_is_written_chosen_and_decided(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert approval.blockers(dossier(), [item("RQ-001")]) == []
    # Existing behaviour needs no decision; a proposed improvement and screen change do.
    waiting = [
        item("RQ-EX-Post", item_class="existing", status="proposed"),
        item("RQ-002", status="proposed"),
        item("UI-001", kind="screen_change", status="proposed"),
    ]
    assert approval.blockers(dossier(), waiting) == [
        "2 requirements or screen changes not decided on: RQ-002, UI-001."
    ]
    stale = dossier(sections={**dossier().sections, "prototype": {"status": "ready",
                                                                 "stale": True}})  # fmt: skip
    assert approval.blockers(stale, []) == [
        "Changed since they were written: Prototype. Write them again first."
    ]
    assert approval.blockers(dossier(selected_strategy=None), []) == [
        "No strategy is chosen: approve one of the strategies."
    ]
    # A strategy this platform cannot execute is said so, with what is missing.
    assert approval.blockers(dossier(selected_strategy="incremental"), []) == []
    monkeypatch.setattr(strategies, "INCREMENTAL_BUILT", False)
    refused = approval.blockers(dossier(selected_strategy="incremental"), [])
    assert refused[0].startswith("Incremental migration cannot be started")
    monkeypatch.undo()
    assert approval.migration(dossier(selected_strategy="incremental"), [])["strategy"] == (
        "incremental"
    )
    assert approval.blockers(dossier(status="draft"), [])[0] == "The study is still being written."
    assert approval.blockers(dossier(status="approved"), []) == ["This version is approved."]
    # A study that compared no strategies is a direct migration.
    quick = dossier(selected_strategy=None, sections={"reverse_engineering": {"status": "ready"}})
    assert (approval.strategy_of(quick), approval.blockers(quick, [])) == ("direct", [])


def test_the_steps_after_the_migration_hold_only_approved_new_requirements() -> None:
    items = [
        item("RQ-EX-Post", item_class="existing", data={"phase": 1}),
        item("RQ-001", item_class="mandatory", data={"priority": "must", "acceptance": ["It "
                                                                                       "holds"]}),
        item("RQ-002", data={"phase": 2, "priority": "should"}),
        item("RQ-003", data={"phase": 4}),
        item("RQ-004", data={"phase": 2}, status="rejected"),
        item("RQ-005", data={"phase": 2}, status="deferred"),
        item("UI-001", kind="screen_change", data={"source": "RQ-002"}, section="prototype"),
    ]  # fmt: skip
    steps = approval.steps(items)
    assert [(s["step"], s["requirements"]) for s in steps] == [
        (1, ["RQ-001"]), (2, ["RQ-002"]), (3, ["RQ-003"])]  # fmt: skip
    assert steps[0]["name"] == "What the migration must also meet"
    assert steps[0]["must"] == 1
    brief = approval.feature_brief(dossier(), steps[1], items)
    assert "- RQ-002 (should): Title of RQ-002" in brief
    assert "- UI-001 (for RQ-002): Title of UI-001" in brief
    assert "RQ-003" not in brief
    first = approval.feature_brief(dossier(), steps[0], items)
    assert "Accepted when: It holds" in first


def test_the_approval_covers_the_strategy_the_items_and_the_requirements_document() -> None:
    items = [item("RQ-001", data={"accepts_difference": ["EP-post-store"]}),
             item("RQ-002", status="proposed", data={"accepts_difference": ["EP-x"]})]  # fmt: skip
    d = dossier()
    details = approval.details(d, items, project="Blog")
    assert details["strategy"]["id"] == "modernization"
    assert details["migration"] == {
        "strategy": "complete", "preservation": "rewrite_ui", "ui_mode": "modernize"}  # fmt: skip
    # Only an approved item accepts a difference.
    assert details["known_differences"] == [
        {"item": "RQ-001", "title": "Title of RQ-001", "endpoints": ["EP-post-store"]}
    ]
    assert [a["key"] for a in details["approved"]] == ["RQ-001"]
    # A reworded approved item changes what is approved.
    reworded = [item("RQ-001", title="Another wording"), items[1]]
    assert approval.details(d, reworded, project="Blog")["approved"] != details["approved"]
    assert approval.details(d, reworded, project="Blog")["prd_sha256"] != details["prd_sha256"]
    assert approval.migration(d, items)["dossier"]["version"] == 2
    record = approval.approval_markdown(d, items, project="Blog")
    assert "- RQ-001 Title of RQ-001: EP-post-store" in record


def test_an_endpoint_is_named_by_its_id_or_its_method_and_path() -> None:
    facts = {"app_model": {"endpoints": [
        {"id": "EP-post-store", "method": "POST", "path": "/api/posts"},
        {"id": "EP-post-index", "method": "GET", "path": "/api/posts"},
    ]}}  # fmt: skip
    known, unknown = approval.clean_endpoints(
        ["EP-post-index", "post  /api/posts", "POST /api/posts", "DELETE /nowhere", "<x>"], facts
    )
    assert known == ["EP-post-index", "EP-post-store"]
    assert unknown == ["DELETE /nowhere", "<x>"]
    # Without a detailed model there is nothing to check against.
    assert approval.clean_endpoints(["GET /health"], None) == (["GET /health"], [])


def case(case_id: str, endpoint: str, klass: str = "normal") -> dict[str, Any]:
    return {"case_id": case_id, "endpoint_id": endpoint, "class": klass, "kind": "replay",
            "statement": f"{endpoint} answers", "request": {"method": "GET", "path": "/"},
            "expected": {"status": 200}}  # fmt: skip


def test_an_approved_difference_is_reported_and_leaves_the_counts() -> None:
    verdicts = [
        Verdict(case("c1", "EP-post-store"), False, ["status 401, expected 201"]),
        Verdict(case("c2", "EP-post-store"), True),
        Verdict(case("c3", "EP-post-index"), False, ["body differs"]),
    ]
    known = [{"item": "RQ-001", "title": "Sign-in is required", "endpoints": ["EP-post-store"]}]
    kept, waived = equivalence.waive(verdicts, known)
    assert [v.case["case_id"] for v in kept] == ["c2", "c3"]
    assert waived == [{
        "case_id": "c1", "endpoint_id": "EP-post-store", "statement": "EP-post-store answers",
        "item": "RQ-001", "title": "Sign-in is required",
        "difference": "status 401, expected 201",
    }]  # fmt: skip
    # The difference nobody approved still fails the gate.
    measured = equivalence.metrics(kept)
    assert (measured["cases_total"], measured["equal"], measured["different"]) == (2, 1, 1)
    # Without approved differences nothing changes.
    assert equivalence.waive(verdicts, []) == (verdicts, [])


def test_a_large_phase_is_split_into_steps_one_run_can_build() -> None:
    many = [
        item(f"RQ-{n:03d}", item_class="mandatory",
             data={"priority": "must" if n > 20 else "should"})
        for n in range(1, 24)
    ]  # fmt: skip
    steps = approval.steps(many)
    assert [len(s["requirements"]) for s in steps] == [10, 10, 3]
    assert [s["step"] for s in steps] == [1, 2, 3]
    assert steps[0]["name"] == "What the migration must also meet (1 of 3)"
    # What must be built comes first.
    assert steps[0]["requirements"][:3] == ["RQ-021", "RQ-022", "RQ-023"]
    assert sorted(k for s in steps for k in s["requirements"]) == [i.key for i in many]
