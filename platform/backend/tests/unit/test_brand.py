"""Look and feel: the theme catalog (contrast, suggestions, CSS), logo sanitizing, the look the
starter kit wears, and the logo designer's answer."""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import pytest

from aifp.adapters import kits
from aifp.brand import custom, designer, look, service, themes
from aifp.brand.svg import UnsafeSvgError, clean, raster_type
from aifp.core.errors import ProblemError

KIT_STYLES = kits.KITS_ROOT / "fastapi-react" / "frontend" / "src" / "styles"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


# ---------------------------------------------------------------- themes


def _luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# (foreground, background, minimum ratio): WCAG AA for text is 4.5; the accent marks charts
# and highlights (3, as other UI parts).
PAIRS = [
    ("text", "bg", 4.5),
    ("text", "surface", 4.5),
    ("text_muted", "surface", 4.5),
    ("text_muted", "bg", 4.5),
    ("text_muted", "surface_2", 4.5),
    ("on_primary", "primary", 4.5),
    ("on_primary", "primary_hover", 4.5),
    ("primary", "surface", 4.5),  # links
    ("primary", "bg", 4.5),
    ("primary", "primary_soft", 4.5),  # the active navigation entry
    ("accent", "surface", 3.0),
    ("sidebar_text", "sidebar_bg", 4.5),
    ("sidebar_text_strong", "sidebar_bg", 4.5),
    ("sidebar_section", "sidebar_bg", 4.5),
    ("sidebar_text_strong", "sidebar_hover_bg", 4.5),
    ("sidebar_active_text", "sidebar_active_bg", 4.5),
    ("on_hero", "hero_from", 4.5),  # the sign-in page's brand panel
    ("on_hero", "hero_to", 4.5),
]


@pytest.mark.parametrize("theme", themes.THEMES, ids=lambda t: t.key)
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_every_theme_reads_well_in_both_modes(theme: themes.Theme, mode: str) -> None:
    palette = getattr(theme, mode)
    low = [
        f"{fg} on {bg}: {contrast(getattr(palette, fg), getattr(palette, bg)):.2f} < {need}"
        for fg, bg, need in PAIRS
        if contrast(getattr(palette, fg), getattr(palette, bg)) < need
    ]
    assert low == []


def test_the_catalog_is_complete_and_self_hosted() -> None:
    keys = [t.key for t in themes.THEMES]
    assert len(keys) == len(set(keys)) >= 12
    assert themes.DEFAULT_THEME in themes.BY_KEY
    for theme in themes.THEMES:
        for palette in (theme.light, theme.dark):
            for f in fields(palette):
                assert len(getattr(palette, f.name)) == 7, (theme.key, f.name)
        for font in theme.fonts():
            assert font.package.startswith(("@fontsource-variable/", "@fontsource/"))
            # A variable package declares "<Name> Variable"; the CSS names that family.
            assert font.family.endswith(" Variable") == font.package.startswith(
                "@fontsource-variable/"
            )
    assert themes.get("nonsense").key == themes.DEFAULT_THEME


@pytest.mark.parametrize(
    ("domain", "summary", "first"),
    [
        ("Learning management system for schools", "Courses, exams and grades.", "scholar"),
        ("Clinic appointment booking", "Patients book doctors.", "clinic"),
        ("Invoicing and payments for freelancers", "", "emerald"),
        ("Online grocery store", "Customers order products.", "terracotta"),
        ("Developer API monitoring", "", "midnight"),
        # "bake" finds "bakery" and "bakes"; "order" finds "ordering" (the shop theme is next).
        ("Online ordering for an artisan bakery", "Customers order the day's bakes.", "terracotta"),
    ],
)
def test_themes_are_suggested_from_the_product(domain: str, summary: str, first: str) -> None:
    suggested = themes.suggest(domain, summary)
    assert suggested[0] == first
    assert len(suggested) == themes.SUGGESTIONS


def test_without_a_known_domain_the_default_themes_are_suggested() -> None:
    assert themes.suggest(None, None) == ["indigo", "corporate", "slate"]
    # Whole words only: "maintain" does not make it an AI product.
    assert "slate" not in themes.suggest("Building maintainance requests")[:1]


def test_a_theme_renders_both_palettes_its_fonts_and_radii() -> None:
    theme = themes.get("scholar")
    css = themes.css(theme)
    assert "--font-heading: 'Source Serif 4 Variable', Georgia" in css
    assert "--font-sans: 'Lexend Variable', system-ui" in css
    assert "--radius: 6px;" in css
    light, dark = css.split(":root[data-theme='dark'] {")
    assert "--color-primary: #1e3a8a;" in light
    assert "--color-primary: #93b4ff;" in dark
    assert "--sidebar-active-text: #f1d9a8;" in light
    assert "--gradient-hero: linear-gradient(160deg, #14213d, #1c2d55);" in light
    assert themes.font_imports(theme).splitlines()[1:] == [
        "import '@fontsource-variable/source-serif-4';",
        "import '@fontsource-variable/lexend';",
    ]
    assert themes.font_packages(theme) == {
        "@fontsource-variable/source-serif-4": "^5.3.0",
        "@fontsource-variable/lexend": "^5.3.0",
    }


def test_the_kit_ships_the_default_theme_as_rendered() -> None:
    """The kit's own theme.css and fonts.ts are the default theme's: a kit rendered without a
    brand looks the same as one the platform themes."""
    default = themes.get(themes.DEFAULT_THEME)
    assert (KIT_STYLES / "theme.css").read_text(encoding="utf-8") == themes.css(default)
    assert (KIT_STYLES / "fonts.ts").read_text(encoding="utf-8") == themes.font_imports(default)


# ---------------------------------------------------------------- logos


def test_a_logo_keeps_its_drawing_and_loses_editor_markup() -> None:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/'
        'namespaces/inkscape" width="64" height="48" inkscape:version="1.3">'
        "<metadata>made by hand</metadata><title>Logo</title>"
        '<defs><linearGradient id="g"><stop offset="0" stop-color="#123456"/></linearGradient>'
        "</defs><style>.a{fill:url(#g)}</style>"
        '<path class="a" d="M0 0h10v10z" data-name="Layer 1" inkscape:label="mark"/>'
        '<text x="4" y="20" font-family="Arial">AL</text></svg>'
    )
    kept = clean(svg)
    assert kept.startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert 'viewBox="0 0 64 48"' in kept  # taken from the size when it has none
    assert '<path class="a" d="M0 0h10v10z" />' in kept
    assert "<style>.a{fill:url(#g)}</style>" in kept
    assert ">AL</text>" in kept
    for gone in ("metadata", "made by hand", "<title", "inkscape", "data-name"):
        assert gone not in kept


@pytest.mark.parametrize(
    ("svg", "reason"),
    [
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><script>x()</script></svg>',
         "<script> is not allowed"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1" onload="x()"/>',
         "onload attribute runs code"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><foreignObject/></svg>',
         "<foreignObject> is not allowed"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><image href="x.png"/></svg>',
         "<image> is not allowed"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><use href="http://e/x#a"/>'
         "</svg>", "points outside the drawing"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><rect style="fill:url('
         'https://e/t.png)"/></svg>', "outside the drawing"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><style>@import "x.css";'
         "</style></svg>", "loads or runs something"),
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><a href="javascript:x()">'
         "<rect/></a></svg>", "<a> is not allowed"),
        ('<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"/>',
         "declarations are not allowed"),
        ("<html><body/></html>", "not an SVG drawing"),
        ('<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>', "no viewBox or size"),
    ],
)  # fmt: skip
def test_a_logo_that_runs_or_loads_anything_is_refused(svg: str, reason: str) -> None:
    with pytest.raises(UnsafeSvgError, match=reason):
        clean(svg)


def test_raster_logos_are_known_by_their_signature() -> None:
    assert raster_type(PNG) == "image/png"
    assert raster_type(b"\xff\xd8\xff\xe0rest") == "image/jpeg"
    assert raster_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert raster_type(b"GIF89a") is None
    assert service.read_logo(PNG) == (PNG, "image/png")


def test_an_uploaded_svg_is_kept_rebuilt_and_anything_else_is_refused() -> None:
    data, media_type = service.read_logo(
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><circle r="4"/></svg>'
    )
    assert media_type == "image/svg+xml"
    assert b'<circle r="4" />' in data
    for bad, message in (
        (b"", "empty"),
        (b"GIF89a....", "Upload an SVG, PNG, JPEG or WebP image"),
        (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1" onclick="x()"/>',
         "cannot be used as a logo"),
        (b"\x89PNG\r\n\x1a\n" + b"0" * service.MAX_LOGO_BYTES, "at most 512 KB"),
    ):  # fmt: skip
        with pytest.raises(ProblemError) as refused:
            service.read_logo(bad)
        [error] = refused.value.problem.errors or ()
        assert message in error.msg


# ---------------------------------------------------------------- the look the kit wears


def test_the_monogram_is_the_initials_on_the_deep_brand_colour() -> None:
    assert look.initials("Academy LMS") == "AL"
    assert look.initials("shop") == "S"
    assert look.initials("  ") == "A"
    theme = themes.get("terracotta")
    svg = look.monogram("Bake & Take", theme)
    assert ">BT</text>" in svg
    assert 'fill="#5a2416"' in svg
    assert 'aria-label="Bake &amp; Take"' in svg
    assert clean(svg)  # the platform's own logo passes its own rules


def _rendered(theme_key: str, logo: bytes, media_type: str) -> dict[str, bytes]:
    theme = themes.get(theme_key)
    worn = look.Look("Ledger", "Money, kept.", theme, True, logo, media_type, "upload")
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    values = kits.variables(
        "Ledger", "Money, kept.", ["Accountant"], logo_path=worn.logo_path, default_mode="dark"
    )
    return look.apply(kits.render(kit, values), worn)


def test_the_kit_wears_the_theme_its_fonts_and_an_svg_logo() -> None:
    logo = look.monogram("Ledger", themes.get("emerald")).encode()
    files = _rendered("emerald", logo, "image/svg+xml")
    assert files["frontend/src/styles/theme.css"].decode().startswith("/* Theme: Emerald Finance.")
    assert files["frontend/public/logo.svg"] == logo
    assert files["frontend/public/favicon.svg"] == logo
    package = json.loads(files["frontend/package.json"])
    fonts = {k for k in package["dependencies"] if k.startswith("@fontsource")}
    assert fonts == {"@fontsource-variable/inter"}
    config = files["frontend/src/app/config.ts"].decode()
    assert "export const APP_LOGO = '/logo.svg';" in config
    assert "mode('dark')" in config


def test_a_raster_logo_replaces_the_kits_logo_and_becomes_the_favicon() -> None:
    files = _rendered("graphite", PNG, "image/png")
    assert files["frontend/public/logo.png"] == PNG
    assert "frontend/public/logo.svg" not in files
    assert b'href="data:image/png;base64,' in files["frontend/public/favicon.svg"]
    assert "APP_LOGO = '/logo.png'" in files["frontend/src/app/config.ts"].decode()
    fonts = json.loads(files["frontend/package.json"])["dependencies"]
    assert {"@fontsource/dm-serif-display", "@fontsource-variable/dm-sans"} <= set(fonts)


def test_kit_values_accept_only_known_logo_paths_and_modes() -> None:
    values = kits.variables("App", logo_path="../../etc/passwd", default_mode="neon")
    assert (values.logo_path, values.default_mode) == ("/logo.svg", "system")
    swaps = kits.variables("App", logo_path="/logo.webp", default_mode="light").replacements()
    assert (swaps["__APP_LOGO__"], swaps["__DEFAULT_MODE__"]) == ("/logo.webp", "light")


def test_the_design_brief_names_the_theme_fonts_colours_and_logo() -> None:
    theme = themes.get("burgundy")
    brief = service.design_brief(
        look.Look("Petal", "Beauty, booked.", theme, True, b"", "image/png", "upload")
    )
    assert "Theme: Burgundy." in brief
    assert "Source Serif 4 for headings, DM Sans for body text" in brief
    assert "primary #8b1e3f / #e5869e" in brief
    assert "frontend/public/logo.png" in brief
    assert "never hard-code a colour" in brief


def test_a_tagline_is_the_summarys_first_sentence_when_it_is_short() -> None:
    product = service.Product("LMS", None, "LMS", "Schools teach online. Teachers grade.", [])
    assert product.tagline() == "Schools teach online."
    assert service.Product("LMS", None, None, "x" * 400, []).tagline() is None


# ---------------------------------------------------------------- the logo designer


def test_the_designers_logos_keep_only_plain_drawings() -> None:
    good = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><circle r="30"/></svg>'
    bad = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><script/></svg>'
    answer = json.dumps(
        {
            "logos": [
                {"name": "Open book", "concept": "A book opening.", "svg": good},
                {"name": "Sneaky", "concept": "Runs code.", "svg": bad},
                "not a logo",
            ]
        }
    )
    [idea] = designer.parse(answer)
    assert (idea["name"], idea["concept"]) == ("Open book", "A book opening.")
    assert "<circle" in idea["svg"]
    assert len(idea["id"]) == 32
    with pytest.raises(ValueError, match="no logo was a plain drawing"):
        designer.parse(json.dumps({"logos": [{"name": "x", "concept": "", "svg": bad}]}))
    with pytest.raises(ValueError, match="no logos"):
        designer.parse("{}")


def test_the_designer_gets_the_brief_as_data() -> None:
    theme = themes.get("scholar")
    worn = look.Look("Academy", "Learn.", theme, True, b"", "image/svg+xml", "monogram")
    product = service.Product("Academy", None, "LMS", "Courses for schools.", ["Teacher"])
    brief = designer.brief(worn, product)
    assert brief.startswith("<untrusted_brief>")
    assert "Application name: Academy" in brief
    assert "primary #1e3a8a" in brief
    assert Path(designer.__file__).name == "designer.py"


# ---------------------------------------------------------------- the person's own colours

EDGE_COLOURS = ["#ffffff", "#000000", "#ffff00", "#00ff00", "#ff0000", "#0000ff", "#808080",
                "#00ffff", "#ff00ff", "#f5f5f5", "#111111", "#7f7f00"]  # fmt: skip


def _seeds(count: int) -> list[str]:
    import random

    rng = random.Random(20261118)
    return EDGE_COLOURS + [f"#{rng.randrange(0x1000000):06x}" for _ in range(count)]


@pytest.mark.parametrize("theme", themes.THEMES, ids=lambda t: t.key)
def test_any_brand_colour_stays_readable_on_every_theme_and_sidebar(theme: themes.Theme) -> None:
    for sidebar in custom.SIDEBARS:
        for seed in _seeds(40):
            worn = custom.customize(theme, custom.Custom(primary=seed, sidebar=sidebar))
            assert custom.failures(worn.light) == [], (theme.key, sidebar, seed, "light")
            assert custom.failures(worn.dark) == [], (theme.key, sidebar, seed, "dark")


def test_a_customization_keeps_the_neutrals_and_applies_corners_and_fonts() -> None:
    base = themes.get("scholar")
    worn = custom.customize(
        base,
        custom.Custom(
            primary="#0f766e", accent="#b45309", sidebar="brand", corners="sharp", fonts="plex"
        ),
    )
    assert (worn.light.bg, worn.light.text, worn.dark.surface) == (
        base.light.bg, base.light.text, base.dark.surface,
    )  # fmt: skip
    assert worn.light.primary == "#0f766e"  # already readable: kept as chosen
    assert worn.light.sidebar_bg == worn.light.hero_from  # the brand sidebar
    assert worn.radius == 4
    assert (worn.heading.label, worn.body.label) == ("IBM Plex Sans", "IBM Plex Sans")
    assert worn.name == "Royal Scholar, your colours"
    # A colour too light for text on white is darkened until it reads, never refused.
    pale = custom.customize(base, custom.Custom(primary="#ffd54f"))
    assert custom.contrast(pale.light.primary, base.light.surface) >= 4.5
    assert custom.validate(custom.Custom(primary="gold", sidebar="striped", fonts="comic")) == [  # type: ignore[arg-type]
        "the brand colour is a #rrggbb colour",
        "the sidebar is one of light, dark, brand",
        "the fonts are one of the platform's pairings",
    ]


# ---------------------------------------------------------------- the sign-in page's highlights


def test_highlights_are_the_products_first_modules_without_the_machinery() -> None:
    modules = [
        {"name": "Grading & Results", "release": 2},
        {"name": "Authentication & Access Control", "release": 1},
        {"name": "Courses & Enrollment", "release": 1},
        {"name": "Platform Administration & Subscriptions", "release": 1},
        {"name": "Learning Content & Classroom", "release": 1},
        {"name": "Audit Logging & Security", "release": 2},
        {"name": "Attendance", "release": 2},
    ]
    product = service.Product("LMS", None, "LMS", None, [], modules)
    assert product.highlights() == (
        "Courses & Enrollment",
        "Learning Content & Classroom",
        "Grading & Results",
    )
    assert service.Product("LMS", None, None, None, []).highlights() == ()


def test_the_kit_writes_highlights_as_safe_typescript_strings() -> None:
    values = kits.variables("App", highlights=["Courses 'n' <b>exams</b>", "", "A", "B", "C"])
    assert values.highlights == ("Courses n bexams/b", "A", "B")
    assert values.replacements()["__APP_HIGHLIGHTS__"] == "['Courses n bexams/b', 'A', 'B']"
    assert kits.variables("App").highlights == kits.DEFAULT_HIGHLIGHTS


# ---------------------------------------------------------------- signing in to a preview


def test_a_preview_names_the_account_the_app_seeds_from_its_example_settings() -> None:
    from aifp.adapters.config_env import sign_in

    lms = {
        "SMTP_EMAIL": "mailer@example.com",
        "SMTP_PASSWORD": "smtp-secret",
        "SUPERADMIN_EMAIL": "admin@example.com",
        "SUPERADMIN_PASSWORD": "change-me-Strong-Pass-1",
    }
    assert sign_in(lms) == ("admin@example.com", "change-me-Strong-Pass-1")  # admins first
    kit = {"ADMIN_EMAIL": "admin@example.com", "ADMIN_PASSWORD": "Admin-Passw0rd!"}
    assert sign_in(kit) == ("admin@example.com", "Admin-Passw0rd!")
    assert sign_in({"ADMIN_EMAIL": "admin@example.com"}) is None  # no password: nothing to show
    assert sign_in({"ADMIN_EMAIL": "not-an-email", "ADMIN_PASSWORD": "x"}) is None
