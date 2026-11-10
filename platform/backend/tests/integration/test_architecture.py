"""The architect's report becomes the project's architecture (13 §2.14, 05 §4.3): a version
with modules, served by the API, summarised in project memory, and replaced by the next one.
Real git and PostgreSQL; a scripted model."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.requirements import service as requirements
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.unit.test_architecture_spec import SPEC


def design(key: str, **overrides: Any) -> dict[str, Any]:
    return task(
        key,
        role="architect",
        task_type="design_architecture",
        owned_paths=["docs/architecture/**"],
        **overrides,
    )


def report(payload: dict[str, Any], path: str) -> list[tuple[str, dict[str, Any]]]:
    return [
        (
            "task.report",
            {
                "status": "completed",
                "summary": "Designed the architecture.",
                "changed_files": [path],
                "role_payload": payload,
            },
        )
    ]


async def test_architect_report_is_stored_and_served(world: World) -> None:  # noqa: F811
    w = world
    assert w.user is not None
    base = f"/api/v1/projects/{w.project}"
    assert (await w.user.get(f"{base}/architecture")).status_code == 404
    assert (await w.user.get(f"{base}/modules")).json() == {"items": []}
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await requirements.create(
            s,
            organization_id=w.org,
            project_id=w.project,
            kind="functional",
            title="Customers place orders",
            description="",
            created_by="user",
        )

    await plan(w, design("architecture"), design("revision", depends_on=["architecture"]))
    w.provider.turns = [
        [("fs.write_new", {"path": "docs/architecture/overview.md", "content": "# Overview\n"})],
        report({"architecture_spec": SPEC}, "docs/architecture/overview.md"),
    ]
    assert await w.execute("architecture") is Outcome.REPORTED

    found = (await w.user.get(f"{base}/architecture")).json()
    assert (found["version"], found["status"]) == (1, "approved")
    assert found["summary"] == "Modular monolith. One deployable keeps a small shop simple."
    assert found["stack"]["backend"] == "fastapi"
    assert [c["type"] for c in found["components"]] == ["module", "module", "integration"]
    assert found["data_model"]["entities"][0]["name"] == "Order"
    assert "### Orders" in found["markdown"]
    assert found["approved_at"] is not None
    modules = (await w.user.get(f"{base}/modules")).json()["items"]
    assert [(m["module_key"], m["kind"], m["depends_on"], m["status"]) for m in modules] == [
        ("catalog", "backend", [], "planned"),
        ("orders", "shared", ["catalog"], "planned"),
    ]
    assert modules[1]["paths"] == ["backend/app/orders/**", "frontend/src/features/orders/**"]
    # The module names its requirement, which now belongs to it.
    assert modules[1]["requirements"] == ["REQ-0001"]
    listed = (await w.user.get(f"{base}/requirements?module_key=orders")).json()["items"]
    assert [r["req_key"] for r in listed] == ["REQ-0001"]
    # Agents read the same architecture from project memory.
    [memory] = await owner_sql(
        w.owner_url,
        "SELECT content, owner_role FROM project_memory WHERE project_id = :p "
        "AND kind = 'architecture_summary' AND is_current",
        {"p": w.project},
    )
    assert memory[0].startswith("# Architecture v1")
    assert memory[1] == "architect"

    # A changed spec is a new version; the old one is superseded and its modules stay with it.
    await w.tick()
    changed = {**SPEC, "modules": [*SPEC["modules"], {"name": "Payments"}]}  # type: ignore[misc]
    w.provider.turns = [
        [("fs.write_new", {"path": "docs/architecture/payments.md", "content": "# Payments\n"})],
        report(changed, "docs/architecture/payments.md"),
    ]
    assert await w.execute("revision") is Outcome.REPORTED
    current = (await w.user.get(f"{base}/architecture")).json()
    assert (current["version"], current["status"]) == (2, "approved")
    versions = (await w.user.get(f"{base}/architecture/versions")).json()["items"]
    assert [(v["version"], v["status"]) for v in versions] == [(2, "approved"), (1, "superseded")]
    keys = [m["module_key"] for m in (await w.user.get(f"{base}/modules")).json()["items"]]
    assert keys == ["catalog", "orders", "payments"]
    counts = await owner_sql(
        w.owner_url, "SELECT count(*) FROM project_modules WHERE project_id = :p", {"p": w.project}
    )
    assert counts[0][0] == 5
    events = await owner_sql(
        w.owner_url,
        "SELECT payload ->> 'version' FROM run_events WHERE project_id = :p "
        "AND type = 'architecture.recorded' ORDER BY id",
        {"p": w.project},
    )
    assert [e[0] for e in events] == ["1", "2"]
