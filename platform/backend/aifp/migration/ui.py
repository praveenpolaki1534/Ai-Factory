"""The migrated application's UI: as it is, or modernized in a layout the person chose (15 §4
``preservation``: ``strict`` keeps the UI, ``rewrite_ui`` redesigns it with the backend still
strict).

The choice is made before the migration starts, on the application's own screens and modules
(the Source Analysis page shows each layout filled with them). It becomes the brief of the UI
tasks of the plan (:func:`aifp.migration.plan.build`):

- ``same``: every page is rebuilt as the source shows it: its template under ``source/`` is the
  reference for structure, field order, labels and actions, and the source's layout for the
  navigation. Screenshots of the running source join the brief once they are taken (P6 UI
  slice 2).
- ``modernize``: the layout's shell and screen patterns replace the source's look; routes,
  fields, labels' meaning and actions stay (the requirements and the API contract hold them).

The layouts are templates, not model output: the same choice gives the same brief every time and
costs no tokens. Their ids are part of the API (``ui.layout``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from aifp.migration import visual

Mode = Literal["same", "modernize"]


@dataclass(frozen=True)
class Layout:
    id: str
    name: str
    summary: str
    shell: str  # what the ui-shell task builds
    screens: str  # how every screen task lays out its pages


LAYOUTS: dict[str, Layout] = {
    layout.id: layout
    for layout in (
        Layout(
            "sidebar",
            "Sidebar workspace",
            "A fixed sidebar with one entry per area and a top bar with search and the user "
            "menu. Lists are data tables with filters; records open on their own page; forms "
            "open in a side panel.",
            "A fixed left sidebar (icons and labels, collapsible to icons) with one entry per "
            "area, a top bar with a global search field, the page title and the user menu, and "
            "a content area with a page header (title, primary action at the right).",
            "Lists: a data table with column sorting, a filter row and row actions in a menu; "
            "empty states with the primary action. Records: their own page with the fields in a "
            "two-column description list. Create and edit: a form in a side panel over the list.",
        ),
        Layout(
            "topnav",
            "Top navigation",
            "A horizontal navigation bar and centred content. Lists are cards; forms are full "
            "pages with a summary column.",
            "A top navigation bar (logo, one link per area, the user menu at the right) and a "
            "centred content column of at most 1100 px; the page title under the bar.",
            "Lists: a responsive grid of cards with the record's main fields and its actions. "
            "Records: a page with a header card and sections. Create and edit: a full page form "
            "with the fields on the left and a summary of what will be saved on the right.",
        ),
        Layout(
            "dashboard",
            "Dashboard",
            "A sidebar and a home dashboard with a count tile per area and the latest records. "
            "Lists are tables; record pages show related records in tabs.",
            "A left sidebar with a Home entry and one entry per area, a top bar with the user "
            "menu, and Home: a row of tiles (one per area: its record count from the list "
            "endpoint, linking to the list) and the latest records of the main area.",
            "Lists: a table with sorting and pagination. Records: a page with the fields at the "
            "top and related records in tabs below. Create and edit: a modal dialog form.",
        ),
        Layout(
            "split",
            "List and detail",
            "A narrow list on the left and the selected record on the right, like a mail client. "
            "Forms edit the record in place.",
            "A left rail with one icon per area, then a two-pane area: a narrow, searchable list "
            "column and a detail pane; the selected record is in the URL.",
            "Lists: the narrow column with each record's title and one secondary line; the "
            "first record selected on wide screens. Records: the detail pane with the fields and "
            "the actions in its header. Create and edit: the form in the detail pane.",
        ),
    )
}

SAME_SHELL = (
    "Rebuild the source's layout as it is: the navigation, header, footer and the parts only "
    "signed-in users see, from the layout template{templates}, with the same entries in the same "
    "order. The design system draws it (its buttons, fields and tables); its tokens carry the "
    "source's look: set the colours, fonts and corner radii in frontend/src/styles/theme.css to "
    "the source's and leave frontend/src/styles/style.css, the UI style's layer, empty."
)
# Both modes: the migrated React app is built from the platform's design system, copied from the
# starter kit by the frontend-scaffold task (aifp.migration.plan), never from raw HTML controls.
KIT_SHELL = (
    "Build the shell in frontend/src/layout/AppShell.tsx from the design system in "
    "frontend/src/components (README.md there lists it): Sidebar, NavGroup, NavItem, Brand, "
    "Menu, Avatar, IconButton and CommandMenu; the signed-in user and sign-out from useSession() "
    "in frontend/src/auth/session.tsx. Extend a component in frontend/src/components only when "
    "the design system has nothing for a need."
)
KIT_LOOK = (
    "The project's theme, UI style and fonts are already in frontend/src/styles (theme.css, "
    "style.css, fonts.ts, from its Look and feel page): build on them and keep them; add tokens, "
    "never replace them."
)
KIT_SCREENS = (
    "Build every page from the design system in frontend/src/components (README.md lists it): "
    "PageHeader, Card, DataTable, Pagination, EmptyState, Form, FormSection, FormGrid, Field, "
    "Input, Textarea, Select, MultiSelect, Combobox, DatePicker, NumberInput, PasswordInput, "
    "FileInput, Checkbox, Switch, Modal, Drawer, Tabs, Button, ConfirmDialog and the toasts. "
    "Never a raw <button>, <input>, <select> or <textarea>, nor a browser date, number, password "
    "or file input: the lint rule and src/components/design-system.test.ts fail them. Colours "
    "and spacing come from the tokens, never hard-coded. A sign-in or sign-up page puts its form "
    "in AuthLayout (frontend/src/auth/AuthLayout.tsx). Calls go through frontend/src/api/, the "
    "signed-in user through useSession()."
)
SAME_SCREENS = (
    "Rebuild each page as the source shows it: its template under source/ is the reference for "
    "the structure, the order of fields, their labels and the actions"
)


_hex = visual.hex_colour


def measured(outline: list[dict[str, Any]]) -> str:
    """The facts a rebuild must match, from a page's measured outline (the browser's boxes and
    computed styles, P6 UI slice 3): the page's background, text colour and font, the header's
    colours and height, the content column, the main heading, buttons and fields."""

    def first(tag: str) -> dict[str, Any] | None:
        return next((o for o in outline if o.get("tag") == tag), None)

    def style(o: dict[str, Any] | None) -> dict[str, Any]:
        return o.get("style") or {} if o else {}

    parts: list[str] = []
    body = style(first("body"))
    font = str(body.get("font") or "").split(",")[0].strip().strip("'\"")
    if body:
        parts.append(
            f"page background {_hex(body.get('background')) or 'white'}, text "
            f"{_hex(body.get('color')) or 'black'}, font {font or 'the browser default'} "
            f"{body.get('size') or ''}".rstrip()
        )
    header = first("header") or first("nav")
    if header:
        rect = header.get("rect") or [0, 0, 0, 0]
        hs = style(header)
        parts.append(
            f"a {header['tag']} {rect[3]} px tall across the top, background "
            f"{_hex(hs.get('background')) or 'none'}, text {_hex(hs.get('color')) or 'inherited'}"
        )
    main = first("main")
    if main and main.get("rect"):
        parts.append(
            f"content in a column {main['rect'][2]} px wide starting at x {main['rect'][0]}"
        )
    heading = first("h1")
    if heading:
        parts.append(
            f"the main heading {style(heading).get('size')} {style(heading).get('weight')}"
        )
    button = first("button")
    if button:
        bs = style(button)
        parts.append(
            f"buttons background {_hex(bs.get('background')) or 'none'}, text "
            f"{_hex(bs.get('color')) or 'inherited'}, corners {bs.get('radius') or '0px'}"
        )
    field = first("input")
    if field:
        parts.append(f"fields with corners {style(field).get('radius') or '0px'}")
    return "; ".join(parts)


def choice(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The run's UI choice, normalised: ``{"mode": "same"}`` when none was made."""
    if not raw or raw.get("mode") != "modernize":
        return {"mode": "same"}
    layout = str(raw.get("layout") or "")
    if layout not in LAYOUTS:
        msg = f"unknown layout {layout!r}"
        raise ValueError(msg)
    return {"mode": "modernize", "layout": layout}


def catalog() -> list[dict[str, str]]:
    """The layouts, as the API lists them."""
    return [{"id": x.id, "name": x.name, "summary": x.summary} for x in LAYOUTS.values()]


# Where planning commits the source's pages as a browser showed them (P6 UI slice 3).
SCREENS_DIR = "docs/migration/screens"


def shell_brief(
    ui: dict[str, Any],
    model: dict[str, Any],
    areas: list[str],
    shots: dict[str, dict[str, str]] | None = None,
) -> str:
    """What the ui-shell task builds. ``shots`` are the source's pages as a browser showed them,
    by screen id: ``{png, json, measured}`` (paths in the run branch and the measured summary)."""
    entries = ", ".join(areas)
    if ui["mode"] == "modernize":
        layout = LAYOUTS[ui["layout"]]
        return (
            f"The layout shell of the migrated app in the {layout.name} layout the person "
            f"chose: {layout.shell} {KIT_SHELL} {KIT_LOOK} Navigation entries: {entries}."
        )
    templates = [f"source/{x['template']}" for x in model.get("layouts") or []]
    navigation = [n["label"] for x in model.get("layouts") or [] for n in x.get("navigation") or []]
    brief = SAME_SHELL.format(templates=f" ({', '.join(templates)})" if templates else "")
    if navigation:
        brief += f" The source's navigation: {', '.join(navigation)}."
    shot = next((x for x in (shots or {}).values() if x.get("measured")), None)
    if shot:
        brief += (
            f" The source's look, measured in a browser on {shot['png']}: {shot['measured']}. "
            f"Every element's box and style is in {shot['json']}; match them."
        )
    return f"{brief} {KIT_SHELL} Navigation entries for the migrated areas: {entries}."


def screen_brief(
    ui: dict[str, Any],
    screens: list[dict[str, Any]],
    shots: dict[str, dict[str, str]] | None = None,
) -> str:
    """How a module's screen task lays out its pages, given that module's source screens and
    their pictures (``shots``, see :func:`shell_brief`)."""
    shots = shots or {}
    if ui["mode"] == "modernize":
        layout = LAYOUTS[ui["layout"]]
        brief = f"Lay the pages out in the {layout.name} layout: {layout.screens}"
        if screens:
            names = ", ".join(f"{s['name']} (source/{s['template']})" for s in screens)
            brief += f" The source's own pages keep their fields and actions: {names}."
            pictures = [shots[s["id"]]["png"] for s in screens if s["id"] in shots]
            if pictures:
                brief += f" What they hold today (not their look): {', '.join(pictures)}."
        return f"{brief} {KIT_SCREENS}"
    if not screens:
        return (
            "This area has no server-rendered page in the source: build its screens from its "
            f"use cases in the style of the rebuilt layout. {KIT_SCREENS}"
        )
    pages = "; ".join(
        f"{s['name']}: source/{s['template']}"
        + (f" (fields {', '.join(f.get('label') or f['name'] for f in s['fields'])})"
           if s.get("fields") else "")
        + (f", as a browser showed it: {shots[s['id']]['png']}, measured "
           f"{shots[s['id']]['measured']} (every element in {shots[s['id']]['json']})"
           if s["id"] in shots else "")
        for s in screens
    )  # fmt: skip
    return f"{SAME_SCREENS}. Pages: {pages}. {KIT_SCREENS}"
