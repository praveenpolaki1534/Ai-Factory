"""Dependency manifests, read as text (gap analysis G-14, G-20). Pure, no I/O.

Three questions about a manifest an agent may have written, each answered against the manifest
as it was at the attempt's base (``before``), so that what an imported application already had
is never judged:

- :func:`dependencies`: ``{package: version range}`` (``package.json``, ``requirements*.txt``,
  ``pyproject.toml``, ``composer.json``, ``*.csproj``). The approval for major upgrades compares
  two of these (:mod:`aifp.orchestrator.sensitive`).
- :func:`refused_sources`: the new or changed entries of an npm or pip manifest that do not come
  from the package registry, and names no registry would accept. Refused: a URL, a git
  reference (``git+…``, ``github:…``, ``user/repo``), a local path (``file:``, ``link:``,
  ``./x``, ``-e``), another index (``--index-url``, ``--extra-index-url``, ``--find-links``,
  ``[tool.uv.sources]``, a Poetry ``git``/``url``/``path`` table), and in a lockfile a
  ``resolved`` address outside the npm registry. A package installed from such a source runs
  code the registry never saw, at install time, with the network the install has. Whether a
  plausible name is the package the agent meant (a typosquat of a popular one) is not judged.
- :func:`new_packages`: the packages a manifest names that ``before`` did not: what an install
  brings in new, for the record.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from typing import Any

NPM, PIP, COMPOSER, NUGET = "npm", "pip", "composer", "nuget"
NPM_REGISTRY = "https://registry.npmjs.org/"
NPM_LOCKFILE = "package-lock.json"
_NPM_SECTIONS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
_PIP_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)$")
_CSPROJ = re.compile(
    r"<PackageReference\b(?=[^>]*\bInclude\s*=\s*\"([^\"]+)\")"
    r"(?:(?=[^>]*\bVersion\s*=\s*\"([^\"]+)\")[^>]*>|[^>]*>\s*<Version>([^<]+)</Version>)",
    re.IGNORECASE | re.DOTALL,
)
_COMPOSER_PLATFORM = re.compile(r"^(?:php|hhvm|composer-(?:plugin|runtime)-api|(?:ext|lib)-.+)$")
# npm: an optional scope, lower case, URL-safe, at most 214 characters (the registry's rule).
_NPM_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$")
# PyPI: letters, digits, ``.``, ``_`` and ``-``, starting and ending with a letter or digit.
_PIP_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
# A version range that is an address instead: a URL, a git or host shorthand, a path.
_NPM_ELSEWHERE = re.compile(
    r"://|^(?:git|git\+\w+|ssh|file|link|portal|github|gitlab|bitbucket|gist|https?):"
    r"|^(?:\.{1,2}|~)?/|^\.{1,2}$|^[\w.-]+/[\w.-]+(?:#.*)?$|^[\w.-]+@[\w.-]+:[\w./~-]+",
    re.IGNORECASE,
)
_PIP_INDEX_OPTIONS = (
    "-i",
    "--index-url",
    "--extra-index-url",
    "-f",
    "--find-links",
    "--trusted-host",
    "--no-index",
)
_RESOLVED = re.compile(r'"resolved"\s*:\s*"([^"]*)"')


def ecosystem_of(path: str) -> str | None:
    """The package ecosystem of a manifest path, or ``None`` when it is not a manifest."""
    name = path.rsplit("/", 1)[-1]
    if name == "package.json":
        return NPM
    if name == "composer.json":
        return COMPOSER
    if name == "pyproject.toml" or re.fullmatch(r"requirements[\w.-]*\.txt", name):
        return PIP
    if name.endswith(".csproj"):
        return NUGET
    return None


def checks_sources(path: str) -> bool:
    """Whether :func:`refused_sources` reads this file: npm and pip manifests, and npm's
    lockfile."""
    return path.rsplit("/", 1)[-1] == NPM_LOCKFILE or ecosystem_of(path) in {NPM, PIP}


def plausible_name(ecosystem: str, name: str) -> bool:
    """Whether the registry of ``ecosystem`` could have a package of this name."""
    if ecosystem == NPM:
        return len(name) <= 214 and _NPM_NAME.match(name) is not None
    if ecosystem in {PIP, "pypi"}:
        return len(name) <= 100 and _PIP_NAME.match(name) is not None
    return bool(name.strip()) and not re.search(r"\s|://", name)


# --- reading -------------------------------------------------------------------------------------


def _json(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _json_deps(
    text: str, sections: tuple[str, ...], *, skip: re.Pattern[str] | None = None
) -> dict[str, str]:
    data = _json(text)
    found: dict[str, str] = {}
    for section in sections:
        deps = data.get(section)
        if not isinstance(deps, dict):
            continue
        for name, spec in deps.items():
            if isinstance(spec, str) and not (skip and skip.match(str(name))):
                found.setdefault(str(name), spec)
    return found


def pip_name(name: str) -> str:
    """A PyPI name as the index compares it (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _clean(line: str) -> str:
    """A requirements line without its comment, environment marker and hashes."""
    line = re.split(r"(?:^|\s)#", line, maxsplit=1)[0]
    line = re.split(r"\s--hash[=\s]", line, maxsplit=1)[0]
    return line.split(";", 1)[0].strip().rstrip("\\").strip()


def _requirement(line: str) -> tuple[str, str] | None:
    """``(name, version range)`` of a requirement that names a registry package."""
    line = _clean(line)
    if not line or line.startswith(("-", "git+", "http:", "https:", ".", "/")) or "@" in line:
        return None
    match = _PIP_LINE.match(line)
    if match is None:
        return None
    return pip_name(match.group(1)), match.group(2).strip()


def _toml(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return {}


def _table(node: Any, *keys: str) -> dict[str, Any]:
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def _toml_listed(data: dict[str, Any]) -> list[str]:
    """Every PEP 508 requirement string of a ``pyproject.toml``."""
    project = _table(data, "project")
    listed: list[Any] = list(project.get("dependencies") or [])
    for groups in (project.get("optional-dependencies"), data.get("dependency-groups")):
        if isinstance(groups, dict):
            listed += [d for group in groups.values() if isinstance(group, list) for d in group]
    listed += list(_table(data, "build-system").get("requires") or [])
    return [item for item in listed if isinstance(item, str)]


def _poetry_tables(data: dict[str, Any]) -> list[dict[str, Any]]:
    poetry = _table(data, "tool", "poetry")
    tables = [poetry.get("dependencies"), poetry.get("dev-dependencies")]
    tables += [
        g.get("dependencies") for g in _table(poetry, "group").values() if isinstance(g, dict)
    ]
    return [t for t in tables if isinstance(t, dict)]


def _toml_deps(text: str) -> dict[str, str]:
    data = _toml(text)
    found: dict[str, str] = {}
    for item in _toml_listed(data):
        parsed = _requirement(item)
        if parsed is not None:
            found.setdefault(*parsed)
    for table in _poetry_tables(data):
        for name, spec in table.items():
            if name == "python":
                continue
            version = spec.get("version") if isinstance(spec, dict) else spec
            if isinstance(version, str):
                found.setdefault(pip_name(str(name)), version)
    return found


def dependencies(path: str, text: str) -> dict[str, str]:
    """``{package: version range}`` of a manifest; empty for text that does not parse."""
    ecosystem = ecosystem_of(path)
    if ecosystem == NPM:
        return _json_deps(text, _NPM_SECTIONS)
    if ecosystem == COMPOSER:
        return _json_deps(text, ("require", "require-dev"), skip=_COMPOSER_PLATFORM)
    if ecosystem == NUGET:
        return {
            m.group(1): (m.group(2) or m.group(3) or "").strip() for m in _CSPROJ.finditer(text)
        }
    if ecosystem == PIP and path.endswith(".toml"):
        return _toml_deps(text)
    if ecosystem == PIP:
        return dict(filter(None, (_requirement(line) for line in text.splitlines())))
    return {}


def new_packages(path: str, text: str, before: str | None) -> list[dict[str, str]]:
    """``[{ecosystem, name, version}]``: the packages of the manifest that ``before`` did not
    name, sorted by name. Everything, for a manifest that did not exist."""
    ecosystem = ecosystem_of(path)
    if ecosystem is None:
        return []
    had = dependencies(path, before) if before else {}
    return [
        {"ecosystem": ecosystem, "name": name, "version": spec}
        for name, spec in sorted(dependencies(path, text).items())
        if name not in had
    ]


# --- sources -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, order=True)
class Refusal:
    path: str
    entry: str  # the package, or the line, that is refused
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "entry": self.entry, "reason": self.reason}


def _npm_entries(text: str) -> dict[tuple[str, str], str]:
    """``{(section, name): spec}`` of every dependency, ``overrides`` and ``resolutions`` too:
    they replace what a name installs."""
    data = _json(text)
    found: dict[tuple[str, str], str] = {}
    for section in (*_NPM_SECTIONS, "overrides", "resolutions"):
        deps = data.get(section)
        if isinstance(deps, dict):
            found.update(
                {(section, str(name)): spec for name, spec in deps.items() if isinstance(spec, str)}
            )
    return found


def _npm_refusals(path: str, text: str, before: str | None) -> list[Refusal]:
    had = _npm_entries(before) if before else {}
    found: list[Refusal] = []
    for (section, name), spec in _npm_entries(text).items():
        if had.get((section, name)) == spec:
            continue
        target = spec.strip()
        if target.lower().startswith("npm:"):  # an alias: still a registry package
            alias = target[4:].rsplit("@", 1)[0] if "@" in target[5:] else target[4:]
            if not plausible_name(NPM, alias):
                found.append(Refusal(path, name, f"`{spec}` is not an alias of a registry package"))
            continue
        if _NPM_ELSEWHERE.search(target) and not target.lower().startswith("workspace:"):
            found.append(
                Refusal(path, name, f"`{spec}` is not a registry version (a URL, git or path)")
            )
        elif section in _NPM_SECTIONS and not plausible_name(NPM, name):
            found.append(Refusal(path, name, "not a name the npm registry accepts"))
    return found


def _lockfile_refusals(path: str, text: str, before: str | None) -> list[Refusal]:
    had = set(_RESOLVED.findall(before)) if before else set()
    elsewhere = sorted(
        {
            url
            for url in _RESOLVED.findall(text)
            if url not in had and url and not url.startswith(NPM_REGISTRY)
        }
    )
    return [Refusal(path, url[:200], "resolved outside the npm registry") for url in elsewhere]


def _pip_reason(line: str) -> str | None:
    """Why a requirement (a requirements line, or a PEP 508 string) is refused; None if not."""
    if line.startswith(("-r", "--requirement", "-c", "--constraint")):
        return None  # another file of the project: read by pip, judged when it changes
    if line.startswith(("-e", "--editable")):
        return "an editable install of a path or repository"
    if line.split("=", 1)[0].split()[0] in _PIP_INDEX_OPTIONS:
        return "another package index or download location"
    if line.startswith("-"):
        return None  # an option that changes no source (--pre, --prefer-binary, …)
    if "://" in line or line.startswith("git+"):
        return "a URL or repository instead of a registry package"
    if re.search(r"\s@\s|^[^=<>~!]*@", line):
        return "a direct reference (name @ address) instead of a registry package"
    if line.startswith((".", "/", "~")) or re.search(r"[\\/]", line.split("[", 1)[0]):
        return "a local path"
    match = _PIP_LINE.match(line)
    if match is None or not plausible_name(PIP, match.group(1)):
        return "not a name the Python package index accepts"
    return None


def _pip_refusals(path: str, text: str, before: str | None) -> list[Refusal]:
    had = {_clean(line) for line in before.splitlines()} if before else set()
    found: list[Refusal] = []
    for raw in text.splitlines():
        line = _clean(raw)
        if not line or line in had:
            continue
        reason = _pip_reason(line)
        if reason is not None:
            found.append(Refusal(path, line[:200], reason))
    return found


def _toml_sources(data: dict[str, Any]) -> dict[str, str]:
    """``{entry: reason}`` of everything in a ``pyproject.toml`` that installs from somewhere
    other than the index, keyed so that two versions of the file can be compared."""
    found: dict[str, str] = {}
    for item in _toml_listed(data):
        reason = _pip_reason(_clean(item))
        if reason is not None:
            found[_clean(item)[:200]] = reason
    for table in _poetry_tables(data):
        for name, spec in table.items():
            if isinstance(spec, dict) and any(k in spec for k in ("git", "url", "path")):
                found[f"{name} = {json.dumps(spec, sort_keys=True)}"[:200]] = (
                    "a git, URL or path source instead of a registry package"
                )
            elif name != "python" and not plausible_name(PIP, str(name)):
                found[str(name)[:200]] = "not a name the Python package index accepts"
    for name, source in _table(data, "tool", "uv", "sources").items():
        found[
            f"tool.uv.sources.{name} = {json.dumps(source, sort_keys=True, default=str)}"[:200]
        ] = "a source override instead of the registry"
    for key, where in (("index", ("tool", "uv")), ("source", ("tool", "poetry"))):
        for index in _table(data, *where).get(key) or []:
            found[
                f"{'.'.join(where)}.{key} = {json.dumps(index, sort_keys=True, default=str)}"[:200]
            ] = "another package index"
    return found


def _toml_refusals(path: str, text: str, before: str | None) -> list[Refusal]:
    had = _toml_sources(_toml(before)) if before else {}
    return [
        Refusal(path, entry, reason)
        for entry, reason in _toml_sources(_toml(text)).items()
        if entry not in had
    ]


def refused_sources(path: str, text: str, before: str | None) -> list[Refusal]:
    """The new or changed entries of the npm or pip manifest at ``path`` that do not come from
    the registry, sorted. ``before`` is the file at the attempt's base (``None``: it is new,
    so every entry is the agent's)."""
    name = path.rsplit("/", 1)[-1]
    if name == NPM_LOCKFILE:
        return sorted(_lockfile_refusals(path, text, before))
    ecosystem = ecosystem_of(path)
    if ecosystem == NPM:
        return sorted(_npm_refusals(path, text, before))
    if ecosystem == PIP and name.endswith(".toml"):
        return sorted(_toml_refusals(path, text, before))
    if ecosystem == PIP:
        return sorted(_pip_refusals(path, text, before))
    return []


def refused_request(ecosystem: str, name: str, version_spec: str) -> str | None:
    """Why a ``task.report`` dependency request is refused, for npm and PyPI; None if it names a
    registry package."""
    if ecosystem == NPM:
        if not plausible_name(NPM, name):
            return "not a name the npm registry accepts"
        if _NPM_ELSEWHERE.search(version_spec.strip()):
            return f"`{version_spec}` is not a registry version (a URL, git or path)"
    elif ecosystem in {PIP, "pypi"}:
        if not plausible_name(PIP, name):
            return "not a name the Python package index accepts"
        if re.search(r"://|^git\+|@|^[./~]", version_spec.strip()):
            return f"`{version_spec}` is not a registry version (a URL, git or path)"
    return None


def message(refusals: list[Refusal]) -> str:
    """What the agent is told: each refused entry and what to write instead."""
    lines = [f"- {r.path}: {r.entry}: {r.reason}" for r in refusals[:20]]
    more = f"\n(and {len(refusals) - 20} more)" if len(refusals) > 20 else ""
    return (
        "Dependencies are installed from the package registry only. These entries name another "
        "source or a name no registry has:\n" + "\n".join(lines) + more + "\n"
        'Use the package\'s registry name with a version range (for example `"left-pad": '
        '"^1.3.0"`, `requests>=2.32`); if the code is not published, add it to the repository '
        "as source instead."
    )
