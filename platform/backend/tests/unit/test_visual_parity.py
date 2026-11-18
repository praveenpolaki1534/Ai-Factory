"""Visual parity of migrated screens (P6 UI slice 4): a migrated page measured in a browser
against the source page it rebuilds."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from aifp.analysis import laravel
from aifp.migration import compat, plan, visual

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "laravel-mini"


def element(tag: str, text: str, rect: list[int] | None, **style: str) -> dict[str, Any]:
    base = {"color": "rgb(34, 34, 34)", "background": "rgba(0, 0, 0, 0)", "font": "Georgia, serif",
            "size": "16px", "weight": "400", "radius": "0px"}  # fmt: skip
    return {"tag": tag, "text": text, "rect": rect, "style": {**base, **style}}


# laravel-mini's login page as the browser measured it (trimmed).
SOURCE = [
    element("body", "", None, background="rgb(250, 248, 243)"),
    element("header", "Mini Blog", [0, 0, 1280, 42], background="rgb(44, 62, 80)",
            color="rgb(255, 255, 255)"),
    element("main", "Log in", [264, 74, 752, 141]),
    element("h1", "Log in", [280, 74, 720, 37], size="32px", weight="700"),
    element("label", "Email address", [280, 133, 90, 17]),
    element("label", "Password", [280, 160, 70, 17]),
    element("input", "", [374, 133, 185, 21], radius="2px"),
    element("button", "Log in", [280, 195, 52, 21], background="rgb(239, 239, 239)",
            color="rgb(0, 0, 0)"),
]  # fmt: skip


def test_the_facts_a_person_sees_first() -> None:
    assert visual.facts(SOURCE) == {
        "page.background": "#faf8f3", "page.text": "#222222", "page.font": "Georgia",
        "page.font_size": "16px", "header.background": "#2c3e50", "header.text": "#ffffff",
        "header.height": 42, "content.width": 752, "heading.size": "32px",
        "heading.weight": "700", "button.background": "#efefef", "button.text": "#000000",
        "button.corners": "0px", "field.corners": "2px", "labels": ["Email address", "Password"],
    }  # fmt: skip
    assert visual.hex_colour("rgba(0, 0, 0, 0)") is None  # transparent
    assert visual.hex_colour("not a colour") is None


def test_a_faithful_rebuild_is_equal_within_tolerances() -> None:
    target = copy.deepcopy(SOURCE)
    target[1]["rect"] = [0, 0, 1280, 44]  # two pixels taller: a border, rounding
    target[2]["rect"] = [240, 74, 800, 141]  # a slightly wider column
    target[0]["style"]["font"] = "georgia, 'Times New Roman', serif"  # same first family
    target.append(element("label", "Remember me", [280, 180, 90, 17]))  # more is fine
    assert visual.compare(SOURCE, target) == []


def test_every_difference_is_named_with_both_values() -> None:
    target = copy.deepcopy(SOURCE)
    target[1]["style"]["background"] = "rgb(51, 51, 51)"
    target[1]["rect"] = [0, 0, 1280, 64]
    target[0]["style"]["font"] = "Inter, sans-serif"
    target = [e for e in target if e.get("text") != "Password"]
    differences = visual.compare(SOURCE, target)
    assert [visual.describe(d) for d in differences] == [
        "page.font is Inter, the source's Georgia",
        "header.background is #333333, the source's #2c3e50",
        "header.height is 64, the source's 42",
        "labels missing: Password",
    ]
    # A target without a header at all says so.
    bare = [e for e in SOURCE if e["tag"] != "header"]
    assert "header.background is missing, the source's #2c3e50" in [
        visual.describe(d) for d in visual.compare(SOURCE, bare)
    ]


def test_the_final_checkpoint_compares_the_screens_only_when_the_ui_is_kept() -> None:
    model = laravel.extract(FIXTURE)
    matrix = compat.classify(model, "laravel")
    assert matrix is not None
    keys = {s.element_id: f"REQ-{n}" for n, s in enumerate(plan.requirements(model, matrix))}
    shots = {"UI-auth-login": {"png": "a.png", "json": "a.json", "measured": "x"}}

    def final(ui: dict[str, Any] | None, pictures: dict[str, Any] | None) -> list[str]:
        built = plan.build(model, matrix, keys, source_stack="laravel", ui=ui, shots=pictures)
        [checkpoint] = [c for c in built["checkpoints"] if c["name"] == "final"]
        return list(checkpoint["gates"])

    assert "visual_parity" in final(None, shots)
    assert "visual_parity" not in final(None, None)  # nothing was measured
    assert "visual_parity" not in final({"mode": "modernize", "layout": "split"}, shots)
