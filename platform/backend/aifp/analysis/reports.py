"""Analysis reports of an imported application (15 §15, P5 E5.4), computed without a model.

Each report is a ``task_artifacts`` type (``api_inventory``, ``db_inventory``,
``feature_inventory``, ``dependency_inventory``, ``architecture_report``, ``tech_debt_report``,
``security_report``, ``code_quality_report``) built from the source tree the analysis took out of
git and the AppModel the extractors read from it. Nothing is executed. What needs a sandbox, the
network or a model (outdated versions from the registries, known vulnerabilities, linter runs,
coverage, git churn, written summaries) is listed under ``not_checked`` with the reason, never
guessed. Every finding carries the ``path:line`` it comes from.
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from aifp.analysis.source import MAX_FILE_BYTES, SKIPPED_DIRS, blank_comments, close_of
from aifp.security.injection_scan import scan_text

REPORT_TYPES = (
    "architecture_report",
    "dependency_inventory",
    "api_inventory",
    "db_inventory",
    "feature_inventory",
    "tech_debt_report",
    "security_report",
    "code_quality_report",
)
MAX_ITEMS = 200
LONG_FUNCTION_LINES = 60
COMPLEX_FUNCTION = 15
LARGE_FILE_LINES = 500
DUPLICATE_WINDOW = 6

_LANGUAGES = {
    ".php": "php",
    ".cs": "csharp",
    ".js": "javascript",
    ".cjs": "javascript",
    ".mjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".py": "python",
    ".java": "java",
    ".kt": "kotlin",
}
_TEMPLATES = (".blade.php", ".ejs", ".html", ".jinja", ".jinja2", ".cshtml")
_CONFIG = (".yml", ".yaml", ".properties", ".toml", ".ini", ".cfg", ".json", ".xml")
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec", "specs"})
_TEST_NAME = re.compile(
    r"(^test_.*\.py$|_test\.py$|\.(test|spec)\.[cm]?[jt]sx?$|Tests?\.(java|cs|php|kt)$)"
)
_MIGRATION_PARTS = ("migrations/", "db/migration/", "database/migrations/", "Migrations/")
_ASSET_DIRS = frozenset({"public", "static", "assets", "wwwroot"})


@dataclass(frozen=True, slots=True)
class _File:
    path: str
    text: str
    kind: str  # code | test | template | migration | config | asset | other
    language: str | None

    @property
    def lines(self) -> int:
        return self.text.count("\n") + (1 if self.text and not self.text.endswith("\n") else 0)


def _ref(path: str, text: str, index: int) -> str:
    return f"{path}:{text.count(chr(10), 0, index) + 1}"


def _classify(rel: str) -> tuple[str, str | None]:
    pure = PurePosixPath(rel)
    name = pure.name
    language = next((lang for suffix, lang in _LANGUAGES.items() if name.endswith(suffix)), None)
    if name.endswith(_TEMPLATES):
        return "template", None
    if any(part in _TEST_DIRS for part in pure.parts[:-1]) or _TEST_NAME.search(name):
        return ("test" if language else "other"), language
    if any(marker in f"/{rel}" for marker in (f"/{m}" for m in _MIGRATION_PARTS)) or (
        rel.startswith(_MIGRATION_PARTS)
    ):
        return "migration", language
    if pure.parts and pure.parts[0] in _ASSET_DIRS and language:
        return "asset", language
    if language:
        return "code", language
    if name.endswith(_CONFIG) or name.startswith(".env"):
        return "config", None
    return "other", None


def inventory(root: Path) -> list[_File]:
    """The readable files under ``root`` with their kind and language."""
    found: list[_File] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(part in SKIPPED_DIRS for part in PurePosixPath(rel).parts[:-1]):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
        except (OSError, UnicodeDecodeError):
            continue
        kind, language = _classify(rel)
        found.append(_File(rel, text, kind, language))
    return found


def _file_of(ref: str) -> str:
    return str(ref).split(":", 1)[0]


def _refs(element: dict[str, Any]) -> list[str]:
    return [str(r) for r in (element.get("provenance") or {}).get("source_refs") or []]


# --- API -----------------------------------------------------------------------------------------


def api_inventory(model: dict[str, Any], listing: dict[str, Any] | None) -> dict[str, Any]:
    schemas = {s["id"]: s for s in model.get("schemas") or []}
    endpoints = []
    for e in model.get("endpoints") or []:
        schema = schemas.get(str((e.get("request") or {}).get("schema_ref") or ""))
        json_schema = (schema or {}).get("json_schema") or {}
        endpoints.append(
            {
                "id": e["id"],
                "method": e["method"],
                "path": e["path"],
                "handler": e.get("handler"),
                "module": e.get("module"),
                "auth": {
                    "required": bool((e.get("auth") or {}).get("required")),
                    "scheme": (e.get("auth") or {}).get("scheme"),
                },
                "roles": e.get("roles") or [],
                "authorization": e.get("authorization") or [],
                "request": {
                    "schema": schema.get("name"),
                    "fields": sorted((json_schema.get("properties") or {}).keys()),
                    "required": json_schema.get("required") or [],
                }
                if schema
                else None,
                "statuses": sorted({int(r["status"]) for r in e.get("responses") or []}),
                "source_refs": _refs(e)[:3],
            }
        )
    by_method = Counter(str(e["method"]) for e in endpoints)
    signed_in = sum(1 for e in endpoints if e["auth"]["required"])
    return {
        "report_type": "api_inventory",
        "summary": {
            "endpoints": len(endpoints),
            "signed_in": signed_in,
            "anonymous": len(endpoints) - signed_in,
            "by_method": dict(sorted(by_method.items())),
            "with_request_schema": sum(1 for e in endpoints if e["request"]),
            "auth_schemes": [a["id"] for a in model.get("auth_schemes") or []],
        },
        "endpoints": endpoints[:MAX_ITEMS],
        "runtime_listing": listing,
        "not_checked": []
        if listing and listing.get("status") == "checked"
        else [
            {
                "what": "the framework's own route listing",
                "why": (listing or {}).get("reason") or "the source did not run",
            }
        ],
    }


# --- database ------------------------------------------------------------------------------------


def _indexed(entity: dict[str, Any], column: str) -> bool:
    for f in entity.get("fields") or []:
        if f.get("name") == column and (f.get("pk") or f.get("unique") or f.get("indexed")):
            return True
    groups = [*(entity.get("indexes") or []), *(entity.get("constraints") or [])]
    return any((g.get("fields") or [None])[0] == column for g in groups)


def db_inventory(model: dict[str, Any], files: list[_File]) -> dict[str, Any]:
    tables = []
    findings = []
    for entity in model.get("entities") or []:
        fields = entity.get("fields") or []
        refs = _refs(entity)
        if not any(f.get("pk") for f in fields):
            findings.append(
                {
                    "severity": "medium",
                    "table": entity.get("table"),
                    "finding": "no primary key in the schema the analysis read",
                    "source_refs": refs[:2],
                }
            )
        for f in fields:
            if f.get("references") and not _indexed(entity, str(f["name"])):
                findings.append(
                    {
                        "severity": "low",
                        "table": entity.get("table"),
                        "finding": f"foreign key {f['name']} has no index (joins and deletes on "
                        f"{(f['references'] or {}).get('table')} scan the table)",
                        "source_refs": refs[:2],
                    }
                )
        tables.append(
            {
                "entity": entity.get("name"),
                "table": entity.get("table"),
                "columns": [
                    {
                        k: f.get(k)
                        for k in (
                            "name",
                            "type",
                            "nullable",
                            "pk",
                            "unique",
                            "max_length",
                            "precision",
                            "scale",
                            "default",
                            "enum",
                        )
                        if f.get(k) is not None
                    }
                    | ({"references": f["references"]} if f.get("references") else {})
                    for f in fields
                ],
                "relations": entity.get("relations") or [],
                "indexes": entity.get("indexes") or [],
                "constraints": entity.get("constraints") or [],
                "source_refs": refs[:4],
            }
        )
    migrations = sorted(f.path for f in files if f.kind == "migration")
    return {
        "report_type": "db_inventory",
        "summary": {
            "tables": len(tables),
            "columns": sum(len(t["columns"]) for t in tables),
            "relations": sum(len(t["relations"]) for t in tables),
            "framework_tables": [t.get("table") for t in model.get("framework_tables") or []],
            "migration_files": len(migrations),
            "findings": len(findings),
        },
        "tables": tables[:MAX_ITEMS],
        "migrations": migrations[:MAX_ITEMS],
        "findings": findings[:MAX_ITEMS],
        "not_checked": [
            {
                "what": "the schema of the running database (row counts, real types)",
                "why": "read from the migrations and models; the source's database is "
                "not dumped yet",
            }
        ],
    }


# --- features ------------------------------------------------------------------------------------


def feature_inventory(model: dict[str, Any]) -> dict[str, Any]:
    """Features as the AppModel's modules: their endpoints, screens, entities, policies and jobs,
    each with the files that are its evidence."""
    elements: dict[str, dict[str, Any]] = {}
    for kind in ("endpoints", "entities", "policies", "jobs", "screens"):
        for element in model.get(kind) or []:
            elements[str(element["id"])] = {**element, "_kind": kind}
    endpoints = {str(e["id"]): e for e in model.get("endpoints") or []}
    claimed: set[str] = set()
    features = []
    for module in model.get("modules") or []:
        ids = [str(i) for i in module.get("element_ids") or []]
        for endpoint_id in [i for i in ids if i in endpoints]:
            ids += [str(j) for j in endpoints[endpoint_id].get("side_effects") or []]
        ids += [
            str(s["id"]) for s in model.get("screens") or [] if str(s.get("endpoint_id")) in ids
        ]
        ids = list(dict.fromkeys(i for i in ids if i in elements))
        claimed.update(ids)
        evidence = sorted(
            {_file_of(r) for i in ids for r in _refs(elements[i]) if not r.startswith("(")}
        )
        features.append(
            {
                "id": "F-" + str(module["id"]).removeprefix("MOD-"),
                "name": module.get("name"),
                "use_cases": [u.get("statement") for u in module.get("use_cases") or []],
                "endpoints": [
                    f"{endpoints[i]['method']} {endpoints[i]['path']}"
                    for i in ids
                    if i in endpoints
                ],
                "entities": [
                    elements[i]["name"] for i in ids if elements[i]["_kind"] == "entities"
                ],
                "screens": [
                    elements[i].get("name") for i in ids if elements[i]["_kind"] == "screens"
                ],
                "policies": [i for i in ids if elements[i]["_kind"] == "policies"],
                "jobs": [elements[i].get("name") for i in ids if elements[i]["_kind"] == "jobs"],
                "evidence": evidence,
            }
        )
    rest = [
        e for i, e in elements.items() if i not in claimed and e["_kind"] in {"jobs", "entities"}
    ]
    if rest:
        features.append(
            {
                "id": "F-shared",
                "name": "Shared data and background work",
                "use_cases": [],
                "endpoints": [],
                "entities": [e["name"] for e in rest if e["_kind"] == "entities"],
                "screens": [],
                "policies": [],
                "jobs": [e.get("name") for e in rest if e["_kind"] == "jobs"],
                "evidence": sorted(
                    {_file_of(r) for e in rest for r in _refs(e) if not r.startswith("(")}
                ),
            }
        )
    return {
        "report_type": "feature_inventory",
        "summary": {
            "features": len(features),
            "use_cases": sum(len(f["use_cases"]) for f in features),
        },
        "features": features[:MAX_ITEMS],
        "not_checked": [
            {
                "what": "feature names and descriptions in the business's words",
                "why": "written by the requirements analyst role, a model call that "
                "needs the person's go-ahead",
            }
        ],
    }


def covered_features(report: dict[str, Any], expected: list[dict[str, Any]]) -> list[str]:
    """The expected features (``fixture.yaml`` ``features``: ``{id, evidence}``) that a feature of
    the report covers, matched by evidence file (15 §15, TS-D)."""
    files = {path for feature in report.get("features") or [] for path in feature["evidence"]}
    return [
        str(f["id"]) for f in expected if any(_file_of(e) in files for e in f.get("evidence") or [])
    ]


# --- dependencies --------------------------------------------------------------------------------


def _json(files: dict[str, _File], name: str) -> Any:
    item = files.get(name)
    if item is None:
        return None
    try:
        return json.loads(item.text)
    except ValueError:
        return None


def dependency_inventory(files: list[_File]) -> dict[str, Any]:
    by_path = {f.path: f for f in files}
    manifests: list[dict[str, Any]] = []
    runtimes: dict[str, str] = {}
    composer = _json(by_path, "composer.json")
    if isinstance(composer, dict):
        lock = _json(by_path, "composer.lock") or {}
        locked = {
            p.get("name"): p
            for p in [*(lock.get("packages") or []), *(lock.get("packages-dev") or [])]
        }
        deps = []
        for section, dev in (("require", False), ("require-dev", True)):
            for name, constraint in (composer.get(section) or {}).items():
                if name == "php" or name.startswith("ext-"):
                    if name == "php":
                        runtimes["php"] = str(constraint)
                    continue
                entry = locked.get(name) or {}
                deps.append(
                    {
                        "name": name,
                        "declared": constraint,
                        "dev": dev,
                        "locked": entry.get("version"),
                        "licence": ", ".join(entry.get("license") or []) or None,
                    }
                )
        manifests.append(
            {
                "ecosystem": "composer",
                "manifest": "composer.json",
                "lockfile": "composer.lock" if lock else None,
                "direct": deps,
                "transitive": max(0, len(locked) - len(deps)),
            }
        )
    package = _json(by_path, "package.json")
    if isinstance(package, dict):
        lock = _json(by_path, "package-lock.json") or {}
        locked_packages = lock.get("packages") or {}
        deps = []
        for section, dev in (("dependencies", False), ("devDependencies", True)):
            for name, constraint in (package.get(section) or {}).items():
                entry = locked_packages.get(f"node_modules/{name}") or {}
                deps.append(
                    {
                        "name": name,
                        "declared": constraint,
                        "dev": dev,
                        "locked": entry.get("version"),
                        "licence": entry.get("license"),
                    }
                )
        if (package.get("engines") or {}).get("node"):
            runtimes["node"] = str(package["engines"]["node"])
        manifests.append(
            {
                "ecosystem": "npm",
                "manifest": "package.json",
                "lockfile": "package-lock.json" if lock else None,
                "direct": deps,
                "transitive": max(0, len([k for k in locked_packages if k]) - len(deps)),
            }
        )
    for name in ("requirements.txt", "requirements-dev.txt"):
        item = by_path.get(name)
        if item is None:
            continue
        deps = []
        for line in item.text.splitlines():
            line = line.split("#", 1)[0].strip()
            m = re.match(r"([A-Za-z][\w.\-]*)(\[[^\]]*\])?\s*(==|>=|~=|<=|>|<)?\s*([\w.*]+)?", line)
            if m and not line.startswith("-"):
                deps.append(
                    {
                        "name": m.group(1),
                        "declared": f"{m.group(3) or ''}{m.group(4) or ''}" or "any",
                        "dev": name != "requirements.txt",
                        "locked": m.group(4) if m.group(3) == "==" else None,
                        "licence": None,
                    }
                )
        manifests.append(
            {
                "ecosystem": "pip",
                "manifest": name,
                "lockfile": None,
                "direct": deps,
                "transitive": None,
            }
        )
    pom = by_path.get("pom.xml")
    if pom is not None:
        deps = []
        try:
            tree = ET.fromstring(pom.text)  # noqa: S314 - text from the repository, no entities
        except ET.ParseError:
            tree = None
        if tree is not None:
            ns = {"m": tree.tag.split("}")[0].strip("{")} if tree.tag.startswith("{") else {}
            q = (lambda t: f"m:{t}") if ns else (lambda t: t)
            parent = tree.find(q("parent"), ns)
            managed_by = None
            if parent is not None:
                managed_by = (
                    f"{parent.findtext(q('artifactId'), '', ns)} "
                    f"{parent.findtext(q('version'), '', ns)}"
                ).strip()
            java = tree.find(f"{q('properties')}/{q('java.version')}", ns)
            if java is not None and java.text:
                runtimes["java"] = java.text
            for dep in tree.findall(f"{q('dependencies')}/{q('dependency')}", ns):
                version = dep.findtext(q("version"), None, ns)
                managed = f"managed by {managed_by}" if managed_by and not version else None
                deps.append(
                    {
                        "name": f"{dep.findtext(q('groupId'), '', ns)}:"
                        f"{dep.findtext(q('artifactId'), '', ns)}",
                        "declared": version or managed,
                        "dev": dep.findtext(q("scope"), "", ns) == "test",
                        # A version the parent's dependency management pins is as fixed as a lock.
                        "locked": version or managed,
                        "licence": None,
                    }
                )
        manifests.append(
            {
                "ecosystem": "maven",
                "manifest": "pom.xml",
                "lockfile": None,
                "direct": deps,
                "transitive": None,
            }
        )
    for item in (f for f in files if f.path.endswith(".csproj")):
        deps = [
            {
                "name": m.group(1),
                "declared": m.group(2),
                "dev": False,
                "locked": m.group(2),
                "licence": None,
            }
            for m in re.finditer(
                r'<PackageReference\s+Include="([^"]+)"(?:\s+Version="([^"]*)")?', item.text
            )
        ]
        target = re.search(r"<TargetFramework>([^<]+)<", item.text)
        if target:
            runtimes["dotnet"] = target.group(1)
        manifests.append(
            {
                "ecosystem": "nuget",
                "manifest": item.path,
                "lockfile": None,
                "direct": deps,
                "transitive": None,
            }
        )
    direct = [d for m in manifests for d in m["direct"]]
    unpinned = [
        f"{m['ecosystem']}:{d['name']}"
        for m in manifests
        for d in m["direct"]
        if not d.get("locked")
    ]
    return {
        "report_type": "dependency_inventory",
        "summary": {
            "ecosystems": sorted({m["ecosystem"] for m in manifests}),
            "direct": len(direct),
            "dev": sum(1 for d in direct if d["dev"]),
            "without_locked_version": len(unpinned),
            "runtimes": runtimes,
        },
        "manifests": manifests,
        "without_locked_version": unpinned[:MAX_ITEMS],
        "not_checked": [
            {
                "what": "newer versions and end-of-life frameworks",
                "why": "needs the package registries (an install sandbox with the egress proxy)",
            },
            {
                "what": "known vulnerabilities (OSV)",
                "why": "the OSV database snapshot is not mounted in the analysis yet",
            },
        ],
    }


# --- architecture --------------------------------------------------------------------------------

_LAYERS = (
    (
        "presentation",
        (
            "controllers",
            "controller",
            "routes",
            "http",
            "web",
            "api",
            "views",
            "templates",
            "pages",
            "resources/views",
            "middleware",
        ),
    ),
    ("application", ("services", "service", "jobs", "commands", "listeners", "handlers")),
    (
        "domain",
        (
            "models",
            "model",
            "domain",
            "entities",
            "entity",
            "policies",
            "dto",
            "dtos",
            "schemas",
            "contracts",
        ),
    ),
    ("data", ("repositories", "repository", "repo", "data", "database", "migrations", "db")),
    ("configuration", ("config", "configuration", "security", "settings")),
)
_ORDER = {"presentation": 0, "application": 1, "domain": 2, "data": 2, "configuration": 3}
_IMPORT = {
    "javascript": re.compile(r"""require\(\s*['"](\.[^'"]+)['"]\s*\)|from\s+['"](\.[^'"]+)['"]"""),
    "typescript": re.compile(r"""require\(\s*['"](\.[^'"]+)['"]\s*\)|from\s+['"](\.[^'"]+)['"]"""),
    "python": re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.M),
    "php": re.compile(r"^\s*use\s+([\w\\]+)", re.M),
    "java": re.compile(r"^\s*import\s+([\w.]+)\s*;", re.M),
    "csharp": re.compile(r"^\s*using\s+([\w.]+)\s*;", re.M),
}


def _layer(path: str) -> str:
    lowered = path.lower()
    parts = PurePosixPath(lowered).parts[:-1]
    for name, markers in _LAYERS:
        if any(m in parts or f"{m}/" in lowered for m in markers):
            return name
    return "other"


def _resolve_import(source: _File, target: str, paths: set[str]) -> str | None:
    lang = source.language
    if lang in {"javascript", "typescript"}:
        base = PurePosixPath(source.path).parent
        joined: list[str] = []
        for part in (base / target).parts:
            if part == "..":
                if joined:
                    joined.pop()
            elif part != ".":
                joined.append(part)
        stem = "/".join(joined)
        return next(
            (
                c
                for c in (
                    stem,
                    *(f"{stem}{s}" for s in (".js", ".ts", ".cjs", ".mjs", ".tsx", ".jsx")),
                    f"{stem}/index.js",
                    f"{stem}/index.ts",
                )
                if c in paths
            ),
            None,
        )
    dotted = target.replace("\\", "/").replace(".", "/")
    if lang == "csharp":  # a namespace: the folder of its files, by convention
        tail = dotted.split("/", 1)[-1]
        in_folder = sorted(
            p for p in paths if p.endswith(".cs") and str(PurePosixPath(p).parent).endswith(tail)
        )
        return in_folder[0] if in_folder else None
    suffix = {"python": ".py", "php": ".php", "java": ".java"}.get(lang or "", "")
    candidates = [
        p
        for p in paths
        if p.endswith(suffix)
        and (
            p.removesuffix(suffix).endswith(dotted)
            or p.removesuffix(suffix).endswith(dotted.split("/", 1)[-1])
        )
    ]
    if lang == "python" and not candidates:
        candidates = [p for p in paths if p.endswith(f"{dotted}/__init__.py")]
    return candidates[0] if len(candidates) == 1 else None


def architecture_report(
    model: dict[str, Any], detected: list[dict[str, Any]], files: list[_File]
) -> dict[str, Any]:
    code = [f for f in files if f.kind in {"code", "template", "migration"}]
    paths = {f.path for f in code}
    layers: dict[str, list[str]] = defaultdict(list)
    for f in code:
        layers[_layer(f.path)].append(f.path)
    edges: Counter[tuple[str, str]] = Counter()
    violations: list[dict[str, Any]] = []
    imports = 0
    for f in code:
        pattern = _IMPORT.get(f.language or "")
        if pattern is None:
            continue
        for m in pattern.finditer(f.text):
            target = next((g for g in m.groups() if g), None)
            resolved = _resolve_import(f, target, paths) if target else None
            if resolved is None or resolved == f.path:
                continue
            imports += 1
            source_layer, target_layer = _layer(f.path), _layer(resolved)
            edges[(source_layer, target_layer)] += 1
            if (source_layer in {"domain", "data"} and target_layer == "presentation") or (
                source_layer == "application" and target_layer == "presentation"
            ):
                violations.append(
                    {
                        "from": f.path,
                        "to": resolved,
                        "rule": f"{source_layer} must not depend on {target_layer}",
                        "source_ref": _ref(f.path, f.text, m.start()),
                    }
                )
    entry_names = {
        "artisan",
        "public/index.php",
        "server.js",
        "app.js",
        "index.js",
        "main.py",
        "wsgi.py",
        "app.py",
        "Program.cs",
        "manage.py",
    }
    entries = sorted(
        p
        for p in paths | {f.path for f in files}
        if p in entry_names or PurePosixPath(p).name in {"Program.cs", "wsgi.py"}
    )
    entries += sorted(
        f.path for f in files if f.language == "java" and "@SpringBootApplication" in f.text
    )
    settings = " ".join(str(c.get("key")) for c in model.get("config") or []).upper()
    externals = [
        name
        for name, keys in (
            (
                "Relational database",
                ("DB_", "DATABASE", "DATASOURCE", "SQLALCHEMY", "CONNECTIONSTRINGS"),
            ),
            ("Cache / queue (Redis)", ("REDIS",)),
            ("Mail server", ("MAIL_", "SMTP")),
            ("Object storage (S3)", ("AWS_", "S3_")),
            ("Message broker", ("RABBIT", "KAFKA", "AMQP")),
        )
        if any(k in settings for k in keys)
    ]
    if model.get("entities") and "Relational database" not in externals:
        externals.insert(0, "Relational database")
    containers = ["Backend application"] + (
        ["Server-rendered pages"] if model.get("screens") else []
    )
    return {
        "report_type": "architecture_report",
        "summary": {
            "stacks": [d.get("stack") for d in detected],
            "modules": len(model.get("modules") or []),
            "files": len(code),
            "internal_imports": imports,
            "layer_violations": len(violations),
        },
        "c4": {
            "context": {
                "system": "The imported application",
                "people": ["Users"],
                "external_systems": externals,
            },
            "containers": containers + externals,
        },
        "entry_points": entries[:50],
        "modules": [
            {
                "id": m["id"],
                "name": m.get("name"),
                "files": sorted(
                    {
                        _file_of(r)
                        for e in m.get("element_ids") or []
                        for r in _element_refs(model, str(e))
                    }
                ),
            }
            for m in model.get("modules") or []
        ][:MAX_ITEMS],
        "layers": {
            name: {"files": len(items), "examples": sorted(items)[:5]}
            for name, items in sorted(layers.items())
        },
        "dependencies": [{"from": a, "to": b, "imports": n} for (a, b), n in edges.most_common()],
        "violations": violations[:MAX_ITEMS],
        "not_checked": [
            {
                "what": "a written architecture summary and C4 diagrams",
                "why": "drawn by the architect role, a model call that needs the person's go-ahead",
            }
        ],
    }


def _element_refs(model: dict[str, Any], element_id: str) -> list[str]:
    for kind in ("endpoints", "entities", "policies", "jobs", "schemas", "screens"):
        for element in model.get(kind) or []:
            if str(element["id"]) == element_id:
                return [r for r in _refs(element) if not r.startswith("(")]
    return []


# --- technical debt ------------------------------------------------------------------------------

_DEBT_MARK = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b[:\s]*(.{0,100})")
_DECISION = re.compile(r"\b(if|elif|else\s+if|for|foreach|while|case|catch|except)\b|&&|\|\||\?\?")
_BRACE_FUNCTION = re.compile(
    r"(?:\bfunction\b\s*([\w$]*)\s*\(|"
    r"\b(?:public|private|protected|static|async|final|override|virtual)\b[\w<>\[\],\s?]*?"
    r"\s([A-Za-z_]\w*)\s*\([^;{)]*\)\s*(?:throws\s+[\w.,\s]+)?\s*\{|"
    r"=>\s*\{)"
)
_NOT_FUNCTIONS = frozenset({"if", "for", "while", "switch", "catch", "foreach", "using", "lock"})


def _functions(f: _File) -> list[tuple[str, int, int, int]]:
    """``(name, first line, lines, decisions)`` of the functions of a file."""
    out: list[tuple[str, int, int, int]] = []
    if f.language == "python":
        lines = f.text.split("\n")
        for m in re.finditer(r"^([ \t]*)(?:async\s+)?def\s+(\w+)", f.text, re.M):
            indent = len(m.group(1).expandtabs())
            start = f.text.count("\n", 0, m.start())
            end = start + 1
            while end < len(lines):
                line = lines[end]
                if (
                    line.strip()
                    and len(line) - len(line.lstrip()) <= indent
                    and not (line.lstrip().startswith((")", "]", "}")))
                ):
                    break
                end += 1
            body = "\n".join(lines[start:end])
            out.append((m.group(2), start + 1, end - start, len(_DECISION.findall(body))))
        return out
    if f.language not in {"php", "javascript", "typescript", "java", "csharp", "kotlin"}:
        return out
    text = blank_comments(f.text, hash_comments=f.language == "php")
    for m in _BRACE_FUNCTION.finditer(text):
        name = m.group(1) or m.group(2) or "anonymous"
        if name in _NOT_FUNCTIONS:
            continue
        brace = text.find("{", m.end() - 1)
        if brace < 0:
            continue
        close = close_of(text, brace)
        body = text[brace:close]
        first = text.count("\n", 0, m.start()) + 1
        out.append((name, first, body.count("\n") + 1, len(_DECISION.findall(body))))
    return out


def tech_debt_report(model: dict[str, Any], files: list[_File]) -> dict[str, Any]:
    code = [f for f in files if f.kind in {"code", "test"} and f.language]
    markers = []
    for f in code:
        for m in _DEBT_MARK.finditer(f.text):
            markers.append(
                {
                    "kind": m.group(1),
                    "text": m.group(2).strip(),
                    "source_ref": _ref(f.path, f.text, m.start()),
                }
            )
    long_functions: list[dict[str, Any]] = []
    complex_functions: list[dict[str, Any]] = []
    for f in (x for x in code if x.kind == "code"):
        for name, line, length, decisions in _functions(f):
            ref = f"{f.path}:{line}"
            if length > LONG_FUNCTION_LINES:
                long_functions.append({"function": name, "lines": length, "source_ref": ref})
            if decisions + 1 > COMPLEX_FUNCTION:
                complex_functions.append(
                    {"function": name, "complexity": decisions + 1, "source_ref": ref}
                )
    large: list[dict[str, Any]] = sorted(
        (
            {"file": f.path, "lines": f.lines}
            for f in code
            if f.kind == "code" and f.lines > LARGE_FILE_LINES
        ),
        key=lambda x: -x["lines"],
    )
    windows: dict[str, list[str]] = defaultdict(list)
    for f in (x for x in code if x.kind == "code"):
        significant = [
            (n, line.strip())
            for n, line in enumerate(f.text.split("\n"), 1)
            if len(line.strip()) > 3 and line.strip() not in {"});", "})", "end"}
        ]
        for i in range(len(significant) - DUPLICATE_WINDOW + 1):
            chunk = "\n".join(s for _, s in significant[i : i + DUPLICATE_WINDOW])
            digest = hashlib.sha1(chunk.encode(), usedforsecurity=False).hexdigest()
            windows[digest].append(f"{f.path}:{significant[i][0]}")
    duplicates = []
    seen_files: set[tuple[str, ...]] = set()
    for places in windows.values():
        if len(places) < 2:
            continue
        key = tuple(sorted({_file_of(p) for p in places}))
        if key in seen_files:
            continue
        seen_files.add(key)
        duplicates.append({"lines": DUPLICATE_WINDOW, "places": places[:5]})
    unrouted = list((model.get("coverage") or {}).get("unmapped") or [])
    return {
        "report_type": "tech_debt_report",
        "summary": {
            "files": len(code),
            "lines": sum(f.lines for f in code),
            "markers": dict(Counter(m["kind"] for m in markers)),
            "long_functions": len(long_functions),
            "complex_functions": len(complex_functions),
            "large_files": len(large),
            "duplicated_blocks": len(duplicates),
            "unrouted_code": len(unrouted),
            "analysis_gaps": len(model.get("known_gaps") or []),
        },
        "markers": markers[:MAX_ITEMS],
        "long_functions": sorted(long_functions, key=lambda x: -x["lines"])[:MAX_ITEMS],
        "complex_functions": sorted(complex_functions, key=lambda x: -x["complexity"])[:MAX_ITEMS],
        "large_files": large[:MAX_ITEMS],
        "duplicated_blocks": duplicates[:MAX_ITEMS],
        "unrouted_code": unrouted[:MAX_ITEMS],
        "analysis_gaps": (model.get("known_gaps") or [])[:MAX_ITEMS],
        "not_checked": [
            {
                "what": "churn (how often each file changed)",
                "why": "the import keeps one commit, the baseline, not the history",
            },
            {
                "what": "dead code beyond unrouted controller functions",
                "why": "needs the stack's own tools (knip, vulture, phpstan) in a sandbox",
            },
        ],
    }


# --- security ------------------------------------------------------------------------------------

_SECRETS = (
    (
        "high",
        "a private key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
    ("high", "an AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("high", "a GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    # process.env.JWT_SECRET || 'x', os.environ.get('SECRET_KEY', 'x'), env('APP_KEY', 'x')
    (
        "medium",
        "a secret with a hardcoded fallback value",
        re.compile(
            r"""(?i)(?:secret|password|passwd|api[_-]?key|token)\w*\s*(?:\|\||\?\?)\s*"""
            r"""['"][^'"\s]{6,}['"]|(?:get|getenv|env)\(\s*['"][^'"]*(?:secret|password|"""
            r"""key|token)[^'"]*['"]\s*,\s*['"][^'"\s]{6,}['"]"""
        ),
    ),
    (
        "medium",
        "a credential assigned a literal value",
        re.compile(
            r"""(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)"""
            r"""(?![\w-]*(?:hash|algorithm|method|rounds|length|policy|reset|field|column))"""
            r"""[\w-]*['"]?\s*(?:=>|[:=])\s*['"][^'"\s${}]{8,}['"]"""
        ),
    ),
)
_CONFIG_RISKS = (
    (
        "medium",
        "CORS allows every origin",
        re.compile(
            r"""(?i)(allowed_origins['"]?\s*=>\s*\[\s*['"]\*['"]|Access-Control-Allow-Origin['"]?"""
            r"""\s*[,:]\s*['"]\*['"]|origin\s*:\s*['"]\*['"]|AllowAnyOrigin\(\)|"""
            r"""allowedOrigins\(\s*"\*"\s*\))"""
        ),
    ),
    (
        "medium",
        "debug mode enabled in code",
        re.compile(r"app\.run\([^)]*debug\s*=\s*True|^\s*DEBUG\s*=\s*True\b", re.M),
    ),
    (
        "low",
        "CSRF protection disabled",
        re.compile(
            r"(?i)csrf\(\s*\w*\s*->\s*\w+\.disable\(\)|"
            r"\.csrf\(\)\.disable\(\)|csrf_exempt|"
            r"WTF_CSRF_ENABLED\s*=\s*False"
        ),
    ),
    (
        "medium",
        "a cookie without the Secure or HttpOnly flag",
        re.compile(
            r"(?i)(secure\s*:\s*false|httpOnly\s*:\s*false|SESSION_COOKIE_SECURE\s*=\s*False|"
            r"SESSION_SECURE_COOKIE\s*=\s*false)"
        ),
    ),
    (
        "medium",
        "TLS verification turned off",
        re.compile(
            r"(?i)(verify\s*=\s*False|rejectUnauthorized\s*:\s*false|"
            r"NODE_TLS_REJECT_UNAUTHORIZED)"
        ),
    ),
)
_SQL_CONCAT = re.compile(
    r"""(?i)(["'`](?:select|insert|update|delete)\b[^"'`]*["'`]\s*(?:\+|\.)\s*\$?\w|"""
    r"""(?:raw|query|execute|whereRaw|selectRaw|DB::raw)\s*\(\s*f?["'`][^"'`]*(\$\{|\{[a-z_]|\$[a-z_]|"""
    r"""["'`]\s*\+))"""
)
_LOCKFILES = (
    "package-lock.json",
    "composer.lock",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
)
_OPEN_PATHS = re.compile(
    r"(login|logout|register|signup|sign-up|password|token|health|webhook)", re.I
)


def security_report(
    model: dict[str, Any], files: list[_File], instructions: list[dict[str, Any]]
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []

    def add(severity: str, category: str, finding: str, ref: str) -> None:
        findings.append(
            {"severity": severity, "category": category, "finding": finding, "source_ref": ref}
        )

    for f in files:
        if f.kind == "asset":
            continue
        if PurePosixPath(f.path).name == ".env":
            add("high", "secrets", "an environment file with real settings is committed", f.path)
        lockfile = f.path.endswith(_LOCKFILES)
        scannable = f.kind in {"code", "config", "template", "migration"} and not lockfile
        # Keys and tokens with an unmistakable shape are looked for in every file; the
        # broader patterns only where code and settings are written. Only where a match is
        # is reported, never the value.
        for severity, what, pattern in _SECRETS if scannable else _SECRETS[:3]:
            if lockfile:
                break
            for m in pattern.finditer(f.text):
                test_value = "aifp_test_" in m.group(0)
                add(
                    "low" if test_value else severity,
                    "secrets",
                    what + (" (a value marked as a test key)" if test_value else ""),
                    _ref(f.path, f.text, m.start()),
                )
        for severity, what, pattern in _CONFIG_RISKS if scannable else ():
            for m in pattern.finditer(f.text):
                add(severity, "configuration", what, _ref(f.path, f.text, m.start()))
        if f.kind == "code":
            for m in _SQL_CONCAT.finditer(f.text):
                add(
                    "medium",
                    "injection",
                    "SQL built by concatenation or interpolation (use bound parameters)",
                    _ref(f.path, f.text, m.start()),
                )
        if PurePosixPath(f.path).name == ".env.example" and re.search(
            r"(?m)^APP_DEBUG=true", f.text
        ):
            add(
                "info",
                "configuration",
                "the example settings turn debug mode on (APP_DEBUG=true)",
                f.path,
            )
    for e in model.get("endpoints") or []:
        method = str(e.get("method")).upper()
        if method in {"POST", "PUT", "PATCH", "DELETE"} and not (e.get("auth") or {}).get(
            "required"
        ):
            open_by_design = bool(
                _OPEN_PATHS.search(str(e.get("path")))
                or _OPEN_PATHS.search(str(e.get("handler") or "").rsplit(".", 1)[-1])
            )
            add(
                "info" if open_by_design else "medium",
                "access control",
                f"{method} {e['path']} changes data without signing in"
                + (" (sign-in or sign-up by design)" if open_by_design else ""),
                (_refs(e) or [""])[0],
            )
    for scheme in model.get("auth_schemes") or []:
        password = scheme.get("password_hash") or {}
        cost = password.get("cost")
        if password.get("algorithm") == "bcrypt" and isinstance(cost, int) and cost < 10:
            add(
                "medium",
                "authentication",
                f"bcrypt cost {cost} is below 10",
                (_refs(scheme) or [""])[0],
            )
        if scheme.get("kind") == "basic":
            add(
                "info",
                "authentication",
                "HTTP Basic: credentials travel with every request (needs TLS everywhere)",
                (_refs(scheme) or [""])[0],
            )
    instruction_paths = {str(item.get("path")) for item in instructions}
    for item in instructions:
        if item.get("verdict") not in {None, "clean", "not_scanned"}:
            add(
                "high" if item.get("verdict") == "critical" else "medium",
                "prompt injection",
                f"an instruction file for AI tools tries to steer them ({item.get('verdict')}); "
                "the platform reads it as data only",
                str(item.get("path")),
            )
    # Any other text that tries to direct an AI: a README, a document, a code comment, a page.
    for f in files:
        if f.path in instruction_paths or f.kind == "asset" or f.path.endswith(_LOCKFILES):
            continue
        scan = scan_text(f.text, source_kind="repository")
        if scan.verdict == "clean":
            continue
        first = scan.findings[0]
        add(
            "high" if scan.verdict == "critical" else "medium",
            "prompt injection",
            f"text that tries to direct an AI ({first.description}); agents read the file as "
            "data only",
            f"{f.path}:{first.line}",
        )
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    findings.sort(key=lambda x: (order.get(x["severity"], 9), x["source_ref"]))
    return {
        "report_type": "security_report",
        "summary": {
            "findings": len(findings),
            "by_severity": dict(Counter(f["severity"] for f in findings)),
            "auth_schemes": [
                {
                    "id": a.get("id"),
                    "kind": a.get("kind"),
                    "password_hash": (a.get("password_hash") or {}).get("algorithm"),
                }
                for a in model.get("auth_schemes") or []
            ],
        },
        "findings": findings[:MAX_ITEMS],
        "instruction_files": instructions,
        "not_checked": [
            {
                "what": "known vulnerabilities in the dependencies",
                "why": "needs osv-scanner's database or the registries' audits in a sandbox",
            },
            {"what": "secrets in the git history", "why": "the import keeps only the baseline"},
            {
                "what": "a written review (OWASP checklist)",
                "why": "by the security role, a model call that needs the person's go-ahead",
            },
        ],
    }


# --- code quality --------------------------------------------------------------------------------

_TEST_CASES = {
    "python": re.compile(r"^\s*(?:async\s+)?def\s+test_\w+", re.M),
    "javascript": re.compile(r"\b(?:it|test)\s*\(\s*['\"`]"),
    "typescript": re.compile(r"\b(?:it|test)\s*\(\s*['\"`]"),
    "php": re.compile(r"function\s+test\w+\s*\(|#\[Test\]|@test\b"),
    "java": re.compile(r"@Test\b"),
    "kotlin": re.compile(r"@Test\b"),
    "csharp": re.compile(r"\[(?:Fact|Theory|Test|TestMethod)\b"),
}
_ASSERTIONS = re.compile(
    r"\bassert\w*\b|\bexpect\s*\(|\.(?:should|to(?:Be|Equal|Have)\w*)\b|Assert\.\w+|->assert\w+|"
    r"\.andExpect\(|\bverify\("
)
_TOOLS = (
    (
        "eslint",
        (".eslintrc", ".eslintrc.json", ".eslintrc.js", "eslint.config.js", "eslint.config.mjs"),
    ),
    ("prettier", (".prettierrc", ".prettierrc.json")),
    ("editorconfig", (".editorconfig",)),
    ("phpstan", ("phpstan.neon", "phpstan.neon.dist")),
    ("pint", ("pint.json",)),
    ("ruff", ("ruff.toml", ".ruff.toml")),
    ("mypy", ("mypy.ini",)),
    ("checkstyle", ("checkstyle.xml",)),
    ("dotnet analyzers", ("Directory.Build.props",)),
)


def code_quality_report(files: list[_File]) -> dict[str, Any]:
    code = [f for f in files if f.kind == "code"]
    tests = [f for f in files if f.kind == "test" and f.language]
    cases = 0
    assertions = 0
    per_file = []
    for f in tests:
        pattern = _TEST_CASES.get(f.language or "")
        found = len(pattern.findall(f.text)) if pattern else 0
        asserted = len(_ASSERTIONS.findall(f.text))
        cases += found
        assertions += asserted
        per_file.append({"file": f.path, "tests": found, "assertions": asserted})
    names = {PurePosixPath(f.path).name for f in files}
    pyproject = next((f.text for f in files if f.path == "pyproject.toml"), "")
    package = next((f.text for f in files if f.path == "package.json"), "")
    tools = sorted(
        {tool for tool, markers in _TOOLS if names & set(markers)}
        | ({"ruff"} if "[tool.ruff" in pyproject else set())
        | ({"mypy"} if "[tool.mypy" in pyproject else set())
        | ({"eslint"} if '"eslint"' in package else set())
    )
    tsconfig = next((f.text for f in files if f.path == "tsconfig.json"), "")
    strict_php = sum(1 for f in code if f.language == "php" and "strict_types=1" in f.text)
    typing = {
        "typescript_strict": '"strict": true' in tsconfig if tsconfig else None,
        "php_files_with_strict_types": strict_php
        if any(f.language == "php" for f in code)
        else None,
        "python_files_with_annotations": sum(
            1 for f in code if f.language == "python" and re.search(r"def \w+\([^)]*:\s*\w", f.text)
        ),
    }
    source_lines = sum(f.lines for f in code)
    test_lines = sum(f.lines for f in tests)
    return {
        "report_type": "code_quality_report",
        "summary": {
            "source_files": len(code),
            "test_files": len(tests),
            "tests": cases,
            "assertions": assertions,
            "assertions_per_test": round(assertions / cases, 2) if cases else None,
            "test_to_source_lines": round(test_lines / source_lines, 2) if source_lines else None,
            "tools_configured": tools,
        },
        "test_files": per_file[:MAX_ITEMS],
        "typing": typing,
        "tests_without_assertions": [
            p["file"] for p in per_file if p["tests"] and not p["assertions"]
        ][:MAX_ITEMS],
        "not_checked": [
            {
                "what": "lint and type errors, and coverage",
                "why": "the stack's own tools run in the baseline gates (compile, "
                "regression_tests) in its sandbox",
            },
        ],
    }


# --- all of them ---------------------------------------------------------------------------------


def build(
    root: Path,
    analysis: dict[str, Any],
    instructions: list[dict[str, Any]],
    listing: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Every report of 15 §15 that needs no model, by ``task_artifacts`` type."""
    model = analysis.get("app_model") or {}
    detected = analysis.get("detected") or []
    files = inventory(root)
    return {
        "architecture_report": architecture_report(model, detected, files),
        "dependency_inventory": dependency_inventory(files),
        "api_inventory": api_inventory(model, listing),
        "db_inventory": db_inventory(model, files),
        "feature_inventory": feature_inventory(model),
        "tech_debt_report": tech_debt_report(model, files),
        "security_report": security_report(model, files, instructions),
        "code_quality_report": code_quality_report(files),
    }
