"""The approvals a task's diff can need before it lands (G-14): when they are asked and what
they carry. The parts without a database."""

from __future__ import annotations

import pytest

from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import approvals
from aifp.orchestrator.approvals import SensitiveContext, digest, task_approval_requests
from aifp.orchestrator.states import (
    FAILED_TASK,
    InvalidTransitionError,
    TaskStatus,
    check_task_transition,
)

MIGRATION = {
    "migration": "backend/migrations/versions/0007_orders_cleanup.py",
    "operations": [
        {"table": "orders", "operation": "drop_column", "column": "legacy_reference"},
        {"table": "order_notes", "operation": "drop_table"},
    ],
}
UPGRADE = {"ecosystem": "npm", "name": "react", "from": "^18.2.0", "to": "^19.0.0"}
SHA = "a" * 40


def test_a_new_projects_first_build_never_asks() -> None:
    first_build = SensitiveContext(validated_commit=None, asks_upgrades=False)
    assert not first_build.applies
    assert task_approval_requests(first_build, migrations=[MIGRATION], upgrades=[UPGRADE]) == []


def test_a_destructive_migration_asks_once_the_project_has_a_validated_version() -> None:
    later_build = SensitiveContext(validated_commit=SHA, asks_upgrades=False)
    assert later_build.applies
    [(kind, title, details)] = task_approval_requests(
        later_build, migrations=[MIGRATION], upgrades=[UPGRADE]
    )
    assert kind == "destructive_db_change"
    # Exactly the payload the inbox shows: the migration and its operations.
    assert details == MIGRATION
    assert "0007_orders_cleanup.py" in title
    assert "2 operations on order_notes, orders" in title
    assert len(title) <= 200
    # One approval per migration file; a migration with nothing destructive asks nothing.
    other = {**MIGRATION, "migration": "backend/migrations/versions/0008_more.py"}
    harmless = {"migration": "backend/migrations/versions/0009_add.py", "operations": []}
    found = task_approval_requests(
        later_build, migrations=[MIGRATION, other, harmless], upgrades=[]
    )
    assert [d["migration"] for _, _, d in found] == [MIGRATION["migration"], other["migration"]]


@pytest.mark.parametrize("validated", [None, SHA])
def test_major_upgrades_ask_in_runs_that_change_an_existing_application(
    validated: str | None,
) -> None:
    feature_run = SensitiveContext(validated_commit=validated, asks_upgrades=True)
    assert feature_run.applies
    more = [UPGRADE, *({**UPGRADE, "name": name} for name in ("vite", "zod", "axios"))]
    [(kind, title, details)] = task_approval_requests(feature_run, migrations=[], upgrades=more)
    assert kind == "dependency_major_upgrade"
    assert details == {"changes": more}
    assert title == "Major dependency upgrade: react, vite, zod and 1 more"
    assert task_approval_requests(feature_run, migrations=[], upgrades=[]) == []


def test_both_kinds_are_decidable_by_the_mapped_permissions() -> None:
    assert {"destructive_db_change", "dependency_major_upgrade"} == approvals.TASK_KINDS
    assert approvals.TASK_KINDS <= approvals.DECIDABLE
    assert {"plan", "budget_overrun"} <= approvals.DECIDABLE
    permission = approvals.APPROVAL_KIND_PERMISSION
    assert permission["destructive_db_change"] is ProjectPermission.APPROVE_DESTRUCTIVE_DB_CHANGE
    assert permission["dependency_major_upgrade"] is ProjectPermission.APPROVE_UPGRADE_OR_EGRESS
    # The kinds no feature raises yet stay undecidable.
    assert not {"network_egress", "deployment", "external_side_effect"} & approvals.DECIDABLE
    # Upgrades are asked about in the runs whose plans are approved by default.
    assert {"feature", "modernize", "migrate"} == approvals.APPROVAL_BY_DEFAULT


def test_the_same_payload_has_the_same_digest_so_it_is_not_asked_twice() -> None:
    again = {"operations": list(MIGRATION["operations"]), "migration": MIGRATION["migration"]}
    assert digest(MIGRATION) == digest(again)
    changed = {**MIGRATION, "operations": MIGRATION["operations"][:1]}
    assert digest(MIGRATION) != digest(changed)


def test_a_waiting_task_can_fail_when_its_approval_is_rejected() -> None:
    check_task_transition("waiting", TaskStatus.FAILED)  # rejected or expired
    check_task_transition("waiting", TaskStatus.READY)  # approved: it lands
    assert TaskStatus.FAILED in FAILED_TASK  # triage sees it like any failed task
    with pytest.raises(InvalidTransitionError):
        check_task_transition("completed", TaskStatus.FAILED)
