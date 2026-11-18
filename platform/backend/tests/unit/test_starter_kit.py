"""The starter kit (plan rule V14): a new application on the default stack starts from the
platform's vetted foundation, copied without a model, and the plan only builds features."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from aifp.adapters import kits
from aifp.agents.planner import kit_plan, rules_text
from aifp.orchestrator.plan import KIT_GATES, KIT_TASK, validate

REACT = {
    "backend": {"framework": "fastapi", "language": "python"},
    "frontend": {"framework": "react", "language": "typescript"},
    "database": {"engine": "postgresql"},
}


def kit() -> kits.Kit:
    found = kits.load(kits.FASTAPI_REACT)
    assert found is not None
    return found


def test_the_kit_is_chosen_for_the_default_stack_only() -> None:
    assert kits.for_stack(REACT) == "fastapi-react"
    assert (
        kits.for_stack({"backend": {"framework": "express"}, **{"frontend": REACT["frontend"]}})
        is None
    )
    assert kits.for_stack({**REACT, "frontend": {"framework": "vue"}}) is None
    assert kits.for_stack({**REACT, "database": {"engine": "mysql"}}) is None
    # No frontend chosen: a backend service gets no React app, a product with screens does.
    assert kits.for_stack({"backend": {"framework": "fastapi"}}) is None
    assert kits.for_stack({}) is None
    assert kits.for_stack({}, screens=True) == "fastapi-react"
    assert kits.load("../secrets") is None
    assert kits.load("no-such-kit") is None


def test_values_are_safe_and_roles_put_admin_first() -> None:
    values = kits.variables(
        'Academy "LMS" <beta>\n',
        "Learn anything.`rm -rf`",
        ["Administrator", "Instructor", "Teaching Assistant", "instructor"],
    )
    assert values.app_name == "Academy LMS beta"
    assert values.app_slug == "academy-lms-beta"
    assert values.tagline == "Learn anything.rm -rf"
    assert values.roles == ("admin", "instructor", "teaching_assistant")
    assert values.default_role == "teaching_assistant"  # the least privileged signs up
    plain = kits.variables("Shop")
    assert (plain.roles, plain.default_role, plain.tagline) == (
        ("admin", "member"),
        "member",
        "Shop",
    )


def test_the_rendered_kit_has_no_placeholders_left() -> None:
    values = kits.variables("Academy LMS", "A learning platform.", ["Instructor", "Student"])
    files = kits.render(kit(), values)
    assert "kit.yaml" not in files
    assert {"app/main.py", "frontend/package.json", "migrations/versions/0001_users.py"} <= set(
        files
    )
    for path, data in files.items():
        text = data.decode("utf-8")
        assert not re.search(
            r"__[A-Z_]+__", text.replace("__init__", "").replace("__name__", "")
        ), path
    roles = files["app/core/roles.py"].decode()
    assert 'ROLES: tuple[str, ...] = ("admin", "instructor", "student")' in roles
    assert 'DEFAULT_ROLE = "student"' in roles
    config = files["frontend/src/app/config.ts"].decode()
    assert "export const ROLES: readonly string[] = ['admin', 'instructor', 'student'];" in config
    assert json.loads(files["frontend/package.json"])["name"] == "academy-lms-frontend"


def test_writing_keeps_files_a_project_already_has(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("ours", encoding="utf-8")
    written = kits.write(tmp_path, {"README.md": b"kit", "app/main.py": b"app"})
    assert written == ["app/main.py"]
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "ours"


def graph(*tasks: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "tasks": list(tasks), "checkpoints": []}


def task(key: str, **extra: Any) -> dict[str, Any]:
    return {
        "key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
        "spec": f"Build {key}.", "requirements": [], "owned_paths": [f"app/modules/{key}/**"],
        "depends_on": [], "gates": ["compile"], "priority": 50, **extra,
    }  # fmt: skip


def test_v14_starts_the_plan_from_the_kit() -> None:
    planned = kit_plan(kit(), kits.variables("Academy", "", ["Student"]))
    assert {"app/**", "frontend/**", "tests/**", "requirements.txt", ".env.example"} <= set(
        planned.owned
    )
    plan = validate(
        graph(task("courses"), task("grades", depends_on=["courses"])),
        stages=True,
        request="Build an LMS.",
        kit=planned,
    )
    by_key = {t.key: t for t in plan.tasks}
    starter = plan.tasks[0]
    assert (starter.key, starter.role, starter.task_type) == (KIT_TASK, "integrator", "scaffold")
    assert starter.gates == KIT_GATES
    assert starter.kit == {"key": "fastapi-react", "values": dict(planned.values)}
    assert starter.depends_on == ()  # it runs alongside the analysis stages
    # The first development task waits for the kit and the design; later ones follow it.
    assert KIT_TASK in by_key["courses"].depends_on
    assert "architecture-design" in by_key["courses"].depends_on
    assert KIT_TASK not in by_key["grades"].depends_on
    assert KIT_TASK not in by_key["requirements-analysis"].depends_on
    assert "V14 added starter-kit: the application starts from the FastAPI + React starter kit" in (
        plan.notes
    )
    # A stored plan keeps its kit task when a build re-validates it.
    stored = plan.snapshot()  # as POST /execute rebuilds a plan run's graph
    again = validate(
        {"schema_version": 1, "tasks": stored["tasks"], "checkpoints": stored["checkpoints"]}
    )
    assert again.tasks[0].kit == starter.kit


def test_the_planner_is_told_what_the_kit_provides() -> None:
    with_kit = rules_text(kit=kit())
    assert "starts from the platform's starter kit" in with_kit
    assert "defineFeature" in with_kit
    assert "Start with a `scaffold` task" not in with_kit
    assert "a `frontend-scaffold` task" not in with_kit
    plain = rules_text()
    assert "Start with a `scaffold` task" in plain
    assert "a `frontend-scaffold` task" in plain
    assert "starter kit" not in plain
