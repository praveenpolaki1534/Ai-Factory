"""The PRD assembled from a dossier's items (18 T4): which items get a requirement, how the
requirements are classed and phased, and what the document leaves out. No database, no model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from aifp.agents import transform, transform_prd
from aifp.transform import prd, store
from tests.unit.test_transform import item


def dossier(**values: Any) -> store.Dossier:
    now = datetime.now(UTC)
    fields: dict[str, Any] = {
        "id": uuid4(), "organization_id": uuid4(), "project_id": uuid4(), "run_id": uuid4(),
        "version": 2, "parent_version": 1, "status": "in_review", "depth": "standard",
        "commit_sha": "c0ffee1234567890", "context": {}, "sections": {},
        "selected_strategy": None, "approval_id": None, "approved_by": None,
        "approved_at": None, "created_by": None, "created_at": now, "updated_at": now,
    }  # fmt: skip
    return store.Dossier(**{**fields, **values})


def requirement(key: str, cls: str = "improvement", **values: Any) -> store.Item:
    data = {"priority": "should", "acceptance": ["A test shows it"], **values.pop("data", {})}
    return item(key, "requirements", kind="requirement", item_class=cls, data=data, **values)


def test_a_requirement_is_written_for_what_changes_and_was_not_rejected() -> None:
    items = [
        item("RE-MOD-Post", kind="module"),  # existing: listed from the facts instead
        item("RD-001", "research", kind="research_finding", item_class="improvement"),
        item("RD-002", "research", kind="research_finding", item_class="improvement",
             status="rejected"),
        item("SC-CTL-001", "compliance", kind="control", item_class="mandatory",
             data={"status": "missing"}),
        item("SC-CTL-002", "compliance", kind="control", item_class="existing",
             data={"status": "met"}),
        item("SC-REQ-001", "compliance", kind="requirement", item_class="mandatory"),
        item("BA-REQ-001", "business_analysis", kind="requirement", item_class="existing"),
        item("BA-REQ-003", "business_analysis", kind="requirement", item_class="improvement"),
        item("AR-OPT-direct", "architecture", kind="architecture", item_class="mandatory",
             data={"strategy": "direct"}),
        item("AR-OPT-platform", "architecture", kind="architecture", item_class="mandatory",
             data={"strategy": "platform"}),
        item("OP-001", "opportunities", kind="opportunity", item_class="future",
             data={"verdict": "keep_internal"}),
        item("OP-002", "opportunities", kind="opportunity", item_class="future",
             data={"verdict": "explore"}),
        item("RM-001", "roadmap", kind="roadmap_entry", item_class="improvement",
             data={"horizon": "0-1"}),
        item("RM-002", "roadmap", kind="roadmap_entry", item_class="future",
             data={"horizon": "3-5"}),  # a scenario is not a requirement
        item("ST-direct", "strategy", kind="strategy", item_class="mandatory"),
    ]  # fmt: skip
    chosen = [i.key for i in prd.requirement_sources(items, "direct")]
    assert chosen == ["RD-001", "SC-CTL-001", "SC-REQ-001", "BA-REQ-003", "AR-OPT-direct",
                      "OP-002", "RM-001"]  # fmt: skip
    # While no strategy is chosen, every strategy's architecture is a source.
    undecided = [i.key for i in prd.requirement_sources(items, None)]
    assert {"AR-OPT-direct", "AR-OPT-platform"} <= set(undecided)


def test_a_deferred_item_is_optional_future_and_the_migration_is_phase_one() -> None:
    requirements = [
        requirement("RQ-EX-Post", "existing", data={"priority": "must", "phase": 1}),
        requirement("RQ-001", "mandatory", data={"priority": "must", "phase": 4}),
        requirement("RQ-002", "improvement", data={"phase": 3}),
        requirement("RQ-003", "improvement", data={"phase": 2, "priority": "must"}),
        requirement("RQ-004", "improvement", status="deferred", data={"phase": 2}),
        requirement("RQ-005", "future"),
        requirement("RQ-006", "improvement", data={"phase": "soon"}),  # not a number: phase 2
    ]
    assert prd.effective_class(requirements[4]) == "future"
    assert prd.effective_class(requirements[1]) == "mandatory"
    planned = prd.phases(requirements)
    assert [(p["phase"], p["requirements"], p["must"]) for p in planned] == [
        (1, ["RQ-EX-Post", "RQ-001"], 2),
        (2, ["RQ-003", "RQ-006"], 1),
        (3, ["RQ-002"], 0),
    ]
    assert planned[0]["name"].startswith("Migration: preserve what exists")
    assert planned[1]["name"] == "Improvements, round 1"


def test_the_document_follows_the_decisions() -> None:
    items = [
        item("RE-PURPOSE", kind="purpose", title="What the application is for",
             body_md="A small blog for authors and readers."),
        item("RE-MOD-Post", kind="module", title="Module: Post"),
        item("RE-POL-update", kind="business_rule", title="Who may update a Post"),
        item("PR-001", "process", kind="process_redesign", item_class="improvement",
             title="Publish in one step", status="approved",
             data={"before": {"steps": 3, "manual": 2}, "after": {"steps": 2, "manual": 1}}),
        item("ST-RECOMMENDED", "strategy", kind="recommendation",
             data={"strategy": "modernization"}),
        item("RM-001", "roadmap", kind="roadmap_entry", title="Year 0 to 1: Migrate",
             data={"horizon": "0-1"}),
        item("RM-002", "roadmap", kind="roadmap_entry", title="Years 3 to 5: Open the API",
             data={"horizon": "3-5", "basis_cap": "assumption"}),
        requirement("RQ-EX-Post", "existing", title="Keep what Post does today",
                    evidence=[{"class": "code", "ref": "app/Post.php:1"}],
                    data={"priority": "must", "source": "RE-MOD-Post", "phase": 1}),
        requirement("RQ-001", "improvement", title="Publish in one step", status="approved",
                    data={"source": "PR-001", "phase": 2}),
        requirement("RQ-002", "improvement", title="A chatbot", status="rejected"),
        requirement("RQ-003", "improvement", title="Moderate comments", status="deferred"),
    ]  # fmt: skip
    text = prd.render(dossier(), items, project="Blog")
    assert text.startswith("# Product requirements: Blog\n")
    assert "A small blog for authors and readers." in text
    assert "**Strategy (recommended, not yet chosen):** Intelligent modernization" in text
    assert "A chatbot" not in text  # rejected: not in the document at all
    existing = text.split("### Existing functionality (to be preserved)", 1)[1]
    existing, rest = existing.split("### Mandatory for the migration", 1)
    assert "#### RQ-EX-Post · Keep what Post does today" in existing
    assert "Rests on: verified in the code" in existing
    improvements, future = rest.split("### Optional future innovations", 1)
    assert "#### RQ-001 · Publish in one step" in improvements
    assert "Moderate comments" not in improvements
    assert "#### RQ-003 · Moderate comments" in future  # deferred: optional future
    assert "| PR-001 Publish in one step | 3 | 2 | 2 | 1 | approved |" in text
    assert "### Years 3 to 5 (scenarios, not commitments)" in text
    assert "- **RM-002** Years 3 to 5: Open the API _(proposed; assumption)_" in text
    assert "| RQ-001 Publish in one step | Recommended improvement | should | PR-001 |" in text

    chosen = prd.render(dossier(selected_strategy="direct"), items, project="Blog")
    assert "**Strategy (chosen by the client):** Direct migration" in chosen
    figures = prd.summary(dossier(), items)
    assert figures["requirements"] == 3
    assert figures["by_class"] == {"existing": 1, "mandatory": 0, "improvement": 1, "future": 1}
    assert figures["undecided"] == 1
    assert figures["verified"] == 1
    assert (figures["strategy"], figures["strategy_basis"]) == (
        "modernization", "recommended, not yet chosen")  # fmt: skip


def test_the_requirements_section_is_written_last_but_the_prototype() -> None:
    assert "requirements" in transform.WRITERS
    quick = transform.available("quick")
    assert quick == ["reverse_engineering", "business_analysis", "architecture", "cost",
                     "strategy", "requirements"]  # fmt: skip
    listing = transform_prd.source_listing(
        [item("RD-001", "research", kind="research_finding", item_class="improvement",
              title="Moderate comments", body_md="Hold  comments\nfor approval.",
              status="deferred")]
    )  # fmt: skip
    # The class a requirement will carry is the one the PRD uses: deferred is optional future.
    assert listing == (
        "- RD-001 [research_finding; future; deferred] Moderate comments\n"
        "  Hold comments for approval."
    )
