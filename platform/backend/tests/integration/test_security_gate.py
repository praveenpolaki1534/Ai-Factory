"""The basic ``security`` gate end to end (08 §B2): the committed files are scanned for
credentials, and a dependency audit that cannot run is reported as not run. Scripted agents and
a local development sandbox (no egress); no real model is called."""

from __future__ import annotations

from typing import Any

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
from tests.integration.test_gates_runtime import APP, gates_on

SERVICE = task("service", owned_paths=["app/**", "requirements.txt"], gates=["compile", "security"])
# A key in the format of a real provider key, made for this test.
LEAKED = "sk-ant-" + "t3stK3yT3stK3yT3stK3yT3stK3y"


def turns(files: dict[str, str]) -> list[Any]:
    return [
        [("fs.write_new", {"path": path, "content": content}) for path, content in files.items()],
        [
            (
                "task.report",
                {"status": "completed", "summary": "Service.", "changed_files": list(files)},
            )
        ],
    ]


async def gate_row(w: World) -> tuple[str, dict[str, Any], int]:
    [row] = await owner_sql(
        w.owner_url,
        "SELECT status, result, cardinality(evidence_exec_ids) FROM quality_gate_results "
        "WHERE gate_type = 'security'",
    )
    return row[0], row[1], row[2]


async def test_clean_code_passes_and_an_audit_that_cannot_run_is_said_so(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(
        {"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\nuvicorn\n"}
    )
    await w.execute("service")
    status, result, execs = await gate_row(w)
    # Nothing leaked, but the dependencies were not audited: never a plain pass.
    assert status == "warn", result
    assert execs == 0
    assert result["blockers"] == []
    assert result["metrics"]["files_scanned"] >= 3
    [audit] = result["metrics"]["audits"]
    assert (audit["tool"], audit["ran"]) == ("pip-audit", False)
    assert "dependency audit not run (pip-audit:" in result["reason"]
    assert (await w.task("service")).status == "completed"  # a warning does not block


async def test_a_committed_credential_fails_the_gate(world: World) -> None:  # noqa: F811
    w = world
    gates_on(w)
    await plan(w, SERVICE)
    w.provider.turns = turns(
        {
            "app/__init__.py": "",
            "app/main.py": APP,
            "app/settings.py": f'PROVIDER_KEY = "{LEAKED}"\n',
        }
    )
    await w.execute("service")
    status, result, _ = await gate_row(w)
    assert status == "fail", result
    [blocker] = result["blockers"]
    assert (blocker["file"], blocker["source"]) == ("app/settings.py", "secret_scan")
    assert "anthropic_key" in blocker["rules"]
    stored = await owner_sql(
        w.owner_url,
        "SELECT result::text FROM quality_gate_results WHERE gate_type = 'security'",
    )
    assert LEAKED not in stored[0][0]  # the path and the rule, never the value
    assert (await w.task("service")).merged_commit is None
