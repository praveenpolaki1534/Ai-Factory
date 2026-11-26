"""What the platform read from the code, with no model: one pack for every section (18 §2
decision 3).

:func:`compute` builds the pack of a commit once and keeps it in the object store
(``transform/v<N>/<commit>.json``): the AppModel and the analysis reports
(:mod:`aifp.analysis`), and the knowledge base (:mod:`aifp.knowledge`). Agents read this pack and
the excerpts chosen from it, never the repository.

:func:`reverse_engineering_items` turns the pack into the items a reverse-engineering report
states as facts: what the application is made of, its modules and use cases, who may do what,
its rules, data, integrations, background work, debt, risks and what could not be read. Every
one cites the file it came from. A model adds only what code structure cannot say (the purpose,
rules buried in handlers, journeys, needless complexity): :mod:`aifp.agents.transform`.

:func:`excerpt_plan` chooses the source files worth showing a model, by how often the facts point
into them; :func:`numbered` gives a file with its line numbers, so a citation can be checked.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID

from aifp.analysis import repository
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, project_key
from aifp.knowledge import service as knowledge_service
from aifp.transform.model import Draft, slug_key
from aifp.workspace.service import WorkspaceService

log = get_logger(__name__)

VERSION = 1
MAX_STORED_BYTES = 12 * 1024 * 1024
MAX_DOCUMENT_CHARS = 14_000
MAX_LISTED = 60
MAX_FINDINGS = 12
# The knowledge documents a section's writer reads, most useful first.
CONTEXT_DOCUMENTS = (
    "PROJECT_OVERVIEW.md",
    "BUSINESS_LOGIC.md",
    "SYSTEM_ARCHITECTURE.md",
    "API_DOCUMENTATION.md",
    "DATABASE_SCHEMA.md",
    "MODULE_DEPENDENCIES.md",
    "FRONTEND_COMPONENTS.md",
)
REF = re.compile(r"(?<![\w/.-])((?:[\w.@-]+/)*[\w.@-]+\.[A-Za-z0-9]{1,8}):(\d+)(?:-(\d+))?")
# Names that say an application takes money (18 §1 revenue model, "where supported by evidence").
REVENUE_WORDS = ("subscription", "plan", "invoice", "payment", "price", "pricing", "order",
                 "checkout", "billing", "coupon", "discount", "refund", "cart", "wallet",
                 "commission", "payout", "license", "licence", "tier", "quota",
                 "credit")  # fmt: skip
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def key_for(org_id: UUID, project_id: UUID, commit: str) -> str:
    return project_key(org_id, project_id, "transform", f"v{VERSION}", f"{commit}.json")


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    end = text.rfind("\n", 0, limit)
    return text[: end if end > limit // 2 else limit].rstrip() + "\n\n_[shortened by the platform]_"


def pack(
    analysis: Mapping[str, Any],
    knowledge: Mapping[str, Any],
    tree: Sequence[tuple[str, int]],
    *,
    commit: str,
    project: str,
) -> dict[str, Any]:
    """The facts pack from an analysis (:func:`aifp.analysis.repository.analyse_commit`), a
    knowledge base and the commit's file list."""
    model = analysis.get("app_model")
    documents = {
        name: _cut(str(body), MAX_DOCUMENT_CHARS)
        for name, body in (knowledge.get("documents") or {}).items()
    }
    return {
        "version": VERSION,
        "commit": commit,
        "project": project,
        "stack": analysis.get("stack"),
        "source_stack": (model or {}).get("source", {}).get("stack") if model else None,
        "detected": list(analysis.get("detected") or []),
        "summary": dict(knowledge.get("summary") or {}),
        "app_model": model,
        "reports": dict(analysis.get("reports") or {}),
        "documents": documents,
        "index": dict(knowledge.get("index") or {}),
        "catalog": dict(knowledge.get("catalog") or {}),
        "files": dict(tree),
    }


async def stored(
    store: ObjectStore, org_id: UUID, project_id: UUID, commit: str
) -> dict[str, Any] | None:
    key = key_for(org_id, project_id, commit)
    if not await store.exists(key):
        return None
    try:
        data = json.loads(await store.read_head(key, MAX_STORED_BYTES))
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("version") == VERSION else None


async def compute(
    workspace: WorkspaceService,
    store: ObjectStore,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    project: str,
) -> dict[str, Any]:
    """The facts pack of ``commit``: the stored one, else built now and stored. Raises
    :class:`~aifp.workspace.service.WorkspaceError` when the commit cannot be read."""
    existing = await stored(store, org_id, project_id, commit)
    if existing is not None:
        return existing
    analysis = await repository.analyse_commit(workspace, org_id, project_id, commit)
    knowledge = await knowledge_service.compute(
        workspace, store, org_id, project_id, commit, project
    )
    tree = [(t.path, t.size) for t in await workspace.tree(org_id, project_id, commit)]
    built = pack(analysis, knowledge, tree, commit=commit, project=project)
    body = json.dumps(built, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(body) <= MAX_STORED_BYTES:
        with tempfile.TemporaryDirectory(prefix="aifp-transform-") as tmp:
            path = Path(tmp) / "facts.json"
            path.write_bytes(body)
            await store.put_file(
                key_for(org_id, project_id, commit), path, content_type="application/json"
            )
    else:  # the knowledge documents and the reports cap their lists; never expected
        log.warning("transform.facts_too_large", project_id=str(project_id), bytes=len(body))
    log.info("transform.facts_built", project_id=str(project_id), commit=commit,
             has_model=built["app_model"] is not None)  # fmt: skip
    return built


# --- reading the pack --------------------------------------------------------------------------


def refs_of(element: Mapping[str, Any]) -> list[str]:
    """An AppModel element's source references."""
    provenance = element.get("provenance") or {}
    refs = [str(r) for r in provenance.get("source_refs") or []]
    if element.get("source_ref"):
        refs.append(str(element["source_ref"]))
    return [r for r in refs if r]


def code_evidence(refs: Iterable[str], limit: int = 6) -> list[dict[str, Any]]:
    seen = list(dict.fromkeys(r for r in refs if r))
    return [{"class": "code", "ref": r} for r in seen[:limit]]


def confidence_of(element: Mapping[str, Any], default: float = 0.9) -> float:
    value = (element.get("provenance") or {}).get("confidence")
    return float(value) if isinstance(value, int | float) else default


def cited_refs(facts: Mapping[str, Any]) -> Counter[str]:
    """How often the facts point into each file: the AppModel's provenance and every
    ``path:line`` the knowledge documents print, for files the commit has."""
    files: Mapping[str, Any] = facts.get("files") or {}
    counted: Counter[str] = Counter()

    def note(ref: str) -> None:
        path = ref.split(":", 1)[0]
        if path in files:
            counted[path] += 1

    model = facts.get("app_model") or {}
    for kind in ("endpoints", "policies", "schemas", "entities", "jobs", "events", "screens"):
        for element in model.get(kind) or []:
            for ref in refs_of(element):
                note(ref)
    for body in (facts.get("documents") or {}).values():
        for match in REF.finditer(str(body)):
            note(match.group(0))
    return counted


# Where the rules of an application usually live: these files are shown before others.
_RULE_DIRS = re.compile(
    r"(?i)(?:^|/)(services?|domain|use_?cases?|policies|rules|handlers?|controllers?|"
    r"actions|workflows?|managers?|validators?|requests|models?)(?:/|$)"
)
_SKIP_SUFFIXES = (".md", ".json", ".lock", ".yml", ".yaml", ".xml", ".css", ".scss", ".svg",
                  ".min.js", ".map", ".txt", ".toml", ".ini", ".cfg")  # fmt: skip
_TEST_PATH = re.compile(r"(?i)(?:^|/)(tests?|spec|__tests__|e2e)(?:/|$)|\.(test|spec)\.")


def excerpt_plan(facts: Mapping[str, Any], *, max_files: int = 40) -> list[str]:
    """The source files to show a model, most cited first; files in the directories where rules
    usually live go before others with the same count. Tests, styles, manifests and data files
    are left out: the facts already carry what they say."""
    counted = cited_refs(facts)
    files: Mapping[str, Any] = facts.get("files") or {}
    candidates = set(counted)
    # Rule-bearing code nothing pointed into yet (a service class no route names directly).
    candidates |= {p for p in files if _RULE_DIRS.search(p)}
    ranked = sorted(
        (
            p
            for p in candidates
            if not p.lower().endswith(_SKIP_SUFFIXES) and not _TEST_PATH.search(p)
        ),
        key=lambda p: (-counted.get(p, 0), 0 if _RULE_DIRS.search(p) else 1, p),
    )
    return ranked[:max_files]


def numbered(text: str, *, max_chars: int = 16_000) -> tuple[str, int]:
    """``text`` with ``N: `` before each line, cut at ``max_chars``; and how many lines the file
    has. A citation's line numbers can then be checked against the count."""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    out: list[str] = []
    size = 0
    for number, line in enumerate(lines, start=1):
        entry = f"{number}: {line}"
        size += len(entry) + 1
        if size > max_chars:
            out.append(f"[lines {number}-{len(lines)} left out for length]")
            break
        out.append(entry)
    return "\n".join(out), len(lines)


def context_text(facts: Mapping[str, Any], *, max_chars: int = 60_000) -> str:
    """The knowledge documents a section's writer reads, in order, within ``max_chars``."""
    parts: list[str] = []
    size = 0
    documents: Mapping[str, Any] = facts.get("documents") or {}
    for name in CONTEXT_DOCUMENTS:
        body = str(documents.get(name) or "").strip()
        if not body:
            continue
        room = max_chars - size
        if room < 1500:
            parts.append(f"[{name} left out for length]")
            continue
        body = _cut(body, room)
        parts.append(body)
        size += len(body)
    return "\n\n---\n\n".join(parts)


# --- the deterministic items of the reverse-engineering report ----------------------------------


def _table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    def cell(value: Any) -> str:
        if value is None or value == "" or value == []:
            return "-"
        if isinstance(value, list | tuple | set):
            value = ", ".join(str(v) for v in value)
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return lines


def _names(values: Iterable[Any], limit: int = MAX_LISTED) -> list[str]:
    out: list[str] = []
    for value in values:
        if isinstance(value, Mapping):
            value = value.get("name") or value.get("id") or value.get("path") or value.get("key")
        if value:
            out.append(str(value))
    return out[:limit]


def _overview(facts: Mapping[str, Any]) -> Draft:
    summary: Mapping[str, Any] = facts.get("summary") or {}
    lines = [
        f"- **Kind:** {summary.get('kind') or 'application'}",
        f"- **Stack:** {', '.join(_names(summary.get('stack') or [])) or 'not detected'}",
        f"- **Languages:** {', '.join(_names(summary.get('languages') or [])) or '-'}",
        f"- **Databases:** {', '.join(_names(summary.get('databases') or [])) or 'none found'}",
        "- **Outside services:** "
        + (", ".join(_names(summary.get("services") or [])) or "none found"),
        f"- **Size:** {summary.get('files', 0)} files, {summary.get('modules', 0)} modules, "
        f"{summary.get('endpoints', 0)} endpoints, {summary.get('tables', 0)} tables, "
        f"{summary.get('components', 0)} UI components",
    ]
    if not facts.get("app_model"):
        lines.append(
            "- **Depth of reading:** the platform has no detailed model for this stack, so "
            "use cases, validation and policies are read from declared routes and conventions "
            "only."
        )
    manifests = [p for p in (facts.get("files") or {}) if p.rsplit("/", 1)[-1] in {
        "package.json", "composer.json", "pyproject.toml", "requirements.txt", "pom.xml",
        "build.gradle", "Gemfile", "go.mod"} or p.endswith(".csproj")]  # fmt: skip
    return Draft(
        key="RE-APP-overview", kind="overview", title="What the application is made of",
        body_md="\n".join(lines), data={"summary": dict(summary)},
        evidence=code_evidence(sorted(manifests)[:4]), confidence=1.0, origin="deterministic",
    )  # fmt: skip


def _modules(model: Mapping[str, Any], reports: Mapping[str, Any]) -> list[Draft]:
    endpoints = {e["id"]: e for e in model.get("endpoints") or []}
    features = {
        str(f.get("name")): f
        for f in (reports.get("feature_inventory") or {}).get("features") or []
    }
    drafts: list[Draft] = []
    for module in (model.get("modules") or [])[:MAX_LISTED]:
        name = str(module.get("name") or module.get("id"))
        cases = module.get("use_cases") or []
        feature = features.get(name) or {}
        lines: list[str] = []
        refs: list[str] = []
        if cases:
            rows = []
            for case in cases:
                endpoint = endpoints.get(str(case.get("endpoint")), {})
                route = f"{endpoint.get('method', '')} {endpoint.get('path', '')}".strip()
                rows.append((case.get("statement"), case.get("actor"), route,
                             case.get("authorization"), case.get("validation")))  # fmt: skip
                refs += refs_of(endpoint)
            lines += _table(["Use case", "Actor", "Endpoint", "Authorization", "Validation"], rows)
        for label, key in (("Entities", "entities"), ("Screens", "screens"), ("Jobs", "jobs")):
            listed = _names(feature.get(key) or [])
            if listed:
                lines += ["", f"**{label}:** {', '.join(listed)}"]
        refs += [str(p) for p in feature.get("evidence") or []]
        if not lines:
            continue
        drafts.append(
            Draft(
                key=slug_key("RE", "MOD", name), kind="module", title=f"Module: {name}",
                body_md="\n".join(lines),
                data={"module": module.get("id"), "use_cases": len(cases),
                      "endpoints": [c.get("endpoint") for c in cases]},
                evidence=code_evidence(refs), confidence=0.9, origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def _access(model: Mapping[str, Any]) -> list[Draft]:
    drafts: list[Draft] = []
    schemes = model.get("auth_schemes") or []
    roles = model.get("roles") or []
    endpoints = model.get("endpoints") or []
    signed = sum(1 for e in endpoints if (e.get("auth") or {}).get("required"))
    lines = [
        "- **Sign-in:** "
        + (", ".join(f"{s.get('id')} ({s.get('kind')})" for s in schemes) or "none found"),
        f"- **Endpoints that need sign-in:** {signed} of {len(endpoints)}",
        "- **Roles:** " + (", ".join(_names(roles)) or "none declared in the code"),
    ]
    hashes = [
        f"{(s.get('password_hash') or {}).get('algorithm')}"
        for s in schemes
        if (s.get("password_hash") or {}).get("algorithm")
    ]
    if hashes:
        lines.append(f"- **Password hashes:** {', '.join(sorted(set(hashes)))}")
    refs = [r for s in schemes for r in refs_of(s)] + [r for role in roles for r in refs_of(role)]
    drafts.append(
        Draft(
            key="RE-ACCESS-summary", kind="access", title="Who may sign in and what is protected",
            body_md="\n".join(lines),
            data={"roles": _names(roles), "protected_endpoints": signed,
                  "endpoints": len(endpoints)},
            evidence=code_evidence(refs), confidence=0.9, origin="deterministic",
        )
    )  # fmt: skip
    entities = {e["id"]: e.get("name") for e in model.get("entities") or []}
    for policy in (model.get("policies") or [])[:MAX_LISTED]:
        subject = entities.get(str(policy.get("subject")), policy.get("subject"))
        rule = str(policy.get("rule") or "").strip()
        action = str(policy.get("action") or "").strip()
        # A policy on an entity reads as a sentence; a route or annotation rule (Spring's
        # request matchers, ``hasRole('ADMIN')``) is named by what it says.
        title = (
            f"Who may {action} a {subject}"
            if subject and re.fullmatch(r"[\w-]+", action)
            else f"Access rule: {action or rule or policy.get('id')}"
        )
        drafts.append(
            Draft(
                key=slug_key("RE", "POL", str(policy.get("id", "")).removeprefix("POL-")),
                kind="business_rule",
                title=title[:200],
                body_md=(f"```\n{rule}\n```" if rule else "The rule could not be read.")
                + (f"\n\nRoles: {', '.join(policy['roles'])}" if policy.get("roles") else ""),
                data={"rule_kind": "authorization", "element": policy.get("id"),
                      "subject": subject, "action": policy.get("action")},
                evidence=code_evidence(refs_of(policy)), confidence=confidence_of(policy, 0.8),
                origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def _validation(model: Mapping[str, Any]) -> list[Draft]:
    drafts: list[Draft] = []
    for schema in (model.get("schemas") or [])[:MAX_LISTED]:
        body: Mapping[str, Any] = schema.get("json_schema") or {}
        properties: Mapping[str, Any] = body.get("properties") or {}
        if not properties:
            continue
        required = set(body.get("required") or [])
        rows = []
        for name, prop in properties.items():
            limits = [f"{k}={v}" for k, v in (prop or {}).items()
                      if k in {"maxLength", "minLength", "minimum", "maximum", "format", "enum",
                               "pattern"}]  # fmt: skip
            rows.append((name, (prop or {}).get("type"), "yes" if name in required else "no",
                         limits))  # fmt: skip
        lines = _table(["Field", "Type", "Required", "Limits"], rows)
        extra = body.get("x-rules") or []
        if extra:
            lines += ["", "Rules the schema cannot express: " + "; ".join(str(r) for r in extra)]
        name = str(schema.get("name") or schema.get("id"))
        drafts.append(
            Draft(
                key=slug_key("RE", "VAL", str(schema.get("id", name)).removeprefix("SCH-")),
                kind="business_rule", title=f"Input rules: {name}", body_md="\n".join(lines),
                data={"rule_kind": "validation", "element": schema.get("id"),
                      "required": sorted(required)},
                evidence=code_evidence(refs_of(schema)), confidence=confidence_of(schema, 0.9),
                origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def _data(model: Mapping[str, Any], reports: Mapping[str, Any]) -> list[Draft]:
    entities = model.get("entities") or []
    if not entities:
        return []
    names = {e["id"]: e.get("name") for e in entities}
    rows = []
    refs: list[str] = []
    for entity in entities[:MAX_LISTED]:
        relations = [
            f"{r.get('kind')} {names.get(str(r.get('target')), r.get('target'))}"
            for r in entity.get("relations") or []
        ]
        rows.append((entity.get("name"), entity.get("table"), len(entity.get("fields") or []),
                     relations))  # fmt: skip
        refs += refs_of(entity)[:1]
    lines = _table(["Entity", "Table", "Columns", "Relations"], rows)
    findings = (reports.get("db_inventory") or {}).get("findings") or []
    if findings:
        lines += ["", "**Findings:**"]
        lines += [f"- {f.get('finding') or f.get('summary') or f}" for f in findings[:MAX_FINDINGS]]
    framework = _names(model.get("framework_tables") or [])
    if framework:
        lines += ["", f"Framework tables (not business data): {', '.join(framework)}"]
    return [
        Draft(
            key="RE-DATA-model", kind="data_model", title="Data model", body_md="\n".join(lines),
            data={"entities": _names(entities), "tables": len(entities)},
            evidence=code_evidence(refs), confidence=0.95, origin="deterministic",
        )
    ]  # fmt: skip


def _integrations(model: Mapping[str, Any]) -> list[Draft]:
    drafts: list[Draft] = []
    for found in (model.get("integrations") or [])[:MAX_LISTED]:
        lines = [f"- **Kind:** {found.get('kind')}"]
        if found.get("config_keys"):
            lines.append(f"- **Settings:** {', '.join(found['config_keys'])}")
        if found.get("packages"):
            lines.append(f"- **Packages:** {', '.join(found['packages'])}")
        drafts.append(
            Draft(
                key=slug_key("RE", "INT", str(found.get("id", "")).removeprefix("INT-")),
                kind="integration", title=f"Outside service: {found.get('name')}",
                body_md="\n".join(lines),
                data={"integration": found.get("id"), "service_kind": found.get("kind")},
                evidence=code_evidence(refs_of(found)), confidence=confidence_of(found, 0.8),
                origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def _background(model: Mapping[str, Any]) -> list[Draft]:
    jobs = model.get("jobs") or []
    events = model.get("events") or []
    if not jobs and not events:
        return []
    rows = [(j.get("name") or j.get("id"), j.get("trigger"), j.get("cron"), "job")
            for j in jobs[:MAX_LISTED]]  # fmt: skip
    rows += [(e.get("name"), "event", None, ", ".join(e.get("listeners") or []) or "no listener")
             for e in events[:MAX_LISTED]]  # fmt: skip
    refs = [r for element in [*jobs, *events] for r in refs_of(element)]
    return [
        Draft(
            key="RE-JOBS-background", kind="background_work", title="Background work and events",
            body_md="\n".join(_table(["Name", "Trigger", "Schedule", "Handled by"], rows)),
            data={"jobs": _names(jobs), "events": _names(events)},
            evidence=code_evidence(refs), confidence=0.85, origin="deterministic",
        )
    ]  # fmt: skip


def _screens(model: Mapping[str, Any], facts: Mapping[str, Any]) -> list[Draft]:
    screens = model.get("screens") or []
    summary: Mapping[str, Any] = facts.get("summary") or {}
    if not screens and not summary.get("components"):
        return []
    lines: list[str] = []
    refs: list[str] = []
    if screens:
        rows = []
        for screen in screens[:MAX_LISTED]:
            fields = [f.get("name") or f.get("label") for f in screen.get("fields") or []]
            actions = [a.get("label") or a.get("target") for a in screen.get("actions") or []]
            rows.append((screen.get("title") or screen.get("id"), screen.get("layout"), fields,
                         actions))  # fmt: skip
            refs += refs_of(screen)[:1]
        lines += _table(["Screen", "Layout", "Fields", "Actions"], rows)
    if summary.get("components"):
        lines += ["", f"{summary['components']} UI components and {summary.get('tokens', 0)} "
                      "design tokens were found (FRONTEND_COMPONENTS, DESIGN_SYSTEM)."]  # fmt: skip
    return [
        Draft(
            key="RE-UI-screens", kind="ui", title="Screens and UI patterns",
            body_md="\n".join(lines), data={"screens": len(screens)},
            evidence=code_evidence(refs), confidence=0.85, origin="deterministic",
        )
    ]  # fmt: skip


def _risks(reports: Mapping[str, Any]) -> list[Draft]:
    drafts: list[Draft] = []
    findings = sorted(
        (reports.get("security_report") or {}).get("findings") or [],
        key=lambda f: SEVERITY_ORDER.get(str(f.get("severity")), 9),
    )
    serious = [f for f in findings if SEVERITY_ORDER.get(str(f.get("severity")), 9) <= 2]
    for number, finding in enumerate(serious[:MAX_FINDINGS], start=1):
        drafts.append(
            Draft(
                key=f"RE-SEC-{number:03d}", kind="security_risk",
                title=f"Security ({finding.get('severity')}): {finding.get('finding')}"[:300],
                body_md=f"Category: {finding.get('category')}.",
                data={"severity": finding.get("severity"), "category": finding.get("category")},
                evidence=code_evidence([str(finding.get("source_ref") or "")]),
                confidence=0.8, origin="deterministic",
            )
        )  # fmt: skip
    minor = [f for f in findings if f not in serious]
    if minor:
        by_category = Counter(str(f.get("category")) for f in minor)
        drafts.append(
            Draft(
                key="RE-SEC-minor", kind="security_risk",
                title=f"{len(minor)} low-severity security findings",
                body_md="\n".join(f"- {category}: {count}"
                                  for category, count in sorted(by_category.items())),
                data={"severity": "low", "count": len(minor)},
                evidence=code_evidence(str(f.get("source_ref") or "") for f in minor),
                confidence=0.8, origin="deterministic",
            )
        )  # fmt: skip
    debt: Mapping[str, Any] = reports.get("tech_debt_report") or {}
    debt_lines: list[str] = []
    debt_refs: list[str] = []
    for label, key in (
        ("Functions over 60 lines", "long_functions"),
        ("Functions with high complexity", "complex_functions"),
        ("Files over 500 lines", "large_files"),
        ("Duplicated blocks", "duplicated_blocks"),
        ("Code no route reaches", "unrouted_code"),
        ("TODO and FIXME markers", "markers"),
    ):
        listed = debt.get(key) or []
        if listed:
            debt_lines.append(f"- **{label}:** {len(listed)}")
            for entry in listed[:3]:
                ref = entry.get("source_ref") or entry.get("path") if isinstance(entry, Mapping) \
                    else str(entry)  # fmt: skip
                if ref:
                    debt_refs.append(str(ref))
    quality: Mapping[str, Any] = (reports.get("code_quality_report") or {}).get("summary") or {}
    if quality:
        debt_lines.append(
            f"- **Tests:** {quality.get('test_files', 0)} test files, "
            f"{quality.get('test_cases', 0)} test cases"
        )
    if debt_lines:
        drafts.append(
            Draft(
                key="RE-DEBT-summary", kind="technical_debt", title="Technical debt",
                body_md="\n".join(debt_lines), data={"summary": dict(debt.get("summary") or {})},
                evidence=code_evidence(debt_refs), confidence=0.85, origin="deterministic",
            )
        )  # fmt: skip
    violations = (reports.get("architecture_report") or {}).get("violations") or []
    if violations:
        drafts.append(
            Draft(
                key="RE-ARCH-violations", kind="technical_debt",
                title=f"{len(violations)} layering violations",
                body_md="\n".join(f"- {v.get('summary') or v}" for v in violations[:MAX_FINDINGS]),
                data={"count": len(violations)},
                evidence=code_evidence(str(v.get("source_ref") or v.get("from") or "")
                                       for v in violations if isinstance(v, Mapping)),
                confidence=0.8, origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def _gaps(model: Mapping[str, Any], reports: Mapping[str, Any]) -> list[Draft]:
    drafts: list[Draft] = []
    gaps = model.get("known_gaps") or []
    if gaps:
        rows = [(g.get("element_ref"), g.get("reason")) for g in gaps[:MAX_LISTED]]
        drafts.append(
            Draft(
                key="RE-GAP-unread", kind="gap",
                title=f"{len(gaps)} things the analysis could not read",
                body_md="\n".join(_table(["Where", "Why"], rows))
                + "\n\nThese are missing from every later section unless a person fills them in.",
                data={"count": len(gaps)},
                evidence=code_evidence(str(g.get("element_ref") or "") for g in gaps),
                confidence=1.0, origin="deterministic",
            )
        )  # fmt: skip
    unchecked: list[str] = []
    for report in reports.values():
        for entry in (report or {}).get("not_checked") or []:
            text = entry.get("check") if isinstance(entry, Mapping) else str(entry)
            reason = entry.get("reason") if isinstance(entry, Mapping) else None
            if text:
                unchecked.append(f"- {text}" + (f" ({reason})" if reason else ""))
    if unchecked:
        drafts.append(
            Draft(
                key="RE-GAP-notchecked", kind="gap",
                title="What a static reading of the code does not check",
                body_md="\n".join(list(dict.fromkeys(unchecked))[:20]),
                data={"count": len(set(unchecked))},
                evidence=[{"class": "assumption", "ref": "not checked by the platform"}],
                confidence=1.0, origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def revenue_signals(facts: Mapping[str, Any]) -> dict[str, Any]:
    """Evidence in the code that the application takes money: payment services, and entities,
    tables or endpoints named for it. Names only: what the model is, a person or a writer says."""
    model: Mapping[str, Any] = facts.get("app_model") or {}
    index: Mapping[str, Any] = facts.get("index") or {}

    def hits(names: Iterable[str]) -> list[str]:
        return sorted({n for n in names if any(w in n.lower() for w in REVENUE_WORDS)})[:20]

    payments = [i for i in model.get("integrations") or [] if i.get("kind") == "payments"]
    entities = hits(
        _names(model.get("entities") or [], 500) or _names(index.get("tables") or [], 500)
    )
    endpoints = hits(
        [str(e.get("path")) for e in model.get("endpoints") or []]
        or _names(index.get("endpoints") or [], 500)
    )
    return {
        "payments": [str(p.get("name")) for p in payments],
        "payment_refs": [r for p in payments for r in refs_of(p)],
        "entities": entities,
        "endpoints": endpoints,
    }


def _revenue(facts: Mapping[str, Any]) -> Draft:
    found = revenue_signals(facts)
    model: Mapping[str, Any] = facts.get("app_model") or {}
    if not (found["payments"] or found["entities"] or found["endpoints"]):
        return Draft(
            key="RE-REV-signals", kind="revenue", title="No revenue model is visible in the code",
            body_md="No payment service, and no entity, table or endpoint named for plans, "
                    "prices, orders, invoices or payments, was found. How the application earns "
                    "money, if it does, has to come from the client.",
            data=found, evidence=[{"class": "assumption", "ref": "nothing found in the code"}],
            confidence=0.7, origin="deterministic",
        )  # fmt: skip
    lines = []
    if found["payments"]:
        lines.append(f"- **Payment services:** {', '.join(found['payments'])}")
    if found["entities"]:
        lines.append(f"- **Data named for money:** {', '.join(found['entities'])}")
    if found["endpoints"]:
        lines.append(f"- **Endpoints named for money:** {', '.join(found['endpoints'])}")
    lines.append("")
    lines.append("These are names in the code. They show that money is handled, not how the "
                 "business earns it.")  # fmt: skip
    refs = list(found["payment_refs"])
    for entity in model.get("entities") or []:
        if str(entity.get("name")) in found["entities"]:
            refs += refs_of(entity)[:1]
    return Draft(
        key="RE-REV-signals", kind="revenue", title="Signs of a revenue model in the code",
        body_md="\n".join(lines), data=found, evidence=code_evidence(refs), confidence=0.6,
        origin="deterministic",
    )  # fmt: skip


def _without_model(facts: Mapping[str, Any]) -> list[Draft]:
    """For a stack the analysers do not read in detail: what the knowledge base's index holds."""
    index: Mapping[str, Any] = facts.get("index") or {}
    drafts: list[Draft] = []
    for key, kind, title in (
        ("modules", "module", "Modules"),
        ("endpoints", "api", "Declared endpoints"),
        ("tables", "data_model", "Tables"),
        ("workflows", "workflow", "Workflows read from states"),
        ("roles", "access", "Roles and permission checks"),
    ):
        listed = _names(index.get(key) or [], 200)
        if not listed:
            continue
        drafts.append(
            Draft(
                key=slug_key("RE", "IDX", key), kind=kind, title=f"{title} ({len(listed)})",
                body_md="\n".join(f"- {name}" for name in listed[:MAX_LISTED])
                + (f"\n- and {len(listed) - MAX_LISTED} more" if len(listed) > MAX_LISTED else ""),
                data={"names": listed[:MAX_LISTED], "count": len(listed)},
                evidence=[{"class": "assumption",
                           "ref": "read from the knowledge base's index; see its documents"}],
                confidence=0.7, origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def reverse_engineering_items(facts: Mapping[str, Any]) -> list[Draft]:
    """The facts of the reverse-engineering report, in reading order (no model)."""
    model: Mapping[str, Any] = facts.get("app_model") or {}
    reports: Mapping[str, Any] = facts.get("reports") or {}
    drafts = [_overview(facts)]
    if model:
        drafts += _modules(model, reports)
        drafts += _access(model)
        drafts += _validation(model)
        drafts += _data(model, reports)
        drafts += _integrations(model)
        drafts += _background(model)
        drafts += _screens(model, facts)
    else:
        drafts += _without_model(facts)
    drafts.append(_revenue(facts))
    drafts += _risks(reports)
    drafts += _gaps(model, reports)
    # A fact with no reference the commit has is still a fact the platform computed, but it
    # must not look verified: it gets the assumption class, said openly.
    files: Mapping[str, Any] = facts.get("files") or {}
    for draft in drafts:
        kept = [
            e
            for e in draft.evidence
            if e.get("class") != "code" or str(e.get("ref", "")).split(":", 1)[0] in files
        ]
        draft.evidence = kept or [{"class": "assumption", "ref": "computed by the platform"}]
    return drafts
