"""Agent definitions and the PlaybookLoader (04 §5-6): every role renders deterministically within
the L1 budget, non-interactive rewrites apply, and drifted sources are refused."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from aifp.agents.definitions import load_definitions
from aifp.agents.playbooks import (
    HUMAN_ASK_RULE,
    L1_TOKEN_BUDGET,
    PlaybookError,
    PlaybookLoader,
    rewrite,
    select_sections,
)
from aifp.tools.specs import TOOLS

ROLES = {
    "orchestrator", "requirements_analyst", "research", "architect", "database", "uiux",
    "frontend_dev", "backend_dev", "integrator", "migration", "testing", "debugging",
    "code_review", "devops", "documentation", "security",
}  # fmt: skip


def test_all_sixteen_roles_are_defined_with_their_tools() -> None:
    definitions = load_definitions()
    assert set(definitions) == ROLES
    backend = definitions["backend_dev"]
    assert {"fs.apply_patch", "exec.run", "task.report", "human.ask"} <= backend.tools
    review = definitions["code_review"]
    assert not review.tools & {"fs.write_new", "fs.apply_patch", "fs.move", "fs.delete"}
    assert definitions["architect"].write_scope == ("docs/architecture/**", "docs/adr/**")
    assert definitions["orchestrator"].kind == "planner"
    assert all(d.tools & set(TOOLS) for d in definitions.values())  # every role can report


@pytest.mark.parametrize("role", sorted(ROLES))
def test_every_role_renders_within_budget_and_deterministically(role: str) -> None:
    loader = PlaybookLoader()
    first = loader.render(role)
    second = PlaybookLoader().render(role)
    assert first.sha256 == second.sha256 == hashlib.sha256(first.text.encode()).digest()
    assert first.tokens <= L1_TOKEN_BUDGET
    assert f"You are the {role} agent" in first.text
    assert "task.report" in first.text
    for banned in ("AskUserQuestion", "config.yaml", "TaskCreate", "{{"):
        assert banned not in first.text
    assert any(s["included"] for s in first.sources) or not first.sources


BACKEND, FRONTEND = "Production standards: backend", "Production standards: frontend"
STANDARDS = {
    "backend_dev": (BACKEND,),
    "database": (BACKEND,),
    "frontend_dev": (FRONTEND,),
    "uiux": (FRONTEND,),
    "integrator": (BACKEND, FRONTEND),
    "debugging": (BACKEND, FRONTEND),
    "migration": (BACKEND, FRONTEND),
    "code_review": ("Production checklist",),
    "security": ("Production checklist",),
    "devops": ("Production standards: delivery",),
}


@pytest.mark.parametrize(("role", "headings"), sorted(STANDARDS.items()))
def test_roles_that_write_or_judge_code_carry_the_production_standards(
    role: str, headings: tuple[str, ...]
) -> None:
    text = PlaybookLoader().render(role).text
    first_reference = text.find("## Reference:")
    for heading in headings:
        at = text.find(f"## {heading}")
        assert at > 0, heading
        # Ahead of every skill reference: the token budget never drops them.
        assert first_reference == -1 or at < first_reference
    if "Production checklist" in headings:
        for check in ("dangerouslySetInnerHTML", "BackgroundTasks", "N+1", "rate limit", "index"):
            assert check in text


def test_section_selection_includes_nested_headings() -> None:
    text = (
        "# Top\nintro\n## Keep\nkept\n### Inner\ninner\n## Drop\ndropped\n"
        "```\n## Not a heading\n```\n"
    )
    selected = select_sections(text, ["Keep", "Inner"])
    assert "kept" in selected
    assert "inner" in selected
    assert "dropped" not in selected
    with pytest.raises(PlaybookError, match="not found"):
        select_sections(text, ["Missing"])


def test_rewrite_rules_make_skills_non_interactive() -> None:
    source = (
        "Use AskUserQuestion to confirm.\nThen ask the user again.\n"
        "Read .ai-factory/config.yaml first.\nRun git commit -m x.\nKeep this line.\n"
        "Path: {{skills_dir}}/x\n"
    )
    out = rewrite(source)
    assert out.count(HUMAN_ASK_RULE) == 1
    assert "Keep this line." in out
    for removed in ("config.yaml", "git commit", "{{skills_dir}}", "AskUserQuestion"):
        assert removed not in out


def test_comments_in_platform_files_are_notes_never_rendered(tmp_path: Path) -> None:
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "x.md").write_text("# Guide\nAlways test.\n")
    playbooks = tmp_path / "platform" / "playbooks"
    for folder in ("common", "roles", "standards"):
        (playbooks / folder).mkdir(parents=True)
    (playbooks / "common" / "platform-rules.md").write_text(
        "You are the {role} agent. task.report\n"
    )
    (playbooks / "roles" / "backend_dev.md").write_text("# Role\nKeep. <!-- inline note -->\n")
    (playbooks / "standards" / "product.md").write_text(
        "## Product\n- P1 Rule.\n<!--\nSources:\n- https://example.test/a\n-->\n"
    )
    (playbooks / "manifest.yaml").write_text(
        "skills_commit: abc\nroles:\n  backend_dev:\n    standards: [product]\n"
        "    sources:\n      - path: skills/x.md\n"
    )
    text = PlaybookLoader(tmp_path).render("backend_dev").text
    assert "Keep." in text
    assert "- P1 Rule." in text
    for note in ("<!--", "inline note", "Sources:", "example.test"):
        assert note not in text


def test_drifted_sources_are_refused(tmp_path: Path) -> None:
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "x.md").write_text("# Guide\nAlways test.\n")
    playbooks = tmp_path / "platform" / "playbooks"
    (playbooks / "common").mkdir(parents=True)
    (playbooks / "roles").mkdir()
    (playbooks / "common" / "platform-rules.md").write_text(
        "You are the {role} agent. task.report\n"
    )
    (playbooks / "roles" / "backend_dev.md").write_text("# Role\n")
    (playbooks / "manifest.yaml").write_text(
        "skills_commit: abc\nroles:\n  backend_dev:\n    sources:\n      - path: skills/x.md\n"
        "files:\n  skills/x.md: " + "0" * 64 + "\n"
    )
    with pytest.raises(PlaybookError, match="changed since it was pinned"):
        PlaybookLoader(tmp_path).render("backend_dev")
