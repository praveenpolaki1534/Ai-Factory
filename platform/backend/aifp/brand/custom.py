"""A person's own colours, on top of a theme.

A customization keeps the base theme's neutrals (backgrounds, text, borders) and derives the rest
from one brand colour: the primary of buttons and links in light and dark mode, its hover and soft
tints, the sidebar (light, dark or in the brand colour) and the sign-in page's brand panel. Every
derived colour is moved in lightness until it reads: 4.5:1 for text (WCAG AA), 3:1 for the
accent. No choice can make the application unreadable. Corners and fonts come from short fixed
lists (:data:`CORNERS`, :data:`FONT_PAIRINGS`).
"""

from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass, replace
from typing import Literal

from aifp.brand import themes
from aifp.brand.themes import Font, Palette, Theme

Sidebar = Literal["light", "dark", "brand"]
Corners = Literal["sharp", "rounded", "soft"]
SIDEBARS: tuple[Sidebar, ...] = ("light", "dark", "brand")
CORNERS: dict[str, int] = {"sharp": 4, "rounded": 8, "soft": 14}
FONT_PAIRINGS: dict[str, tuple[str, Font, Font]] = {
    "inter": ("Inter", themes.INTER, themes.INTER),
    "plex": ("IBM Plex Sans", themes.IBM_PLEX, themes.IBM_PLEX),
    "jakarta": ("Plus Jakarta Sans", themes.JAKARTA, themes.JAKARTA),
    "manrope": ("Manrope", themes.MANROPE, themes.MANROPE),
    "figtree": ("Figtree", themes.FIGTREE, themes.FIGTREE),
    "rubik": ("Rubik", themes.RUBIK, themes.RUBIK),
    "serif-lexend": ("Source Serif 4 and Lexend", themes.SOURCE_SERIF, themes.LEXEND),
    "serif-dm": ("Source Serif 4 and DM Sans", themes.SOURCE_SERIF, themes.DM_SANS),
    "editorial": ("DM Serif Display and DM Sans", themes.DM_SERIF, themes.DM_SANS),
    "natural": ("Fraunces and DM Sans", themes.FRAUNCES, themes.DM_SANS),
    "technical": ("Space Grotesk and Inter", themes.SPACE_GROTESK, themes.INTER),
}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
WHITE = "#ffffff"
BLACK = "#000000"

# (foreground, background, minimum ratio) every palette must meet: WCAG AA 4.5:1 for text
# (buttons, links, sidebar labels, the sign-in panel); 3:1 for the accent, which marks charts.
CONTRAST_PAIRS: tuple[tuple[str, str, float], ...] = (
    ("text", "bg", 4.5),
    ("text", "surface", 4.5),
    ("text_muted", "surface", 4.5),
    ("text_muted", "bg", 4.5),
    ("text_muted", "surface_2", 4.5),
    ("on_primary", "primary", 4.5),
    ("on_primary", "primary_hover", 4.5),
    ("primary", "surface", 4.5),
    ("primary", "bg", 4.5),
    ("primary", "primary_soft", 4.5),
    ("accent", "surface", 3.0),
    ("sidebar_text", "sidebar_bg", 4.5),
    ("sidebar_text_strong", "sidebar_bg", 4.5),
    ("sidebar_section", "sidebar_bg", 4.5),
    ("sidebar_text_strong", "sidebar_hover_bg", 4.5),
    ("sidebar_active_text", "sidebar_active_bg", 4.5),
    ("on_hero", "hero_from", 4.5),
    ("on_hero", "hero_to", 4.5),
)


@dataclass(frozen=True, slots=True)
class Custom:
    primary: str  # "#rrggbb"
    accent: str | None = None  # None: the theme's own accent
    sidebar: Sidebar = "light"
    corners: Corners | None = None  # None: the theme's radius
    fonts: str | None = None  # a key of FONT_PAIRINGS; None: the theme's fonts


# ---------------------------------------------------------------- colour arithmetic (sRGB)


def _channels(color: str) -> tuple[float, float, float]:
    value = color.lstrip("#")
    return tuple(int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(r: float, g: float, b: float) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02x}" for c in (r, g, b))


def luminance(color: str) -> float:
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in _channels(color)]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def mix(a: str, b: str, share: float) -> str:
    """``a`` with ``share`` of ``b`` blended in."""
    ca, cb = _channels(a), _channels(b)
    return _hex(*(x + (y - x) * share for x, y in zip(ca, cb, strict=True)))


def _hls(color: str) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*_channels(color))


def _from_hls(hue: float, lightness: float, saturation: float) -> str:
    return _hex(*colorsys.hls_to_rgb(hue, max(0.0, min(1.0, lightness)), saturation))


def with_lightness(color: str, lightness: float, saturation: float | None = None) -> str:
    hue, _, sat = _hls(color)
    return _from_hls(hue, lightness, sat if saturation is None else saturation)


def readable(color: str, background: str, minimum: float, *, darker: bool) -> str:
    """``color`` moved in lightness, darker or lighter, until it reads on ``background``."""
    hue, light, sat = _hls(color)
    candidate = color
    step = -0.01 if darker else 0.01
    while contrast(candidate, background) < minimum and 0.0 < light < 1.0:
        light = max(0.0, min(1.0, light + step))
        candidate = _from_hls(hue, light, sat)
    if contrast(candidate, background) >= minimum:
        return candidate
    return BLACK if contrast(BLACK, background) >= contrast(WHITE, background) else WHITE


def text_on(background: str, dark_text: str) -> str:
    """White or the palette's dark text, whichever reads better on ``background``."""
    return WHITE if contrast(WHITE, background) >= contrast(dark_text, background) else dark_text


def failures(palette: Palette) -> list[str]:
    """The pairs of ``palette`` under their minimum contrast; empty when it reads everywhere."""
    out: list[str] = []
    for fg, bg, need in CONTRAST_PAIRS:
        ratio = contrast(getattr(palette, fg), getattr(palette, bg))
        if ratio < need:
            out.append(f"{fg} on {bg}: {ratio:.2f} < {need}")
    return out


# ---------------------------------------------------------------- deriving a theme


def _sidebar_on(background: str, accent: str) -> dict[str, str]:
    """A dark sidebar's text and states on ``background``."""
    return {
        "sidebar_bg": background,
        "sidebar_border": mix(background, WHITE, 0.08),
        "sidebar_text": readable(mix(background, WHITE, 0.72), background, 4.5, darker=False),
        "sidebar_text_strong": WHITE,
        "sidebar_section": readable(mix(background, accent, 0.65), background, 4.5, darker=False),
        "sidebar_hover_bg": mix(background, WHITE, 0.07),
        "sidebar_active_bg": mix(background, WHITE, 0.14),
        "sidebar_active_text": WHITE,
    }


def _light(base: Palette, seed: str, accent_seed: str, sidebar: Sidebar) -> Palette:
    primary = readable(seed, base.surface, 4.5, darker=True)
    primary = readable(primary, base.bg, 4.5, darker=True)
    soft = mix(base.surface, primary, 0.08)
    primary = readable(primary, soft, 4.5, darker=True)
    hue, light, sat = _hls(primary)
    hover = _from_hls(hue, max(0.0, light - 0.07), sat)
    on_primary = text_on(hover, base.text)
    if contrast(on_primary, primary) < 4.5:  # a very dark text on a mid primary: deepen it
        primary = readable(primary, on_primary, 4.5, darker=on_primary == WHITE)
    hero_from = readable(_from_hls(hue, min(light, 0.2), min(sat, 0.75)), WHITE, 4.5, darker=True)
    hero_to = readable(_from_hls(hue, min(light, 0.27), min(sat, 0.75)), WHITE, 4.5, darker=True)
    if sidebar == "light":
        bars = {
            "sidebar_bg": base.surface,
            "sidebar_border": base.border,
            "sidebar_text": readable(base.text_muted, base.surface, 4.5, darker=True),
            "sidebar_text_strong": base.text,
            "sidebar_section": readable(base.text_faint, base.surface, 4.5, darker=True),
            "sidebar_hover_bg": base.surface_2,
            "sidebar_active_bg": soft,
            "sidebar_active_text": readable(hover, soft, 4.5, darker=True),
        }
    elif sidebar == "dark":
        bars = _sidebar_on(_from_hls(hue, 0.13, min(sat, 0.32)), accent_seed)
    else:
        bars = _sidebar_on(hero_from, accent_seed)
    return replace(
        base,
        primary=primary,
        primary_hover=hover,
        primary_soft=soft,
        on_primary=on_primary,
        accent=readable(accent_seed, base.surface, 3.0, darker=True),
        hero_from=hero_from,
        hero_to=hero_to,
        on_hero=WHITE,
        **bars,
    )


def _dark(base: Palette, seed: str, accent_seed: str, sidebar: Sidebar) -> Palette:
    primary = readable(seed, base.surface, 4.5, darker=False)
    primary = readable(primary, base.bg, 4.5, darker=False)
    soft = mix(base.surface, primary, 0.16)
    primary = readable(primary, soft, 4.5, darker=False)
    hue, light, sat = _hls(primary)
    hover = _from_hls(hue, min(1.0, light + 0.08), sat)
    on_primary = base.bg if contrast(base.bg, primary) >= 4.5 else BLACK
    hero_from = readable(_from_hls(hue, 0.14, min(sat, 0.6)), WHITE, 4.5, darker=True)
    hero_to = readable(_from_hls(hue, 0.19, min(sat, 0.6)), WHITE, 4.5, darker=True)
    if sidebar == "light":  # in dark mode a light sidebar is the theme's own dark one
        bars = {
            "sidebar_active_bg": soft,
            "sidebar_active_text": readable(hover, soft, 4.5, darker=False),
        }
    elif sidebar == "dark":
        bars = _sidebar_on(_from_hls(hue, 0.08, min(sat, 0.3)), accent_seed)
    else:
        bars = _sidebar_on(hero_from, accent_seed)
    return replace(
        base,
        primary=primary,
        primary_hover=hover,
        primary_soft=soft,
        on_primary=on_primary,
        accent=readable(accent_seed, base.surface, 3.0, darker=False),
        hero_from=hero_from,
        hero_to=hero_to,
        on_hero=WHITE,
        **bars,
    )


def validate(custom: Custom) -> list[str]:
    """What is wrong with a customization, in words; empty when it is usable."""
    problems: list[str] = []
    if not HEX.match(custom.primary):
        problems.append("the brand colour is a #rrggbb colour")
    if custom.accent is not None and not HEX.match(custom.accent):
        problems.append("the accent colour is a #rrggbb colour")
    if custom.sidebar not in SIDEBARS:
        problems.append(f"the sidebar is one of {', '.join(SIDEBARS)}")
    if custom.corners is not None and custom.corners not in CORNERS:
        problems.append(f"the corners are one of {', '.join(CORNERS)}")
    if custom.fonts is not None and custom.fonts not in FONT_PAIRINGS:
        problems.append("the fonts are one of the platform's pairings")
    return problems


def customize(base: Theme, custom: Custom) -> Theme:
    """``base`` in the person's colours, corners and fonts; readable in both modes."""
    seed = custom.primary.lower()
    light = _light(base.light, seed, (custom.accent or base.light.accent).lower(), custom.sidebar)
    dark = _dark(
        base.dark,
        seed,
        (custom.accent or base.dark.accent).lower(),
        custom.sidebar,
    )
    heading, body = base.heading, base.body
    if custom.fonts in FONT_PAIRINGS:
        _, heading, body = FONT_PAIRINGS[custom.fonts]
    return replace(
        base,
        name=f"{base.name}, your colours",
        mood=f"Your brand colour on the {base.name} theme, kept readable in light and dark.",
        heading=heading,
        body=body,
        radius=CORNERS[custom.corners] if custom.corners else base.radius,
        light=light,
        dark=dark,
    )


__all__ = [
    "CONTRAST_PAIRS",
    "CORNERS",
    "FONT_PAIRINGS",
    "SIDEBARS",
    "Custom",
    "contrast",
    "customize",
    "failures",
    "mix",
    "readable",
    "validate",
]
