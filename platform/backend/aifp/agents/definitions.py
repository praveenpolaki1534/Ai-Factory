"""Agent definitions (04 §5): ``platform/playbooks/agents.yaml`` → ``agent_definitions`` rows.

Rows are immutable per ``(role, version)``: the seed inserts missing versions and never changes an
existing row (a changed definition needs a version bump). Tool groups (``@read`` …) expand to the
canonical tools of 04 §4.2; the runtime intersects them with the tools implemented so far.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.agents.playbooks import L1_TOKEN_BUDGET, PlaybookLoader, default_repo_root
from aifp.core.ids import uuid7
from aifp.tools.specs import ReportIn

ROLE_KINDS = {"planner", "analyst", "writer", "judge"}


@dataclass(frozen=True, slots=True)
class AgentDef:
    role: str
    version: int
    name: str
    kind: str
    tier: str
    effort: str | None
    escalation: dict[str, str]
    tools: frozenset[str]
    write_scope: tuple[str, ...] = ()
    max_tool_turns: int = 40
    description: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _expand(tools: list[str], groups: dict[str, list[str]]) -> frozenset[str]:
    out: set[str] = set()
    for item in tools:
        if item.startswith("@"):
            out.update(groups[item[1:]])
        else:
            out.add(item)
    return frozenset(out)


def load_definitions(path: Path | None = None) -> dict[str, AgentDef]:
    return dict(_load(path or default_repo_root() / "platform" / "playbooks" / "agents.yaml"))


@lru_cache(maxsize=4)
def _load(path: Path) -> tuple[tuple[str, AgentDef], ...]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    groups = raw["groups"]
    out: list[tuple[str, AgentDef]] = []
    for role, spec in raw["agents"].items():
        if spec["kind"] not in ROLE_KINDS:
            msg = f"{role}: unknown kind {spec['kind']}"
            raise ValueError(msg)
        out.append(
            (
                role,
                AgentDef(
                    role=role,
                    version=int(spec["version"]),
                    name=spec["name"],
                    kind=spec["kind"],
                    tier=spec["tier"],
                    effort=spec.get("effort"),
                    escalation=dict(spec.get("escalation") or {}),
                    tools=_expand(list(spec["tools"]), groups),
                    write_scope=tuple(spec.get("write_scope") or ()),
                    max_tool_turns=int(spec.get("max_tool_turns", 40)),
                    description=spec.get("description", spec["name"]),
                ),
            )
        )
    return tuple(out)


_INSERT = text(
    """
    INSERT INTO agent_definitions (id, organization_id, role, version, manifest_version, name,
      description, role_kind, default_tier, default_effort, escalation, allowed_tools,
      playbook_manifest, output_schema, max_tool_turns)
    VALUES (:id, NULL, :role, :version, :manifest_version, :name, :description, :kind, :tier,
      :effort, CAST(:escalation AS jsonb), :tools, CAST(:playbook AS jsonb),
      CAST(:schema AS jsonb), :turns)
    ON CONFLICT DO NOTHING
    """
)


async def seed_agent_definitions(
    session: AsyncSession, loader: PlaybookLoader | None = None
) -> list[str]:
    """Insert missing platform definitions (as ``aifp_system``). Returns ``role@vN`` created."""
    loader = loader or PlaybookLoader()
    created: list[str] = []
    schema = json.dumps(ReportIn.model_json_schema(), sort_keys=True)
    for role, spec in load_definitions().items():
        rendered = loader.render(role)
        exists = await session.scalar(
            text(
                "SELECT 1 FROM agent_definitions WHERE organization_id IS NULL "
                "AND role = :r AND version = :v"
            ),
            {"r": role, "v": spec.version},
        )
        if exists:
            continue
        playbook = {
            "skills_commit": loader.manifest.get("skills_commit"),
            "platform_playbook": f"roles/{role}.md",
            "sources": list(rendered.sources),
            "token_budget": L1_TOKEN_BUDGET,
            "write_scope": list(spec.write_scope),
        }
        await session.execute(
            _INSERT,
            {
                "id": uuid7(),
                "role": role,
                "version": spec.version,
                "manifest_version": loader.manifest_version,
                "name": spec.name,
                "description": spec.description,
                "kind": spec.kind,
                "tier": spec.tier,
                "effort": spec.effort,
                "escalation": json.dumps(spec.escalation),
                "tools": sorted(spec.tools),
                "playbook": json.dumps(playbook, sort_keys=True),
                "schema": schema,
                "turns": spec.max_tool_turns,
            },
        )
        created.append(f"{role}@v{spec.version}")
    return created


async def definition_id(session: AsyncSession, role: str, version: int) -> UUID | None:
    value = await session.scalar(
        text(
            "SELECT id FROM agent_definitions WHERE organization_id IS NULL AND role = :r "
            "AND version = :v AND enabled"
        ),
        {"r": role, "v": version},
    )
    return value if isinstance(value, UUID) else None
