"""The starter-kit task (plan rule V14) runs without a model: the executor copies the platform's
kit, filled in with the project's name and roles, and it merges like any other task."""

from __future__ import annotations

from aifp.adapters import kits
from aifp.agents.planner import kit_plan
from aifp.agents.runtime import Outcome
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)


async def test_the_starter_kit_is_copied_without_a_model(world: World) -> None:  # noqa: F811
    w = world
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    planned = kit_plan(kit, kits.variables("Academy LMS", "Learn anything.", ["Student"]))
    await plan(
        w,
        task(
            "starter-kit",
            role="integrator",
            task_type="scaffold",
            owned_paths=list(planned.owned),
            gates=[],  # the gates need a sandbox; the kit's own checks are its tests
            kit={"key": planned.key, "values": dict(planned.values)},
        ),
    )
    assert await w.execute("starter-kit") is Outcome.REPORTED
    starter = await w.task("starter-kit")
    assert starter.status == "completed"
    assert starter.merged_commit is not None
    assert not w.provider.requests  # no model call at all

    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, roles, _ = await w.executor.workspace.git(repo, "show", "aif/run/1:app/core/roles.py")
    assert 'ROLES: tuple[str, ...] = ("admin", "student")' in roles
    _, readme, _ = await w.executor.workspace.git(repo, "show", "aif/run/1:README.md")
    assert readme.startswith("# Academy LMS")
    _, files, _ = await w.executor.workspace.git(repo, "ls-tree", "-r", "--name-only", "aif/run/1")
    assert {"app/main.py", "frontend/src/App.tsx", "tests/conftest.py", ".env.example"} <= set(
        files.split()
    )

    [execution] = await owner_sql(
        w.owner_url,
        "SELECT status, tool_turns, cost_usd, input_tokens FROM agent_executions",
    )
    assert tuple(execution) == ("reported", 0, 0, 0)
    [message] = await owner_sql(
        w.owner_url,
        "SELECT content::text FROM agent_messages WHERE type = 'assistant' ORDER BY seq",
    )
    assert "Started the application from the FastAPI + React starter kit" in message[0]


async def test_the_starter_kit_wears_the_projects_brand(world: World) -> None:  # noqa: F811
    """The brand chosen on the Look and feel page: the theme's tokens and fonts, the name and
    the uploaded logo go into the kit, still without a model."""
    w = world
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    await owner_sql(
        w.owner_url,
        "INSERT INTO project_brands (organization_id, project_id, app_name, theme_key, "
        "logo_kind, logo_media_type, logo, logo_sha256) VALUES (:o, :p, 'Ledger', 'emerald', "
        "'upload', 'image/png', :logo, 'sha')",
        {"o": w.org, "p": w.project, "logo": png},
    )
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    planned = kit_plan(kit, kits.variables("Shop", "Sell more.", ["Clerk"]))
    await plan(
        w,
        task(
            "starter-kit",
            role="integrator",
            task_type="scaffold",
            owned_paths=list(planned.owned),
            gates=[],
            kit={"key": planned.key, "values": dict(planned.values)},
        ),
    )
    assert await w.execute("starter-kit") is Outcome.REPORTED
    assert not w.provider.requests

    repo = w.executor.workspace.repo_dir(w.org, w.project)

    async def show(path: str) -> str:
        _, content, _ = await w.executor.workspace.git(repo, "show", f"aif/run/1:{path}")
        return content

    assert (await show("frontend/src/styles/theme.css")).startswith("/* Theme: Emerald Finance.")
    assert "import '@fontsource-variable/inter';" in await show("frontend/src/styles/fonts.ts")
    assert '"@fontsource-variable/inter": "^5.3.0"' in await show("frontend/package.json")
    config = await show("frontend/src/app/config.ts")
    assert "export const APP_NAME = 'Ledger';" in config
    assert "export const APP_LOGO = '/logo.png';" in config
    _, files, _ = await w.executor.workspace.git(repo, "ls-tree", "-r", "--name-only", "aif/run/1")
    assert "frontend/public/logo.png" in files.split()
    assert "frontend/public/logo.svg" not in files.split()
    [message] = await owner_sql(
        w.owner_url,
        "SELECT content::text FROM agent_messages WHERE type = 'assistant' ORDER BY seq",
    )
    assert "in the Emerald Finance theme with the uploaded logo" in message[0]


async def test_a_migration_takes_only_the_kits_design_system(world: World) -> None:  # noqa: F811
    """A migrated application's backend is the source's port: its React app takes the kit's
    frontend part (kits.PARTS), the design system without what calls the kit's own API."""
    w = world
    await plan(
        w,
        task(
            "frontend-scaffold",
            role="frontend_dev",
            task_type="scaffold",
            owned_paths=["frontend/**"],
            gates=[],
            kit={"key": kits.FASTAPI_REACT, "part": "frontend", "values": {"roles": ["editor"]}},
        ),
    )
    assert await w.execute("frontend-scaffold") is Outcome.REPORTED
    assert not w.provider.requests  # no model call at all
    repo = w.executor.workspace.repo_dir(w.org, w.project)
    _, listed, _ = await w.executor.workspace.git(repo, "ls-tree", "-r", "--name-only", "aif/run/1")
    files = set(listed.split())
    assert {"frontend/src/components/Select.tsx", "frontend/src/styles/style.css",
            "frontend/src/auth/AuthLayout.tsx", "frontend/package.json"} <= files  # fmt: skip
    assert not {"app/main.py", "frontend/src/api/client.ts", "frontend/src/auth/AuthContext.tsx",
                "frontend/src/layout/AppShell.tsx", "frontend/src/main.tsx"} & files  # fmt: skip
    [message] = await owner_sql(
        w.owner_url,
        "SELECT content::text FROM agent_messages WHERE type = 'assistant' ORDER BY seq",
    )
    assert "Started the React app from the FastAPI + React starter kit" in message[0]


async def test_an_unknown_kit_part_fails_the_task(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task(
            "frontend-scaffold",
            role="frontend_dev",
            task_type="scaffold",
            owned_paths=["frontend/**"],
            gates=[],
            kit={"key": kits.FASTAPI_REACT, "part": "mobile", "values": {}},
        ),
    )
    assert await w.execute("frontend-scaffold") is Outcome.FAILED
    assert not w.provider.requests
