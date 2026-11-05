"""Tool definitions (04 §8.1): input models, side effects, permissions, limits.

Implemented now: the workspace tools (``fs.*``, ``git.diff``, ``git.log``) and the control tools
(``task.report``, ``task.request_change``, ``human.ask``) that end or redirect an attempt.
``code.*``, ``context.*``, ``exec.*``, ``http.request``, ``db.query``, ``browser.check``,
``web.research`` and ``doc.read_chunk`` arrive with the index, sandbox and research slices.

Descriptions are stable text: they are part of the cached prompt prefix (07 §3.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aifp.llm.types import ToolSpec

SideEffect = Literal["read", "write", "exec", "probe", "external", "control"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadIn(_Input):
    path: str = Field(description="Workspace-relative POSIX path.")
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)


class ListIn(_Input):
    path: str = Field(default=".", description="Directory to list; '.' is the workspace root.")
    recursive: bool = False


class SearchIn(_Input):
    query: str = Field(min_length=1, max_length=200, description="Literal text to find.")
    path: str = Field(default="", description="Limit the search to this file or directory.")
    ignore_case: bool = False


class WriteNewIn(_Input):
    path: str
    content: str = Field(max_length=524_288)


class PatchEdit(_Input):
    search: str = Field(min_length=1, description="Exact text to replace, with enough context.")
    replace: str
    occurrence: int | None = Field(default=None, ge=1, description="Expected match count.")


class ApplyPatchIn(_Input):
    path: str
    expected_sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="From your last fs.read.")
    edits: list[PatchEdit] = Field(min_length=1, max_length=50)
    rewrite_reason: str | None = Field(default=None, max_length=500)


class MoveIn(_Input):
    source: str
    destination: str


class DeleteIn(_Input):
    path: str


class GitDiffIn(_Input):
    paths: list[str] = Field(default_factory=list, max_length=20)


class GitLogIn(_Input):
    limit: int = Field(default=20, ge=1, le=100)


class RequirementStatus(_Input):
    key: str = Field(pattern=r"^REQ-[0-9]{3,5}$")
    impl_status: Literal[
        "implemented", "partial", "not_implemented", "blocked", "needs_human_input"
    ]
    evidence: str = Field(max_length=500)


class SelfCheck(_Input):
    exec_ref: str
    purpose: str


class Decision(_Input):
    title: str
    choice: str
    rationale: str


class DependencyRequest(_Input):
    ecosystem: Literal["npm", "pypi", "composer", "nuget", "maven"]
    name: str
    version_spec: str
    dev: bool


class ReportIn(_Input):
    """The common report envelope (04 §7.5); ``role_payload`` carries the role contract (§11)."""

    status: Literal["completed", "partial", "blocked", "needs_human_input", "failed"]
    summary: str = Field(min_length=1, max_length=2000)
    changed_files: list[str] = Field(default_factory=list, max_length=500)
    requirements: list[RequirementStatus] = Field(default_factory=list)
    self_checks: list[SelfCheck] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    follow_ups: list[str] = Field(default_factory=list)
    deps_requested: list[DependencyRequest] = Field(default_factory=list)
    role_payload: dict[str, Any] = Field(default_factory=dict)


class RequestChangeIn(_Input):
    target_paths: list[str] = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=2000)
    proposed_change: str = Field(min_length=1, max_length=8000)


class AskOption(_Input):
    id: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    label: str = Field(min_length=1, max_length=200)


class AskIn(_Input):
    question: str = Field(min_length=1, max_length=4000)
    options: list[AskOption] = Field(default_factory=list, max_length=8)


@dataclass(frozen=True, slots=True)
class ToolDef:
    name: str
    description: str
    input_model: type[_Input]
    side_effect: SideEffect
    permission: str
    requires_lease: bool = False
    parallel_safe: bool = False
    timeout_s: int = 30
    max_result_bytes: int = 16 * 1024
    max_calls: int | None = None  # per attempt (04 §8.5)

    @property
    def wire_name(self) -> str:
        return self.name.replace(".", "__")

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    def llm_spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.input_schema())


TOOLS: dict[str, ToolDef] = {
    t.name: t
    for t in (
        ToolDef(
            "fs.read",
            "Read a text file by line range. Returns content and its sha256.",
            ReadIn,
            "read",
            "workspace.read",
            parallel_safe=True,
            max_result_bytes=40 * 1024,
        ),
        ToolDef(
            "fs.list",
            "List a directory of the workspace.",
            ListIn,
            "read",
            "workspace.read",
            parallel_safe=True,
        ),
        ToolDef(
            "fs.search",
            "Find literal text in workspace files.",
            SearchIn,
            "read",
            "workspace.read",
            parallel_safe=True,
        ),
        ToolDef(
            "fs.write_new",
            "Create a new text file. Fails if the file exists.",
            WriteNewIn,
            "write",
            "workspace.write",
            requires_lease=True,
        ),
        ToolDef(
            "fs.apply_patch",
            "Edit an existing file with exact search/replace edits. Read the file first and "
            "pass its sha256.",
            ApplyPatchIn,
            "write",
            "workspace.write",
            requires_lease=True,
        ),
        ToolDef(
            "fs.move",
            "Move or rename a file.",
            MoveIn,
            "write",
            "workspace.write",
            requires_lease=True,
        ),
        ToolDef(
            "fs.delete",
            "Delete a file.",
            DeleteIn,
            "write",
            "workspace.write",
            requires_lease=True,
            max_calls=10,
        ),
        ToolDef(
            "git.diff",
            "Show your uncommitted changes against the task's base commit.",
            GitDiffIn,
            "read",
            "workspace.read",
            parallel_safe=True,
        ),
        ToolDef(
            "git.log",
            "Show recent commits of the run branch.",
            GitLogIn,
            "read",
            "workspace.read",
            parallel_safe=True,
        ),
        ToolDef(
            "task.report",
            "Finish the task with your report. Ends the attempt.",
            ReportIn,
            "control",
            "task.control",
        ),
        ToolDef(
            "task.request_change",
            "Ask the owner of files you may not write to change them. Ends the attempt.",
            RequestChangeIn,
            "control",
            "task.control",
        ),
        ToolDef(
            "human.ask",
            "Ask the user one question when you cannot proceed. Ends the attempt.",
            AskIn,
            "control",
            "task.control",
            max_calls=1,
        ),
    )
}


def llm_tools(names: frozenset[str] | set[str]) -> tuple[ToolSpec, ...]:
    """Tool specs for a role, sorted by canonical name (cache-stable, 07 §3.1)."""
    return tuple(TOOLS[n].llm_spec() for n in sorted(names) if n in TOOLS)
