"""Visual parity of migrated screens (P6 UI slice 4): a migrated page measured in a browser
against the source page it rebuilds, when the person chose to keep the same UI.

Both pages are measured the same way (the runner's browser companion: each main element's box
and computed style, ``outline``). A page is reduced to the facts a person sees first
(:func:`facts`): the page's background, text colour and font, the header's colours and height,
the width of the content column, the main heading's size and weight, the buttons' and fields'
look, and the labels on the page. Two pages are equal when every fact the source has is there on
the target, within a small tolerance for sizes (:func:`compare`). Pixels are not compared: fonts
render differently across machines, and a migrated page may wrap text differently and still look
the same to a person.
"""

from __future__ import annotations

import re
from typing import Any

_RGB = re.compile(r"rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)")
PIXELS = 4  # how far a height may differ (rounding, borders)
WIDTH_SHARE = 0.1  # how far the content column's width may differ, as a share of the source's


def hex_colour(colour: str | None) -> str | None:
    """``rgb(44, 62, 80)`` -> ``#2c3e50``; None for a transparent or unreadable colour."""
    m = _RGB.fullmatch(str(colour or "").strip())
    if m is None or (m.group(4) is not None and float(m.group(4)) == 0):
        return None
    return "#" + "".join(f"{int(m.group(i)):02x}" for i in (1, 2, 3))


def _font(family: str | None) -> str | None:
    first = str(family or "").split(",")[0].strip().strip("'\"")
    return first or None


def _first(outline: list[dict[str, Any]], *tags: str) -> dict[str, Any] | None:
    return next((o for o in outline if o.get("tag") in tags), None)


def _style(element: dict[str, Any] | None) -> dict[str, Any]:
    return (element.get("style") or {}) if element else {}


def facts(outline: list[dict[str, Any]]) -> dict[str, Any]:
    """The facts of a measured page, by name; a fact the page does not have is left out."""
    out: dict[str, Any] = {}
    body = _style(_first(outline, "body"))
    if body:
        out["page.background"] = hex_colour(body.get("background")) or "#ffffff"
        out["page.text"] = hex_colour(body.get("color"))
        out["page.font"] = _font(body.get("font"))
        out["page.font_size"] = body.get("size")
    header = _first(outline, "header", "nav")
    if header:
        hs = _style(header)
        out["header.background"] = hex_colour(hs.get("background"))
        out["header.text"] = hex_colour(hs.get("color"))
        rect = header.get("rect") or []
        if len(rect) == 4:
            out["header.height"] = rect[3]
    main = _first(outline, "main")
    if main and len(main.get("rect") or []) == 4:
        out["content.width"] = main["rect"][2]
    heading = _first(outline, "h1")
    if heading:
        out["heading.size"] = _style(heading).get("size")
        out["heading.weight"] = _style(heading).get("weight")
    button = _first(outline, "button")
    if button:
        bs = _style(button)
        out["button.background"] = hex_colour(bs.get("background"))
        out["button.text"] = hex_colour(bs.get("color"))
        out["button.corners"] = bs.get("radius")
    field = _first(outline, "input", "select", "textarea")
    if field:
        out["field.corners"] = _style(field).get("radius")
    labels = sorted({str(o.get("text") or "").strip() for o in outline if o.get("tag") == "label"})
    if labels:
        out["labels"] = [label for label in labels if label]
    return {k: v for k, v in out.items() if v is not None}


def _same(name: str, expected: Any, actual: Any) -> bool:
    if name == "header.height":
        return isinstance(actual, int) and abs(actual - int(expected)) <= PIXELS
    if name == "content.width":
        return isinstance(actual, int) and abs(actual - int(expected)) <= max(
            PIXELS, int(expected) * WIDTH_SHARE
        )
    if name == "labels":
        return set(expected) <= set(actual or [])
    if name == "page.font":
        return str(actual or "").lower() == str(expected).lower()
    return bool(actual == expected)


def compare(source: list[dict[str, Any]], target: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Where the target page differs from the source page: ``{fact, expected, actual}`` for
    every fact the source has that the target does not match (an empty list: equal)."""
    expected, actual = facts(source), facts(target)
    differences: list[dict[str, Any]] = []
    for name, value in expected.items():
        found = actual.get(name)
        if not _same(name, value, found):
            if name == "labels":
                value = sorted(set(value) - set(found or []))
                found = None
            differences.append({"fact": name, "expected": value, "actual": found})
    return differences


def describe(difference: dict[str, Any]) -> str:
    """One difference in words: ``header.background is #333333, the source's #2c3e50``."""
    if difference["fact"] == "labels":
        return f"labels missing: {', '.join(difference['expected'])}"
    actual = difference["actual"] if difference["actual"] is not None else "missing"
    return f"{difference['fact']} is {actual}, the source's {difference['expected']}"
