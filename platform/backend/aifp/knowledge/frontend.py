"""The application's UI (17 §4 phase 3, FR-EXT-08; E2 basics, deepened in E3).

:func:`scan` reads the frontend sources under a materialized commit and finds:

- **UI libraries** and the styling approach (Tailwind, CSS modules, CSS-in-JS, Sass, plain CSS);
- **components** (React, Vue, Svelte, Angular, Blade, Razor), each with the number of files that
  use it, so the agents reuse the ones the application already relies on;
- **layout and navigation** components (shells, layouts, sidebars, headers, menus);
- **design tokens**: CSS custom properties grouped by role (colour, typography, spacing, radius,
  shadow, …), Sass variables, a Tailwind theme, and whether a dark theme exists;
- **breakpoints** from media queries, and the **routes** the frontend declares.

Pure: regular expressions over source text, no parsing that can execute anything.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from aifp.analysis.source import blank_comments
from aifp.knowledge.discovery import LEFT_OUT_DIRS

MAX_FILES = 6000
MAX_FILE_BYTES = 256 * 1024
MAX_COMPONENTS = 400
MAX_TOKENS_PER_GROUP = 40
MAX_TOKENS_SEEN = 5000
MAX_ROUTES = 80

UI_LIBRARIES: dict[str, tuple[str, str]] = {
    "@mui/material": ("Material UI", "components"),
    "@material-ui/core": ("Material UI", "components"),
    "antd": ("Ant Design", "components"),
    "@chakra-ui/react": ("Chakra UI", "components"),
    "@mantine/core": ("Mantine", "components"),
    "react-bootstrap": ("React Bootstrap", "components"),
    "bootstrap": ("Bootstrap", "components"),
    "@radix-ui/*": ("Radix UI", "primitives"),
    "@headlessui/react": ("Headless UI", "primitives"),
    "@headlessui/vue": ("Headless UI", "primitives"),
    "@ark-ui/*": ("Ark UI", "primitives"),
    "react-aria-components": ("React Aria", "primitives"),
    "tailwindcss": ("Tailwind CSS", "styling"),
    "@tailwindcss/vite": ("Tailwind CSS", "styling"),
    "daisyui": ("daisyUI", "components"),
    "styled-components": ("styled-components", "styling"),
    "@emotion/react": ("Emotion", "styling"),
    "@emotion/styled": ("Emotion", "styling"),
    "sass": ("Sass", "styling"),
    "node-sass": ("Sass", "styling"),
    "less": ("Less", "styling"),
    "@vanilla-extract/css": ("vanilla-extract", "styling"),
    "bulma": ("Bulma", "styling"),
    "vuetify": ("Vuetify", "components"),
    "element-plus": ("Element Plus", "components"),
    "quasar": ("Quasar", "components"),
    "primevue": ("PrimeVue", "components"),
    "primereact": ("PrimeReact", "components"),
    "primeng": ("PrimeNG", "components"),
    "@angular/material": ("Angular Material", "components"),
    "semantic-ui-react": ("Semantic UI", "components"),
    "@fluentui/react-components": ("Fluent UI", "components"),
    "@carbon/react": ("Carbon", "components"),
    "@nextui-org/react": ("NextUI", "components"),
    "lucide-react": ("Lucide icons", "icons"),
    "lucide-vue-next": ("Lucide icons", "icons"),
    "react-icons": ("React Icons", "icons"),
    "@heroicons/react": ("Heroicons", "icons"),
    "@fortawesome/fontawesome-svg-core": ("Font Awesome", "icons"),
    "@mui/icons-material": ("Material icons", "icons"),
    "recharts": ("Recharts", "charts"),
    "chart.js": ("Chart.js", "charts"),
    "echarts": ("ECharts", "charts"),
    "apexcharts": ("ApexCharts", "charts"),
    "d3": ("D3", "charts"),
    "@nivo/core": ("Nivo", "charts"),
    "react-hook-form": ("React Hook Form", "forms"),
    "formik": ("Formik", "forms"),
    "vee-validate": ("VeeValidate", "forms"),
    "zod": ("Zod", "validation"),
    "yup": ("Yup", "validation"),
    "@tanstack/react-table": ("TanStack Table", "tables"),
    "ag-grid-react": ("AG Grid", "tables"),
    "@tanstack/react-query": ("TanStack Query", "data"),
    "swr": ("SWR", "data"),
    "axios": ("axios", "data"),
    "@apollo/client": ("Apollo Client", "data"),
    "react-router": ("React Router", "routing"),
    "react-router-dom": ("React Router", "routing"),
    "@tanstack/react-router": ("TanStack Router", "routing"),
    "vue-router": ("Vue Router", "routing"),
    "@reduxjs/toolkit": ("Redux Toolkit", "state"),
    "redux": ("Redux", "state"),
    "zustand": ("Zustand", "state"),
    "mobx": ("MobX", "state"),
    "pinia": ("Pinia", "state"),
    "vuex": ("Vuex", "state"),
    "jotai": ("Jotai", "state"),
    "recoil": ("Recoil", "state"),
    "i18next": ("i18next", "i18n"),
    "react-intl": ("react-intl", "i18n"),
    "vue-i18n": ("vue-i18n", "i18n"),
    "framer-motion": ("Framer Motion", "motion"),
    "clsx": ("clsx", "styling"),
    "class-variance-authority": ("class-variance-authority", "styling"),
    "tailwind-merge": ("tailwind-merge", "styling"),
}
COMPONENT_SUFFIXES = (".tsx", ".jsx", ".vue", ".svelte", ".razor")
STYLE_SUFFIXES = (".css", ".scss", ".sass", ".less")
SOURCE_SUFFIXES = (".tsx", ".jsx", ".ts", ".js", ".vue", ".svelte", ".html", ".cshtml", ".razor")
LAYOUT_WORDS = re.compile(
    r"(Layout|Shell|Sidebar|SideBar|Header|Footer|Nav|Navbar|Menu|Topbar|Breadcrumb)"
)
COMPONENT_DIRS = frozenset({"components", "ui", "shared", "common", "widgets", "layout", "layouts"})

_PASCAL = re.compile(r"^[A-Z][A-Za-z0-9]+$")
_TAG = re.compile(r"<([A-Za-z][\w.-]*)")
_VAR_REFERENCE = re.compile(r"var\(\s*(--[A-Za-z0-9][\w-]*)")
_REACT_EXPORT = re.compile(
    r"export\s+(?:default\s+)?(?:function|const|class)\s+([A-Z][A-Za-z0-9]*)", re.M
)
_ANGULAR = re.compile(r"@Component\(\s*\{[^}]*?selector:\s*['\"]([a-z][\w-]*)['\"]", re.S)
_CUSTOM_PROPERTY = re.compile(r"(?<![\w-])(--[A-Za-z0-9][\w-]*)\s*:\s*([^;{}]+?)\s*(?:;|$)", re.M)
_SASS_VARIABLE = re.compile(r"^\s*\$([A-Za-z][\w-]*)\s*:\s*([^;]+?)\s*(?:!default)?\s*;", re.M)
_MEDIA = re.compile(r"@media[^{]*?\((?:min|max)-width:\s*([\d.]+)(px|rem|em)\)")
_DARK = re.compile(
    r"prefers-color-scheme:\s*dark|\[data-theme=['\"]?dark|\.dark\s*[{,]|\[data-mode=['\"]?dark|:root\.dark"
)
_FONT_FAMILY = re.compile(r"font-family\s*:\s*([^;]+);")
_ROUTE_JSX = re.compile(r"<Route\b[^>]*\bpath=\{?['\"]([^'\"]+)['\"]")
_ROUTE_OBJECT = re.compile(r"\bpath\s*:\s*['\"](/[^'\"]*|[a-z][\w/:.-]*)['\"]")
_COLOR = re.compile(r"^(#[0-9a-fA-F]{3,8}|rgba?\(|hsla?\(|oklch\(|oklab\(|lab\(|lch\(|color-mix\()")
_TAILWIND_KEYS = re.compile(
    r"\b(colors|fontFamily|spacing|borderRadius|boxShadow|screens)\s*:\s*\{"
)

TOKEN_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "colour",
        (
            "color",
            "colour",
            "bg",
            "background",
            "fg",
            "foreground",
            "text-color",
            "border-color",
            "primary",
            "secondary",
            "accent",
            "success",
            "warning",
            "danger",
            "error",
            "info",
            "muted",
            "surface",
            "brand",
            "neutral",
            "gray",
            "grey",
        ),
    ),
    (
        "typography",
        ("font", "text", "leading", "line-height", "letter", "tracking", "heading", "weight"),
    ),
    ("spacing", ("space", "spacing", "gap", "gutter", "padding", "margin", "inset", "size")),
    ("radius", ("radius", "rounded", "corner")),
    ("shadow", ("shadow", "elevation")),
    ("motion", ("duration", "ease", "transition", "motion")),
    (
        "layout",
        ("width", "height", "container", "sidebar", "header", "z-", "z", "breakpoint", "screen"),
    ),
)


def _libraries(npm: Mapping[str, str | None]) -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for name, version in sorted(npm.items()):
        rule = UI_LIBRARIES.get(name)
        if rule is None:
            rule = next(
                (v for k, v in UI_LIBRARIES.items() if k.endswith("*") and name.startswith(k[:-1])),
                None,
            )
        if rule and rule[0] not in found:
            found[rule[0]] = {
                "name": rule[0],
                "kind": rule[1],
                "package": name,
                "version": version or "",
            }
    return list(found.values())


def _group(name: str, value: str) -> str:
    bare = name.lstrip("-").lower()
    if _COLOR.match(value.strip()):
        return "colour"
    for group, words in TOKEN_GROUPS:
        if any(bare == w or bare.startswith(w + "-") or f"-{w}" in bare for w in words):
            return group
    return "other"


def _files(root: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for path in sorted(root.rglob("*")):
        if len(out) >= MAX_FILES:
            break
        rel = path.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        if any(p in LEFT_OUT_DIRS for p in parts[:-1]) or not path.is_file():
            continue
        name = path.name.lower()
        if (
            name.endswith(SOURCE_SUFFIXES + STYLE_SUFFIXES)
            or ".blade." in name
            or name.startswith("tailwind.config")
        ):
            out.append((rel, path))
    return out


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        return path.read_text("utf-8", errors="replace")
    except OSError:
        return ""


def _is_test(rel: str) -> bool:
    name = PurePosixPath(rel).name
    return ".test." in name or ".spec." in name or ".stories." in name or "__tests__" in rel


# --- E3: component props, usage examples, API calls ----------------------------------------

CATALOG = 60  # components that get an example of a real use
# Components whose props are read (E15: beyond the most reused; examples stay with CATALOG).
PROPS_FOR = 400
MAX_PROPS = 14
MAX_CALLS = 400
_PROP_MEMBER = re.compile(r"^\s*(?:readonly\s+)?([A-Za-z_$][\w$]*)(\?)?\s*:\s*(.+?)\s*$")
_VUE_PROPS = re.compile(r"defineProps\s*<\s*\{([\s\S]*?)\}\s*>|props\s*:\s*\{([\s\S]*?)\n\s*\}")
_SVELTE_PROP = re.compile(r"export\s+let\s+(\w+)(?:\s*:\s*([^=;]+))?(?:\s*=\s*([^;]+))?;")
_ANGULAR_INPUT = re.compile(r"@Input\(\)\s*(?:set\s+)?(\w+)(?:\s*[!?])?\s*(?::\s*([^;=]+))?")
_BLADE_PROPS = re.compile(r"@props\(\s*\[([\s\S]*?)\]\s*\)")
_CALL_FETCH = re.compile(r"\bfetch\(\s*([`'\"])(.+?)\1(?P<rest>[\s\S]{0,240})")
_CALL_CLIENT = re.compile(
    r"\b(?:axios|api|http|client|request|apiClient|httpClient|\$http|this\.http|ky)\s*\.\s*"
    r"(get|post|put|patch|delete|GET|POST|PUT|PATCH|DELETE)\s*(?:<[^>()]*>)?\(\s*([`'\"])(.+?)\2"
)
_CALL_REQUEST = re.compile(
    r"\brequest\s*(?:<[^>()]*>)?\(\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]\s*,\s*([`'\"])(.+?)\2"
)
_FETCH_METHOD = re.compile(r"method\s*:\s*['\"](\w+)['\"]")
_TEMPLATE = re.compile(r"\$\{[^}]*\}")


def _members(body: str) -> list[str]:
    """Top-level members of a TypeScript object type body (split on ; and newlines)."""
    out, depth, current = [], 0, ""
    for ch in body:
        if ch in "{([<":
            depth += 1
        elif ch in "})]>":
            depth = max(0, depth - 1)
        if ch in ";\n," and depth == 0:
            if current.strip():
                out.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        out.append(current.strip())
    return out


def _braced(text: str, start: int) -> str:
    """The text between the brace at ``start`` and its match."""
    depth = 0
    for i in range(start, min(len(text), start + 20_000)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1 : i]
    return ""


def props(component: dict[str, Any], text: str) -> list[dict[str, Any]]:
    """The props a component takes: name, whether optional, its type (short) and its default."""
    kind, name = component["kind"], component["name"]
    found: list[dict[str, Any]] = []
    if kind == "react":
        declared = re.search(
            rf"(?:interface\s+{re.escape(name)}Props\b[^{{]*|type\s+{re.escape(name)}Props\s*=[^{{]*)\{{",
            text,
        )
        if declared:
            for member in _members(_braced(text, declared.end() - 1)):
                if member.startswith(("//", "/*", "*")):
                    continue
                match = _PROP_MEMBER.match(member)
                if match:
                    found.append(
                        {"name": match.group(1), "optional": bool(match.group(2)),
                         "type": match.group(3)[:60]}
                    )  # fmt: skip
        destructured = re.search(
            rf"(?:function\s+{re.escape(name)}\s*(?:<[^>]*>)?\(|const\s+{re.escape(name)}\s*=\s*"
            rf"(?:\w+\()?\(?)\s*\{{([^}}]*)\}}",
            text,
        )
        if destructured:
            defaults = {}
            for part in _members(destructured.group(1)):
                if "=" in part and not part.startswith("..."):
                    key, _, value = part.partition("=")
                    defaults[key.strip()] = value.strip()[:40]
                elif not found and part and not part.startswith("..."):
                    found.append({"name": part.split(":")[0].strip(), "optional": None, "type": ""})
            for prop in found:
                if prop["name"] in defaults:
                    prop["default"] = defaults[prop["name"]]
    elif kind == "vue":
        match = _VUE_PROPS.search(text)
        body = (match.group(1) or match.group(2) or "") if match else ""
        for member in _members(body):
            parsed = _PROP_MEMBER.match(member)
            if parsed:
                found.append(
                    {"name": parsed.group(1), "optional": bool(parsed.group(2)),
                     "type": parsed.group(3)[:60]}
                )  # fmt: skip
    elif kind == "svelte":
        for prop_name, kind_, default in _SVELTE_PROP.findall(text):
            found.append(
                {"name": prop_name, "optional": bool(default), "type": kind_.strip()[:60],
                 **({"default": default.strip()[:40]} if default else {})}
            )  # fmt: skip
    elif kind == "angular":
        for prop_name, kind_ in _ANGULAR_INPUT.findall(text):
            found.append({"name": prop_name, "optional": None, "type": kind_.strip()[:60]})
    elif kind == "blade":
        match = _BLADE_PROPS.search(text)
        for part in _members(match.group(1) if match else ""):
            key, _, default = part.partition("=>")
            key = key.strip().strip("'\"")
            if key:
                found.append(
                    {"name": key, "optional": bool(default), "type": "",
                     **({"default": default.strip()[:40]} if default else {})}
                )  # fmt: skip
    return found[:MAX_PROPS]


def example(component: dict[str, Any], users: Iterable[str], sources: Mapping[str, str]) -> Any:
    """The first place another file uses the component: the opening tag as written."""
    # The tag up to its closing ">", past the "=>" of an arrow function in a prop.
    pattern = re.compile(r"<" + re.escape(component["tag"]) + r"(?=[\s/>.])(?:=>|[^<>]){0,240}/?>")
    for rel in sorted(users):
        if rel == component["path"] or _is_test(rel):
            continue
        match = pattern.search(sources.get(rel, ""))
        if match:
            snippet = re.sub(r"\s+", " ", match.group(0))
            return {"file": rel, "line": sources[rel].count("\n", 0, match.start()) + 1,
                    "code": snippet[:180]}  # fmt: skip
    return None


def normalize_path(raw: str) -> str | None:
    """A called URL as a path: templates become ``{param}``, the origin and query go."""
    path = _TEMPLATE.sub("{param}", raw.strip())
    if "://" in path:
        path = "/" + path.split("://", 1)[1].partition("/")[2]
    path = path.split("?", 1)[0].split("#", 1)[0]
    while path.startswith("{param}"):  # a base URL in a variable: `${API}/orders`
        path = path[len("{param}") :]
    if not path.startswith("/") or len(path) > 200 or " " in path:
        return None
    return re.sub(r"/{2,}", "/", path).rstrip("/") or "/"


def api_calls(sources: Mapping[str, str]) -> list[dict[str, Any]]:
    """Every HTTP call the frontend sources make to a path: file, line, method, path."""
    calls: list[dict[str, Any]] = []
    for rel, text in sorted(sources.items()):
        if _is_test(rel) or not rel.endswith((".ts", ".tsx", ".js", ".jsx", ".vue", ".svelte")):
            continue
        text = blank_comments(text, hash_comments=False)  # an example in a comment is no call
        found: list[tuple[int, str, str]] = []
        for m in _CALL_FETCH.finditer(text):
            declared = _FETCH_METHOD.search(m.group("rest") or "")
            found.append((m.start(), (declared.group(1) if declared else "GET"), m.group(2)))
        for m in _CALL_CLIENT.finditer(text):
            found.append((m.start(), m.group(1), m.group(3)))
        for m in _CALL_REQUEST.finditer(text):
            found.append((m.start(), m.group(1), m.group(3)))
        for start, method, raw in sorted(found):
            path = normalize_path(raw)
            if path is None:
                continue
            calls.append(
                {"file": rel, "line": text.count("\n", 0, start) + 1, "method": method.upper(),
                 "path": path}
            )  # fmt: skip
            if len(calls) >= MAX_CALLS:
                return calls
    return calls


def scan(root: Path, npm: Mapping[str, str | None], composer: Iterable[str] = ()) -> dict[str, Any]:
    """The UI of the application materialized under ``root``. ``npm``: its npm packages with
    versions (discovery's ``npm``); ``composer``: its Composer package names."""
    files = _files(root)
    texts = {rel: _read(path) for rel, path in files}
    sources = {
        rel: t for rel, t in texts.items() if rel.endswith(SOURCE_SUFFIXES) or ".blade." in rel
    }

    # Components: a file that defines one, by stack.
    components: list[dict[str, Any]] = []
    for rel, text in sources.items():
        if len(components) >= MAX_COMPONENTS or _is_test(rel):
            continue
        pure = PurePosixPath(rel)
        stem = pure.name.split(".")[0]
        if rel.endswith((".vue", ".svelte", ".razor")) and _PASCAL.match(stem):
            kind = {".vue": "vue", ".svelte": "svelte", ".razor": "razor"}[pure.suffix]
            components.append({"name": stem, "path": rel, "kind": kind, "tag": stem})
        elif rel.endswith((".tsx", ".jsx")):
            names = [
                n
                for n in _REACT_EXPORT.findall(text)
                if not n.endswith(("Props", "Context", "Provider"))
            ]
            if not names and _PASCAL.match(stem) and "<" in text:
                names = [stem]
            for name in dict.fromkeys(names):
                components.append({"name": name, "path": rel, "kind": "react", "tag": name})
        elif rel.endswith(".ts") and (match := _ANGULAR.search(text)):
            components.append(
                {
                    "name": stem.replace(".component", ""),
                    "path": rel,
                    "kind": "angular",
                    "tag": match.group(1),
                }
            )
        elif ".blade." in pure.name and "components" in pure.parts:
            index = pure.parts.index("components")
            name = ".".join([*pure.parts[index + 1 : -1], pure.name.split(".blade.")[0]])
            components.append({"name": name, "path": rel, "kind": "blade", "tag": f"x-{name}"})
        elif rel.endswith(".cshtml") and pure.name.startswith("_") and "Shared" in pure.parts:
            components.append(
                {"name": pure.stem, "path": rel, "kind": "razor partial", "tag": pure.stem}
            )

    # Usage: the files other than its own that use the component's tag (one pass over the
    # sources, not one per component).
    tag_files: dict[str, set[str]] = {}
    for rel, text in sources.items():
        for tag in set(_TAG.findall(text)):
            tag_files.setdefault(tag, set()).add(rel)
    for component in components:
        component["used_by"] = len(tag_files.get(component["tag"], set()) - {component["path"]})
        component["layout"] = bool(LAYOUT_WORDS.search(component["name"]))
        component["shared"] = bool(
            COMPONENT_DIRS.intersection(PurePosixPath(component["path"]).parts)
        )
    components.sort(key=lambda c: (-c["used_by"], c["path"], c["name"]))
    # E3: the most reused components with the props they take and a real use of each; from
    # E15 the props of the others too, up to PROPS_FOR (an example stays with the first CATALOG).
    for rank, component in enumerate(components[:PROPS_FOR]):
        component["props"] = props(component, sources.get(component["path"], ""))
        if rank >= CATALOG:
            continue
        found = example(component, tag_files.get(component["tag"], set()), sources)
        if found:
            component["example"] = found

    # Design tokens: every custom property, then per group the base values (a value of their
    # own, not var(--other)) first, most referenced first: the design system's primitives,
    # whichever stylesheet happens to sort first.
    found_tokens: dict[str, list[dict[str, Any]]] = {}
    counts: Counter[str] = Counter()
    seen: set[str] = set()
    sass: list[dict[str, str]] = []
    breakpoints: set[str] = set()
    fonts: list[str] = []
    dark: list[str] = []
    references: Counter[str] = Counter()
    for rel, text in texts.items():
        references.update(_VAR_REFERENCE.findall(text))
        if rel.endswith(STYLE_SUFFIXES) or rel.endswith((".vue", ".svelte")):
            for name, value in _CUSTOM_PROPERTY.findall(text):
                if name in seen or len(seen) >= MAX_TOKENS_SEEN:
                    continue
                seen.add(name)
                group = _group(name, value)
                counts[group] += 1
                found_tokens.setdefault(group, []).append(
                    {"name": name, "value": value.strip()[:80], "file": rel}
                )
            if rel.endswith((".scss", ".sass")):
                for name, value in _SASS_VARIABLE.findall(text)[:MAX_TOKENS_PER_GROUP]:
                    if len(sass) < MAX_TOKENS_PER_GROUP * 2:
                        sass.append({"name": f"${name}", "value": value.strip()[:80], "file": rel})
            for value, unit in _MEDIA.findall(text):
                breakpoints.add(f"{value}{unit}")
            for family in _FONT_FAMILY.findall(text):
                family = family.strip()
                if not family.startswith("var(") and family not in fonts and len(fonts) < 10:
                    fonts.append(family[:120])
            if _DARK.search(text) and rel not in dark:
                dark.append(rel)
    tokens: dict[str, list[dict[str, Any]]] = {}
    for group, items in found_tokens.items():
        for item in items:
            item["uses"] = references[item["name"]]
        items.sort(key=lambda t: (t["value"].startswith("var("), -t["uses"], t["name"]))
        tokens[group] = items[:MAX_TOKENS_PER_GROUP]
    tailwind = {}
    for rel, text in texts.items():
        if PurePosixPath(rel).name.startswith("tailwind.config"):
            tailwind = {"file": rel, "extends": sorted(set(_TAILWIND_KEYS.findall(text)))}
            break

    # Routes the frontend declares, and the files that declare most of them (where a new screen
    # registers).
    routes: list[str] = []
    route_files: Counter[str] = Counter()
    for rel, text in sources.items():
        if _is_test(rel):
            continue
        for pattern in (_ROUTE_JSX, _ROUTE_OBJECT):
            for path in pattern.findall(text):
                if path.startswith(("http", "./", "../")):
                    continue
                route_files[rel] += 1
                if path not in routes and len(routes) < MAX_ROUTES:
                    routes.append(path)
        parts = PurePosixPath(rel).parts
        if rel.endswith(("page.tsx", "page.jsx")) and "app" in parts:
            route = "/" + "/".join(parts[parts.index("app") + 1 : -1])
            if route not in routes and len(routes) < MAX_ROUTES:
                routes.append(route)

    libraries = _libraries(npm)
    library_names = {lib["name"] for lib in libraries}
    module_css = sum(1 for rel in texts if ".module." in rel and rel.endswith(STYLE_SUFFIXES))
    styling = [
        label
        for label, present in (
            ("Tailwind CSS utility classes", "Tailwind CSS" in library_names or bool(tailwind)),
            ("CSS modules", module_css > 0),
            (
                "CSS-in-JS",
                bool({"styled-components", "Emotion", "vanilla-extract"} & library_names),
            ),
            ("Sass", any(rel.endswith((".scss", ".sass")) for rel in texts)),
            ("Plain CSS with custom properties", counts.total() > 0),
        )
        if present
    ]
    stacks = sorted({c["kind"] for c in components})
    for package in composer:
        if package == "livewire/livewire":
            libraries.append(
                {"name": "Livewire", "kind": "components", "package": package, "version": ""}
            )
    return {
        "has_frontend": bool(components or texts),
        "component_stacks": stacks,
        "libraries": libraries,
        "styling": styling,
        "components": components,
        "components_total": len(components),
        "layout_components": [c for c in components if c["layout"]][:30],
        "tokens": tokens,
        "token_counts": dict(counts),
        "sass_variables": sass,
        "tailwind": tailwind,
        "dark_theme": dark[:10],
        "fonts": fonts,
        "breakpoints": sorted(
            breakpoints, key=lambda b: (b[-2:] != "px", float(re.sub(r"[a-z]", "", b)))
        ),
        "routes": routes,
        "route_files": [f for f, _ in route_files.most_common(3)],
        "api_calls": api_calls(sources),
        "style_files": sorted(rel for rel in texts if rel.endswith(STYLE_SUFFIXES))[:60],
    }
