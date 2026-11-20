"""UI styles: the catalog, the style layers the kit imports (light and dark, colours from the
theme only, accessibility kept), the scoped previews and the guides the agents get."""

from __future__ import annotations

import re
from uuid import uuid4

import pytest

from aifp.adapters import kits
from aifp.brand import look, service, styles, themes

KIT_FRONTEND = kits.KITS_ROOT / "fastapi-react" / "frontend" / "src"
KEYS = [
    "minimalism",
    "bento",
    "glassmorphism",
    "neumorphism",
    "claymorphism",
    "brutalism",
    "skeuomorphism",
    "maximalism",
    "liquid-glass",
    "spatial",
]
STYLED = [s for s in styles.STYLES if s.key != styles.DEFAULT_STYLE]
# The only surfaces that may blur: panels and cards, never a list's rows or items.
BLURRED = {".card", ".stat-card", ".modal", ".menu", ".toast", ".topbar"}


def _selectors(rules: tuple[styles._Rule, ...]) -> list[tuple[str, str]]:
    """(selector, declarations) of every plain rule, at-rules opened."""
    out: list[tuple[str, str]] = []
    for rule in rules:
        if isinstance(rule.body, tuple):
            out += _selectors(rule.body)
        elif not rule.prelude.startswith("@"):
            out += [(part.strip(), rule.body) for part in rule.prelude.split(",")]
    return out


def test_the_catalog_has_the_ten_styles_and_marks_the_approximations() -> None:
    assert [s.key for s in styles.STYLES] == KEYS
    assert {s.key for s in styles.STYLES if s.approximate} == {"liquid-glass", "spatial"}
    assert styles.BY_KEY["bento"].name == "Bento Grid"
    assert styles.BY_KEY["spatial"].name == "Spatial UI"
    for style in styles.STYLES:
        assert style.summary.endswith(".")
        assert style.suits.endswith(".")


def test_minimalism_is_the_default_and_the_kits_own_look() -> None:
    assert styles.DEFAULT_STYLE == "minimalism"
    assert styles.get(None).key == "minimalism"
    assert styles.get("neon-dreams").key == "minimalism"
    # No rule at all: a project without a style looks exactly as the kit did before styles.
    assert styles.parse(styles.css("minimalism")) == ()
    assert styles.preview_css("minimalism") == ""


def _root_tokens(text: str) -> str:
    """The declarations of the layer's top-level ``:root`` rules (light mode)."""
    return " ".join(body for prelude, body in _selectors(styles.parse(text)) if prelude == ":root")


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_every_style_restyles_the_component_tokens_in_light_and_dark(
    style: styles.Style,
) -> None:
    text = styles.css(style)
    assert text.startswith(f"/* UI style: {style.name}.")
    rules = _selectors(styles.parse(text))
    dark = [sel for sel, _ in rules if sel.startswith(":root[data-theme='dark']")]
    # A style is made of the component tokens (components.css): cards, and controls or buttons.
    root = _root_tokens(text)
    assert "--card-" in root
    assert "--control-" in root or "--button-" in root or "--icon-tile-" in root
    # Brutalism's ink is the text colour itself, so it turns light in dark mode with the theme.
    if style.key != "brutalism":
        assert dark, "a dark variant"
    # Colours come from the theme: no colour of its own, only black or white light and shade.
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", text)
    assert "var(--color-" in text
    # Cheap: no SVG filters, no images.
    assert "url(" not in text
    assert "filter: url" not in text


# What makes forms line up: the same in every style. A style changes surfaces, never these.
SIZE_TOKENS = re.compile(
    r"--(control-h-|control-pad-x|control-font-|button-pad-|space-|text-|field-gap|form-|choice-size|"
    r"switch-|textarea-min-height|topbar-height|sidebar-width)"
)
# Buttons, inputs, selects, fields, forms, choices, tabs, tables, menus and toolbars, with
# their sizes and parts (.btn-sm, .field-label, .form-grid, .table th...).
SIZED = re.compile(
    r"\.(btn|icon-button|input|select|textarea|search|field|form|choice|switch|tab|menu-item|toolbar)"
)
SIZE_PROPS = re.compile(
    r"(?:^|;)\s*(height|min-height|max-height|width|min-width|padding[\w-]*|margin[\w-]*|gap|row-gap|"
    r"column-gap|font-size|line-height)\s*:"
)


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_no_style_changes_control_heights_spacing_or_alignment(style: styles.Style) -> None:
    for selector, body in _selectors(styles.parse(styles.css(style))):
        declared = [d.split(":", 1)[0].strip() for d in body.split(";") if ":" in d]
        assert not [d for d in declared if SIZE_TOKENS.match(d)], (selector, body)
        if SIZED.search(selector):
            assert not SIZE_PROPS.search(body), (selector, body)


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_every_style_keeps_text_colours_focus_rings_and_reduced_motion(
    style: styles.Style,
) -> None:
    text = styles.css(style)
    assert styles.GUARD.strip() in text
    rules = _selectors(styles.parse(text))
    focus = {sel for sel, body in rules if ":focus-visible" in sel and "outline: 2px solid" in body}
    assert {".btn:focus-visible", ".input:focus-visible", ".nav-link:focus-visible"} <= focus
    assert "@media (prefers-reduced-motion: reduce)" in text
    for selector, body in rules:
        for color in re.findall(r"(?:^|;|\s)color:\s*([^;]+)", body):
            # Text stays in the theme's colours.
            assert color.strip().startswith(("var(--color-", "currentColor")), (selector, color)
        for declaration in (d for d in body.split(";") if "blur(" in d):
            # Blur only through the surface tokens, which only panels and cards read.
            name = declaration.split(":", 1)[0].strip()
            assert name in BLUR_TOKENS or selector.split()[-1] in BLURRED, f"blur on {selector}"


BLUR_TOKENS = {"--card-blur", "--overlay-blur", "--topbar-blur"}


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_every_style_keeps_visible_borders_on_controls(style: styles.Style) -> None:
    # Controls keep a boundary of at least 3:1 (WCAG 1.4.11): a style may only make it stronger.
    for _, body in _selectors(styles.parse(styles.css(style))):
        for value in re.findall(r"--control-border:\s*([^;]+)", body):
            assert "var(--color-text)" in value, value
        for value in re.findall(r"--control-border-width:\s*([^;]+)", body):
            assert value.strip() in {"1px", "2px"}, value


@pytest.mark.parametrize("key", ["glassmorphism", "liquid-glass"])
def test_glass_styles_turn_solid_without_blur_or_with_reduced_transparency(key: str) -> None:
    text = styles.css(key)
    assert "prefers-reduced-transparency: reduce" in text
    assert "@supports not ((backdrop-filter" in text


def test_bento_brings_the_tile_grid_for_dashboards() -> None:
    selectors = {sel for sel, _ in _selectors(styles.parse(styles.css("bento")))}
    assert {".bento-grid", ".bento-wide", ".bento-tall", ".bento-hero"} <= selectors


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_a_preview_is_the_same_layer_scoped_to_its_style(style: styles.Style) -> None:
    scope = f".ui-style-preview[data-style='{style.key}']"
    preview = styles.preview_css(style)
    rules = _selectors(styles.parse(preview))
    assert len(rules) == len(_selectors(styles.parse(styles.css(style))))
    for selector, _ in rules:
        assert selector.startswith(scope), selector
        assert ":root" not in selector
        assert not re.search(r"(^|\s)body\b", selector)
    if style.key != "brutalism":
        assert any(sel.startswith(f"{scope}[data-theme='dark']") for sel, _ in rules)
    # A preview scrolls with the page: nothing is fixed to the window.
    assert "background-attachment" not in preview
    assert styles.preview_css(style, ".x") != preview


def test_the_preview_base_is_the_kits_design_system_scoped() -> None:
    base = styles.preview_base_css()
    rules = _selectors(styles.parse(base))
    assert all(sel.startswith((".ui-style-tokens", ".ui-style-preview")) for sel, _ in rules)
    tokens = dict(rules)
    assert "--space-4: 16px" in tokens[".ui-style-tokens"]
    assert "--shadow-sm" in tokens[".ui-style-tokens[data-theme='dark']"]
    # Component tokens are computed inside the preview, from the theme set around it.
    assert "--card-radius: var(--radius-lg)" in tokens[".ui-style-preview"]
    assert "border-radius: var(--card-radius)" in tokens[".ui-style-preview .card"]
    assert any(
        sel == ".ui-style-preview .input" and "height: var(--control-h-md)" in body
        for sel, body in rules
    )
    assert "#root" not in base
    assert "@keyframes shimmer" in base


def test_the_kit_ships_minimalism_and_imports_the_style_after_its_components() -> None:
    styles_dir = KIT_FRONTEND / "styles"
    assert (styles_dir / "style.css").read_text(encoding="utf-8") == styles.css("minimalism")
    imports = re.findall(
        r"^import '\./styles/([\w.]+)';", (KIT_FRONTEND / "main.tsx").read_text("utf-8"), re.M
    )
    assert imports[-1] == "style.css"
    assert imports.index("theme.css") < imports.index("components.css") < imports.index("style.css")


def _rendered(worn: look.Look) -> dict[str, bytes]:
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    values = kits.variables("Ledger", "Money, kept.", ["Accountant"], logo_path=worn.logo_path)
    return look.apply(kits.render(kit, values), worn)


def test_the_kit_wears_the_chosen_style_and_minimalism_without_one() -> None:
    theme = themes.get("emerald")
    logo = look.monogram("Ledger", theme).encode()
    plain = look.Look("Ledger", None, theme, True, logo, "image/svg+xml", "monogram")
    files = _rendered(plain)
    assert files[styles.STYLE_FILE].decode() == styles.css("minimalism")
    glass = look.Look(
        "Ledger",
        None,
        theme,
        True,
        logo,
        "image/svg+xml",
        "monogram",
        style=styles.get("glassmorphism"),
        style_chosen=True,
    )
    worn = _rendered(glass)
    assert worn[styles.STYLE_FILE].decode().startswith("/* UI style: Glassmorphism.")
    # The theme is the same with any style.
    assert worn["frontend/src/styles/theme.css"] == files["frontend/src/styles/theme.css"]


def test_the_style_is_kept_in_the_brands_own_settings() -> None:
    brand = service.Brand(uuid4(), custom={"style": "brutalism"})
    assert brand.style_key == "brutalism"
    assert service.Brand(uuid4(), custom={"style": "retired"}).style_key is None
    assert service.Brand(uuid4()).style_key is None


@pytest.mark.parametrize("style", styles.STYLES, ids=lambda s: s.key)
def test_every_style_has_a_guide_for_the_agents(style: styles.Style) -> None:
    guide = styles.guide(style)
    assert guide.startswith(f"## UI style: {style.name}")
    for part in ("Layout", "Surfaces", "Typography", "Motion", "Do", "Accessibility guard"):
        assert f"\n{part}\n" in guide, part
    assert ("approximation" in guide) is style.approximate
    assert len(guide) < 3000  # concise: it is in every screen task's context


def test_the_bento_guide_covers_dashboard_tiles() -> None:
    guide = styles.guide("bento")
    assert ".bento-grid" in guide
    assert "Dashboards and home pages" in guide


def test_the_design_brief_names_the_style() -> None:
    theme = themes.get("indigo")
    worn = look.Look(
        "Petal", None, theme, True, b"", "image/png", "upload", style=styles.get("spatial")
    )
    brief = service.design_brief(worn)
    assert "UI style: Spatial UI (a browser approximation)." in brief
    assert "frontend/src/styles/style.css" in brief
    plain = service.design_brief(look.Look("Petal", None, theme, True, b"", "image/png", "upload"))
    assert "UI style: Minimalism." in plain


def test_cards_inside_a_card_do_not_blur() -> None:
    # Once in the kit's components, for every style: one blur per panel.
    rules = _selectors(
        styles.parse((KIT_FRONTEND / "styles" / "components.css").read_text("utf-8"))
    )
    nested = [body for sel, body in rules if sel == ".card .card"]
    assert nested
    assert all("backdrop-filter: none" in body for body in nested)
