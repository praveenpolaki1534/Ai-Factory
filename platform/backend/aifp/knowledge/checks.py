"""The ``extend_rules`` gate's checks (17 §5.3, FR-EXT-04/10; E4).

At the final checkpoint of an extend project's feature run, the change from the untouched code
(the baseline commit) to the run's head is held to the extend rules, deterministically and
without running anything:

- **errors**: an existing migration edited, renamed or deleted; a UI or styling library added
  that the request does not name; an API endpoint of the untouched code removed or renamed,
  unless the request asks for it;
- **warnings**: a dependency moved to a new major version; colours hard-coded in changed style or
  component files where the application has colour tokens.

The status follows from the findings alone: ``fail`` with an error, ``warn`` with a warning,
else ``pass``. The worker gives :class:`ExtendRules` to the gate runner (the gates cannot import
this package; 03 layering).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.analysis.extract import analyse
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.knowledge import apimap, discovery, endpoints, frontend
from aifp.knowledge import service as knowledge

log = get_logger(__name__)

MAX_LISTED = 20
UI_KINDS = frozenset({"components", "primitives", "styling"})
STYLE_OR_UI = (".css", ".scss", ".sass", ".less", ".tsx", ".jsx", ".vue", ".svelte")
REMOVAL_WORDS = re.compile(r"\b(remove|delete|drop|rename|replace|deprecate|retire)\w*\b", re.I)
_LITERAL_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(\s*\d|\bhsla?\(\s*\d")
_MAJOR = re.compile(r"(\d+)")


def is_migration(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return any(
        part in discovery.MIGRATION_PARTS
        or (part == "versions" and i and parts[i - 1] == "alembic")
        for i, part in enumerate(parts[:-1])
    )


def _major(version: str | None) -> int | None:
    found = _MAJOR.search(version or "")
    return int(found.group(1)) if found else None


async def _git(workdir: Path, *args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git", "-C", str(workdir), *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, err = await proc.communicate()
    if proc.returncode != 0:
        msg = f"git {args[0]} failed: {err.decode(errors='replace')[:200]}"
        raise RuntimeError(msg)
    return out.decode("utf-8", errors="replace")


async def changes(workdir: Path, base: str) -> list[tuple[str, str, str | None]]:
    """``(status, path, old path)`` of every application file the run changed since ``base``;
    the platform's own context (``.ai-factory/``: the knowledge base, project memory) is not
    the application's code and is left out, as the push leaves it out."""
    out = await _git(
        workdir, "diff", "--name-status", "-M", "--no-color", base, "HEAD",
        "--", ".", ":(exclude).ai-factory",
    )  # fmt: skip
    found: list[tuple[str, str, str | None]] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            status = parts[0][:1]
            if status == "R" and len(parts) >= 3:
                found.append(("R", parts[2], parts[1]))
            else:
                found.append((status, parts[1], None))
    return found


def _npm_dependencies(text_: str) -> dict[str, str]:
    try:
        data = json.loads(text_)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        block = data.get(section)
        if isinstance(block, dict):
            out.update({str(k).lower(): str(v) for k, v in block.items()})
    return out


def _library(package: str) -> tuple[str, str] | None:
    rule = frontend.UI_LIBRARIES.get(package)
    if rule is None:
        rule = next(
            (
                v
                for k, v in frontend.UI_LIBRARIES.items()
                if k.endswith("*") and package.startswith(k[:-1])
            ),
            None,
        )
    return rule


def _mentioned(request: str, *names: str) -> bool:
    lowered = request.lower()
    return any(name and name.lower() in lowered for name in names)


def evaluate(
    *,
    changed: Iterable[tuple[str, str, str | None]],
    request: str,
    manifests: Mapping[str, tuple[str, str]],
    endpoints_before: Iterable[str],
    endpoints_after: Iterable[str],
    added_lines: Mapping[str, list[str]],
    has_colour_tokens: bool,
) -> dict[str, Any]:
    """The gate's verdict from what changed. ``manifests``: package.json path → (before, after)
    text; ``endpoints_*``: ``"METHOD path"``; ``added_lines``: per changed style or component
    file, the lines the run added."""
    changed = list(changed)
    blockers: list[dict[str, Any]] = []

    def block(severity: str, file: str | None, summary: str) -> None:
        if len(blockers) < MAX_LISTED * 3:
            blockers.append(
                {"id": f"extend-{len(blockers) + 1}", "severity": severity,
                 **({"file": file} if file else {}), "summary": summary[:300]}
            )  # fmt: skip

    edited = [
        (s, p, old) for s, p, old in changed if s in {"M", "D", "R"} and is_migration(old or p)
    ]
    for status, path, previous in edited:
        verb = {"M": "edits", "D": "deletes", "R": "renames"}[status]
        where = previous or path
        block(
            "error",
            where,
            f"The change {verb} an existing migration ({where}); add a new migration instead.",
        )

    new_libraries: list[str] = []
    upgrades: list[str] = []
    for path, (before, after) in sorted(manifests.items()):
        old, new = _npm_dependencies(before), _npm_dependencies(after)
        for package in sorted(set(new) - set(old)):
            rule = _library(package)
            if rule and rule[1] in UI_KINDS:
                new_libraries.append(rule[0])
                if not _mentioned(request, rule[0], package):
                    block("error", path, f"Adds {rule[0]} ({package}), a {rule[1]} library the "
                          "request does not ask for: use the application's own components and "
                          "styling.")  # fmt: skip
        for package in sorted(set(new) & set(old)):
            a, b = _major(old[package]), _major(new[package])
            if a is not None and b is not None and b > a and not _mentioned(request, package):
                upgrades.append(f"{package} {old[package]} → {new[package]}")
                block("warning", path, f"Upgrades {package} from {old[package]} to "
                      f"{new[package]}, a new major version the feature may not need.")  # fmt: skip

    after_routes = [
        (e.split(" ", 1)[0], apimap.segments(e.split(" ", 1)[-1])) for e in endpoints_after
    ]
    removed: list[str] = []
    for endpoint in sorted(set(endpoints_before)):
        method, _, path = endpoint.partition(" ")
        wanted = apimap.segments(path)
        still = any(
            m in {method, "ANY"} and len(seg) == len(wanted)
            and all(a == b or apimap.PARAM in (a, b) for a, b in zip(seg, wanted, strict=True))
            for m, seg in after_routes
        )  # fmt: skip
        if still:
            continue
        removed.append(endpoint)
        literal = [s for s in wanted if s != apimap.PARAM]
        # The request names it when it says remove/rename and every word of its last segment
        # ("legacy-report" → "legacy", "report").
        named = [w for w in re.split(r"[-_.]", literal[-1]) if w] if literal else []
        asked = (
            bool(named)
            and REMOVAL_WORDS.search(request)
            and all(_mentioned(request, w) for w in named)
        )
        block("warning" if asked else "error", None,
              f"Removes or renames the endpoint {endpoint}, which the untouched code served"
              + ("; the request asks for that." if asked else
                 ": keep existing API contracts backward compatible."))  # fmt: skip

    colours = 0
    if has_colour_tokens:
        for path, lines in sorted(added_lines.items()):
            found = sum(
                len(_LITERAL_COLOUR.findall(line)) for line in lines if "var(--" not in line
            )
            if found:
                colours += found
                block("warning", path, f"Hard-codes {found} colour value(s); the application "
                      "has colour tokens (DESIGN_SYSTEM.md): use them.")  # fmt: skip

    errors = sum(1 for b in blockers if b["severity"] == "error")
    warnings = len(blockers) - errors
    status = "fail" if errors else "warn" if warnings else "pass"
    reason = (
        f"{errors} extend-rule violation(s), {warnings} warning(s)"
        if blockers
        else f"the change keeps the extend rules ({len(changed)} files changed)"
    )
    return {
        "status": status,
        "reason": reason,
        "blockers": blockers,
        "metrics": {
            "changed_files": len(changed),
            "migrations_edited": len(edited),
            "new_ui_libraries": new_libraries,
            "major_upgrades": upgrades[:MAX_LISTED],
            "removed_endpoints": removed[:MAX_LISTED],
            "hardcoded_colours": colours,
        },
    }


class ExtendRules:
    """The gate runner's ``extend_rules`` check: reads the run and its baseline, diffs the run's
    worktree against it, and calls :func:`evaluate`."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], store: ObjectStore | None
    ) -> None:
        self.sessions = sessions
        self.store = store

    async def __call__(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        run_id: UUID,
        workdir: Path,
        commit_sha: str,
    ) -> dict[str, Any]:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=organization_id),
        ):
            row = (
                await session.execute(
                    text("SELECT params, summary FROM execution_runs WHERE id = :r"), {"r": run_id}
                )
            ).one_or_none()
        if row is None:
            return {"status": "not_run", "reason": "the run is gone"}
        params, summary = row.params or {}, row.summary or {}
        base = str(((summary.get("baseline") or {}).get("commit_sha")) or "").strip()
        if not base:
            return {"status": "not_run", "reason": "no recorded baseline commit to compare with"}
        request = " ".join(
            [str(params.get("prompt") or ""), *[str(c) for c in params.get("constraints") or []]]
        )
        try:
            changed = await changes(workdir, base)
            manifests: dict[str, tuple[str, str]] = {}
            for status, path, old in changed:
                if PurePosixPath(path).name == "package.json" and status in {"M", "A"}:
                    before = (
                        await _git(workdir, "show", f"{base}:{old or path}")
                        if status == "M"
                        else "{}"
                    )
                    after = (workdir / path).read_text("utf-8", errors="replace")
                    manifests[path] = (before, after)
            added: dict[str, list[str]] = {}
            for status, path, _ in changed:
                if status in {"M", "A"} and path.endswith(STYLE_OR_UI) and not path.startswith("."):
                    diff = await _git(
                        workdir, "diff", "-U0", "--no-color", base, "HEAD", "--", path
                    )
                    added[path] = [
                        line[1:] for line in diff.splitlines()
                        if line.startswith("+") and not line.startswith("+++")
                    ]  # fmt: skip
        except (RuntimeError, OSError) as exc:
            return {"status": "error", "reason": f"the change could not be read: {exc}"}

        stored = None
        known = summary.get("knowledge") or {}
        if self.store is not None and known.get("commit"):
            stored = await knowledge.stored(
                self.store, organization_id, project_id, str(known["commit"])
            )
        served_before = list((stored or {}).get("index", {}).get("endpoints") or [])
        detailed = bool((stored or {}).get("summary", {}).get("detailed_model"))
        served_after = (
            await asyncio.to_thread(_endpoints_of, workdir, detailed) if served_before else []
        )
        verdict = evaluate(
            changed=changed,
            request=request,
            manifests=manifests,
            endpoints_before=served_before,
            endpoints_after=served_after,
            added_lines=added,
            has_colour_tokens=int((stored or {}).get("summary", {}).get("tokens") or 0) > 0,
        )
        if stored is None:
            verdict["metrics"]["endpoints_compared"] = False
        log.info("extend_rules.checked", run_id=str(run_id), status=verdict["status"])
        return verdict


def _endpoints_of(workdir: Path, detailed: bool) -> list[str]:
    """The head's endpoints the same way the knowledge base read the untouched code's."""
    if detailed:
        model = analyse(workdir).get("app_model") or {}
        if model.get("endpoints"):
            return [f"{e['method']} {e['path']}" for e in model["endpoints"]]
    return [f"{r['method']} {r['path']}" for r in endpoints.scan(workdir)]
