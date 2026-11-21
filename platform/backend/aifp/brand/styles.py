"""The UI style catalog: how the application's surfaces, type and motion look, on any theme.

A theme (:mod:`aifp.brand.themes`) decides colours and corners; a style decides what the
application is made of and how it speaks: flat hairline cards or frosted glass, soft extruded
shapes or thick ink borders, a precise grotesque or a soft serif, a quiet fade or a bouncy pop.
The two are independent, so any theme combines with any style: a style's CSS reads every colour
from the theme's tokens (``var(--color-*)``, ``var(--sidebar-*)``) and never names one of its own.

Each style is a signature, not a tweak:

- a typography pairing (:class:`Typography`, at most two self-hosted OFL families), which
  :mod:`aifp.brand.look` writes into ``theme.css`` and ``fonts.ts`` when the style is chosen
  (a person's own font pairing wins; a project that never chose a style keeps the theme's);
- a layer (:func:`css`, ``frontend/src/styles/style.css``, imported after the components) that
  restyles the kit's component tokens (``--card-*``, ``--control-*``, ``--button-*``,
  ``--overlay-*``...) and its signature tokens (``frontend/src/styles/signature.css``: the page
  background, label type, icon stroke, chart palette, page-load motion and hover feedback), plus
  the few rules only that style has (bento tiles, ink offsets, floating panels, the sign-in
  page's art);
- a sign-in layout (:data:`AUTH_LAYOUTS`) the kit's auth pages arrange themselves in.

A style never changes a size: control heights, padding, gaps and form alignment are the same in
every style (``tests/unit/test_brand_styles.py``). Text keeps the theme's colours (pairs that
are AA by the theme's own checks), interactive elements keep a visible boundary and focus ring
(:data:`GUARD`), and nothing moves for ``prefers-reduced-motion``. Liquid glass and spatial UI
can only be approximated in a browser; they say so (``approximate``) and stay cheap: blur on
panels only, never on lists, no SVG filters, no images, no animated backgrounds under glass.

:func:`preview_css` renders the same rules scoped under ``.ui-style-preview[data-style=<key>]``
and :func:`preview_base_css` the kit's own tokens and components scoped the same way, so the
platform's previews are drawn with exactly the CSS the application gets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from aifp.adapters import kits
from aifp.brand import themes
from aifp.brand.themes import Font


@dataclass(frozen=True, slots=True)
class Typography:
    """A style's type: headings, body text, and at most one more family between a monospaced
    face (``mono``: figures, labels, code) and a display accent (``accent``: an italic serif
    for heroes). Two families at most, all self-hosted from npm under the SIL Open Font
    Licence."""

    heading: Font
    body: Font
    mono: Font | None = None
    accent: Font | None = None
    mono_labels: bool = False  # eyebrows, table heads and stat labels in the mono face

    def fonts(self) -> list[Font]:
        out: list[Font] = []
        for font in (self.heading, self.body, self.mono, self.accent):
            if font is not None and font not in out:
                out.append(font)
        return out

    def describe(self) -> str:
        """``Space Grotesk for headings and text, JetBrains Mono for labels and figures``."""
        if self.heading == self.body:
            parts = [f"{self.heading.label} for headings and text"]
        else:
            parts = [f"{self.heading.label} for headings", f"{self.body.label} for text"]
        if self.mono is not None:
            parts.append(f"{self.mono.label} for labels and figures")
        if self.accent is not None:
            parts.append(f"{self.accent.label} italic as a display accent in heroes")
        return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class Style:
    key: str
    name: str
    summary: str  # one line: what it looks like
    suits: str  # what kind of product it suits
    typography: Typography
    auth_layout: str  # how the sign-in pages are arranged (AUTH_LAYOUTS)
    approximate: bool = False  # only approximated in a browser (no real refraction or depth)


# The sign-in layouts of the kit's auth pages (frontend/src/auth/AuthLayout.tsx).
AUTH_LAYOUTS: dict[str, str] = {
    "minimal": "the brand top left, the form high in a narrow column, line art and the value "
    "points beside it across a hairline",
    "bento": "tiles on one grid: a tall form tile, the headline on a brand-coloured tile, the "
    "illustration, the value points and a preview of the app's modules",
    "collage": "a floating form card beside a collage of the app's own screens (its modules as "
    "a mini dashboard) and the illustration, layered at different depths",
    "centered": "one card in the upper middle over a full-bleed backdrop, the illustration "
    "beside it and the value points as chips below",
    "split": "a brand panel with a large illustration, the headline and the value points; the "
    "form on the other half",
    "editorial": "a magazine spread: an oversized headline, numbered value points and a figure, "
    "with the form in a ruled column",
    "poster": "a colour-blocked poster with the app's name in display type, the headline in an "
    "italic serif and sticker-like value points; the form on a contrasting block",
}

STYLES: tuple[Style, ...] = (
    Style(
        "minimalism",
        "Minimalism",
        "Precise hairlines, white space and one accent colour on a monochrome page.",
        "Business software, admin tools and anything that should stay out of the way.",
        Typography(themes.GEIST, themes.GEIST, mono=themes.GEIST_MONO, mono_labels=True),
        "minimal",
    ),
    Style(
        "bento",
        "Bento Grid",
        "Rounded tiles of different sizes on one grid, with big numbers on brand-coloured tiles.",
        "Dashboards, home pages and products with many small summaries.",
        Typography(themes.OUTFIT, themes.FIGTREE),
        "bento",
    ),
    Style(
        "glassmorphism",
        "Glassmorphism",
        "Frosted, translucent panels with light edges, floating over a soft aurora.",
        "Modern consumer apps, media, AI assistants and landing-style dashboards.",
        Typography(themes.SORA, themes.DM_SANS),
        "collage",
    ),
    Style(
        "neumorphism",
        "Neumorphism",
        "Soft extruded and pressed-in shapes lit from the top left, on one calm plane.",
        "Calm personal tools, smart-home and wellness apps with few controls.",
        Typography(themes.LEXEND, themes.LEXEND),
        "centered",
    ),
    Style(
        "claymorphism",
        "Claymorphism",
        "Puffy clay tiles with inner light, pastel colour and a bouncy, playful feel.",
        "Friendly products: education, kids, games, community and onboarding.",
        Typography(themes.BALOO, themes.NUNITO),
        "split",
    ),
    Style(
        "brutalism",
        "Brutalism",
        "A raw grid, thick ink borders, hard offset shadows, mono labels and loud type.",
        "Creative studios, portfolios, developer tools and bold brands.",
        Typography(
            themes.SPACE_GROTESK, themes.SPACE_GROTESK, mono=themes.JETBRAINS_MONO, mono_labels=True
        ),
        "editorial",
    ),
    Style(
        "skeuomorphism",
        "Skeuomorphism",
        "Tactile materials: paper cards on linen, bevelled buttons, stitched panels, a serif.",
        "Familiar, tactile tools: finance desks, music, notes and older audiences.",
        Typography(themes.FRAUNCES, themes.SOURCE_SANS),
        "split",
    ),
    Style(
        "maximalism",
        "Maximalism",
        "Bold colour blocks, layered patterns, offset accents and oversized display type.",
        "Fashion, events, entertainment, marketing and brands that want to be loud.",
        Typography(themes.BRICOLAGE, themes.BRICOLAGE, accent=themes.INSTRUMENT_SERIF),
        "poster",
    ),
    Style(
        "liquid-glass",
        "Liquid glass",
        "Glossy glass with specular edges over a vivid wallpaper, and pill-shaped controls.",
        "Premium consumer apps and showcases that want an Apple-like feel.",
        Typography(themes.INTER_TIGHT, themes.INTER),
        "centered",
        approximate=True,
    ),
    Style(
        "spatial",
        "Spatial UI",
        "Floating panels at different depths with volumetric shadows and gentle tilt.",
        "Immersive products, media hubs and command centres with layered content.",
        Typography(themes.MANROPE, themes.MANROPE),
        "collage",
        approximate=True,
    ),
)

BY_KEY = {style.key: style for style in STYLES}
DEFAULT_STYLE = "minimalism"
STYLE_FILE = "frontend/src/styles/style.css"
PREVIEW_SCOPE = ".ui-style-preview"
TOKENS_SCOPE = ".ui-style-tokens"
GUIDES = Path(__file__).resolve().parents[3] / "playbooks" / "standards" / "styles"


def get(key: str | None) -> Style:
    """The style called ``key``; minimalism (the kit's own look) for an unknown or missing key."""
    return BY_KEY.get(key or "", BY_KEY[DEFAULT_STYLE])


# ---------------------------------------------------------------- the style layers
# Each layer first restyles tokens on :root: the kit's component tokens (--card-*, --control-*,
# --button-*, --overlay-*, --page-bg...: the top of components.css), so every component, new
# ones included, takes the style, and its signature tokens (signature.css: --font-label,
# --icon-stroke, --chart-*, --enter-*, --ill-*...). Then the rules only that style has. Never a
# height, padding, gap or font size of a control or a form: alignment is the same in every
# style. Colours come only from the theme's tokens (directly or mixed with transparency, black
# or white light and shade); light first, then dark.

_LAYERS: dict[str, str] = {
    "minimalism": """
:root {
  --page-bg: var(--color-surface);
  --divider: var(--color-border);
  --heading-weight: var(--weight-semibold);
  --heading-tracking: -0.025em;
  --display-weight: var(--weight-semibold);
  --display-tracking: -0.045em;
  --label-case: uppercase;
  --label-tracking: 0.08em;
  --card-border: var(--color-border);
  --card-radius: var(--radius);
  --card-shadow: none;
  --card-hover-border: var(--color-border-strong);
  --control-radius: var(--radius-sm);
  --button-weight: var(--weight-medium);
  --overlay-radius: var(--radius-lg);
  --overlay-shadow: 0 1px 2px rgba(0, 0, 0, 0.04), 0 24px 56px -16px rgba(0, 0, 0, 0.2);
  --menu-shadow: 0 1px 2px rgba(0, 0, 0, 0.04), 0 12px 32px -12px rgba(0, 0, 0, 0.18);
  --table-head-bg: transparent;
  --badge-radius: var(--radius-sm);
  --icon-tile-radius: var(--radius-sm);
  --topbar-bg: var(--color-surface);
  --icon-stroke: 1.5;
  --enter-from: translateY(4px);
  --enter-duration: 360ms;
  --enter-stagger: 40ms;
  --chart-1: var(--color-primary);
  --chart-2: color-mix(in srgb, var(--color-text) 72%, var(--color-surface));
  --chart-3: color-mix(in srgb, var(--color-primary) 45%, var(--color-surface));
  --chart-4: color-mix(in srgb, var(--color-text) 38%, var(--color-surface));
  --chart-5: color-mix(in srgb, var(--color-primary) 22%, var(--color-surface));
  --chart-6: color-mix(in srgb, var(--color-text) 18%, var(--color-surface));
  --ill-soft: transparent;
  --ill-paper: var(--color-surface);
  --ill-b: var(--color-surface-2);
  --ill-stroke: var(--color-text);
  --ill-stroke-width: 1.25px;
  /* The pickers, lists, chips, calendars and drop zones */
  --option-radius: var(--radius-sm);
  --chip-radius: var(--radius-sm);
  --chip-bg: transparent;
  --calendar-day-radius: var(--radius-sm);
  --dropzone-bg: transparent;
  --dropzone-border-width: 1px;
  --segmented-thumb-shadow: 0 0 0 1px var(--color-border-strong);
}
:root[data-theme='dark'] {
  --page-bg: var(--color-bg);
  --card-bg: var(--color-bg);
  --topbar-bg: var(--color-bg);
  --overlay-shadow: 0 0 0 1px rgba(255, 255, 255, 0.06), 0 24px 56px -16px rgba(0, 0, 0, 0.7);
  --ill-paper: var(--color-bg);
}
.page-header {
  padding-bottom: var(--space-5);
  border-bottom: 1px solid var(--divider);
}
.stat-icon {
  background: transparent;
  border: 1px solid var(--color-border);
}
.stat-label {
  font-size: var(--text-xs);
  text-transform: var(--label-case);
  letter-spacing: var(--label-tracking);
}
.stat-value {
  font-family: var(--font-label);
  font-weight: var(--weight-medium);
  letter-spacing: -0.03em;
}
.badge {
  background: transparent;
  box-shadow: inset 0 0 0 1px color-mix(in srgb, currentColor 40%, transparent);
}
.nav-link-active,
.nav-link-active:hover {
  background: transparent;
  box-shadow: inset 2px 0 0 var(--sidebar-active-text);
}
.table th {
  border-bottom: 1px solid var(--divider);
}
.auth-art {
  color: var(--color-primary);
}
""",
    "bento": """
:root {
  --page-bg: color-mix(in srgb, var(--color-text) 5%, var(--color-bg));
  --heading-weight: var(--weight-bold);
  --heading-tracking: -0.02em;
  --display-weight: var(--weight-bold);
  --display-tracking: -0.035em;
  --label-case: none;
  --label-tracking: 0;
  --card-border: color-mix(in srgb, var(--color-text) 7%, transparent);
  --card-radius: calc(var(--radius-lg) + 12px);
  --card-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 1px 1px rgba(16, 24, 40, 0.03);
  --card-hover-shadow: 0 2px 4px rgba(16, 24, 40, 0.05), 0 18px 36px -14px rgba(16, 24, 40, 0.2);
  --hover-lift: 3px;
  --overlay-radius: calc(var(--radius-lg) + 12px);
  --control-radius: calc(var(--radius) + 4px);
  --icon-tile-radius: calc(var(--radius) + 6px);
  --table-head-bg: transparent;
  --badge-radius: var(--radius-sm);
  --nav-radius: calc(var(--radius) + 4px);
  --topbar-bg: color-mix(in srgb, var(--color-text) 5%, var(--color-bg));
  --topbar-border: transparent;
  --icon-stroke: 1.75;
  --enter-from: scale(0.96);
  --enter-duration: 520ms;
  --enter-ease: cubic-bezier(0.34, 1.32, 0.64, 1);
  --enter-stagger: 55ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: color-mix(in srgb, var(--color-primary) 55%, var(--color-accent));
  --chart-4: color-mix(in srgb, var(--color-primary) 35%, var(--color-surface));
  --chart-5: color-mix(in srgb, var(--color-accent) 40%, var(--color-surface));
  --chart-6: var(--color-warning);
  /* The pickers, lists, chips, calendars and drop zones */
  --option-radius: var(--radius);
  --chip-radius: var(--radius-sm);
  --calendar-day-radius: var(--radius);
  --segmented-radius: calc(var(--radius) + 4px);
  --dropzone-bg: var(--color-surface);
  --dropzone-border: color-mix(in srgb, var(--color-text) 18%, transparent);
}
:root[data-theme='dark'] {
  --page-bg: var(--color-bg);
  --topbar-bg: var(--color-bg);
  --card-border: color-mix(in srgb, var(--color-text) 9%, transparent);
  --card-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
  --card-hover-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 18px 36px -14px rgba(0, 0, 0, 0.6);
}
.sidebar {
  border-right-color: transparent;
}
.card-header {
  border-bottom-color: transparent;
}
.card-title {
  letter-spacing: -0.01em;
}
.stat-card {
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
  min-height: 148px;
}
.stat-value {
  font-family: var(--font-display);
  font-size: var(--text-3xl);
  letter-spacing: -0.035em;
  line-height: 1;
}
.grid-stats {
  grid-template-columns: repeat(auto-fit, minmax(min(200px, 100%), 1fr));
}
.grid-stats > .stat-card:first-child {
  background: var(--color-primary);
  color: var(--color-on-primary);
  border-color: transparent;
}
.grid-stats > .stat-card:first-child .stat-label,
.grid-stats > .stat-card:first-child .stat-hint,
.grid-stats > .stat-card:first-child .stat-icon {
  color: var(--color-on-primary);
}
.grid-stats > .stat-card:first-child .stat-icon {
  background: color-mix(in srgb, var(--color-on-primary) 16%, transparent);
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow:
    0 1px 2px rgba(16, 24, 40, 0.08),
    inset 0 0 0 1px color-mix(in srgb, var(--sidebar-active-text) 16%, transparent);
}
.table th {
  border-bottom: 1px solid var(--divider);
}
.bento-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  grid-auto-rows: minmax(148px, auto);
  grid-auto-flow: dense;
  gap: var(--space-4);
  margin-bottom: var(--space-5);
}
.bento-grid > .card {
  margin-bottom: 0;
}
.bento-wide {
  grid-column: span 2;
}
.bento-tall {
  grid-row: span 2;
}
.bento-hero {
  grid-column: span 2;
  grid-row: span 2;
}
@media (min-width: 768px) {
  .grid-stats > .stat-card:first-child {
    grid-column: span 2;
  }
}
@media (max-width: 1023px) {
  .bento-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 639px) {
  .bento-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .bento-wide,
  .bento-hero {
    grid-column: auto;
  }
  .bento-tall,
  .bento-hero {
    grid-row: auto;
  }
}
""",
    "glassmorphism": """
:root {
  --page-bg:
    radial-gradient(
      44% 56% at 10% 6%,
      color-mix(in srgb, var(--color-primary) 48%, transparent) 0,
      transparent 70%
    ),
    radial-gradient(
      40% 50% at 92% 12%,
      color-mix(in srgb, var(--color-accent) 40%, transparent) 0,
      transparent 70%
    ),
    radial-gradient(
      46% 46% at 62% 58%,
      color-mix(in srgb, var(--color-accent) 22%, transparent) 0,
      transparent 70%
    ),
    color-mix(in srgb, var(--color-primary) 6%, var(--color-bg));
  --sidebar-bg: color-mix(in srgb, var(--color-surface) 52%, transparent);
  --sidebar-border: rgba(255, 255, 255, 0.6);
  --sidebar-text: var(--color-text-muted);
  --sidebar-text-strong: var(--color-text);
  --sidebar-section: var(--color-text-muted);
  --sidebar-hover-bg: color-mix(in srgb, var(--color-surface) 62%, transparent);
  --sidebar-active-bg: color-mix(in srgb, var(--color-surface) 88%, transparent);
  --sidebar-active-text: var(--color-primary);
  --heading-tracking: -0.02em;
  --display-tracking: -0.035em;
  --label-case: none;
  --label-tracking: 0;
  --card-bg: color-mix(in srgb, var(--color-surface) 64%, transparent);
  --card-border: rgba(255, 255, 255, 0.62);
  --card-radius: calc(var(--radius-lg) + 8px);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.75),
    0 1px 2px rgba(15, 23, 42, 0.04),
    0 12px 40px -8px rgba(15, 23, 42, 0.14);
  --card-hover-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.85),
    0 20px 48px -12px rgba(15, 23, 42, 0.22);
  --card-blur: blur(20px) saturate(160%);
  --hover-lift: 2px;
  --overlay-bg: color-mix(in srgb, var(--color-surface) 82%, transparent);
  --overlay-border: rgba(255, 255, 255, 0.6);
  --overlay-radius: calc(var(--radius-lg) + 8px);
  --overlay-blur: blur(24px) saturate(160%);
  --topbar-bg: color-mix(in srgb, var(--color-surface) 58%, transparent);
  --topbar-border: rgba(255, 255, 255, 0.5);
  --topbar-blur: blur(20px) saturate(160%);
  --sidebar-blur: blur(20px) saturate(160%);
  --control-bg: color-mix(in srgb, var(--color-surface) 80%, transparent);
  --button-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.35),
    0 8px 20px -10px color-mix(in srgb, var(--color-primary) 70%, transparent);
  --button-secondary-bg: color-mix(in srgb, var(--color-surface) 60%, transparent);
  --table-head-bg: color-mix(in srgb, var(--color-surface) 42%, transparent);
  --table-row-hover: color-mix(in srgb, var(--color-surface) 56%, transparent);
  --divider: color-mix(in srgb, var(--color-text) 10%, transparent);
  --badge-radius: var(--radius-full);
  --icon-tile-radius: calc(var(--radius) + 6px);
  --color-backdrop: rgba(10, 12, 20, 0.3);
  --icon-stroke: 1.75;
  --enter-from: translateY(12px) scale(0.985);
  --enter-duration: 640ms;
  --enter-ease: cubic-bezier(0.16, 1, 0.3, 1);
  --enter-stagger: 70ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: color-mix(in srgb, var(--color-primary) 50%, var(--color-accent));
  --chart-4: color-mix(in srgb, var(--color-primary) 40%, var(--color-surface));
  --chart-5: color-mix(in srgb, var(--color-accent) 45%, var(--color-surface));
  --chart-6: var(--color-success);
  --chart-area-opacity: 0.3;
  --ill-a: color-mix(in srgb, var(--color-primary) 88%, transparent);
  --ill-b: color-mix(in srgb, var(--color-accent) 80%, transparent);
  --ill-soft: color-mix(in srgb, var(--color-surface) 55%, transparent);
  --ill-paper: color-mix(in srgb, var(--color-surface) 85%, transparent);
  /* The pickers, lists, chips, calendars and drop zones */
  --option-active-bg: color-mix(in srgb, var(--color-primary) 8%, transparent);
  --chip-bg: color-mix(in srgb, var(--color-surface) 60%, transparent);
  --chip-radius: var(--radius-full);
  --calendar-day-radius: var(--radius-full);
  --segmented-bg: color-mix(in srgb, var(--color-surface) 40%, transparent);
  --segmented-thumb-bg: color-mix(in srgb, var(--color-surface) 88%, transparent);
  --segmented-thumb-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.8),
    0 4px 12px -4px rgba(15, 23, 42, 0.2);
  --dropzone-bg: color-mix(in srgb, var(--color-surface) 45%, transparent);
  --dropzone-border: rgba(255, 255, 255, 0.8);
  --file-chip-bg: color-mix(in srgb, var(--color-surface) 70%, transparent);
}
:root[data-theme='dark'] {
  --sidebar-bg: color-mix(in srgb, var(--color-surface) 52%, transparent);
  --sidebar-border: rgba(255, 255, 255, 0.08);
  --sidebar-text: var(--color-text-muted);
  --sidebar-text-strong: var(--color-text);
  --sidebar-section: var(--color-text-muted);
  --sidebar-hover-bg: color-mix(in srgb, var(--color-surface) 62%, transparent);
  --sidebar-active-bg: color-mix(in srgb, var(--color-surface) 92%, transparent);
  --sidebar-active-text: var(--color-primary);
  --page-bg:
    radial-gradient(
      44% 56% at 10% 6%,
      color-mix(in srgb, var(--color-primary) 30%, transparent) 0,
      transparent 70%
    ),
    radial-gradient(
      40% 50% at 92% 12%,
      color-mix(in srgb, var(--color-accent) 24%, transparent) 0,
      transparent 70%
    ),
    radial-gradient(
      46% 46% at 62% 58%,
      color-mix(in srgb, var(--color-accent) 16%, transparent) 0,
      transparent 70%
    ),
    var(--color-bg);
  --card-bg: color-mix(in srgb, var(--color-surface) 56%, transparent);
  --card-border: rgba(255, 255, 255, 0.1);
  --card-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 12px 40px -8px rgba(0, 0, 0, 0.5);
  --card-hover-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.12),
    0 20px 48px -12px rgba(0, 0, 0, 0.6);
  --overlay-border: rgba(255, 255, 255, 0.12);
  --topbar-border: rgba(255, 255, 255, 0.08);
  --dropzone-border: rgba(255, 255, 255, 0.2);
  --segmented-thumb-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.1),
    0 4px 12px -4px rgba(0, 0, 0, 0.5);
}
body {
  background-attachment: fixed;
}
.sidebar {
  border-right-color: var(--sidebar-border);
  box-shadow: inset -1px 0 0 rgba(255, 255, 255, 0.35), 8px 0 32px -16px rgba(15, 23, 42, 0.18);
}
.stat-card {
  background:
    radial-gradient(
      120% 90% at 0% 0%,
      color-mix(in srgb, var(--color-primary) 18%, transparent),
      transparent 62%
    ),
    var(--card-bg);
}
.grid-stats > .stat-card:nth-child(2n) {
  background:
    radial-gradient(
      120% 90% at 0% 0%,
      color-mix(in srgb, var(--color-accent) 18%, transparent),
      transparent 62%
    ),
    var(--card-bg);
}
.badge,
.stat-icon {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.5),
    inset 0 0 0 1px color-mix(in srgb, currentColor 18%, transparent);
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.25);
}
:root[data-theme='dark'] .sidebar {
  border-right-color: rgba(255, 255, 255, 0.06);
}
.auth[data-layout='collage'] .mini-window {
  background: color-mix(in srgb, var(--color-surface) 55%, transparent);
  border-color: rgba(255, 255, 255, 0.7);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.8), 0 30px 60px -20px rgba(15, 23, 42, 0.3);
}
.auth[data-layout='collage'] .mini-main {
  background: transparent;
}
.auth[data-layout='collage'] .mini-side {
  background: color-mix(in srgb, var(--sidebar-bg) 88%, transparent);
}
:root[data-theme='dark'] .auth[data-layout='collage'] .mini-window {
  border-color: rgba(255, 255, 255, 0.12);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 30px 60px -20px rgba(0, 0, 0, 0.6);
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  :root {
    --card-bg: color-mix(in srgb, var(--color-surface) 96%, transparent);
    --overlay-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
  }
  :root {
    --sidebar-bg: var(--color-surface);
  }
}
@media (prefers-reduced-transparency: reduce) {
  :root {
    --card-bg: var(--color-surface);
    --overlay-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
    --control-bg: var(--color-surface);
    --button-secondary-bg: var(--color-surface);
    --card-blur: none;
    --overlay-blur: none;
    --topbar-blur: none;
    --sidebar-blur: none;
    --sidebar-bg: var(--color-surface);
  }
}
""",
    "neumorphism": """
:root {
  --neu-plane: color-mix(in srgb, var(--color-text) 4%, var(--color-bg));
  --neu-shade: color-mix(in srgb, var(--color-text) 22%, transparent);
  --neu-light: rgba(255, 255, 255, 0.95);
  --page-bg: var(--neu-plane);
  --divider: color-mix(in srgb, var(--color-text) 8%, transparent);
  --label-case: none;
  --label-tracking: 0.01em;
  --sidebar-bg: var(--neu-plane);
  --sidebar-border: transparent;
  --sidebar-text: var(--color-text-muted);
  --sidebar-text-strong: var(--color-text);
  --sidebar-section: var(--color-text-muted);
  --sidebar-hover-bg: var(--neu-plane);
  --sidebar-active-bg: var(--neu-plane);
  --sidebar-active-text: var(--color-primary);
  --card-bg: var(--neu-plane);
  --card-border: transparent;
  --card-radius: calc(var(--radius-lg) + 10px);
  --card-shadow: 9px 9px 20px var(--neu-shade), -9px -9px 20px var(--neu-light);
  --card-hover-shadow: 13px 13px 28px var(--neu-shade), -11px -11px 26px var(--neu-light);
  --control-bg: var(--neu-plane);
  --control-radius: calc(var(--radius) + 6px);
  --control-shadow: inset 3px 3px 7px var(--neu-shade), inset -3px -3px 7px var(--neu-light);
  --button-shadow: 5px 5px 12px var(--neu-shade), -5px -5px 12px var(--neu-light);
  --button-shadow-hover: 7px 7px 16px var(--neu-shade), -7px -7px 16px var(--neu-light);
  --button-shadow-active: inset 4px 4px 9px var(--neu-shade), inset -4px -4px 9px var(--neu-light);
  --button-secondary-bg: var(--neu-plane);
  --button-secondary-bg-hover: var(--neu-plane);
  --press-scale: 0.99;
  --overlay-bg: var(--neu-plane);
  --overlay-border: transparent;
  --overlay-radius: calc(var(--radius-lg) + 10px);
  --overlay-shadow: 16px 16px 36px var(--neu-shade), -12px -12px 30px var(--neu-light);
  --menu-shadow: 8px 8px 20px var(--neu-shade), -6px -6px 16px var(--neu-light);
  --topbar-bg: var(--neu-plane);
  --topbar-border: transparent;
  --table-head-bg: transparent;
  --badge-radius: var(--radius-full);
  --icon-tile-radius: 50%;
  --nav-radius: calc(var(--radius) + 6px);
  --icon-stroke: 1.75;
  --enter-from: scale(0.97);
  --enter-duration: 560ms;
  --enter-ease: cubic-bezier(0.22, 1, 0.36, 1);
  --enter-stagger: 60ms;
  --chart-1: var(--color-primary);
  --chart-2: color-mix(in srgb, var(--color-primary) 55%, var(--neu-plane));
  --chart-3: var(--color-accent);
  --chart-4: color-mix(in srgb, var(--color-accent) 50%, var(--neu-plane));
  --chart-5: color-mix(in srgb, var(--color-text) 40%, var(--neu-plane));
  --chart-6: color-mix(in srgb, var(--color-primary) 25%, var(--neu-plane));
  --ill-paper: var(--neu-plane);
  --ill-soft: var(--neu-plane);
  /* The pickers, lists, chips, calendars and drop zones */
  --option-radius: calc(var(--radius) + 4px);
  --option-active-bg: color-mix(in srgb, var(--color-text) 5%, var(--neu-plane));
  --chip-bg: var(--neu-plane);
  --chip-radius: var(--radius-full);
  --calendar-day-radius: var(--radius-full);
  --segmented-bg: var(--neu-plane);
  --segmented-radius: var(--radius-full);
  --segmented-thumb-bg: var(--neu-plane);
  --segmented-thumb-shadow: 3px 3px 7px var(--neu-shade), -3px -3px 7px var(--neu-light);
  --dropzone-bg: var(--neu-plane);
  --dropzone-border: color-mix(in srgb, var(--color-text) 28%, transparent);
  --file-chip-bg: var(--neu-plane);
  --progress-track: var(--neu-plane);
}
:root[data-theme='dark'] {
  --neu-plane: var(--color-bg);
  --neu-shade: rgba(0, 0, 0, 0.55);
  --neu-light: rgba(255, 255, 255, 0.05);
  --sidebar-bg: var(--neu-plane);
  --sidebar-border: transparent;
  --sidebar-text: var(--color-text-muted);
  --sidebar-text-strong: var(--color-text);
  --sidebar-section: var(--color-text-muted);
  --sidebar-hover-bg: var(--neu-plane);
  --sidebar-active-bg: var(--neu-plane);
  --sidebar-active-text: var(--color-primary);
}
.card-header,
.tabs {
  border-bottom-color: transparent;
}
.page-header {
  padding: var(--space-5) var(--space-6);
  border-radius: var(--card-radius);
  box-shadow: inset 6px 6px 14px var(--neu-shade), inset -6px -6px 14px var(--neu-light);
}
.stat-card {
  flex-direction: column;
  align-items: center;
  gap: var(--space-3);
  text-align: center;
}
.stat-icon {
  width: 56px;
  height: 56px;
}
.stat-value {
  font-size: var(--text-2xl);
}
@media (min-width: 1024px) {
  .sidebar {
    top: var(--space-4);
    height: calc(100vh - 2 * var(--space-4));
    margin: var(--space-4) 0 var(--space-4) var(--space-4);
    border-radius: var(--card-radius);
    box-shadow: 9px 9px 20px var(--neu-shade), -9px -9px 20px var(--neu-light);
  }
}
.stat-icon,
.empty-icon {
  background: var(--neu-plane);
  box-shadow: 5px 5px 12px var(--neu-shade), -5px -5px 12px var(--neu-light);
}
.badge {
  box-shadow: inset 2px 2px 4px var(--neu-shade), inset -2px -2px 4px var(--neu-light);
}
.nav-link:hover {
  box-shadow: 4px 4px 10px var(--neu-shade), -4px -4px 10px var(--neu-light);
}
.nav-link-active,
.nav-link-active:hover,
.tab-active {
  box-shadow: inset 3px 3px 7px var(--neu-shade), inset -3px -3px 7px var(--neu-light);
}
.user-button {
  border-color: transparent;
  background: var(--neu-plane);
  box-shadow: 4px 4px 10px var(--neu-shade), -4px -4px 10px var(--neu-light);
}
.auth-art {
  aspect-ratio: 1;
  padding: 12%;
  border-radius: 50%;
  box-shadow:
    inset 8px 8px 18px var(--neu-shade),
    inset -8px -8px 18px var(--neu-light),
    14px 14px 30px var(--neu-shade),
    -14px -14px 30px var(--neu-light);
}
.auth-point {
  border-radius: var(--radius-full);
  box-shadow: inset 3px 3px 7px var(--neu-shade), inset -3px -3px 7px var(--neu-light);
}
""",
    "claymorphism": """
:root {
  --page-bg:
    radial-gradient(
      30% 40% at 4% 8%,
      color-mix(in srgb, var(--color-accent) 18%, transparent) 0,
      transparent 70%
    ),
    radial-gradient(
      34% 44% at 98% 2%,
      color-mix(in srgb, var(--color-primary) 20%, transparent) 0,
      transparent 70%
    ),
    color-mix(in srgb, var(--color-primary-soft) 60%, var(--color-bg));
  --heading-weight: var(--weight-bold);
  --heading-tracking: -0.01em;
  --display-weight: 800;
  --display-tracking: -0.02em;
  --label-case: none;
  --label-tracking: 0;
  --card-border: transparent;
  --card-radius: calc(var(--radius-lg) + 16px);
  --card-shadow:
    0 18px 36px -18px color-mix(in srgb, var(--color-primary) 40%, transparent),
    0 4px 10px -4px color-mix(in srgb, var(--color-primary) 14%, transparent),
    inset -6px -6px 14px color-mix(in srgb, var(--color-primary) 9%, transparent),
    inset 6px 6px 14px rgba(255, 255, 255, 0.85);
  --card-hover-shadow:
    0 26px 44px -18px color-mix(in srgb, var(--color-primary) 46%, transparent),
    inset -6px -6px 14px color-mix(in srgb, var(--color-primary) 9%, transparent),
    inset 6px 6px 14px rgba(255, 255, 255, 0.85);
  --hover-lift: 4px;
  --control-radius: calc(var(--radius) + 8px);
  --button-radius: var(--radius-full);
  --choice-radius: calc(var(--radius-sm) + 3px);
  --control-shadow: inset 3px 4px 8px rgba(15, 23, 42, 0.07);
  --button-weight: var(--weight-bold);
  --button-shadow:
    0 8px 16px -8px color-mix(in srgb, var(--color-primary) 55%, transparent),
    inset 0 -4px 0 rgba(0, 0, 0, 0.14),
    inset 0 2px 0 rgba(255, 255, 255, 0.3);
  --button-shadow-active: inset 0 3px 6px rgba(0, 0, 0, 0.2);
  --button-lift: 2px;
  --press-scale: 0.95;
  --overlay-radius: calc(var(--radius-lg) + 16px);
  --overlay-border: transparent;
  --overlay-shadow:
    0 30px 60px -20px rgba(15, 23, 42, 0.42),
    inset 6px 6px 14px rgba(255, 255, 255, 0.7),
    inset -6px -6px 14px color-mix(in srgb, var(--color-primary) 8%, transparent);
  --menu-shadow:
    0 16px 32px -12px rgba(15, 23, 42, 0.3),
    inset 3px 3px 8px rgba(255, 255, 255, 0.7);
  --icon-tile-radius: 38%;
  --table-head-bg: color-mix(in srgb, var(--color-primary-soft) 70%, var(--color-surface));
  --badge-radius: var(--radius-full);
  --nav-radius: var(--radius-full);
  --topbar-bg: color-mix(in srgb, var(--color-primary-soft) 60%, var(--color-bg));
  --topbar-border: transparent;
  --icon-stroke: 2.25;
  --enter-from: translateY(18px) scale(0.94);
  --enter-duration: 640ms;
  --enter-ease: cubic-bezier(0.34, 1.56, 0.64, 1);
  --enter-stagger: 70ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: var(--color-warning);
  --chart-4: var(--color-success);
  --chart-5: color-mix(in srgb, var(--color-primary) 45%, var(--color-surface));
  --chart-6: var(--color-info);
  --ill-soft: color-mix(in srgb, var(--color-primary) 14%, var(--color-surface));
  /* The pickers, lists, chips, calendars and drop zones */
  --option-radius: calc(var(--radius) + 6px);
  --chip-radius: var(--radius-full);
  --chip-bg: color-mix(in srgb, var(--color-primary) 12%, var(--color-surface));
  --calendar-day-radius: var(--radius-full);
  --segmented-radius: var(--radius-full);
  --segmented-thumb-shadow:
    0 6px 12px -6px color-mix(in srgb, var(--color-primary) 45%, transparent),
    inset 0 2px 0 rgba(255, 255, 255, 0.6);
  --dropzone-bg: color-mix(in srgb, var(--color-primary-soft) 70%, var(--color-surface));
  --dropzone-border: color-mix(in srgb, var(--color-primary) 40%, transparent);
  --dropzone-radius: calc(var(--radius-lg) + 16px);
}
:root[data-theme='dark'] {
  --page-bg:
    radial-gradient(
      30% 40% at 4% 8%,
      color-mix(in srgb, var(--color-accent) 12%, transparent) 0,
      transparent 70%
    ),
    radial-gradient(
      34% 44% at 98% 2%,
      color-mix(in srgb, var(--color-primary) 14%, transparent) 0,
      transparent 70%
    ),
    color-mix(in srgb, var(--color-primary-soft) 30%, var(--color-bg));
  --topbar-bg: color-mix(in srgb, var(--color-primary-soft) 30%, var(--color-bg));
  --card-shadow:
    0 18px 36px -18px rgba(0, 0, 0, 0.7),
    inset -6px -6px 14px rgba(0, 0, 0, 0.28),
    inset 6px 6px 14px rgba(255, 255, 255, 0.06);
  --card-hover-shadow:
    0 26px 44px -18px rgba(0, 0, 0, 0.8),
    inset -6px -6px 14px rgba(0, 0, 0, 0.28),
    inset 6px 6px 14px rgba(255, 255, 255, 0.06);
  --control-shadow: inset 3px 4px 8px rgba(0, 0, 0, 0.35);
  --button-shadow:
    0 8px 16px -8px rgba(0, 0, 0, 0.6),
    inset 0 -4px 0 rgba(0, 0, 0, 0.22),
    inset 0 2px 0 rgba(255, 255, 255, 0.22);
  --overlay-shadow:
    0 30px 60px -20px rgba(0, 0, 0, 0.75),
    inset 6px 6px 14px rgba(255, 255, 255, 0.05);
  --menu-shadow: 0 16px 32px -12px rgba(0, 0, 0, 0.6), inset 3px 3px 8px rgba(255, 255, 255, 0.05);
  --ill-soft: color-mix(in srgb, var(--color-primary) 22%, var(--color-surface));
  --segmented-thumb-shadow:
    0 6px 12px -6px rgba(0, 0, 0, 0.6),
    inset 0 2px 0 rgba(255, 255, 255, 0.1);
}
.card-header {
  border-bottom-color: transparent;
}
.stat-icon,
.empty-icon {
  box-shadow: inset -3px -3px 6px rgba(0, 0, 0, 0.08), inset 3px 3px 6px rgba(255, 255, 255, 0.7);
}
.stat-icon-primary {
  background: var(--color-primary);
  color: var(--color-on-primary);
  box-shadow:
    inset -4px -4px 8px rgba(0, 0, 0, 0.2),
    inset 4px 4px 8px rgba(255, 255, 255, 0.3),
    0 10px 18px -10px color-mix(in srgb, var(--color-primary) 70%, transparent);
}
.grid-stats > .stat-card:nth-child(4n + 1) {
  background: color-mix(in srgb, var(--color-primary) 10%, var(--color-surface));
}
.grid-stats > .stat-card:nth-child(4n + 2) {
  background: color-mix(in srgb, var(--color-accent) 12%, var(--color-surface));
}
.grid-stats > .stat-card:nth-child(4n + 3) {
  background: color-mix(in srgb, var(--color-warning) 12%, var(--color-surface));
}
.grid-stats > .stat-card:nth-child(4n + 4) {
  background: color-mix(in srgb, var(--color-success) 12%, var(--color-surface));
}
.grid-stats .stat-label {
  color: var(--color-text);
}
.stat-value {
  font-family: var(--font-display);
  font-size: var(--text-2xl);
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow:
    inset 0 -3px 0 rgba(0, 0, 0, 0.12),
    inset 0 2px 0 rgba(255, 255, 255, 0.25),
    0 6px 12px -8px rgba(15, 23, 42, 0.4);
}
.badge {
  font-weight: var(--weight-bold);
  box-shadow: inset 0 -2px 0 rgba(0, 0, 0, 0.08), inset 0 1px 0 rgba(255, 255, 255, 0.6);
}
.auth-art svg {
  filter: drop-shadow(0 14px 18px color-mix(in srgb, var(--color-primary) 30%, transparent));
}
.auth[data-layout='split'] .auth-backdrop {
  overflow: hidden;
  background: color-mix(in srgb, var(--color-primary) 16%, var(--color-surface));
  box-shadow:
    inset -10px -10px 24px color-mix(in srgb, var(--color-primary) 14%, transparent),
    inset 10px 10px 24px rgba(255, 255, 255, 0.6);
}
.auth[data-layout='split'] .auth-backdrop::before,
.auth[data-layout='split'] .auth-backdrop::after {
  content: '';
  position: absolute;
  inset: auto -40px -44px auto;
  width: 180px;
  height: 180px;
  border-radius: 50%;
  background: var(--color-accent);
  box-shadow:
    inset -18px -18px 36px rgba(0, 0, 0, 0.2),
    inset 18px 18px 36px rgba(255, 255, 255, 0.4);
  mask-image: none;
}
.auth[data-layout='split'] .auth-backdrop::after {
  inset: 16% -28px auto auto;
  width: 96px;
  height: 96px;
  background: var(--color-primary);
}
.auth[data-layout='split'] .auth-brandbar,
.auth[data-layout='split'] .auth-intro,
.auth[data-layout='split'] .auth-points,
.auth[data-layout='split'] .auth-point-text span {
  color: var(--color-text);
}
.auth[data-layout='split'] .auth-foot {
  color: var(--color-text-muted);
}
.auth[data-layout='split'] .auth-point-mark {
  background: var(--color-primary);
  color: var(--color-on-primary);
}
.auth[data-layout='split'] .auth-art {
  rotate: 0deg;
  border-radius: calc(var(--radius-lg) + 20px);
  box-shadow: var(--card-shadow);
}
:root[data-theme='dark'] .auth[data-layout='split'] .auth-backdrop {
  box-shadow:
    inset -10px -10px 24px rgba(0, 0, 0, 0.3),
    inset 10px 10px 24px rgba(255, 255, 255, 0.05);
}
@media (max-width: 1023px) {
  .auth[data-layout='split'] .auth-backdrop::before,
  .auth[data-layout='split'] .auth-backdrop::after {
    display: none;
  }
}
""",
    "brutalism": """
:root {
  --page-bg:
    linear-gradient(color-mix(in srgb, var(--color-text) 7%, transparent) 1px, transparent 1px)
      0 0 / 32px 32px,
    linear-gradient(
        90deg,
        color-mix(in srgb, var(--color-text) 7%, transparent) 1px,
        transparent 1px
      )
      0 0 / 32px 32px,
    var(--color-bg);
  --heading-weight: var(--weight-bold);
  --heading-tracking: -0.03em;
  --display-weight: var(--weight-bold);
  --display-tracking: -0.05em;
  --label-case: uppercase;
  --label-tracking: 0.06em;
  --divider: var(--color-text);
  --card-border: var(--color-text);
  --card-border-width: 2px;
  --card-radius: 0px;
  --card-shadow: 6px 6px 0 var(--color-text);
  --card-hover-shadow: 9px 9px 0 var(--color-text);
  --control-border: var(--color-text);
  --control-border-hover: var(--color-text);
  --control-border-width: 2px;
  --control-radius: 0px;
  --choice-radius: 0px;
  --button-weight: var(--weight-bold);
  --button-case: uppercase;
  --button-tracking: 0.06em;
  --button-shadow: 4px 4px 0 var(--color-text);
  --button-shadow-hover: 6px 6px 0 var(--color-text);
  --button-shadow-active: 0 0 0 0 transparent;
  --button-lift: 2px;
  --button-secondary-border: var(--color-text);
  --press-scale: 1;
  --overlay-border: var(--color-text);
  --overlay-border-width: 2px;
  --overlay-radius: 0px;
  --overlay-shadow: 10px 10px 0 var(--color-text);
  --menu-shadow: 5px 5px 0 var(--color-text);
  --table-head-bg: var(--color-text);
  --table-head-text: var(--color-surface);
  --table-row-hover: var(--color-primary-soft);
  --badge-radius: 0px;
  --icon-tile-radius: 0px;
  --nav-radius: 0px;
  --topbar-border: var(--color-text);
  --icon-stroke: 2.5;
  --enter-from: translate(-10px, 10px);
  --enter-duration: 300ms;
  --enter-ease: steps(3, end);
  --enter-stagger: 80ms;
  --chart-1: var(--color-text);
  --chart-2: var(--color-primary);
  --chart-3: var(--color-accent);
  --chart-4: var(--color-warning);
  --chart-5: var(--color-danger);
  --chart-6: var(--color-success);
  --chart-grid: color-mix(in srgb, var(--color-text) 25%, transparent);
  --ill-stroke: var(--color-text);
  --ill-stroke-width: 2.5px;
  --ill-soft: var(--color-primary-soft);
  /* The pickers, lists, chips, calendars and drop zones */
  --option-radius: 0px;
  --option-active-bg: var(--color-primary-soft);
  --option-selected-bg: color-mix(in srgb, var(--color-text) 10%, var(--color-surface));
  --option-selected-text: var(--color-text);
  --chip-radius: 0px;
  --chip-bg: var(--color-surface);
  --calendar-day-radius: 0px;
  --calendar-selected-bg: var(--color-text);
  --calendar-selected-text: var(--color-surface);
  --segmented-bg: var(--color-surface);
  --segmented-radius: 0px;
  --segmented-thumb-bg: var(--color-primary-soft);
  --segmented-thumb-shadow: 3px 3px 0 var(--color-text);
  --dropzone-bg: var(--color-surface);
  --dropzone-border: var(--color-text);
  --dropzone-radius: 0px;
  --dropzone-active-border: var(--color-text);
  --file-chip-border: var(--color-text);
  --stepper-line: var(--color-text);
}
.btn {
  font-family: var(--font-label);
}
.btn-primary,
.btn-danger {
  border-color: var(--color-text);
}
.btn-primary:hover:not(:disabled),
.btn-secondary:hover:not(:disabled),
.btn-danger:hover:not(:disabled) {
  transform: translate(-2px, -2px);
}
.btn-primary:active:not(:disabled),
.btn-secondary:active:not(:disabled),
.btn-danger:active:not(:disabled) {
  transform: translate(3px, 3px);
}
.badge,
.stat-icon,
.empty-icon,
.error-icon {
  border: 2px solid currentColor;
  border-radius: 0;
}
.badge {
  font-family: var(--font-label);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.sidebar {
  border-right: 2px solid var(--color-text);
}
.topbar,
.card-header {
  border-bottom-width: 2px;
}
.page-header h1,
.card-title {
  text-transform: uppercase;
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 4px 0 0 var(--sidebar-active-text);
}
.tab-active {
  border-bottom-width: 3px;
}
.user-button {
  border: 2px solid var(--color-text);
  border-radius: 0;
}
.toast {
  border-left-width: 6px;
}
.stat-card:hover {
  transform: translate(-3px, -3px);
}
.stat-label {
  font-size: var(--text-xs);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.stat-value {
  font-family: var(--font-display);
  font-size: var(--text-3xl);
  letter-spacing: -0.04em;
}
.grid-stats > .stat-card:first-child {
  background: var(--color-primary);
  color: var(--color-on-primary);
}
.grid-stats > .stat-card:first-child .stat-label,
.grid-stats > .stat-card:first-child .stat-hint,
.grid-stats > .stat-card:first-child .stat-icon {
  color: var(--color-on-primary);
  background: transparent;
}
.grid-stats > .stat-card:nth-child(2) {
  background: var(--color-text);
  color: var(--color-surface);
}
.grid-stats > .stat-card:nth-child(2) .stat-label,
.grid-stats > .stat-card:nth-child(2) .stat-hint,
.grid-stats > .stat-card:nth-child(2) .stat-icon {
  color: var(--color-surface);
  background: transparent;
}
.lucide {
  stroke-linecap: square;
  stroke-linejoin: miter;
}
.auth-art svg {
  filter: drop-shadow(5px 5px 0 var(--color-text));
}
""",
    "skeuomorphism": """
:root {
  --page-bg:
    repeating-linear-gradient(45deg, rgba(0, 0, 0, 0.022) 0 1px, transparent 1px 5px),
    repeating-linear-gradient(-45deg, rgba(0, 0, 0, 0.022) 0 1px, transparent 1px 5px),
    linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-warning) 5%, var(--color-bg)),
      var(--color-bg)
    );
  --heading-weight: var(--weight-semibold);
  --heading-tracking: -0.01em;
  --display-weight: var(--weight-semibold);
  --display-tracking: -0.02em;
  --label-case: none;
  --label-tracking: 0.01em;
  --divider: color-mix(in srgb, var(--color-border-strong) 80%, transparent);
  --card-bg:
    linear-gradient(
      180deg,
      var(--color-surface),
      color-mix(in srgb, var(--color-surface) 96%, var(--color-text))
    );
  --card-border: var(--color-border-strong);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.9),
    0 1px 1px rgba(0, 0, 0, 0.08),
    0 2px 4px rgba(0, 0, 0, 0.06),
    0 8px 18px -6px rgba(0, 0, 0, 0.14);
  --card-hover-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.9),
    0 2px 4px rgba(0, 0, 0, 0.08),
    0 14px 28px -8px rgba(0, 0, 0, 0.22);
  --hover-lift: 1px;
  --control-bg: color-mix(in srgb, var(--color-surface) 97%, var(--color-text));
  --control-shadow:
    inset 0 2px 3px rgba(0, 0, 0, 0.12),
    0 1px 0 rgba(255, 255, 255, 0.8);
  --button-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.35),
    inset 0 -1px 0 rgba(0, 0, 0, 0.18),
    0 1px 2px rgba(0, 0, 0, 0.25),
    0 2px 6px -2px rgba(0, 0, 0, 0.2);
  --button-shadow-active: inset 0 2px 5px rgba(0, 0, 0, 0.3);
  --button-primary-bg:
    linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-primary) 92%, white),
      var(--color-primary) 55%,
      var(--color-primary-hover)
    );
  --button-primary-bg-hover:
    linear-gradient(180deg, var(--color-primary), var(--color-primary-hover));
  --button-secondary-bg:
    linear-gradient(
      180deg,
      var(--color-surface),
      color-mix(in srgb, var(--color-surface) 90%, var(--color-text))
    );
  --button-secondary-bg-hover:
    linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-surface) 96%, var(--color-text)),
      color-mix(in srgb, var(--color-surface) 87%, var(--color-text))
    );
  --press-scale: 0.99;
  --table-head-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --topbar-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --topbar-border: var(--color-border-strong);
  --overlay-border: var(--color-border-strong);
  --overlay-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.8),
    0 2px 6px rgba(0, 0, 0, 0.12),
    0 24px 48px -12px rgba(0, 0, 0, 0.35);
  --badge-radius: var(--radius-sm);
  --icon-tile-radius: 50%;
  --icon-stroke: 1.75;
  --enter-from: translateY(-8px);
  --enter-duration: 420ms;
  --enter-ease: cubic-bezier(0.25, 1.1, 0.4, 1);
  --enter-stagger: 60ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: var(--color-warning);
  --chart-4: color-mix(in srgb, var(--color-primary) 50%, var(--color-text));
  --chart-5: var(--color-success);
  --chart-6: color-mix(in srgb, var(--color-accent) 45%, var(--color-surface));
  /* The pickers, lists, chips, calendars and drop zones */
  --chip-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --segmented-bg: linear-gradient(
    180deg,
    color-mix(in srgb, var(--color-surface) 88%, var(--color-text)),
    var(--color-surface-2)
  );
  --segmented-thumb-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --segmented-thumb-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.8), 0 1px 2px rgba(0, 0, 0, 0.25);
  --dropzone-bg: color-mix(in srgb, var(--color-surface) 97%, var(--color-text));
  --dropzone-border: var(--color-border-strong);
  --progress-track: color-mix(in srgb, var(--color-surface) 90%, var(--color-text));
}
:root[data-theme='dark'] {
  --page-bg:
    repeating-linear-gradient(45deg, rgba(255, 255, 255, 0.018) 0 1px, transparent 1px 5px),
    repeating-linear-gradient(-45deg, rgba(255, 255, 255, 0.018) 0 1px, transparent 1px 5px),
    var(--color-bg);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 1px 2px rgba(0, 0, 0, 0.5),
    0 8px 18px -6px rgba(0, 0, 0, 0.5);
  --card-hover-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.08),
    0 14px 28px -8px rgba(0, 0, 0, 0.6);
  --control-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.5), 0 1px 0 rgba(255, 255, 255, 0.04);
  --button-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.12),
    inset 0 -1px 0 rgba(0, 0, 0, 0.3),
    0 1px 2px rgba(0, 0, 0, 0.5);
  --overlay-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 24px 48px -12px rgba(0, 0, 0, 0.7);
}
.card-header {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-bottom-color: var(--color-border-strong);
}
.card-title,
.page-header h1,
.auth-head h1 {
  text-shadow: 0 1px 0 rgba(255, 255, 255, 0.8);
}
:root[data-theme='dark'] .card-title,
:root[data-theme='dark'] .page-header h1,
:root[data-theme='dark'] .auth-head h1 {
  text-shadow: 0 -1px 0 rgba(0, 0, 0, 0.6);
}
.btn-primary {
  border-color: var(--color-primary-hover);
}
.stat-icon,
.empty-icon {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.7),
    inset 0 -2px 3px rgba(0, 0, 0, 0.12),
    0 1px 2px rgba(0, 0, 0, 0.2);
}
.badge {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), 0 1px 1px rgba(0, 0, 0, 0.15);
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.25), 0 1px 0 rgba(255, 255, 255, 0.06);
}
.tab-active {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-radius: var(--radius-sm) var(--radius-sm) 0 0;
}
.sidebar {
  outline: 1px dashed color-mix(in srgb, var(--sidebar-text) 35%, transparent);
  outline-offset: -8px;
  box-shadow: inset -1px 0 0 rgba(255, 255, 255, 0.06), 4px 0 12px rgba(0, 0, 0, 0.08);
}
.auth[data-layout='split'] .auth-backdrop {
  background:
    repeating-linear-gradient(45deg, rgba(255, 255, 255, 0.03) 0 1px, transparent 1px 4px),
    repeating-linear-gradient(-45deg, rgba(0, 0, 0, 0.06) 0 1px, transparent 1px 4px),
    radial-gradient(120% 80% at 30% 15%, rgba(255, 255, 255, 0.14), transparent 60%),
    var(--gradient-hero);
  outline: 1.5px dashed color-mix(in srgb, var(--color-on-hero) 40%, transparent);
  outline-offset: -12px;
  box-shadow:
    inset 0 2px 0 rgba(255, 255, 255, 0.14),
    inset 0 -4px 10px rgba(0, 0, 0, 0.3),
    0 12px 30px rgba(0, 0, 0, 0.22);
}
.auth[data-layout='split'] .auth-backdrop::before {
  display: none;
}
.auth[data-layout='split'] .auth-headline {
  text-shadow: 0 2px 0 rgba(0, 0, 0, 0.3);
}
.auth[data-layout='split'] .auth-art {
  position: relative;
  rotate: -3deg;
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-radius: var(--radius-sm);
  box-shadow: 0 2px 3px rgba(0, 0, 0, 0.3), 0 26px 44px -18px rgba(0, 0, 0, 0.6);
}
.auth[data-layout='split'] .auth-art::before {
  content: '';
  position: absolute;
  top: -14px;
  left: 50%;
  width: 120px;
  height: 30px;
  translate: -50% 0;
  rotate: 4deg;
  background: rgba(255, 255, 255, 0.55);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.18);
}
.table td {
  border-top-color: color-mix(in srgb, var(--color-border-strong) 60%, transparent);
}
.stat-value,
.table .num {
  font-family: var(--font-display);
}
.auth-art svg {
  filter: drop-shadow(0 1px 0 rgba(255, 255, 255, 0.8)) drop-shadow(0 6px 8px rgba(0, 0, 0, 0.18));
}
""",
    "maximalism": """
:root {
  --page-bg:
    radial-gradient(
        color-mix(in srgb, var(--color-primary) 16%, transparent) 1.5px,
        transparent 1.7px
      )
      0 0 / 20px 20px,
    linear-gradient(
      115deg,
      color-mix(in srgb, var(--color-accent) 10%, transparent) 0 28%,
      transparent 28% 72%,
      color-mix(in srgb, var(--color-primary) 9%, transparent) 72%
    ),
    color-mix(in srgb, var(--color-primary) 5%, var(--color-bg));
  --heading-weight: 800;
  --heading-tracking: -0.03em;
  --display-weight: 800;
  --display-tracking: -0.045em;
  --label-case: uppercase;
  --label-tracking: 0.08em;
  --card-border: color-mix(in srgb, var(--color-primary) 55%, var(--color-text));
  --card-border-width: 2px;
  --card-radius: calc(var(--radius-lg) + 6px);
  --card-shadow: 8px 8px 0 color-mix(in srgb, var(--color-accent) 55%, transparent);
  --card-hover-shadow: 12px 12px 0 color-mix(in srgb, var(--color-accent) 65%, transparent);
  --hover-lift: 3px;
  --control-border: color-mix(in srgb, var(--color-primary) 40%, var(--color-text));
  --control-border-width: 2px;
  --control-radius: calc(var(--radius) + 2px);
  --button-weight: 800;
  --button-shadow: 4px 4px 0 var(--color-accent);
  --button-shadow-hover: 6px 6px 0 var(--color-accent);
  --button-shadow-active: 0 0 0 0 transparent;
  --button-lift: 2px;
  --button-secondary-border: var(--color-primary);
  --press-scale: 0.97;
  --overlay-border: var(--color-primary);
  --overlay-border-width: 2px;
  --overlay-shadow:
    12px 12px 0 color-mix(in srgb, var(--color-accent) 50%, transparent),
    0 30px 70px rgba(15, 23, 42, 0.3);
  --menu-shadow: 6px 6px 0 color-mix(in srgb, var(--color-accent) 45%, transparent);
  --table-head-bg: var(--color-primary);
  --table-head-text: var(--color-on-primary);
  --table-row-hover: color-mix(in srgb, var(--color-accent) 10%, var(--color-surface));
  --badge-radius: var(--radius-full);
  --topbar-border: var(--color-primary);
  --icon-stroke: 2.25;
  --enter-from: translateY(22px) rotate(-1.5deg);
  --enter-duration: 620ms;
  --enter-ease: cubic-bezier(0.34, 1.45, 0.64, 1);
  --enter-stagger: 75ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: var(--color-warning);
  --chart-4: var(--color-danger);
  --chart-5: var(--color-success);
  --chart-6: var(--color-info);
  --ill-soft: color-mix(in srgb, var(--color-accent) 22%, var(--color-surface));
  --ill-stroke: var(--color-text);
  --ill-stroke-width: 2px;
  /* The pickers, lists, chips, calendars and drop zones */
  --option-selected-bg: color-mix(in srgb, var(--color-primary) 14%, var(--color-surface));
  --option-selected-text: var(--color-primary);
  --chip-radius: var(--radius-full);
  --chip-bg: color-mix(in srgb, var(--color-accent) 18%, var(--color-surface));
  --calendar-day-radius: var(--radius-full);
  --segmented-thumb-shadow: 3px 3px 0 var(--color-accent);
  --dropzone-bg: color-mix(in srgb, var(--color-primary) 6%, var(--color-surface));
  --dropzone-border: var(--color-primary);
}
:root[data-theme='dark'] {
  --page-bg:
    radial-gradient(
        color-mix(in srgb, var(--color-primary) 13%, transparent) 1.5px,
        transparent 1.7px
      )
      0 0 / 20px 20px,
    linear-gradient(
      115deg,
      color-mix(in srgb, var(--color-accent) 8%, transparent) 0 28%,
      transparent 28% 72%,
      color-mix(in srgb, var(--color-primary) 7%, transparent) 72%
    ),
    color-mix(in srgb, var(--color-primary) 4%, var(--color-bg));
  --card-shadow: 8px 8px 0 color-mix(in srgb, var(--color-accent) 40%, transparent);
  --card-hover-shadow: 12px 12px 0 color-mix(in srgb, var(--color-accent) 50%, transparent);
  --overlay-shadow:
    12px 12px 0 color-mix(in srgb, var(--color-accent) 35%, transparent),
    0 30px 70px rgba(0, 0, 0, 0.6);
}
.page-header h1 {
  text-decoration: underline;
  text-decoration-color: var(--color-accent);
  text-decoration-thickness: 5px;
  text-underline-offset: 7px;
}
.card-header {
  background: var(--color-primary-soft);
  border-bottom: 2px solid var(--card-border);
}
.card-title {
  font-family: var(--font-display);
}
.grid-stats > .stat-card:nth-child(3n + 1) {
  background: var(--color-primary);
  color: var(--color-on-primary);
}
.grid-stats > .stat-card:nth-child(3n + 2) {
  background: color-mix(in srgb, var(--color-accent) 16%, var(--color-surface));
}
.grid-stats > .stat-card:nth-child(3n) {
  background: color-mix(in srgb, var(--color-warning) 16%, var(--color-surface));
}
.grid-stats .stat-label {
  color: var(--color-text);
}
.grid-stats > .stat-card:nth-child(3n + 1) .stat-label,
.grid-stats > .stat-card:nth-child(3n + 1) .stat-hint,
.grid-stats > .stat-card:nth-child(3n + 1) .stat-icon {
  color: var(--color-on-primary);
}
.grid-stats > .stat-card:nth-child(3n + 1) .stat-icon {
  background: color-mix(in srgb, var(--color-on-primary) 18%, transparent);
}
.stat-label {
  font-family: var(--font-accent);
  font-style: italic;
  font-size: var(--text-md);
}
.stat-value {
  font-size: var(--text-3xl);
  letter-spacing: -0.04em;
}
.stat-card:hover {
  transform: translateY(-3px) rotate(-0.6deg);
}
.btn-secondary {
  color: var(--color-primary);
}
.btn-primary:hover:not(:disabled) {
  transform: translate(-2px, -2px) rotate(-1deg);
}
.badge {
  border: 1.5px solid currentColor;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 5px 0 0 var(--color-accent);
}
.topbar {
  border-bottom-width: 3px;
}
.tab-active {
  border-bottom-width: 4px;
}
.auth-art svg {
  filter: drop-shadow(7px 7px 0 color-mix(in srgb, var(--color-accent) 60%, transparent));
}
""",
    "liquid-glass": """
:root {
  --page-bg:
    radial-gradient(
      60% 70% at 0% 0%,
      color-mix(in srgb, var(--color-primary) 54%, transparent) 0,
      transparent 62%
    ),
    radial-gradient(
      55% 65% at 100% 6%,
      color-mix(in srgb, var(--color-accent) 48%, transparent) 0,
      transparent 62%
    ),
    radial-gradient(
      60% 60% at 84% 100%,
      color-mix(in srgb, var(--color-primary) 38%, var(--color-accent)) 0,
      transparent 66%
    ),
    radial-gradient(
      45% 55% at 6% 96%,
      color-mix(in srgb, var(--color-accent) 34%, transparent) 0,
      transparent 66%
    ),
    color-mix(in srgb, var(--color-primary) 8%, var(--color-bg));
  --sidebar-bg: color-mix(in srgb, var(--color-surface) 66%, transparent);
  --sidebar-border: rgba(255, 255, 255, 0.75);
  --sidebar-text: var(--color-text-muted);
  --sidebar-text-strong: var(--color-text);
  --sidebar-section: var(--color-text-muted);
  --sidebar-hover-bg: color-mix(in srgb, var(--color-surface) 70%, transparent);
  --sidebar-active-bg: color-mix(in srgb, var(--color-surface) 94%, transparent);
  --sidebar-active-text: var(--color-primary);
  --heading-tracking: -0.025em;
  --display-weight: var(--weight-bold);
  --display-tracking: -0.04em;
  --label-case: none;
  --label-tracking: 0;
  --card-bg:
    linear-gradient(
        160deg,
        color-mix(in srgb, var(--color-surface) 78%, transparent),
        color-mix(in srgb, var(--color-surface) 64%, transparent)
      )
      padding-box,
    linear-gradient(
        150deg,
        rgba(255, 255, 255, 0.95),
        rgba(255, 255, 255, 0.2) 38%,
        rgba(255, 255, 255, 0.06) 62%,
        rgba(255, 255, 255, 0.75)
      )
      border-box;
  --card-border: transparent;
  --card-radius: calc(var(--radius-lg) + 14px);
  --card-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.9),
    inset 0 -1px 1px rgba(255, 255, 255, 0.3),
    0 2px 6px rgba(15, 23, 42, 0.05),
    0 18px 44px -12px rgba(15, 23, 42, 0.18);
  --card-hover-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.95),
    0 4px 10px rgba(15, 23, 42, 0.06),
    0 26px 56px -14px rgba(15, 23, 42, 0.26);
  --card-blur: blur(26px) saturate(190%);
  --hover-lift: 2px;
  --overlay-bg: color-mix(in srgb, var(--color-surface) 84%, transparent);
  --overlay-border: rgba(255, 255, 255, 0.6);
  --overlay-radius: calc(var(--radius-lg) + 14px);
  --overlay-blur: blur(28px) saturate(190%);
  --overlay-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.9),
    0 30px 80px -20px rgba(15, 23, 42, 0.35);
  --control-radius: calc(var(--radius) + 10px);
  --button-radius: var(--radius-full);
  --choice-radius: calc(var(--radius-sm) + 2px);
  --control-bg: color-mix(in srgb, var(--color-surface) 82%, transparent);
  --control-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.06);
  --button-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.55),
    inset 0 -2px 4px rgba(0, 0, 0, 0.08),
    0 8px 18px -8px color-mix(in srgb, var(--color-primary) 65%, transparent);
  --button-secondary-bg: color-mix(in srgb, var(--color-surface) 62%, transparent);
  --press-scale: 0.96;
  --topbar-bg: color-mix(in srgb, var(--color-surface) 62%, transparent);
  --topbar-border: rgba(255, 255, 255, 0.55);
  --topbar-blur: blur(26px) saturate(190%);
  --sidebar-blur: blur(26px) saturate(190%);
  --table-head-bg: transparent;
  --table-row-hover: color-mix(in srgb, var(--color-surface) 50%, transparent);
  --divider: color-mix(in srgb, var(--color-text) 9%, transparent);
  --badge-radius: var(--radius-full);
  --icon-tile-radius: 50%;
  --nav-radius: var(--radius-full);
  --color-backdrop: rgba(10, 12, 20, 0.25);
  --icon-stroke: 1.6;
  --enter-from: translateY(10px) scale(0.96);
  --enter-duration: 720ms;
  --enter-ease: cubic-bezier(0.32, 0.72, 0, 1);
  --enter-stagger: 60ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: color-mix(in srgb, var(--color-primary) 50%, var(--color-accent));
  --chart-4: color-mix(in srgb, var(--color-primary) 30%, var(--color-surface));
  --chart-5: color-mix(in srgb, var(--color-accent) 35%, var(--color-surface));
  --chart-6: var(--color-success);
  --chart-area-opacity: 0.32;
  --ill-a: color-mix(in srgb, var(--color-primary) 85%, transparent);
  --ill-b: color-mix(in srgb, var(--color-accent) 75%, transparent);
  --ill-soft: rgba(255, 255, 255, 0.4);
  --ill-paper: rgba(255, 255, 255, 0.82);
  /* The pickers, lists, chips, calendars and drop zones */
  --option-radius: calc(var(--radius) + 6px);
  --option-active-bg: color-mix(in srgb, var(--color-primary) 8%, transparent);
  --chip-radius: var(--radius-full);
  --chip-bg: color-mix(in srgb, var(--color-surface) 62%, transparent);
  --calendar-day-radius: var(--radius-full);
  --segmented-radius: var(--radius-full);
  --segmented-bg: color-mix(in srgb, var(--color-surface) 42%, transparent);
  --segmented-thumb-bg: color-mix(in srgb, var(--color-surface) 92%, transparent);
  --segmented-thumb-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.9),
    0 2px 8px rgba(15, 23, 42, 0.12);
  --dropzone-bg: color-mix(in srgb, var(--color-surface) 50%, transparent);
  --dropzone-border: rgba(255, 255, 255, 0.85);
  --dropzone-radius: calc(var(--radius-lg) + 14px);
  --file-chip-bg: color-mix(in srgb, var(--color-surface) 72%, transparent);
}
:root[data-theme='dark'] {
  --sidebar-bg: color-mix(in srgb, var(--color-surface) 58%, transparent);
  --sidebar-border: rgba(255, 255, 255, 0.12);
  --sidebar-text: var(--color-text-muted);
  --sidebar-text-strong: var(--color-text);
  --sidebar-section: var(--color-text-muted);
  --sidebar-hover-bg: color-mix(in srgb, var(--color-surface) 70%, transparent);
  --sidebar-active-bg: color-mix(in srgb, var(--color-surface) 94%, transparent);
  --sidebar-active-text: var(--color-primary);
  --page-bg:
    radial-gradient(
      60% 70% at 0% 0%,
      color-mix(in srgb, var(--color-primary) 30%, transparent) 0,
      transparent 60%
    ),
    radial-gradient(
      50% 60% at 100% 8%,
      color-mix(in srgb, var(--color-accent) 24%, transparent) 0,
      transparent 60%
    ),
    radial-gradient(
      60% 60% at 82% 100%,
      color-mix(in srgb, var(--color-primary) 18%, transparent) 0,
      transparent 65%
    ),
    var(--color-bg);
  --card-bg:
    linear-gradient(
        160deg,
        color-mix(in srgb, var(--color-surface) 66%, transparent),
        color-mix(in srgb, var(--color-surface) 50%, transparent)
      )
      padding-box,
    linear-gradient(
        150deg,
        rgba(255, 255, 255, 0.4),
        rgba(255, 255, 255, 0.06) 38%,
        rgba(255, 255, 255, 0.02) 62%,
        rgba(255, 255, 255, 0.24)
      )
      border-box;
  --card-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.16),
    0 18px 44px -12px rgba(0, 0, 0, 0.55);
  --card-hover-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.22),
    0 26px 56px -14px rgba(0, 0, 0, 0.65);
  --overlay-border: rgba(255, 255, 255, 0.14);
  --overlay-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.14), 0 30px 80px -20px rgba(0, 0, 0, 0.7);
  --topbar-border: rgba(255, 255, 255, 0.1);
  --button-shadow:
    inset 0 1px 1px rgba(255, 255, 255, 0.35),
    0 8px 18px -8px rgba(0, 0, 0, 0.6);
  --ill-soft: rgba(255, 255, 255, 0.08);
  --ill-paper: rgba(255, 255, 255, 0.16);
  --dropzone-border: rgba(255, 255, 255, 0.22);
  --segmented-thumb-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.16), 0 2px 8px rgba(0, 0, 0, 0.4);
}
body {
  background-attachment: fixed;
}
.stat-card {
  flex-direction: row-reverse;
  justify-content: space-between;
}
.stat-icon {
  width: 52px;
  height: 52px;
}
.stat-value {
  font-size: var(--text-2xl);
  letter-spacing: -0.035em;
}
.tab-active {
  background: color-mix(in srgb, var(--color-surface) 70%, transparent);
  border-radius: var(--radius-full);
  box-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.8), 0 2px 8px rgba(15, 23, 42, 0.08);
}
.badge {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), inset 0 0 0 1px rgba(255, 255, 255, 0.35);
}
.stat-icon,
.empty-icon {
  background: linear-gradient(
    160deg,
    color-mix(in srgb, var(--color-surface) 88%, transparent),
    color-mix(in srgb, var(--color-surface) 55%, transparent)
  );
  box-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.9), 0 6px 14px -6px rgba(15, 23, 42, 0.22);
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.35), 0 4px 12px -6px rgba(15, 23, 42, 0.3);
}
.auth-art {
  aspect-ratio: 1;
  padding: 7%;
  border-radius: 50%;
  background:
    radial-gradient(
        circle at 30% 22%,
        rgba(255, 255, 255, 0.85),
        rgba(255, 255, 255, 0) 38%
      )
      padding-box,
    linear-gradient(
        160deg,
        color-mix(in srgb, var(--color-surface) 70%, transparent),
        color-mix(in srgb, var(--color-surface) 30%, transparent)
      )
      padding-box,
    linear-gradient(
        150deg,
        rgba(255, 255, 255, 0.95),
        rgba(255, 255, 255, 0.1) 50%,
        rgba(255, 255, 255, 0.7)
      )
      border-box;
  border: 1.5px solid transparent;
  box-shadow:
    inset 0 -10px 30px color-mix(in srgb, var(--color-primary) 14%, transparent),
    0 30px 60px -24px rgba(15, 23, 42, 0.35);
}
:root[data-theme='dark'] .auth-art {
  background:
    radial-gradient(circle at 30% 22%, rgba(255, 255, 255, 0.22), rgba(255, 255, 255, 0) 38%),
    color-mix(in srgb, var(--color-surface) 50%, transparent);
  border-color: rgba(255, 255, 255, 0.14);
}
@media (min-width: 1024px) {
  .sidebar {
    top: var(--space-3);
    height: calc(100vh - 2 * var(--space-3));
    margin: var(--space-3) 0 var(--space-3) var(--space-3);
    border: 1px solid var(--sidebar-border);
    border-radius: calc(var(--radius-lg) + 18px);
    box-shadow:
      inset 0 1px 1px rgba(255, 255, 255, 0.9),
      inset 0 -1px 1px rgba(255, 255, 255, 0.3),
      0 24px 60px -24px rgba(15, 23, 42, 0.35);
  }
  :root[data-theme='dark'] .sidebar {
    box-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.14), 0 24px 60px -24px rgba(0, 0, 0, 0.7);
  }
  .topbar {
    top: var(--space-2);
    margin: var(--space-2) var(--space-3) 0;
    border: 1px solid var(--topbar-border);
    border-radius: var(--radius-full);
    box-shadow: inset 0 1px 1px rgba(255, 255, 255, 0.7), 0 10px 30px -10px rgba(15, 23, 42, 0.18);
  }
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  :root {
    --card-bg: color-mix(in srgb, var(--color-surface) 96%, transparent);
    --overlay-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
  }
  :root {
    --sidebar-bg: var(--color-surface);
  }
}
@media (prefers-reduced-transparency: reduce) {
  :root {
    --card-bg: var(--color-surface);
    --card-border: var(--color-border);
    --overlay-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
    --control-bg: var(--color-surface);
    --button-secondary-bg: var(--color-surface);
    --card-blur: none;
    --overlay-blur: none;
    --topbar-blur: none;
    --sidebar-blur: none;
    --sidebar-bg: var(--color-surface);
  }
}
""",
    "spatial": """
:root {
  --page-bg:
    radial-gradient(
      90% 60% at 50% -12%,
      color-mix(in srgb, var(--color-primary) 20%, transparent),
      transparent 70%
    ),
    radial-gradient(
      60% 40% at 50% 112%,
      color-mix(in srgb, var(--color-accent) 12%, transparent),
      transparent 70%
    ),
    linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-primary) 16%, var(--color-bg)) 0%,
      var(--color-bg) 42%,
      color-mix(in srgb, var(--color-text) 18%, var(--color-bg)) 100%
    );
  --heading-weight: var(--weight-bold);
  --heading-tracking: -0.02em;
  --display-weight: 800;
  --display-tracking: -0.04em;
  --label-case: none;
  --label-tracking: 0;
  --card-bg: color-mix(in srgb, var(--color-surface) 90%, transparent);
  --card-border: color-mix(in srgb, var(--color-text) 6%, transparent);
  --card-radius: calc(var(--radius-lg) + 10px);
  --card-shadow:
    0 1px 1px rgba(15, 23, 42, 0.04),
    0 4px 8px rgba(15, 23, 42, 0.04),
    0 16px 32px -8px rgba(15, 23, 42, 0.1),
    0 48px 72px -28px rgba(15, 23, 42, 0.22);
  --card-hover-shadow:
    0 2px 2px rgba(15, 23, 42, 0.04),
    0 24px 48px -12px rgba(15, 23, 42, 0.18),
    0 64px 96px -32px rgba(15, 23, 42, 0.32);
  --card-blur: blur(12px);
  --hover-lift: 6px;
  --overlay-radius: calc(var(--radius-lg) + 10px);
  --overlay-shadow:
    0 2px 4px rgba(15, 23, 42, 0.06),
    0 32px 64px -16px rgba(15, 23, 42, 0.3),
    0 80px 120px -40px rgba(15, 23, 42, 0.35);
  --control-radius: calc(var(--radius) + 4px);
  --control-shadow: 0 1px 2px rgba(15, 23, 42, 0.06), inset 0 1px 0 rgba(255, 255, 255, 0.6);
  --button-shadow: 0 1px 2px rgba(15, 23, 42, 0.1), 0 8px 18px -8px rgba(15, 23, 42, 0.35);
  --button-shadow-hover: 0 2px 4px rgba(15, 23, 42, 0.12), 0 14px 26px -10px rgba(15, 23, 42, 0.4);
  --button-lift: 2px;
  --table-head-bg: transparent;
  --divider: color-mix(in srgb, var(--color-text) 8%, transparent);
  --topbar-bg: color-mix(in srgb, var(--color-surface) 86%, transparent);
  --topbar-blur: blur(12px);
  --badge-radius: var(--radius-full);
  --icon-tile-radius: calc(var(--radius) + 6px);
  --icon-stroke: 1.75;
  --enter-from: perspective(1200px) translateY(28px) rotateX(10deg);
  --enter-duration: 760ms;
  --enter-ease: cubic-bezier(0.16, 1, 0.3, 1);
  --enter-stagger: 80ms;
  --dialog-from: perspective(1200px) translateY(24px) rotateX(8deg) scale(0.94);
  --dialog-duration: 420ms;
  --chart-1: var(--color-primary);
  --chart-2: var(--color-accent);
  --chart-3: color-mix(in srgb, var(--color-primary) 55%, var(--color-accent));
  --chart-4: color-mix(in srgb, var(--color-primary) 35%, var(--color-surface));
  --chart-5: color-mix(in srgb, var(--color-accent) 40%, var(--color-surface));
  --chart-6: var(--color-info);
  /* The pickers, lists, chips, calendars and drop zones */
  --chip-radius: var(--radius-full);
  --calendar-day-radius: var(--radius);
  --segmented-thumb-shadow: 0 1px 2px rgba(15, 23, 42, 0.1), 0 6px 14px -6px rgba(15, 23, 42, 0.3);
  --dropzone-bg: color-mix(in srgb, var(--color-surface) 70%, transparent);
  --dropzone-border: color-mix(in srgb, var(--color-text) 22%, transparent);
}
:root[data-theme='dark'] {
  --page-bg:
    radial-gradient(
      90% 60% at 50% -12%,
      color-mix(in srgb, var(--color-primary) 26%, transparent),
      transparent 70%
    ),
    radial-gradient(
      60% 40% at 50% 112%,
      color-mix(in srgb, var(--color-accent) 14%, transparent),
      transparent 70%
    ),
    var(--color-bg);
  --card-bg: color-mix(in srgb, var(--color-surface) 84%, transparent);
  --card-border: rgba(255, 255, 255, 0.07);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 4px 8px rgba(0, 0, 0, 0.25),
    0 16px 32px -8px rgba(0, 0, 0, 0.4),
    0 48px 72px -28px rgba(0, 0, 0, 0.6);
  --card-hover-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.08),
    0 24px 48px -12px rgba(0, 0, 0, 0.55),
    0 64px 96px -32px rgba(0, 0, 0, 0.7);
  --overlay-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 32px 64px -16px rgba(0, 0, 0, 0.6),
    0 80px 120px -40px rgba(0, 0, 0, 0.7);
  --control-shadow: 0 1px 2px rgba(0, 0, 0, 0.3), inset 0 1px 0 rgba(255, 255, 255, 0.04);
  --button-shadow: 0 1px 2px rgba(0, 0, 0, 0.4), 0 8px 18px -8px rgba(0, 0, 0, 0.6);
  --button-shadow-hover: 0 2px 4px rgba(0, 0, 0, 0.4), 0 14px 26px -10px rgba(0, 0, 0, 0.7);
  --segmented-thumb-shadow: 0 1px 2px rgba(0, 0, 0, 0.4), 0 6px 14px -6px rgba(0, 0, 0, 0.6);
}
.stat-card {
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
}
.stat-value {
  font-size: var(--text-2xl);
}
.stat-card:hover {
  transform: perspective(900px) translateY(-6px) rotateX(4deg);
}
@media (min-width: 1024px) {
  .grid-stats > .stat-card {
    transform: perspective(800px) rotateX(18deg);
    transform-origin: 50% 100%;
  }
  .grid-stats > .stat-card:hover {
    transform: perspective(900px) translateY(-6px) rotateX(2deg);
  }
}
.stat-icon {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.5),
    0 10px 18px -8px color-mix(in srgb, currentColor 50%, transparent);
}
@media (min-width: 1024px) {
  .sidebar {
    top: var(--space-3);
    height: calc(100vh - 2 * var(--space-3));
    margin: var(--space-3) 0 var(--space-3) var(--space-3);
    border: 1px solid color-mix(in srgb, var(--sidebar-text) 18%, transparent);
    border-radius: calc(var(--radius-lg) + 14px);
    box-shadow:
      inset 0 1px 0 rgba(255, 255, 255, 0.12),
      0 40px 80px -24px rgba(15, 23, 42, 0.45),
      0 8px 16px -8px rgba(15, 23, 42, 0.2);
  }
  .topbar {
    top: var(--space-3);
    margin: var(--space-3) var(--space-3) 0;
    border: 1px solid var(--card-border);
    border-radius: calc(var(--radius-lg) + 4px);
    box-shadow: 0 14px 34px -14px rgba(15, 23, 42, 0.25);
  }
  :root[data-theme='dark'] .sidebar,
  :root[data-theme='dark'] .topbar {
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 24px 48px -16px rgba(0, 0, 0, 0.7);
  }
}
.auth-art svg {
  filter: drop-shadow(0 24px 24px rgba(15, 23, 42, 0.25));
}
.auth[data-layout='collage'] .auth-preview {
  perspective: 1400px;
  transform-style: preserve-3d;
}
.auth[data-layout='collage'] .mini-layer-back {
  transform:
    translate3d(calc(var(--px, 0) * -10px), calc(var(--py, 0) * -8px), 0)
    rotateY(-14deg)
    rotateX(6deg);
}
.auth[data-layout='collage'] .mini-layer-mid {
  transform:
    translate3d(calc(var(--px, 0) * 18px), calc(var(--py, 0) * 14px), 60px)
    rotateY(-8deg);
}
.auth[data-layout='collage'] .mini-layer-front {
  transform:
    translate3d(calc(var(--px, 0) * 26px), calc(var(--py, 0) * 20px), 120px)
    rotateY(-10deg);
}
.auth[data-layout='collage'] .mini-window {
  box-shadow:
    0 2px 4px rgba(15, 23, 42, 0.06),
    0 40px 80px -24px rgba(15, 23, 42, 0.4),
    0 90px 120px -60px rgba(15, 23, 42, 0.35);
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  :root {
    --card-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
  }
}
""",
}

# Added to every style: whatever the surfaces do, interactive elements keep a visible focus
# ring, and nothing moves for people who asked so.
GUARD = """
/* Accessibility guard: a style's shadows never hide the focus ring, nothing moves for people
   who asked for reduced motion. */
.btn:focus-visible,
.icon-button:focus-visible,
.input:focus-visible,
.tab:focus-visible,
.menu-item:focus-visible,
.user-button:focus-visible,
a:focus-visible {
  outline: 2px solid var(--color-primary);
  outline-offset: 2px;
}
.nav-link:focus-visible {
  outline: 2px solid var(--sidebar-active-text);
  outline-offset: 1px;
}
@media (prefers-reduced-motion: reduce) {
  .card,
  .stat-card,
  .btn,
  .icon-button,
  .nav-link,
  .auth-card,
  .auth-preview,
  .auth-art {
    transition: none !important;
    transform: none !important;
    animation: none !important;
  }
  .btn {
    scale: none !important;
  }
}
"""


def css(style: Style | str | None) -> str:
    """``frontend/src/styles/style.css``: the style layer the kit imports after its components
    (minimalism, the default, included: it is the kit's own look)."""
    chosen = style if isinstance(style, Style) else get(style)
    head = [
        f"/* UI style: {chosen.name}. {chosen.summary}",
        "   Chosen on the platform's Look and feel page. Every colour comes from the theme's",
        "   tokens (theme.css), so any theme combines with any style; the style's fonts are in",
        f"   theme.css too. Sign-in layout: {chosen.auth_layout}."
        + (" A browser can only approximate" if chosen.approximate else ""),
    ]
    if chosen.approximate:
        head.append("   this style: blur and layered light, kept on panels.")
    head[-1] += " */"
    return "\n".join(head) + "\n" + _layer(chosen.key)


def _layer(key: str) -> str:
    return f"{_LAYERS[key].strip()}\n{GUARD.lstrip()}"


# ---------------------------------------------------------------- previews: the same CSS, scoped


@dataclass(frozen=True, slots=True)
class _Rule:
    prelude: str  # a selector list, or an at-rule ("@media ...", "@keyframes ...")
    body: str | tuple[_Rule, ...]  # declarations, or the rules of a grouping at-rule


_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_ROOT = re.compile(r"^(?::root|html|body)(?=$|[\[\s:.>])")
_ROOT_BODY = re.compile(r"^(:root(?:\[[^\]]*\])*)\s+body(?=$|[\[\s:.>])")
_FIXED = re.compile(r"background-attachment:\s*fixed;?\s*")
_GROUPING = ("@media", "@supports")


def parse(text: str) -> tuple[_Rule, ...]:
    """Rules of a plain stylesheet (the kit's and the style layers': no strings with braces)."""
    rules, rest = _parse(_COMMENT.sub("", text))
    if rest.strip():
        msg = f"unbalanced CSS near {rest.strip()[:40]!r}"
        raise ValueError(msg)
    return rules


def _parse(text: str) -> tuple[tuple[_Rule, ...], str]:
    rules: list[_Rule] = []
    while True:
        text = text.lstrip()
        if not text or text.startswith("}"):
            return tuple(rules), text
        brace = text.find("{")
        if brace < 0:
            return tuple(rules), text
        prelude = " ".join(text[:brace].split())
        text = text[brace + 1 :]
        if prelude.startswith(_GROUPING):
            inner, text = _parse(text)
            if not text.startswith("}"):
                msg = f"unclosed {prelude!r}"
                raise ValueError(msg)
            rules.append(_Rule(prelude, inner))
            text = text[1:]
        elif prelude.startswith("@"):  # @keyframes and the like: kept as they are
            depth, end = 1, 0
            while depth:
                end = min(i for i in (text.find("{", end), text.find("}", end)) if i >= 0) + 1
                depth += 1 if text[end - 1] == "{" else -1
            rules.append(_Rule(prelude, text[: end - 1].strip()))
            text = text[end:]
        else:
            close = text.find("}")
            if close < 0:
                msg = f"unclosed rule {prelude!r}"
                raise ValueError(msg)
            rules.append(_Rule(prelude, text[:close].strip()))
            text = text[close + 1 :]


def _scope_selector(selector: str, scope: str) -> str | None:
    """``selector`` inside ``scope``: the root (``:root``, ``html``, ``body``) is the scope
    itself, anything else a descendant. The document's own frame (``#root``) has none."""
    selector = _ROOT_BODY.sub(r"\1", selector.strip())  # the body is the root, in a preview
    if "#root" in selector or selector == "html":
        return None
    match = _ROOT.match(selector)
    if match:
        return scope + selector[match.end() :]
    return f"{scope} {selector}"


def _render(rules: tuple[_Rule, ...], scope: str, indent: str = "") -> list[str]:
    lines: list[str] = []
    for rule in rules:
        if isinstance(rule.body, tuple):
            inner = _render(rule.body, scope, indent + "  ")
            if inner:
                lines += [f"{indent}{rule.prelude} {{", *inner, f"{indent}}}"]
        elif rule.prelude.startswith("@"):
            lines.append(f"{indent}{rule.prelude} {{ {rule.body} }}")
        else:
            selectors = [
                s
                for s in (_scope_selector(part, scope) for part in rule.prelude.split(","))
                if s is not None
            ]
            if selectors:
                # A preview scrolls with its page: a background fixed to the window would not.
                body = _FIXED.sub("", " ".join(rule.body.split())).strip()
                lines.append(f"{indent}{', '.join(selectors)} {{ {body} }}")
    return lines


def preview_css(style: Style | str, scope: str = PREVIEW_SCOPE) -> str:
    """The style's layer, scoped to ``{scope}[data-style='<key>']``: a preview element with
    ``data-theme='dark'`` shows the dark rules. Empty for minimalism (the kit as it is)."""
    chosen = style if isinstance(style, Style) else get(style)
    return "\n".join(_render(parse(_layer(chosen.key)), f"{scope}[data-style='{chosen.key}']"))


@cache
def preview_base_css(scope: str = PREVIEW_SCOPE, tokens_scope: str = TOKENS_SCOPE) -> str:
    """The kit's own design system, scoped for previews: its primitive tokens on ``tokens_scope``
    (an element around the preview, so the theme's tokens set between the two win over them) and
    its base, component, form and signature styles on ``scope``. The component tokens at the top of
    ``components.css`` (``--card-bg: var(--color-surface)``...) land on ``scope`` too, so they
    are computed from the theme's colours, not the defaults. Style layers then apply on top, as
    in the kit."""
    styles = kits.KITS_ROOT / kits.FASTAPI_REACT / "frontend" / "src" / "styles"
    tokens = parse((styles / "tokens.css").read_text(encoding="utf-8"))
    rest = parse(
        "".join(
            (styles / name).read_text(encoding="utf-8")
            for name in ("base.css", "components.css", "forms.css", "signature.css")
        )
    )
    return "\n".join(_render(tokens, tokens_scope) + _render(rest, scope))


def guide(style: Style | str | None) -> str:
    """The style's guide for the agents that build screens (``playbooks/standards/styles``); its
    summary alone if the guide cannot be read, so a missing file never stops an agent."""
    chosen = style if isinstance(style, Style) else get(style)
    path = GUIDES / f"{chosen.key}.md"
    if not path.is_file():
        return f"## UI style: {chosen.name}\n\n{chosen.summary} Suits: {chosen.suits}\n"
    return path.read_text(encoding="utf-8").strip() + "\n"


__all__ = [
    "AUTH_LAYOUTS",
    "BY_KEY",
    "DEFAULT_STYLE",
    "GUARD",
    "PREVIEW_SCOPE",
    "STYLES",
    "STYLE_FILE",
    "TOKENS_SCOPE",
    "Style",
    "Typography",
    "css",
    "get",
    "guide",
    "parse",
    "preview_base_css",
    "preview_css",
]
