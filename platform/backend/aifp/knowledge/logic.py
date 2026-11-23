"""Business logic read from code, for any stack (17 §4 phase 2, FR-EXT-07; E3).

The AppModel reads use cases, roles and policies for five stacks. For every stack, :func:`scan`
also finds:

- **value sets**: enums, literal unions, database CHECK constraints and enum columns. Those named
  like a status, state, stage or phase describe a workflow; those named like a role, the roles;
- **role and permission checks**: where the code requires a role or a permission (decorators,
  attributes, middleware, guard calls), with the names it checks.

:func:`transitions` turns action endpoints (``POST /leaves/{id}/approve``) into workflow steps.
Regular expressions over source text with comments blanked; nothing is executed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from aifp.analysis.source import blank_comments
from aifp.knowledge.discovery import LEFT_OUT_DIRS

MAX_FILES = 6000
MAX_FILE_BYTES = 256 * 1024
MAX_SETS = 60
MAX_VALUES = 20
SUFFIXES = (
    ".py", ".ts", ".tsx", ".js", ".jsx", ".php", ".cs", ".java", ".kt", ".go", ".rb", ".sql",
    ".prisma",
)  # fmt: skip
WORKFLOW_NAME = re.compile(r"(status|state|stage|phase|step|lifecycle)", re.I)
ROLE_NAME = re.compile(r"(role|permission|scope|access|level)", re.I)
VERBS = frozenset(
    {"approve", "reject", "submit", "cancel", "publish", "unpublish", "archive", "unarchive",
     "restore", "close", "reopen", "assign", "unassign", "complete", "start", "stop", "pause",
     "resume", "activate", "deactivate", "confirm", "verify", "accept", "decline", "review",
     "escalate", "sign", "refund", "pay", "checkout", "ship", "deliver", "enroll", "invite",
     "lock", "unlock", "transition", "promote", "demote", "schedule", "finalize", "return",
     "suspend", "block", "unblock", "withdraw", "resolve", "dispatch", "fulfil", "fulfill"}
)  # fmt: skip

_PY_ENUM = re.compile(r"^class\s+(\w+)\((?:[\w.]+,\s*)*(?:[\w.]*Enum)\):\s*$", re.M)
_PY_MEMBER = re.compile(r"^\s{4}(\w+)\s*=\s*['\"]?([\w.-]+)['\"]?")
_PY_LITERAL = re.compile(r"^(\w+)\s*(?::\s*\w+)?\s*=\s*Literal\[([^\]]+)\]", re.M)
_TS_UNION = re.compile(r"\btype\s+(\w+)\s*=\s*((?:\s*\|?\s*['\"][^'\"]+['\"]){2,})", re.S)
_ENUM_BLOCK = re.compile(r"\benum\s+(\w+)\s*(?::\s*\w+)?\s*\{([^}]*)\}", re.S)
_ENUM_MEMBER = re.compile(r"(?:case\s+)?([A-Za-z_]\w*)\s*(?:=\s*['\"]?([\w.-]+)['\"]?)?")
_SQL_CHECK = re.compile(r"CHECK\s*\(\s*\(?\s*(\w+)\s+IN\s*\(([^)]*)\)", re.I)
_SQL_ENUM_TYPE = re.compile(r"CREATE\s+TYPE\s+(\w+)\s+AS\s+ENUM\s*\(([^)]*)\)", re.I)
_LARAVEL_ENUM = re.compile(r"->enum\(\s*['\"](\w+)['\"]\s*,\s*\[([^\]]*)\]")
_SA_ENUM = re.compile(r"\bEnum\(\s*((?:['\"][\w.-]+['\"]\s*,\s*)+)[^)]*name\s*=\s*['\"](\w+)['\"]")
_PRISMA_ENUM = re.compile(r"^enum\s+(\w+)\s*\{([^}]*)\}", re.M)
_QUOTED = re.compile(r"['\"]([\w.-]+)['\"]")
# ROLES = ("admin", "manager"), const roles = ['admin', ...]
_ROLE_LIST = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var|public\s+static\s+final\s+\S+)?\s*"
    r"(\w*(?:ROLE|Role|role)S?\w*)\s*(?::[^=\n]+)?=\s*[\[(\{]([^\])}]*)[\])}]",
    re.M,
)

# Role and permission checks: (pattern, kind, literal). ``literal``: the captured group is
# already the names inside quotes (comma-separated); otherwise it is an argument list, where
# quoted names count and bare words only as constants (Role.ADMIN), never as variables (role).
CHECKS: tuple[tuple[re.Pattern[str], str, bool], ...] = (
    (re.compile(r"require_roles?\(([^)]*)\)"), "roles", False),
    (re.compile(r"(?:roles_(?:required|accepted)|has_role|role_required)\(([^)]*)\)"), "roles",
     False),
    (re.compile(r"@PreAuthorize\(\s*\"[^\"]*?has(?:Any)?Role\(([^)]*)\)"), "roles", False),
    (re.compile(r"@(?:Secured|RolesAllowed)\(\s*\{?([^)}]*)"), "roles", False),
    (re.compile(r"\[Authorize\(\s*Roles\s*=\s*\"([^\"]+)\""), "roles", True),
    (re.compile(r"\[Authorize\(\s*Policy\s*=\s*\"([^\"]+)\""), "permissions", True),
    (re.compile(r"(?:->|::)middleware\(\s*['\"]role:([^'\"]+)['\"]"), "roles", True),
    (re.compile(r"(?:->|::)middleware\(\s*['\"]permission:([^'\"]+)['\"]"), "permissions", True),
    (re.compile(r"Gate::define\(\s*['\"]([\w.-]+)['\"]"), "permissions", True),
    (re.compile(r"\$this->authorize\(\s*['\"]([\w.-]+)['\"]"), "permissions", True),
    (re.compile(r"\bcan\(\s*['\"]([\w.:-]+)['\"]"), "permissions", True),
    (re.compile(r"has_perm(?:ission)?s?\(\s*['\"]([\w.:-]+)['\"]"), "permissions", True),
    (re.compile(r"permission_required\(\s*['\"]([\w.:-]+)['\"]"), "permissions", True),
    (re.compile(r"@Roles\(([^)]*)\)"), "roles", False),
    (re.compile(r"requireRole\(([^)]*)\)"), "roles", False),
    (re.compile(r"\.role\s*(?:===|==|!==|!=)\s*['\"](\w+)['\"]"), "roles", True),
    (re.compile(r"\bhasRole\(\s*['\"](\w+)['\"]"), "roles", True),
)  # fmt: skip


def _files(root: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for path in sorted(root.rglob("*")):
        if len(out) >= MAX_FILES:
            break
        rel = path.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        if any(p in LEFT_OUT_DIRS for p in parts[:-1]) or not rel.endswith(SUFFIXES):
            continue
        if path.is_file():
            out.append((rel, path))
    return out


def _is_test(rel: str) -> bool:
    name = PurePosixPath(rel).name
    return (
        ".test." in name or ".spec." in name or name.startswith("test_") or "/tests/" in f"/{rel}"
    )


def _code(rel: str, text: str) -> str:
    if rel.endswith((".py", ".rb")):
        # Docstrings and comment lines blanked, newlines kept.
        text = re.sub(
            r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'',
            lambda m: re.sub(r"[^\n]", " ", m.group(0)),
            text,
        )
        return re.sub(r"^[ \t]*#.*$", "", text, flags=re.M)
    if rel.endswith(".sql"):
        return re.sub(r"--[^\n]*", "", text)
    return blank_comments(text, hash_comments=rel.endswith(".php"))


def _line(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _add(sets: list[dict[str, Any]], name: str, values: Iterable[str], rel: str, line: int) -> None:
    values = [v for v in dict.fromkeys(v.strip() for v in values) if v and len(v) <= 40]
    if not 2 <= len(values) <= MAX_VALUES * 2 or len(sets) >= MAX_SETS:
        return
    if any(s["name"] == name and s["values"] == values[:MAX_VALUES] for s in sets):
        return
    kind = (
        "workflow"
        if WORKFLOW_NAME.search(name)
        else "roles"
        if ROLE_NAME.search(name)
        else "values"
    )
    sets.append(
        {"name": name, "kind": kind, "values": values[:MAX_VALUES], "source": f"{rel}:{line}"}
    )


def _value_sets(rel: str, text: str, sets: list[dict[str, Any]]) -> None:
    if rel.endswith((".py", ".ts", ".tsx", ".js", ".jsx", ".php", ".java", ".kt", ".cs", ".rb")):
        for m in _ROLE_LIST.finditer(text):
            _add(sets, m.group(1), _QUOTED.findall(m.group(2)), rel, _line(text, m.start()))
    if rel.endswith(".py"):
        for m in _PY_ENUM.finditer(text):
            body = text[m.end() : m.end() + 3000].split("\n")
            values = []
            for line in body[1:]:
                if line.strip() and not line.startswith((" ", "\t")):
                    break
                member = _PY_MEMBER.match(line)
                if member:
                    values.append(member.group(2) if member.group(2) else member.group(1))
            _add(sets, m.group(1), values, rel, _line(text, m.start()))
        for m in _PY_LITERAL.finditer(text):
            _add(sets, m.group(1), _QUOTED.findall(m.group(2)), rel, _line(text, m.start()))
        for m in _SA_ENUM.finditer(text):
            _add(sets, m.group(2), _QUOTED.findall(m.group(1)), rel, _line(text, m.start()))
    if rel.endswith((".ts", ".tsx", ".js", ".jsx")):
        for m in _TS_UNION.finditer(text):
            _add(sets, m.group(1), _QUOTED.findall(m.group(2)), rel, _line(text, m.start()))
    if rel.endswith((".ts", ".tsx", ".php", ".cs", ".java", ".kt")):
        for m in _ENUM_BLOCK.finditer(text):
            members = []
            for part in re.split(r"[;,\n]", m.group(2)):
                part = part.strip()
                if not part or part.startswith(("public", "private", "function", "@", "//")):
                    continue
                member = _ENUM_MEMBER.match(part)
                if member:
                    members.append(member.group(2) or member.group(1))
            _add(sets, m.group(1), members, rel, _line(text, m.start()))
    if rel.endswith(".sql") or rel.endswith(".py") or rel.endswith(".php"):
        for pattern in (_SQL_CHECK, _SQL_ENUM_TYPE):
            for m in pattern.finditer(text):
                _add(sets, m.group(1), _QUOTED.findall(m.group(2)), rel, _line(text, m.start()))
    if rel.endswith(".php"):
        for m in _LARAVEL_ENUM.finditer(text):
            _add(sets, m.group(1), _QUOTED.findall(m.group(2)), rel, _line(text, m.start()))
    if rel.endswith(".prisma"):
        for m in _PRISMA_ENUM.finditer(text):
            _add(sets, m.group(1), m.group(2).split(), rel, _line(text, m.start()))


def _checks(rel: str, text: str, checks: dict[str, dict[str, list[str]]]) -> None:
    for pattern, kind, literal in CHECKS:
        for m in pattern.finditer(text):
            raw = m.group(1)
            names = (
                [n.strip() for n in re.split(r"[,|]", raw) if n.strip()]
                if literal
                else _QUOTED.findall(raw)
            )
            if not names and not literal:
                # Unquoted: a constant (Role.ADMIN, ADMIN), never a variable (role).
                bare = (n.strip().rsplit(".", 1)[-1] for n in re.split(r"[,|]", raw))
                names = [n for n in bare if re.fullmatch(r"[A-Z][A-Z0-9_]+", n)]
            for name in names:
                name = name.strip("'\" ").removeprefix("ROLE_")
                if not re.fullmatch(r"[\w.:-]{2,60}", name):
                    continue
                where = checks.setdefault(kind, {}).setdefault(name, [])
                ref = f"{rel}:{_line(text, m.start())}"
                if ref not in where and len(where) < 8:
                    where.append(ref)


def scan(root: Path) -> dict[str, Any]:
    """Value sets and role/permission checks in the code under ``root``."""
    sets: list[dict[str, Any]] = []
    checks: dict[str, dict[str, list[str]]] = {}
    for rel, path in _files(root):
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = _code(rel, path.read_text("utf-8", errors="replace"))
        except OSError:
            continue
        if not _is_test(rel):
            _value_sets(rel, text, sets)
            _checks(rel, text, checks)
    roles = sorted(
        set(checks.get("roles", {}))
        | {
            v
            for s in sets
            if s["kind"] == "roles" and re.search(r"role", s["name"], re.I)
            for v in s["values"]
        }
    )
    return {
        "value_sets": sets,
        "workflows": [s for s in sets if s["kind"] == "workflow"],
        "roles": roles,
        "role_checks": checks.get("roles", {}),
        "permission_checks": checks.get("permissions", {}),
    }


def transitions(endpoints: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Action endpoints as workflow steps: the verb, and the entity it acts on."""
    out: list[dict[str, Any]] = []
    for e in endpoints:
        segments = [s for s in str(e.get("path") or "").split("/") if s]
        if not segments:
            continue
        verb = segments[-1].lower().replace("-", "_").split("_")[0]
        if verb not in VERBS:
            continue
        literal = [s for s in segments[:-1] if not s.startswith((":", "{", "<"))]
        out.append(
            {"method": e.get("method"), "path": e.get("path"), "verb": verb,
             "entity": literal[-1] if literal else None, "source": e.get("source")}
        )  # fmt: skip
    return out
