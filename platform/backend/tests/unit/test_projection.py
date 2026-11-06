"""The `.ai-factory/` projection renderer (14 §10, E3.12) and the context-tool section splitter:
deterministic output in the CLI formats, with the original request kept verbatim."""

from __future__ import annotations

from datetime import date

from aifp.tools.context_tools import sections
from aifp.workspace.projection import PlanTask, ProjectionInput, render, slugify

REQUEST = (
    "Create a FastAPI service with /health and an in-memory /items CRUD, with tests.\n  Use pytest."
)


def projection(**overrides: object) -> ProjectionInput:
    base: dict[str, object] = {
        "project_name": "Items",
        "run_no": 3,
        "created": date(2026, 11, 6),
        "original_request": REQUEST,
        "tech_stack": {"backend": "fastapi", "language": "python", "flags": {"x": 1}},
        "tasks": (
            PlanTask("scaffold", "Scaffold", "completed", role="integrator", gates=("compile",)),
            PlanTask("items-api", "Items  CRUD", "completed", ("scaffold",), role="backend_dev"),
            PlanTask("items-tests", "Items tests", "running", ("items-api",), role="testing"),
            PlanTask("docs", "Docs", "skipped", ("scaffold",), role="documentation"),
            PlanTask("debug-final-1", "Fix the failing unit_tests gate", "pending", inserted=True),
        ),
    }
    base.update(overrides)
    return ProjectionInput(**base)  # type: ignore[arg-type]


def test_renders_the_cli_files_deterministically() -> None:
    files = render(projection())
    assert list(files) == [
        ".ai-factory/DESCRIPTION.md",
        ".ai-factory/plans/3-create-a-fastapi-service-with-health.md",
    ]
    assert render(projection()) == files  # byte-identical: no commit when nothing changed
    assert all(b"\r" not in data and data.endswith(b"\n") for data in files.values())


def test_plan_uses_the_cli_full_plan_format() -> None:
    text = render(projection())[".ai-factory/plans/3-create-a-fastapi-service-with-health.md"]
    assert text.decode() == (
        "# Implementation Plan: Items, run 3\n"
        "\n"
        "Branch: aif/run/3\n"
        "Created: 2026-11-06\n"
        "\n"
        "## Original Request\n"
        "Create a FastAPI service with /health and an in-memory /items CRUD, with tests.\n"
        "  Use pytest.\n"
        "\n"
        "## Settings\n"
        "- Testing: yes\n"
        "- Logging: standard\n"
        "- Docs: no\n"
        "- Commit strategy: incremental\n"
        "\n"
        "## Tasks\n"
        "\n"
        "### Phase 1\n"
        "- [x] Task 1: Scaffold\n"
        "\n"
        "### Phase 2\n"
        "- [x] Task 2: Items CRUD (depends on 1)\n"
        "- [x] Task 3: Docs (depends on 1) (skipped)\n"
        "\n"
        "### Phase 3\n"
        "- [ ] Task 4: Items tests (depends on 2)\n"
        "\n"
        "### Phase 4: Fixes from checkpoint validation\n"
        "- [ ] Task 5: Fix the failing unit_tests gate\n"
    )


def test_plan_without_a_request_omits_the_section() -> None:
    files = render(projection(original_request=None))
    text = files[".ai-factory/plans/3-plan.md"].decode()
    assert "## Original Request" not in text


def test_description_falls_back_to_the_project_row() -> None:
    text = render(projection(project_description="An items service."))[
        ".ai-factory/DESCRIPTION.md"
    ].decode()
    assert text == (
        "# Items\n\n## Overview\nAn items service.\n\n"
        "## Tech Stack\n- **Backend:** fastapi\n- **Language:** python\n"
    )


def test_memory_wins_and_optional_files_appear_with_their_memory() -> None:
    files = render(
        projection(
            project_summary="Items is a small CRUD service.\r\n",
            architecture_summary="# Architecture: Layered\n\n## Overview\nRouters call services.",
            conventions=(("", "- Use type hints."), ("backend", "- Routers stay thin.")),
            tasks=(),
        )
    )
    assert files[".ai-factory/DESCRIPTION.md"] == b"# Items\n\nItems is a small CRUD service.\n"
    assert files[".ai-factory/ARCHITECTURE.md"].startswith(b"# Architecture: Layered\n")
    assert files[".ai-factory/RULES.md"].decode() == (
        "# Project Rules\n\n"
        "> Short, actionable rules and conventions for this project. "
        "Loaded automatically by /aif-implement.\n\n"
        "## Rules\n\n- Use type hints.\n\n### backend\n\n- Routers stay thin.\n"
    )
    assert not any("/plans/" in path for path in files)  # no tasks, no plan file


def test_slugify() -> None:
    assert slugify("Build a To-Do app: React + FastAPI!") == "build-a-to-do-app-react"
    assert slugify("???") == "plan"


def test_sections_split_at_headings_or_paragraphs() -> None:
    spec = "Intro.\n\n## REQ-0001 Health\nGET /health\n\n## REQ-0002 Items\nCRUD on /items\n"
    assert sections(spec) == [
        "Intro.",
        "## REQ-0001 Health\nGET /health",
        "## REQ-0002 Items\nCRUD on /items",
    ]
    assert sections("a\n\nb\n  \nc") == ["a", "b", "c"]
