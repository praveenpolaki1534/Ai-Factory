"""PlaybookLoader (04 §6): the role's L1 prompt, rendered deterministically.

Pipeline for a role:

1. read ``platform/playbooks/manifest.yaml``; refuse a source whose sha256 differs from the
   manifest's ``files`` block (drift must be reviewed and re-pinned, 04 §6.4);
2. select the listed sections (an ATX heading and its subtree, fenced code respected) or the whole
   file; ``render: false`` sources are reference only;
3. apply the non-interactive rewrite rules (04 §6.2): interactive questions become the
   ``human.ask`` rule, CLI config loading, task-list and git steps are removed, CLI template
   variables are dropped, and a glossary maps CLI tool names to canonical tools;
4. assemble ``common/platform-rules.md`` (with ``{role}``), ``roles/<role>.md``, the selected
   sections and the glossary; HTML comments in the platform's own files are notes for their
   maintainers (a standard's sources, for example) and are never rendered;
5. enforce the role's L1 budget (07 §5.3; 6,000 tokens, more for the two reviewers, see
   :data:`ROLE_L1_BUDGETS`): sources are listed by priority and each is kept while it still
   fits, so a large source cannot crowd out every later one; platform text alone over budget is
   an error. The rendered ``sources`` say which were included.

L1 holds no project data (07 §3.1), so the same role always renders the same bytes and its
prefix is cacheable across projects. ``sha256`` is stored on every agent execution (04 §6.4).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from aifp.llm.tokens import DEFAULT_HEURISTIC

L1_TOKEN_BUDGET = 6_000
# The two judges read their references instead of writing code, and a reference the budget
# drops is a check the reviewer never makes: at 6,000 tokens the code reviewer lost five of its
# nine sources (the validation contract, API compatibility, coupling and both verification
# audits) and the security reviewer its race-condition reference. Their whole listed set fits
# in these budgets (tests/unit/test_agents.py fails when a reviewer's source is dropped). L1 is
# the cached prefix, so the larger playbook is paid for in full once per cache window.
# The designer carries the screen-review standard beside its design references.
ROLE_L1_BUDGETS: dict[str, int] = {"code_review": 18_000, "security": 9_000, "uiux": 7_000}
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_COMMENT = re.compile(r"[ \t]*<!--.*?-->[ \t]*\n?", re.DOTALL)
_INTERACTIVE = re.compile(r"AskUserQuestion|ask the user|Runtime-aware question", re.IGNORECASE)
_REMOVED = re.compile(
    r"\.ai-factory/config\.yaml|config\.yaml|TaskCreate|TaskList|TaskUpdate|HANDOFF_MODE|"
    r"git (?:commit|push|checkout -b|worktree)|/aif-commit|allowed-tools:|\{\{[^}]+\}\}",
    re.IGNORECASE,
)
HUMAN_ASK_RULE = (
    "If a decision is genuinely blocking, call `human.ask` with options; otherwise choose the "
    "documented default and record it in `task.report.decisions`."
)
GLOSSARY = (
    "## Tool names\n"
    "References above use CLI tool names. Here: Read = `fs.read`, Grep = `fs.search`, "
    "Glob = `fs.list`, Edit = `fs.apply_patch`, Write = `fs.write_new`, Bash = `exec.run` "
    "(when available). The platform commits, merges and runs gates after your `task.report`.\n"
)


def l1_budget(role: str) -> int:
    """The L1 token budget of ``role``'s playbook: what the loader renders within, and the
    ceiling the context builder allows for it."""
    return ROLE_L1_BUDGETS.get(role, L1_TOKEN_BUDGET)


class PlaybookError(Exception):
    """A playbook cannot be rendered (missing file or section, drift, budget)."""


@dataclass(frozen=True, slots=True)
class RenderedPlaybook:
    role: str
    text: str
    sha256: bytes
    tokens: int
    manifest_version: str
    sources: tuple[dict[str, Any], ...]  # {path, sections, included}


def default_repo_root() -> Path:
    """``platform/backend/aifp/agents/playbooks.py`` → the repository root."""
    return Path(__file__).resolve().parents[4]


def select_sections(text: str, sections: list[str]) -> str:
    """The listed headings with their subtrees, in file order."""
    lines = text.splitlines()
    wanted = set(sections)
    found: set[str] = set()
    out: list[str] = []
    in_fence = False
    level_open: int | None = None
    for line in lines:
        if _FENCE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match:
            level, title = len(match.group(1)), match.group(2).strip()
            if level_open is not None and level <= level_open:
                level_open = None
            if title in wanted:
                found.add(title)  # also when nested inside another selected section
                if level_open is None:
                    level_open = level
        if level_open is not None:
            out.append(line)
    missing = wanted - found
    if missing:
        msg = f"sections not found: {sorted(missing)}"
        raise PlaybookError(msg)
    return "\n".join(out).strip() + "\n"


def rewrite(text: str) -> str:
    """04 §6.2: non-interactive, delegated semantics."""
    out: list[str] = []
    asked = False
    for line in text.splitlines():
        # Also inside code fences: an example of an interactive prompt still teaches asking.
        if _INTERACTIVE.search(line):
            if not asked:
                out.append(HUMAN_ASK_RULE)
                asked = True
            continue
        if _REMOVED.search(line):
            continue
        out.append(line.rstrip())
    return "\n".join(out).strip() + "\n"


class PlaybookLoader:
    def __init__(self, repo_root: Path | None = None) -> None:
        self.repo_root = repo_root or default_repo_root()
        self.playbooks_dir = self.repo_root / "platform" / "playbooks"
        manifest_path = self.playbooks_dir / "manifest.yaml"
        raw = manifest_path.read_bytes()
        self.manifest: dict[str, Any] = yaml.safe_load(raw)
        self.manifest_sha = hashlib.sha256(raw).hexdigest()
        self.manifest_version = (
            f"{self.manifest.get('skills_commit', 'unknown')}+{self.manifest_sha[:12]}"
        )

    def _platform(self, rel: str, role: str) -> str:
        path = self.playbooks_dir / rel
        if not path.is_file():
            msg = f"missing platform playbook {rel}"
            raise PlaybookError(msg)
        text = _COMMENT.sub("", path.read_text(encoding="utf-8"))
        return text.replace("{role}", role).strip() + "\n"

    def _source(self, source: dict[str, Any]) -> str:
        rel = str(source["path"])
        path = self.repo_root / rel
        if not path.is_file():
            msg = f"missing skill source {rel}"
            raise PlaybookError(msg)
        data = path.read_bytes()
        pinned = (self.manifest.get("files") or {}).get(rel)
        if pinned is not None and hashlib.sha256(data).hexdigest() != pinned:
            msg = f"{rel} changed since it was pinned; review and re-pin the manifest"
            raise PlaybookError(msg)
        text = data.decode("utf-8")
        sections = source.get("sections")
        body = select_sections(text, list(sections)) if sections else text
        return rewrite(body)

    def render(self, role: str) -> RenderedPlaybook:
        return _render_cached(self, role)

    def _render(self, role: str) -> RenderedPlaybook:
        roles = self.manifest.get("roles") or {}
        if role not in roles:
            msg = f"role {role!r} is not in the playbook manifest"
            raise PlaybookError(msg)
        # The production standards come right after the role card: always rendered, before any
        # skill reference, so a role never loses them to the budget.
        standards = "".join(
            "\n" + self._platform(f"standards/{name}.md", role)
            for name in roles[role].get("standards") or []
        )
        head = (
            self._platform("common/platform-rules.md", role)
            + "\n"
            + self._platform(f"roles/{role}.md", role)
            + standards
        )
        parts: list[tuple[dict[str, Any], str]] = []
        for source in roles[role].get("sources") or []:
            if source.get("render") is False:
                continue
            sections = source.get("sections")
            label = source["path"] + (f" > {', '.join(sections)}" if sections else "")
            parts.append((source, f"## Reference: {label}\n\n{self._source(source)}"))

        def assemble(chosen: list[str]) -> str:
            return "\n".join([head, *chosen, GLOSSARY]).strip() + "\n"

        def tokens(text: str) -> int:
            return DEFAULT_HEURISTIC.text_tokens(len(text))

        budget = l1_budget(role)
        if tokens(assemble([])) > budget:
            msg = f"platform playbook for {role} exceeds {budget} tokens"
            raise PlaybookError(msg)
        # Sources are listed by priority: keep each one that still fits, skip the rest.
        chosen: list[str] = []
        kept: list[bool] = []
        for _, body in parts:
            fits = tokens(assemble([*chosen, body])) <= budget
            if fits:
                chosen.append(body)
            kept.append(fits)
        text = assemble(chosen)
        sources = tuple(
            {
                "path": source["path"],
                "sections": list(source.get("sections") or []),
                "included": kept[i],
            }
            for i, (source, _) in enumerate(parts)
        )
        return RenderedPlaybook(
            role=role,
            text=text,
            sha256=hashlib.sha256(text.encode("utf-8")).digest(),
            tokens=tokens(text),
            manifest_version=self.manifest_version,
            sources=sources,
        )


@lru_cache(maxsize=64)
def _render_cached(loader: PlaybookLoader, role: str) -> RenderedPlaybook:
    return loader._render(role)
