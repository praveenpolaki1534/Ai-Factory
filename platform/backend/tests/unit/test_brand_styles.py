"""UI styles: the catalog, the style layers the kit imports (light and dark, colours from the
theme only, accessibility kept), their typography and sign-in layouts, the scoped previews, the
sign-in pages' content and the guides the agents get."""

from __future__ import annotations

import json
import re
from uuid import uuid4

import pytest

from aifp.adapters import kits
from aifp.brand import look, service, signin, styles, themes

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
# Every style has a layer, minimalism (the default, the kit's own look) included.
STYLED = list(styles.STYLES)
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
    # The kit ships it: a project without a chosen style is minimal, not unstyled.
    assert styles.parse(styles.css("minimalism"))
    assert styles.preview_css("minimalism")


def test_every_style_has_its_own_typography_of_at_most_two_self_hosted_families() -> None:
    headings = [s.typography.heading.family for s in styles.STYLES]
    assert len(set(headings)) == len(headings), "one display face per style"
    for style in styles.STYLES:
        fonts = style.typography.fonts()
        assert 1 <= len(fonts) <= 2, style.key
        for font in fonts:
            assert font.package.startswith(("@fontsource-variable/", "@fontsource/"))
            assert font.family.endswith(" Variable") == font.package.startswith(
                "@fontsource-variable/"
            )
        mono = style.typography.mono
        assert mono is None or mono.mono
        assert not style.typography.mono_labels or mono is not None


def test_every_style_signs_in_with_a_layout_of_the_kit() -> None:
    used = {s.auth_layout for s in styles.STYLES}
    assert used <= set(styles.AUTH_LAYOUTS)
    assert len(used) >= 5
    layouts = (KIT_FRONTEND / "auth" / "types.ts").read_text("utf-8")
    for key in styles.AUTH_LAYOUTS:
        assert f"'{key}'" in layouts, key


def test_the_styles_are_distinct_side_by_side() -> None:
    signatures = set()
    for style in styles.STYLES:
        declarations = [d.split(":", 1) for d in _root_tokens(styles.css(style)).split(";")]
        tokens = {d[0].strip(): " ".join(d[1].split()) for d in declarations if len(d) == 2}
        signatures.add(
            (tokens.get("--card-shadow"), tokens.get("--card-radius"), tokens.get("--page-bg"))
        )
    assert len(signatures) == len(styles.STYLES)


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
    # A signature, not a tweak: its own page-load motion, icon weight, labels and chart colours.
    for token in ("--enter-from", "--icon-stroke", "--label-case", "--chart-1", "--chart-6"):
        assert token in root, token


# What makes forms line up: the same in every style. A style changes surfaces, never these.
SIZE_TOKENS = re.compile(
    r"--(control-h-|control-pad-x|control-font-|button-pad-|space-|text-|field-gap|form-|choice-size|"
    r"calendar-day-size|progress-height|stepper-marker-size|popover-max-height|"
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


BLUR_TOKENS = {"--card-blur", "--overlay-blur", "--topbar-blur", "--sidebar-blur"}

# Text on a solid token background: only pairs the themes check for AA (themes, custom).
AA_PAIRS = {
    ("primary", "on-primary"),
    ("text", "surface"),
    ("surface", "text"),
    ("bg", "text"),
    ("surface", "text-muted"),
}
SOLID_BG = re.compile(r"(?:^|;)\s*background(?:-color)?:\s*var\(--color-([\w-]+)\)\s*(?:;|$)")
TEXT = re.compile(r"(?:^|;)\s*color:\s*var\(--color-([\w-]+)\)")


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_text_on_a_coloured_block_is_a_pair_the_themes_keep_readable(
    style: styles.Style,
) -> None:
    for selector, body in _selectors(styles.parse(styles.css(style))):
        background = SOLID_BG.search(body)
        if background is None or background.group(1) not in {"primary", "text", "surface", "bg"}:
            continue
        if "::" in selector:  # a decorative shape (::before, ::after) holds no text
            continue
        color = TEXT.search(body)
        if background.group(1) in {"primary", "text"}:
            assert color is not None, f"{selector}: text colour on a {background.group(1)} block"
        if color is not None:
            assert (background.group(1), color.group(1)) in AA_PAIRS, (selector, body)


@pytest.mark.parametrize("style", STYLED, ids=lambda s: s.key)
def test_a_chosen_option_stays_readable_in_any_list(style: styles.Style) -> None:
    # The lists colour a chosen option's text even when it is not highlighted (no background):
    # it must read on the popover's surface, so never the surface or on-primary colour.
    for _, body in _selectors(styles.parse(styles.css(style))):
        for value in re.findall(r"--option-selected-text:\s*([^;]+)", body):
            assert value.strip() in {"var(--color-primary)", "var(--color-text)"}, value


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
    tokens: dict[str, str] = {}
    for selector, body in rules:  # a selector in several files (components, signature)
        tokens[selector] = f"{tokens.get(selector, '')} {body}".strip()
    assert "--space-4: 16px" in tokens[".ui-style-tokens"]
    assert "--shadow-sm" in tokens[".ui-style-tokens[data-theme='dark']"]
    # Component tokens are computed inside the preview, from the theme set around it.
    assert "--card-radius: var(--radius-lg)" in tokens[".ui-style-preview"]
    # The signature tokens (motion, type roles, chart palette) are scoped the same way.
    assert "--enter-from" in tokens[".ui-style-preview"]
    assert "--chart-1" in tokens[".ui-style-preview"]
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
    for entry in ("main.tsx", "gallery/main.tsx"):
        imports = re.findall(
            r"^import '(?:\./|@/)styles/([\w.]+)';",
            (KIT_FRONTEND / entry).read_text("utf-8"),
            re.M,
        )
        assert imports[-1] == "style.css", entry
        order = [imports.index(n) for n in ("theme.css", "components.css", "signature.css")]
        assert order == sorted(order), entry
        assert imports.index("auth.css") < imports.index("style.css"), entry
    # The sign-in pages ship minimalism's layout with the brief's highlights.
    assert (KIT_FRONTEND / "auth" / "brand.ts").read_text("utf-8") == signin.brand_ts("minimal")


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
    # The colours are the theme's with any style; the chosen style brings its fonts.
    plain_theme = files["frontend/src/styles/theme.css"].decode()
    glass_theme = worn["frontend/src/styles/theme.css"].decode()
    assert plain_theme.split("--radius-sm")[1] == glass_theme.split("--radius-sm")[1]
    assert "--font-heading: 'Sora Variable'" in glass_theme
    assert "--font-sans: 'DM Sans Variable'" in glass_theme
    assert "--font-heading: 'Inter Variable'" in plain_theme
    dependencies = json.loads(worn["frontend/package.json"])["dependencies"]
    fonts = {k for k in dependencies if "fontsource" in k}
    assert fonts == {"@fontsource-variable/sora", "@fontsource-variable/dm-sans"}
    assert "import '@fontsource-variable/sora';" in worn["frontend/src/styles/fonts.ts"].decode()
    # The sign-in pages take the style's layout.
    assert '"layout": "collage"' in worn[signin.BRAND_FILE].decode()
    assert '"layout": "minimal"' in files[signin.BRAND_FILE].decode()


def _chosen(key: str, **extra: object) -> look.Look:
    theme = themes.get("indigo")
    logo = look.monogram("Ledger", theme).encode()
    return look.Look(
        "Ledger",
        None,
        theme,
        True,
        logo,
        "image/svg+xml",
        "monogram",
        style=styles.get(key),
        style_chosen=True,
        **extra,  # type: ignore[arg-type]
    )


def test_a_mono_label_face_and_a_display_accent_reach_the_theme() -> None:
    brutal = _rendered(_chosen("brutalism"))["frontend/src/styles/theme.css"].decode()
    assert "--font-mono: 'JetBrains Mono Variable', ui-monospace" in brutal
    assert "--font-label: var(--font-mono);" in brutal
    loud = _rendered(_chosen("maximalism"))["frontend/src/styles/theme.css"].decode()
    assert "--font-accent: 'Instrument Serif', Georgia" in loud
    assert "--font-label" not in loud


def test_a_persons_own_font_pairing_wins_over_the_styles() -> None:
    worn = _chosen("brutalism", fonts_chosen=True)
    assert look.typography(worn).fonts() == worn.theme.fonts()
    css = _rendered(worn)["frontend/src/styles/theme.css"].decode()
    assert "--font-heading: 'Inter Variable'" in css
    assert "--font-mono" not in css


def test_the_style_is_kept_in_the_brands_own_settings() -> None:
    brand = service.Brand(uuid4(), custom={"style": "brutalism"})
    assert brand.style_key == "brutalism"
    assert service.Brand(uuid4(), custom={"style": "retired"}).style_key is None
    assert service.Brand(uuid4()).style_key is None


@pytest.mark.parametrize("style", styles.STYLES, ids=lambda s: s.key)
def test_every_style_has_a_guide_for_the_agents(style: styles.Style) -> None:
    guide = styles.guide(style)
    assert guide.startswith(f"## UI style: {style.name}")
    for part in (
        "Signature",
        "Typography",
        "Surfaces",
        "Layout",
        "Motion",
        "Sign-in pages",
        "Do",
        "Don't",
        "Accessibility guard",
    ):
        assert f"\n{part}\n" in guide, part
    assert ("approximation" in guide) is style.approximate
    # It names the style's own fonts and sign-in layout, so screens and the code agree.
    assert style.typography.heading.label in guide
    assert f"`{style.auth_layout}`" in guide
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
    assert "Sign-in pages: the collage layout" in brief
    chosen = service.design_brief(_chosen("brutalism"))
    assert (
        "Fonts: Space Grotesk for headings and text, JetBrains Mono for labels and figures"
        in chosen
    )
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


# ---------------------------------------------------------------- the sign-in pages' content


@pytest.mark.parametrize(
    ("domain", "name", "summary", "modules", "expected"),
    [
        (
            "Personal finance",
            "PocketLedger",
            "Track spending and budgets.",
            ["Expenses"],
            "finance",
        ),
        (None, "Brew & Co", "Order coffee ahead from your neighbourhood cafe.", [], "cafe"),
        ("Healthcare", "CarePoint", "Patients book clinic visits.", ["Appointments"], "health"),
        ("Events", "Gatherly", "Sell tickets for concerts.", [], "events"),
        (None, "Shelfie", "A library catalogue for book clubs.", ["Loans"], "books"),
        ("Education", "Classly", "Teachers run courses and quizzes.", [], "learning"),
        ("Salon", "Snip", "Clients book appointments.", ["Calendar"], "calendar"),
        (None, "Acme", "Something else entirely.", [], "generic"),
    ],
)
def test_the_illustration_follows_the_products_own_words(
    domain: str | None, name: str, summary: str, modules: list[str], expected: str
) -> None:
    assert signin.motif(domain, name, summary, None, modules) == expected


def test_value_points_carry_each_modules_purpose_and_skip_the_machinery() -> None:
    raw = [
        {"name": "Authentication", "purpose": "Sign in.", "release": 1},
        {"name": "Expenses", "purpose": "Log every spend in seconds. Then more.", "release": 1},
        {"name": "Budgets", "purpose": "", "release": 2},
        {"name": "Reports", "purpose": "Monthly charts.", "release": 1},
    ]
    assert signin.points(["Expenses", "Budgets", "Expenses", "Goals"], raw) == (
        ("Expenses", "Log every spend in seconds"),
        ("Budgets", ""),
        ("Goals", ""),
    )
    assert signin.modules(raw) == ("Expenses", "Reports", "Budgets")


def test_the_sign_in_design_is_safe_typescript() -> None:
    text = signin.brand_ts("poster", "pirate", [('Say "hi" </script>', "a\\b")], ["`x`"])
    data = json.loads(text.split("export const AUTH_BRAND: AuthBrand = ", 1)[1].rstrip(";\n"))
    assert data["motif"] == "generic"
    assert data["points"] == [{"title": 'Say "hi" </script>', "detail": "a\\b"}]
    assert data["modules"] == ["`x`"]


def test_the_kit_writes_the_products_sign_in_design() -> None:
    worn = _chosen(
        "bento",
        highlights=("Expenses", "Budgets"),
        motif="finance",
        modules=(("Expenses", "Log every spend."), ("Budgets", "Plan the month.")),
    )
    data = _rendered(worn)[signin.BRAND_FILE].decode()
    assert '"layout": "bento"' in data
    assert '"motif": "finance"' in data
    assert '"detail": "Plan the month"' in data
