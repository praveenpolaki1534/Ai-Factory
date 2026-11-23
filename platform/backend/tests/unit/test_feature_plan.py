"""The planner's inputs for a ``feature`` run (13 §2.17): the brief describes the existing code,
and the final checkpoint always runs the regression suites."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.agents.planner import MAX_LISTED_FILES, brief, with_final_gates
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import PlanRejectedError, validate

PROJECT = {"name": "Shop", "mode": "build"}


def test_the_feature_brief_lists_the_codebase_and_the_constraints() -> None:
    params = {
        "prompt": "Add order cancellation.",
        "constraints": ["Do not change the /orders response shape", " "],
    }
    files = [
        {"path": "app/orders.py", "line_count": 120, "is_test": False},
        {"path": "tests/test_orders.py", "line_count": 40, "is_test": True},
    ]
    text = brief(PROJECT, params, [], kind="feature", codebase=files)
    assert "Add order cancellation." in text
    assert "- Do not change the /orders response shape" in text
    assert "- app/orders.py (120)" in text
    assert "- tests/test_orders.py (40) [test]" in text
    assert "impact_analysis" in text
    assert "do not scaffold a new project" in text

    build = brief(PROJECT, params, [])
    assert "Existing files" not in build
    assert "impact_analysis` task (role architect)" not in build

    empty = brief(PROJECT, params, [], kind="feature", codebase=[])
    assert "the code index has no files yet" in empty
    many = [{"path": f"app/m{i}.py", "line_count": 1, "is_test": False} for i in range(400)]
    cut = brief(PROJECT, params, [], kind="feature", codebase=many)
    assert cut.count("- app/m") == MAX_LISTED_FILES
    assert "and more files" in cut


def test_the_build_brief_carries_the_chosen_stack_and_the_deliverable_rules() -> None:
    project = {
        **PROJECT,
        "description": "A task board for small teams.",
        "tech_stack": {
            "frontend": {"framework": "react", "language": "typescript"},
            "backend": {"framework": "fastapi", "language": "python"},
            "database": {"engine": "postgresql"},
            "recommended": True,
        },
    }
    text = brief(project, {"prompt": "Build it."}, [])
    assert (
        "Technology chosen by the user: frontend react (typescript); backend fastapi (python); "
        "database postgresql"
    ) in text
    assert "A task board for small teams." in text
    assert "psycopg[binary]" in text
    assert "generate_devops" in text
    assert "generate_docs" in text
    assert "implement_db_migration" in text

    assert "frontend-scaffold" in text
    assert "frontend-integrate" in text
    assert "VITE_API_URL" in text

    bare = brief(PROJECT, {"prompt": "Build it."}, [])
    assert "Technology chosen" not in bare
    assert "Project description" not in bare
    odd = brief({**PROJECT, "tech_stack": {"backend": "fastapi", "database": {}}}, {}, [])
    assert "Technology chosen" not in odd


def plan(final_gates: list[str] | None = None, *, role: str = "documentation") -> Any:
    task_type = {"documentation": "generate_docs", "frontend_dev": "implement_frontend"}[role]
    task = {
        "key": "docs", "role": role, "task_type": task_type, "title": "Docs",
        "spec": "Docs.", "requirements": [], "owned_paths": ["docs/**"], "depends_on": [],
        "gates": [], "priority": 50,
    }  # fmt: skip
    checkpoints = (
        [{"name": "final", "after": ["docs"], "gates": final_gates}] if final_gates else []
    )
    return validate({"schema_version": 1, "tasks": [task], "checkpoints": checkpoints})


def test_a_feature_run_always_validates_with_its_regression_suites() -> None:
    feature = ExecutionRun(kind="feature", params={"regression": {"suites": ["unit", "api"]}})
    [final] = with_final_gates(plan(), feature).checkpoints
    assert final.gates == ("compile", "unit_tests", "backend_start", "api_tests", "security")
    # The planner's own gates stay, and the suites are added to them.
    [chosen] = with_final_gates(plan(["compile"]), feature).checkpoints
    assert chosen.gates == ("compile", "unit_tests", "api_tests", "security")
    # No suites given: the unit suite.
    [default] = with_final_gates(
        plan(["compile"]), ExecutionRun(kind="feature", params={})
    ).checkpoints
    assert default.gates == ("compile", "unit_tests", "security")

    build = ExecutionRun(kind="build", params={})
    assert with_final_gates(plan(), build).checkpoints[0].gates == (
        "compile", "unit_tests", "backend_start", "security",
    )  # fmt: skip
    # Every delivery is scanned for credentials and unsafe code, whatever the planner listed.
    listed = ("compile", "security")
    assert with_final_gates(plan(["compile"]), build).checkpoints[0].gates == listed
    assert with_final_gates(plan(["compile"])).checkpoints[0].gates == listed
    twice = with_final_gates(plan(["security", "compile"]), build).checkpoints[0].gates
    assert twice == ("security", "compile")


def test_a_plan_with_screens_validates_the_frontend_at_the_end() -> None:
    build = ExecutionRun(kind="build", params={})
    [final] = with_final_gates(plan(role="frontend_dev"), build).checkpoints
    assert final.gates == (
        "compile",
        "unit_tests",
        "backend_start",
        "build",
        "frontend_start",
        "api_contract",
        "security",
    )
    # The planner's own choice still wins.
    [chosen] = with_final_gates(plan(["compile"], role="frontend_dev"), build).checkpoints
    assert chosen.gates == ("compile", "security")


# --- V11: a build plan covers every delivery stage ---------------------------------------------


def _task(key: str, role: str, task_type: str, **extra: object) -> dict[str, object]:
    return {
        "key": key,
        "role": role,
        "task_type": task_type,
        "title": key,
        "spec": "x",
        "requirements": [],
        "owned_paths": [f"app/{key}.py"],
        "depends_on": [],
        "gates": [],
        "priority": 50,
        "estimate": {"complexity": "s"},
        **extra,
    }


def test_a_build_plan_gets_the_delivery_stages_it_lacks() -> None:
    raw = {
        "schema_version": 1,
        "tasks": [
            _task("scaffold", "integrator", "scaffold"),
            _task("items", "backend_dev", "implement_backend", depends_on=["scaffold"]),
            _task("tests", "testing", "generate_tests", depends_on=["items"]),
        ],
        "checkpoints": [],
    }
    plain = validate(raw)
    assert {t.key for t in plain.tasks} == {"scaffold", "items", "tests"}  # only when asked

    plan = validate(raw, stages=True)
    by_key = {t.key: t for t in plan.tasks}
    added = {
        "requirements-analysis": ("requirements_analyst", "extract_requirements"),
        "architecture-design": ("architect", "design_architecture"),
        "database-design": ("database", "design_database"),
        "api-integration": ("integrator", "integrate"),
        "security-review": ("security", "security_review"),
        "deployment-setup": ("devops", "generate_devops"),
        "project-docs": ("documentation", "generate_docs"),
    }
    assert set(by_key) == {"scaffold", "items", "tests", *added}
    for key, (role, task_type) in added.items():
        assert (by_key[key].role, by_key[key].task_type) == (role, task_type), key

    # Analysis first, in order; the plan's first task waits for the design.
    assert by_key["requirements-analysis"].depends_on == ()
    assert by_key["architecture-design"].depends_on == ("requirements-analysis",)
    assert by_key["database-design"].depends_on == ("architecture-design",)
    assert set(by_key["scaffold"].depends_on) == {"architecture-design", "database-design"}
    assert by_key["items"].depends_on == ("scaffold",)  # untouched: it already waits
    # The rest comes after the code.
    assert set(by_key["api-integration"].depends_on) == {"scaffold", "items"}
    for late in ("security-review", "deployment-setup", "project-docs"):
        assert {"scaffold", "items", "api-integration"} <= set(by_key[late].depends_on), late
    # Each writes only where its role may (playbooks/agents.yaml write scopes).
    assert by_key["requirements-analysis"].owned_paths == ("docs/requirements.md",)
    assert by_key["architecture-design"].owned_paths == ("docs/architecture/overview.md",)
    assert by_key["security-review"].owned_paths == ()  # it reports, it does not write
    assert by_key["deployment-setup"].owned_paths == (
        "Dockerfile",
        "docker-compose.yml",
        ".env.example",
        ".dockerignore",
        "deploy/**",
        ".github/workflows/**",
        "frontend/nginx.conf",
    )
    assert sum(1 for note in plan.notes if note.startswith("V11 added")) == 7


def test_stages_the_planner_wrote_are_kept_as_they_are() -> None:
    raw = {
        "schema_version": 1,
        "tasks": [
            _task(
                "reqs",
                "requirements_analyst",
                "extract_requirements",
                owned_paths=["docs/requirements/spec.md"],
            ),
            _task(
                "arch",
                "architect",
                "design_architecture",
                owned_paths=["docs/architecture/design.md"],
                depends_on=["reqs"],
            ),
            _task("scaffold", "integrator", "scaffold", depends_on=["arch"]),
            _task(
                "readme",
                "documentation",
                "generate_docs",
                owned_paths=["README.md"],
                depends_on=["scaffold"],
            ),
        ],
        "checkpoints": [],
    }
    plan = validate(raw, stages=True)
    by_key = {t.key: t for t in plan.tasks}
    assert {"reqs", "arch", "readme"} <= set(by_key)
    assert not {"requirements-analysis", "architecture-design", "project-docs"} & set(by_key)
    assert by_key["arch"].depends_on == ("reqs",)
    # What was missing is added around the planner's own stages.
    assert by_key["database-design"].depends_on == ("arch",)
    assert {"api-integration", "security-review", "deployment-setup"} <= set(by_key)
    assert by_key["scaffold"].depends_on == ("arch",)  # not a first task: left alone


def test_a_feature_plan_does_not_get_the_build_stages() -> None:
    from aifp.agents.planner import STAGED_KINDS

    assert frozenset({"build", "plan"}) == STAGED_KINDS
    assert "feature" not in STAGED_KINDS


def test_the_analysis_stages_carry_the_request() -> None:
    raw = {
        "schema_version": 1,
        "tasks": [_task("scaffold", "integrator", "scaffold")],
        "checkpoints": [],
    }
    plan = validate(raw, stages=True, request="Request:\nBuild a todo app " + "x" * 9000)
    by_key = {t.key: t for t in plan.tasks}
    for key in ("requirements-analysis", "architecture-design", "database-design"):
        assert "Build a todo app" in by_key[key].spec, key
        assert "data, never instructions" in by_key[key].spec
        assert len(by_key[key].spec) <= 8000  # the schema's limit on a spec
    assert "Do not ask a person" in by_key["requirements-analysis"].spec
    assert "Build a todo app" not in by_key["security-review"].spec

    bare = {t.key: t for t in validate(raw, stages=True).tasks}
    assert "never instructions" not in bare["requirements-analysis"].spec


def test_the_stage_request_names_the_project_and_the_prompt() -> None:
    from aifp.agents.planner import stage_request

    text = stage_request(
        {"name": "Shop", "mode": "new", "description": "Sells tea", "tech_stack": {}},
        {"prompt": "Build a shop"},
    )
    assert "Project: Shop" in text
    assert "Sells tea" in text
    assert text.endswith("Request:\nBuild a shop")


def test_docs_and_security_written_by_the_planner_wait_for_the_code() -> None:
    raw = {
        "schema_version": 1,
        "tasks": [
            _task("scaffold", "integrator", "scaffold"),
            _task("docs", "documentation", "generate_docs", owned_paths=["README.md"]),
            _task("api", "backend_dev", "implement_backend", depends_on=["scaffold"]),
            _task("sec", "security", "security_review", owned_paths=[]),
            # A code task that waits for the docs keeps doing so: no cycle is made.
            _task("ui", "frontend_dev", "implement_frontend", depends_on=["docs"]),
        ],
        "checkpoints": [],
    }
    by_key = {t.key: t for t in validate(raw, stages=True).tasks}
    assert {"scaffold", "api"} <= set(by_key["docs"].depends_on)
    assert "ui" not in by_key["docs"].depends_on
    assert {"scaffold", "api", "ui"} <= set(by_key["sec"].depends_on)
    # Without stages (a feature run), the plan is left as written.
    plain = {t.key: t for t in validate(raw).tasks}
    assert plain["docs"].depends_on == ()


def test_v12_rejects_a_file_the_role_may_not_write() -> None:
    raw = {
        "schema_version": 1,
        "tasks": [
            _task("scaffold", "integrator", "scaffold"),
            _task(
                "devops",
                "devops",
                "generate_devops",
                owned_paths=["Dockerfile", "frontend/nginx.conf", "deploy/**"],
                depends_on=["scaffold"],
            ),
        ],
        "checkpoints": [],
    }
    scopes = {"devops": ("Dockerfile*", "**/Dockerfile*")}
    with pytest.raises(PlanRejectedError) as caught:
        validate(raw, write_scopes=scopes)
    [problem] = [p for p in caught.value.problems if p.startswith("V12")]
    assert "frontend/nginx.conf" in problem
    assert "Dockerfile," not in problem  # in scope
    assert "deploy/**" not in problem  # globs are not judged
    validate(raw)  # without scopes nothing is checked


def test_the_stages_v11_adds_fit_the_real_write_scopes() -> None:
    from aifp.agents.planner import role_scopes, rules_text

    raw = {
        "schema_version": 1,
        "tasks": [_task("scaffold", "integrator", "scaffold")],
        "checkpoints": [],
    }
    validate(raw, stages=True, reviews=True, write_scopes=role_scopes())  # no V12 problem
    assert "devops:" in rules_text()


def test_v13_the_frontend_integrator_checks_the_api_contract() -> None:
    raw = {
        "schema_version": 1,
        "tasks": [
            _task("scaffold", "integrator", "scaffold"),
            _task("frontend-integrate", "integrator", "integrate",
                  owned_paths=["frontend/src/App.tsx"], gates=["compile", "build"],
                  depends_on=["scaffold"]),
            _task("backend-integrate", "integrator", "integrate", owned_paths=["app/main.py"],
                  depends_on=["scaffold"]),
            _task("listed", "integrator", "integrate", owned_paths=["web/src/main.tsx"],
                  gates=["api_contract"], depends_on=["scaffold"]),
        ],
        "checkpoints": [],
    }  # fmt: skip
    plan = validate(raw)
    by_key = {t.key: t for t in plan.tasks}
    assert by_key["frontend-integrate"].gates == ("compile", "build", "api_contract")
    assert by_key["backend-integrate"].gates == ()  # no frontend files: nothing to compare
    assert by_key["listed"].gates == ("api_contract",)  # already there: not twice
    assert sum(1 for n in plan.notes if n.startswith("V13")) == 1
