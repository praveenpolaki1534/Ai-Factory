"""A brand as the generated application wears it: the kit's theme, style, fonts and logo.

:func:`apply` writes the chosen theme (``theme.css``), the UI style's layer (``style.css``,
:mod:`aifp.brand.styles`), the self-hosted fonts (``fonts.ts`` and the frontend's
``package.json``), the sign-in pages' design (``src/auth/brand.ts``, :mod:`aifp.brand.signin`)
and the logo (``public/logo.*`` and the favicon) into the kit's rendered files. No model is
called: the look costs no tokens and is the same every time.

The fonts (:func:`typography`): the person's own font pairing when they chose one, else the
chosen UI style's typography, else (a project that never chose a style) the theme's.

Every application has a logo from the start: :func:`monogram` draws the name's initials on the
theme's gradient until a logo is uploaded or generated.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, replace
from html import escape

from aifp.brand import signin, styles, themes
from aifp.brand.svg import EXTENSIONS

SVG = "image/svg+xml"
KIT_LOGO = "frontend/public/logo.svg"
MONOGRAM_FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif"


@dataclass(frozen=True, slots=True)
class Look:
    app_name: str
    tagline: str | None
    theme: themes.Theme
    theme_chosen: bool
    logo: bytes
    logo_media_type: str
    logo_kind: str  # monogram, upload or ai
    # The sign-in page's lines beside the form: the person's, else the product's main modules.
    highlights: tuple[str, ...] = ()
    customized: bool = False  # the person's own colours on top of the theme
    # The UI style the surfaces are made in; minimalism (the kit's own look) unless chosen.
    style: styles.Style = styles.BY_KEY[styles.DEFAULT_STYLE]
    style_chosen: bool = False
    fonts_chosen: bool = False  # the person picked a font pairing (it wins over the style's)
    # The sign-in pages: the illustration's motif and the product's modules (name, purpose).
    motif: str = signin.GENERIC
    modules: tuple[tuple[str, str], ...] = ()

    @property
    def logo_path(self) -> str:
        """Where the application serves its logo (``APP_LOGO`` in ``src/app/config.ts``)."""
        return f"/logo.{EXTENSIONS.get(self.logo_media_type, 'svg')}"


def initials(name: str) -> str:
    """One letter for a one-word name, the first and last words' letters otherwise."""
    words: list[str] = re.findall(r"[^\W_]+", name)
    if not words:
        return "A"
    letters = words[0][0] if len(words) == 1 else words[0][0] + words[-1][0]
    return letters.upper()


def monogram(name: str, theme: themes.Theme) -> str:
    """The default logo: the initials on the theme's deep brand colour (one solid colour, as a
    professional mark is), in the theme's corner radius."""
    letters = escape(initials(name))
    palette = theme.light
    radius = min(32, round(theme.radius * 1.4))
    size = 28 if len(letters) > 1 else 34
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" '
        f'aria-label="{escape(name)}">'
        f'<rect width="64" height="64" rx="{radius}" fill="{palette.hero_from}"/>'
        f'<text x="32" y="33" text-anchor="middle" dominant-baseline="central" '
        f'font-family="{MONOGRAM_FONT}" font-size="{size}" font-weight="700" '
        f'fill="{palette.on_hero}">{letters}</text>'
        "</svg>"
    )


def favicon(look: Look) -> str:
    """The browser tab's icon: the logo itself, a raster logo wrapped in an SVG."""
    if look.logo_media_type == SVG:
        return look.logo.decode("utf-8")
    encoded = base64.b64encode(look.logo).decode("ascii")
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<image href="data:{look.logo_media_type};base64,{encoded}" width="64" height="64" '
        'preserveAspectRatio="xMidYMid meet"/></svg>'
    )


def typography(look: Look) -> styles.Typography:
    """The application's fonts: the person's pairing (already in the customized theme), else
    the chosen style's, else the theme's."""
    theme = look.theme
    if look.style_chosen and not look.fonts_chosen:
        return look.style.typography
    return styles.Typography(theme.heading, theme.body)


def sign_in(look: Look) -> str:
    """``src/auth/brand.ts``: the style's sign-in layout, the motif, the value points and the
    preview's module names."""
    raw = [{"name": name, "purpose": purpose} for name, purpose in look.modules]
    return signin.brand_ts(
        look.style.auth_layout,
        look.motif,
        signin.points(look.highlights, raw),
        signin.modules(raw),
    )


REFERENCES_STYLE = (
    "/* UI style layer: empty. This application's look comes from the person's design\n"
    "   references (a Figma design or screenshots): the colours, fonts and radii are set in\n"
    "   theme.css and the shapes in the shared components, never here. */\n"
)


def apply(
    files: dict[str, bytes], look: Look, *, follows_references: bool = False
) -> dict[str, bytes]:
    """The kit's rendered files with the look's theme, style, fonts, sign-in design and logo.
    With design references, the platform's UI style layer stays empty (the references decide
    the surfaces) and the theme's fonts stand until the references' are set."""
    if follows_references:
        look = replace(look, style_chosen=False)
    out = dict(files)
    fonts = typography(look)
    theme = replace(look.theme, heading=fonts.heading, body=fonts.body)
    styled = look.style_chosen and not look.fonts_chosen
    out["frontend/src/styles/theme.css"] = themes.css(
        theme, mono=fonts.mono, accent=fonts.accent, mono_labels=fonts.mono_labels
    ).encode("utf-8")
    out[styles.STYLE_FILE] = (
        REFERENCES_STYLE if follows_references else styles.css(look.style)
    ).encode("utf-8")
    out["frontend/src/styles/fonts.ts"] = (
        themes.font_imports(theme, fonts.fonts(), f"the {look.style.name} style")
        if styled
        else themes.font_imports(theme)
    ).encode("utf-8")
    out[signin.BRAND_FILE] = sign_in(look).encode("utf-8")
    out.pop(KIT_LOGO, None)
    out[f"frontend/public{look.logo_path}"] = look.logo
    out["frontend/public/favicon.svg"] = favicon(look).encode("utf-8")
    package = out.get("frontend/package.json")
    if package is not None:
        data = json.loads(package)
        dependencies = {
            name: version
            for name, version in (data.get("dependencies") or {}).items()
            if not name.startswith(("@fontsource/", "@fontsource-variable/"))
        }
        dependencies.update(themes.font_packages(theme, fonts.fonts()))
        data["dependencies"] = dict(sorted(dependencies.items()))
        out["frontend/package.json"] = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    return out


__all__ = ["Look", "apply", "favicon", "initials", "monogram", "sign_in", "typography"]
