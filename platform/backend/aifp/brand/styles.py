"""The UI style catalog: how the application's surfaces look, on top of any colour theme.

A theme (:mod:`aifp.brand.themes`) decides colours, fonts and corners; a style decides what the
surfaces are made of: flat cards or frosted glass, soft extruded shapes or thick ink borders. The
two are independent, so any theme combines with any style: a style's CSS reads every colour from
the theme's tokens (``var(--color-*)``, ``var(--sidebar-*)``) and never names one of its own.

:func:`css` renders ``frontend/src/styles/style.css``, the layer the starter kit imports after its
components, targeting the kit's own class names (``.card``, ``.btn``, ``.input``, ``.table``,
``.sidebar``, ``.modal``...) and, above all, its component tokens (``--card-radius``,
``--control-shadow``, ``--button-shadow``...), in light and dark mode
(``:root[data-theme='dark']``). A style changes surfaces only: control heights, spacing and form
alignment are the same in every style.
:func:`preview_css` renders the same rules scoped under ``.ui-style-preview[data-style=<key>]``
and :func:`preview_base_css` the kit's own tokens and components scoped the same way, so the
platform's previews are drawn with exactly the CSS the application gets.

``minimalism`` is the default and adds nothing: it is the kit's own look, so a project that never
chose a style (or was built before styles existed) looks the same as before. Liquid glass and
spatial UI can only be approximated in a browser; they say so (``approximate``) and stay cheap:
blur on panels and cards only, never on lists, and no SVG displacement filters.

Every style keeps the theme's text colours, keeps a visible boundary and focus ring on
interactive elements (:data:`GUARD`), and stops moving for ``prefers-reduced-motion``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from aifp.adapters import kits


@dataclass(frozen=True, slots=True)
class Style:
    key: str
    name: str
    summary: str  # one line: what it looks like
    suits: str  # what kind of product it suits
    approximate: bool = False  # only approximated in a browser (no real refraction or depth)


STYLES: tuple[Style, ...] = (
    Style(
        "minimalism",
        "Minimalism",
        "Flat, quiet surfaces with thin borders and generous white space.",
        "Business software, admin tools and anything that should stay out of the way.",
    ),
    Style(
        "bento",
        "Bento Grid",
        "Rounded tiles of different sizes on one grid, like a bento box.",
        "Dashboards, home pages and products with many small summaries.",
    ),
    Style(
        "glassmorphism",
        "Glassmorphism",
        "Frosted, translucent panels floating over soft colour blobs.",
        "Modern consumer apps, media, AI assistants and landing-style dashboards.",
    ),
    Style(
        "neumorphism",
        "Neumorphism",
        "Soft extruded shapes lit from the top left, on one calm colour.",
        "Calm personal tools, smart-home and wellness apps with few controls.",
    ),
    Style(
        "claymorphism",
        "Claymorphism",
        "Puffy, rounded clay shapes with soft inner light and playful depth.",
        "Friendly products: education, kids, games, community and onboarding.",
    ),
    Style(
        "brutalism",
        "Brutalism",
        "Thick ink borders, hard offset shadows, square corners and loud type.",
        "Creative studios, portfolios, developer tools and bold brands.",
    ),
    Style(
        "skeuomorphism",
        "Skeuomorphism",
        "Real materials: bevelled buttons, gentle gradients and a paper texture.",
        "Familiar, tactile tools: finance desks, music, notes and older audiences.",
    ),
    Style(
        "maximalism",
        "Maximalism",
        "Layered colour, patterns, big type and offset accents everywhere.",
        "Fashion, events, entertainment, marketing and brands that want to be loud.",
    ),
    Style(
        "liquid-glass",
        "Liquid glass",
        "Glossy glass with bright edge light and pill-shaped controls.",
        "Premium consumer apps and showcases that want an Apple-like feel.",
        approximate=True,
    ),
    Style(
        "spatial",
        "Spatial UI",
        "Floating panels at different depths, detached from the window's edges.",
        "Immersive products, media hubs and command centres with layered content.",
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
# Each layer first restyles the kit's component tokens on :root (--card-*, --control-*,
# --button-*, --overlay-*, --page-bg...: the top of components.css), so every component, new
# ones included, takes the style; then a few rules for what only that style has (bento tiles,
# ink offsets, a floating sidebar). Never a height, padding, gap or font size of a control or a
# form: alignment is the same in every style (tests/unit/test_brand_styles.py). Colours come
# only from the theme's tokens (directly or mixed with transparency); light first, then dark.

_LAYERS: dict[str, str] = {
    "minimalism": "",
    "bento": """
:root {
  --card-radius: calc(var(--radius-lg) + 8px);
  --card-shadow: 0 1px 2px rgba(16, 24, 40, 0.04);
  --overlay-radius: calc(var(--radius-lg) + 8px);
  --control-radius: calc(var(--radius) + 2px);
  --icon-tile-radius: calc(var(--radius) + 4px);
  --table-head-bg: transparent;
  --badge-radius: var(--radius-sm);
}
:root[data-theme='dark'] {
  --card-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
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
  min-height: 140px;
}
.stat-value {
  font-size: var(--text-2xl);
  letter-spacing: -0.02em;
}
.bento-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  grid-auto-rows: minmax(140px, auto);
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
      at 8% 4%,
      color-mix(in srgb, var(--color-primary) 22%, transparent) 0,
      transparent 42%
    ),
    radial-gradient(
      at 92% 10%,
      color-mix(in srgb, var(--color-accent) 18%, transparent) 0,
      transparent 46%
    ),
    var(--color-bg);
  --card-bg: color-mix(in srgb, var(--color-surface) 74%, transparent);
  --card-border: color-mix(in srgb, var(--color-border-strong) 70%, transparent);
  --card-radius: calc(var(--radius-lg) + 4px);
  --card-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), 0 8px 32px rgba(15, 23, 42, 0.08);
  --card-blur: blur(16px) saturate(140%);
  --overlay-bg: color-mix(in srgb, var(--color-surface) 86%, transparent);
  --overlay-border: color-mix(in srgb, var(--color-border-strong) 70%, transparent);
  --overlay-radius: calc(var(--radius-lg) + 4px);
  --overlay-blur: blur(20px) saturate(140%);
  --topbar-bg: color-mix(in srgb, var(--color-surface) 66%, transparent);
  --topbar-border: color-mix(in srgb, var(--color-border-strong) 60%, transparent);
  --topbar-blur: blur(16px) saturate(140%);
  --control-bg: color-mix(in srgb, var(--color-surface) 88%, transparent);
  --button-secondary-bg: color-mix(in srgb, var(--color-surface) 72%, transparent);
  --table-head-bg: color-mix(in srgb, var(--color-surface-2) 55%, transparent);
  --table-row-hover: color-mix(in srgb, var(--color-surface-2) 60%, transparent);
  --divider: color-mix(in srgb, var(--color-border-strong) 55%, transparent);
  --color-backdrop: rgba(10, 12, 20, 0.35);
}
:root[data-theme='dark'] {
  --page-bg:
    radial-gradient(
      at 8% 4%,
      color-mix(in srgb, var(--color-primary) 16%, transparent) 0,
      transparent 42%
    ),
    radial-gradient(
      at 92% 10%,
      color-mix(in srgb, var(--color-accent) 12%, transparent) 0,
      transparent 46%
    ),
    var(--color-bg);
  --card-bg: color-mix(in srgb, var(--color-surface) 64%, transparent);
  --card-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 8px 32px rgba(0, 0, 0, 0.35);
}
.badge,
.stat-icon {
  border: 1px solid color-mix(in srgb, currentColor 20%, transparent);
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  :root {
    --card-bg: color-mix(in srgb, var(--color-surface) 96%, transparent);
    --overlay-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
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
  }
}
""",
    "neumorphism": """
:root {
  --card-bg: var(--color-bg);
  --card-border: color-mix(in srgb, var(--color-border) 70%, transparent);
  --card-radius: calc(var(--radius-lg) + 6px);
  --card-shadow:
    8px 8px 18px color-mix(in srgb, var(--color-text) 12%, transparent),
    -8px -8px 18px rgba(255, 255, 255, 0.85);
  --control-bg: var(--color-bg);
  --control-radius: calc(var(--radius) + 2px);
  --control-shadow:
    inset 2px 2px 5px color-mix(in srgb, var(--color-text) 10%, transparent),
    inset -2px -2px 5px rgba(255, 255, 255, 0.8);
  --button-shadow:
    4px 4px 10px color-mix(in srgb, var(--color-text) 14%, transparent),
    -4px -4px 10px rgba(255, 255, 255, 0.85);
  --button-shadow-active:
    inset 3px 3px 7px color-mix(in srgb, var(--color-text) 18%, transparent),
    inset -3px -3px 7px rgba(255, 255, 255, 0.7);
  --button-secondary-bg: var(--color-bg);
  --button-secondary-bg-hover: var(--color-surface-2);
  --overlay-bg: var(--color-bg);
  --overlay-radius: calc(var(--radius-lg) + 6px);
  --overlay-shadow:
    12px 12px 28px color-mix(in srgb, var(--color-text) 18%, transparent),
    -10px -10px 24px rgba(255, 255, 255, 0.6);
  --menu-shadow:
    6px 6px 16px color-mix(in srgb, var(--color-text) 16%, transparent),
    -6px -6px 16px rgba(255, 255, 255, 0.6);
  --topbar-bg: var(--color-bg);
  --table-head-bg: transparent;
  --icon-tile-radius: calc(var(--radius) + 4px);
}
:root[data-theme='dark'] {
  --card-shadow: 8px 8px 18px rgba(0, 0, 0, 0.55), -6px -6px 16px rgba(255, 255, 255, 0.035);
  --control-shadow:
    inset 3px 3px 6px rgba(0, 0, 0, 0.5),
    inset -2px -2px 5px rgba(255, 255, 255, 0.04);
  --button-shadow: 4px 4px 10px rgba(0, 0, 0, 0.55), -3px -3px 8px rgba(255, 255, 255, 0.04);
  --button-shadow-active:
    inset 3px 3px 7px rgba(0, 0, 0, 0.6),
    inset -2px -2px 6px rgba(255, 255, 255, 0.04);
  --overlay-shadow: 12px 12px 28px rgba(0, 0, 0, 0.6), -8px -8px 20px rgba(255, 255, 255, 0.03);
  --menu-shadow: 6px 6px 16px rgba(0, 0, 0, 0.6), -4px -4px 12px rgba(255, 255, 255, 0.03);
}
.stat-icon,
.empty-icon,
.badge {
  box-shadow:
    inset 2px 2px 5px color-mix(in srgb, var(--color-text) 12%, transparent),
    inset -2px -2px 5px rgba(255, 255, 255, 0.8);
}
.nav-link-active {
  box-shadow: inset 2px 2px 5px rgba(0, 0, 0, 0.12),
  inset -2px -2px 5px rgba(255, 255, 255, 0.1);
}
:root[data-theme='dark'] .stat-icon,
:root[data-theme='dark'] .empty-icon,
:root[data-theme='dark'] .badge {
  box-shadow: inset 3px 3px 6px rgba(0, 0, 0, 0.5),
  inset -2px -2px 5px rgba(255, 255, 255, 0.04);
}
""",
    "claymorphism": """
:root {
  --page-bg: color-mix(in srgb, var(--color-primary-soft) 40%, var(--color-bg));
  --heading-weight: var(--weight-bold);
  --card-border: color-mix(in srgb, var(--color-primary) 12%, var(--color-border));
  --card-radius: calc(var(--radius-lg) + 12px);
  --card-shadow:
    0 14px 30px -14px color-mix(in srgb, var(--color-primary) 28%, transparent),
    inset -4px -4px 10px color-mix(in srgb, var(--color-primary) 6%, transparent),
    inset 4px 4px 10px rgba(255, 255, 255, 0.7);
  --control-radius: calc(var(--radius) + 6px);
  --choice-radius: calc(var(--radius-sm) + 2px);
  --control-shadow: inset 2px 3px 6px rgba(15, 23, 42, 0.06);
  --button-shadow:
    0 6px 14px -8px color-mix(in srgb, var(--color-primary) 45%, transparent),
    inset 0 -3px 0 rgba(0, 0, 0, 0.12),
    inset 0 2px 0 rgba(255, 255, 255, 0.25);
  --button-shadow-active: inset 0 2px 4px rgba(0, 0, 0, 0.16);
  --button-lift: 1px;
  --overlay-radius: calc(var(--radius-lg) + 12px);
  --overlay-shadow:
    0 24px 48px -18px rgba(15, 23, 42, 0.4),
    inset 4px 4px 10px rgba(255, 255, 255, 0.6);
  --icon-tile-radius: calc(var(--radius) + 8px);
  --table-head-bg: color-mix(in srgb, var(--color-primary-soft) 60%, var(--color-surface));
  --nav-radius: var(--radius-full);
  --topbar-border: transparent;
}
:root[data-theme='dark'] {
  --page-bg: color-mix(in srgb, var(--color-primary-soft) 30%, var(--color-bg));
  --card-shadow:
    0 14px 30px -14px rgba(0, 0, 0, 0.6),
    inset -4px -4px 10px rgba(0, 0, 0, 0.25),
    inset 4px 4px 10px rgba(255, 255, 255, 0.05);
  --control-shadow: inset 2px 3px 6px rgba(0, 0, 0, 0.35);
  --button-shadow:
    0 6px 14px -8px rgba(0, 0, 0, 0.6),
    inset 0 -3px 0 rgba(0, 0, 0, 0.2),
    inset 0 2px 0 rgba(255, 255, 255, 0.2);
  --overlay-shadow:
    0 24px 48px -18px rgba(0, 0, 0, 0.7),
    inset 4px 4px 10px rgba(255, 255, 255, 0.04);
}
.topbar {
  box-shadow: 0 8px 20px -16px rgba(15, 23, 42, 0.35);
}
.stat-icon,
.empty-icon {
  box-shadow: inset -3px -3px 6px rgba(0, 0, 0, 0.08),
  inset 3px 3px 6px rgba(255, 255, 255, 0.6);
}
""",
    "brutalism": """
:root {
  --heading-weight: 800;
  --heading-tracking: -0.02em;
  --divider: var(--color-text);
  --card-border: var(--color-text);
  --card-border-width: 2px;
  --card-radius: 0px;
  --card-shadow: 4px 4px 0 var(--color-text);
  --control-border: var(--color-text);
  --control-border-hover: var(--color-text);
  --control-border-width: 2px;
  --control-radius: 0px;
  --choice-radius: 0px;
  --button-weight: var(--weight-bold);
  --button-case: uppercase;
  --button-tracking: 0.04em;
  --button-shadow: 3px 3px 0 var(--color-text);
  --button-shadow-hover: 4px 4px 0 var(--color-text);
  --button-shadow-active: 0 0 0 0 transparent;
  --button-lift: 1px;
  --button-secondary-border: var(--color-text);
  --overlay-border: var(--color-text);
  --overlay-border-width: 2px;
  --overlay-radius: 0px;
  --overlay-shadow: 6px 6px 0 var(--color-text);
  --menu-shadow: 4px 4px 0 var(--color-text);
  --table-head-bg: var(--color-text);
  --table-head-text: var(--color-surface);
  --badge-radius: 0px;
  --icon-tile-radius: 0px;
  --nav-radius: 0px;
  --topbar-border: var(--color-text);
}
.btn-primary,
.btn-danger {
  border-color: var(--color-text);
}
.badge,
.stat-icon,
.empty-icon,
.error-icon {
  border: 1px solid currentColor;
  border-radius: 0;
}
.sidebar {
  border-right: 2px solid var(--color-text);
}
.topbar {
  border-bottom-width: 2px;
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
""",
    "skeuomorphism": """
:root {
  --page-bg:
    repeating-linear-gradient(0deg, rgba(0, 0, 0, 0.012) 0 1px, transparent 1px 3px),
    var(--color-bg);
  --divider: var(--color-border-strong);
  --card-bg:
    linear-gradient(
      180deg,
      var(--color-surface),
      color-mix(in srgb, var(--color-surface) 97%, var(--color-text))
    );
  --card-border: var(--color-border-strong);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.8),
    0 1px 2px rgba(0, 0, 0, 0.12),
    0 4px 10px rgba(0, 0, 0, 0.06);
  --control-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.12);
  --button-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.3), 0 1px 2px rgba(0, 0, 0, 0.2);
  --button-shadow-active: inset 0 2px 4px rgba(0, 0, 0, 0.25);
  --button-primary-bg:
    linear-gradient(180deg, var(--color-primary), var(--color-primary-hover));
  --button-primary-bg-hover:
    linear-gradient(180deg, var(--color-primary-hover), var(--color-primary-hover));
  --button-secondary-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --button-secondary-bg-hover:
    linear-gradient(180deg, var(--color-surface-2), var(--color-surface-2));
  --table-head-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --topbar-bg: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  --topbar-border: var(--color-border-strong);
  --overlay-border: var(--color-border-strong);
  --overlay-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7), 0 18px 40px rgba(0, 0, 0, 0.22);
}
:root[data-theme='dark'] {
  --page-bg:
    repeating-linear-gradient(0deg, rgba(255, 255, 255, 0.012) 0 1px, transparent 1px 3px),
    var(--color-bg);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 1px 2px rgba(0, 0, 0, 0.5),
    0 4px 10px rgba(0, 0, 0, 0.35);
  --control-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.5);
  --button-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 1px 2px rgba(0, 0, 0, 0.5);
  --overlay-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 18px 40px rgba(0, 0, 0, 0.6);
}
.card-header {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
}
.btn-primary {
  border-color: var(--color-primary-hover);
}
.stat-icon,
.empty-icon,
.badge {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.5), 0 1px 1px rgba(0, 0, 0, 0.12);
}
.nav-link-active {
  box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.16);
}
.tab-active {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-radius: var(--radius-sm) var(--radius-sm) 0 0;
}
.sidebar {
  box-shadow: 2px 0 8px rgba(0, 0, 0, 0.06);
}
:root[data-theme='dark'] .stat-icon,
:root[data-theme='dark'] .empty-icon,
:root[data-theme='dark'] .badge {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 1px 1px rgba(0, 0, 0, 0.4);
}
""",
    "maximalism": """
:root {
  --page-bg:
    radial-gradient(
      color-mix(in srgb, var(--color-primary) 12%, transparent) 1.5px,
      transparent 1.6px
    ) 0 0 / 22px 22px,
    color-mix(in srgb, var(--color-primary) 6%, var(--color-bg));
  --heading-weight: 800;
  --heading-tracking: -0.02em;
  --card-border: color-mix(in srgb, var(--color-primary) 35%, var(--color-border));
  --card-border-width: 2px;
  --card-shadow: 6px 6px 0 color-mix(in srgb, var(--color-accent) 35%, transparent);
  --control-border: color-mix(in srgb, var(--color-primary) 45%, var(--color-text));
  --control-border-width: 2px;
  --button-weight: 800;
  --button-shadow: 3px 3px 0 var(--color-accent);
  --button-shadow-hover: 4px 4px 0 var(--color-accent);
  --button-shadow-active: 0 0 0 0 transparent;
  --button-lift: 1px;
  --button-secondary-border: var(--color-primary);
  --overlay-border: var(--color-primary);
  --overlay-border-width: 2px;
  --overlay-shadow:
    8px 8px 0 color-mix(in srgb, var(--color-accent) 40%, transparent),
    0 24px 60px rgba(15, 23, 42, 0.25);
  --menu-shadow: 4px 4px 0 color-mix(in srgb, var(--color-accent) 40%, transparent);
  --table-head-bg: var(--color-primary-soft);
  --table-head-text: var(--color-primary);
  --topbar-border: var(--color-primary);
}
:root[data-theme='dark'] {
  --page-bg:
    radial-gradient(
      color-mix(in srgb, var(--color-primary) 10%, transparent) 1.5px,
      transparent 1.6px
    ) 0 0 / 22px 22px,
    color-mix(in srgb, var(--color-primary) 5%, var(--color-bg));
  --card-shadow: 6px 6px 0 color-mix(in srgb, var(--color-accent) 30%, transparent);
  --overlay-shadow:
    8px 8px 0 color-mix(in srgb, var(--color-accent) 30%, transparent),
    0 24px 60px rgba(0, 0, 0, 0.6);
}
.page-header h1 {
  text-decoration: underline;
  text-decoration-color: var(--color-accent);
  text-decoration-thickness: 4px;
  text-underline-offset: 6px;
}
.card-header {
  background: var(--color-primary-soft);
}
.stat-card {
  border-top: 6px solid var(--color-primary);
}
.stat-card:nth-child(2n) {
  border-top-color: var(--color-accent);
}
.btn-secondary {
  color: var(--color-primary);
}
.badge {
  border: 1px solid currentColor;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 4px 0 0 var(--color-accent);
}
.topbar {
  border-bottom-width: 3px;
}
.tab-active {
  border-bottom-width: 3px;
}
""",
    "liquid-glass": """
:root {
  --page-bg:
    radial-gradient(
      at 0% 0%,
      color-mix(in srgb, var(--color-primary) 26%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 0%,
      color-mix(in srgb, var(--color-accent) 22%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 100%,
      color-mix(in srgb, var(--color-primary) 16%, transparent) 0,
      transparent 50%
    ),
    var(--color-bg);
  --card-bg: linear-gradient(
    135deg,
    color-mix(in srgb, var(--color-surface) 80%, transparent),
    color-mix(in srgb, var(--color-surface) 68%, transparent)
  );
  --card-border: color-mix(in srgb, var(--color-border-strong) 55%, rgba(255, 255, 255, 0.5));
  --card-radius: calc(var(--radius-lg) + 10px);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.85),
    inset 0 0 20px rgba(255, 255, 255, 0.15),
    0 12px 32px rgba(15, 23, 42, 0.12);
  --card-blur: blur(22px) saturate(180%);
  --overlay-bg: color-mix(in srgb, var(--color-surface) 88%, transparent);
  --overlay-border:
    color-mix(in srgb, var(--color-border-strong) 55%, rgba(255, 255, 255, 0.5));
  --overlay-radius: calc(var(--radius-lg) + 10px);
  --overlay-blur: blur(22px) saturate(180%);
  --control-radius: calc(var(--radius) + 10px);
  --choice-radius: calc(var(--radius-sm) + 2px);
  --control-bg: color-mix(in srgb, var(--color-surface) 82%, transparent);
  --button-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.4),
    0 6px 16px -8px color-mix(in srgb, var(--color-primary) 55%, transparent);
  --button-secondary-bg: color-mix(in srgb, var(--color-surface) 66%, transparent);
  --topbar-bg: color-mix(in srgb, var(--color-surface) 66%, transparent);
  --topbar-border: color-mix(in srgb, var(--color-border-strong) 50%, rgba(255, 255, 255, 0.5));
  --topbar-blur: blur(22px) saturate(180%);
  --table-head-bg: transparent;
  --table-row-hover: color-mix(in srgb, var(--color-surface-2) 60%, transparent);
  --divider: color-mix(in srgb, var(--color-border-strong) 45%, transparent);
  --icon-tile-radius: 50%;
  --color-backdrop: rgba(10, 12, 20, 0.3);
}
:root[data-theme='dark'] {
  --page-bg:
    radial-gradient(
      at 0% 0%,
      color-mix(in srgb, var(--color-primary) 18%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 0%,
      color-mix(in srgb, var(--color-accent) 14%, transparent) 0,
      transparent 45%
    ),
    var(--color-bg);
  --card-bg: linear-gradient(
    135deg,
    color-mix(in srgb, var(--color-surface) 72%, transparent),
    color-mix(in srgb, var(--color-surface) 60%, transparent)
  );
  --card-border: color-mix(in srgb, var(--color-border-strong) 70%, rgba(255, 255, 255, 0.12));
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.14),
    inset 0 0 20px rgba(255, 255, 255, 0.03),
    0 12px 32px rgba(0, 0, 0, 0.45);
  --overlay-border:
    color-mix(in srgb, var(--color-border-strong) 70%, rgba(255, 255, 255, 0.12));
  --topbar-border:
    color-mix(in srgb, var(--color-border-strong) 70%, rgba(255, 255, 255, 0.12));
  --button-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.25), 0 6px 16px -8px rgba(0, 0, 0, 0.6);
}
@media (min-width: 1024px) {
  .topbar {
    top: var(--space-2);
    margin: var(--space-2) var(--space-3) 0;
    border: 1px solid var(--topbar-border);
    border-radius: var(--radius-full);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), 0 8px 24px rgba(15, 23, 42, 0.1);
  }
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  :root {
    --card-bg: color-mix(in srgb, var(--color-surface) 96%, transparent);
    --overlay-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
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
  }
}
""",
    "spatial": """
:root {
  --page-bg:
    radial-gradient(
      ellipse 80% 60% at 50% -10%,
      color-mix(in srgb, var(--color-primary) 16%, transparent),
      transparent 70%
    ),
    var(--color-bg);
  --card-bg: color-mix(in srgb, var(--color-surface) 88%, transparent);
  --card-border: color-mix(in srgb, var(--color-border-strong) 60%, transparent);
  --card-radius: calc(var(--radius-lg) + 8px);
  --card-shadow:
    0 1px 1px rgba(15, 23, 42, 0.04),
    0 4px 8px rgba(15, 23, 42, 0.05),
    0 16px 32px -8px rgba(15, 23, 42, 0.12),
    0 40px 64px -24px rgba(15, 23, 42, 0.18);
  --card-blur: blur(12px);
  --overlay-radius: calc(var(--radius-lg) + 8px);
  --overlay-shadow:
    0 2px 4px rgba(15, 23, 42, 0.06),
    0 24px 48px -12px rgba(15, 23, 42, 0.25),
    0 64px 96px -32px rgba(15, 23, 42, 0.3);
  --control-radius: calc(var(--radius) + 4px);
  --button-shadow: 0 1px 2px rgba(15, 23, 42, 0.1), 0 6px 14px -8px rgba(15, 23, 42, 0.3);
  --button-lift: 1px;
  --table-head-bg: transparent;
  --divider: color-mix(in srgb, var(--color-border-strong) 50%, transparent);
  --topbar-bg: color-mix(in srgb, var(--color-surface) 86%, transparent);
  --topbar-blur: blur(12px);
}
:root[data-theme='dark'] {
  --card-bg: color-mix(in srgb, var(--color-surface) 82%, transparent);
  --card-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 4px 8px rgba(0, 0, 0, 0.25),
    0 16px 32px -8px rgba(0, 0, 0, 0.4),
    0 40px 64px -24px rgba(0, 0, 0, 0.5);
  --overlay-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 24px 48px -12px rgba(0, 0, 0, 0.6),
    0 64px 96px -32px rgba(0, 0, 0, 0.7);
  --button-shadow: 0 1px 2px rgba(0, 0, 0, 0.4), 0 6px 14px -8px rgba(0, 0, 0, 0.6);
}
@media (min-width: 1024px) {
  .sidebar {
    top: var(--space-3);
    height: calc(100vh - 2 * var(--space-3));
    margin: var(--space-3) 0 var(--space-3) var(--space-3);
    border: 1px solid var(--sidebar-border);
    border-radius: var(--card-radius);
    box-shadow: 0 16px 40px -12px rgba(15, 23, 42, 0.25), 0 2px 6px rgba(15, 23, 42, 0.06);
  }
  .topbar {
    top: var(--space-3);
    margin: var(--space-3) var(--space-3) 0;
    border: 1px solid var(--card-border);
    border-radius: calc(var(--radius-lg) + 4px);
    box-shadow: 0 10px 30px -12px rgba(15, 23, 42, 0.2);
  }
  :root[data-theme='dark'] .sidebar,
  :root[data-theme='dark'] .topbar {
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 16px 40px -12px rgba(0, 0, 0, 0.6);
  }
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  :root {
    --card-bg: var(--color-surface);
    --topbar-bg: var(--color-surface);
  }
}
""",
}

# Added to every style but minimalism (which is the kit as it is): whatever the surfaces do,
# interactive elements keep a visible focus ring, and nothing moves for people who asked so.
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
  .nav-link {
    transition: none !important;
    transform: none !important;
  }
}
"""


def css(style: Style | str | None) -> str:
    """``frontend/src/styles/style.css``: the style layer the kit imports after its components.
    Minimalism is the kit's own look, so its file only says so."""
    chosen = style if isinstance(style, Style) else get(style)
    head = [
        f"/* UI style: {chosen.name}. {chosen.summary}",
        "   Chosen on the platform's Look and feel page. Surfaces only: every colour comes from",
        "   the theme's tokens (theme.css), so any theme combines with any style."
        + (" A browser" if chosen.approximate else ""),
    ]
    if chosen.approximate:
        head.append("   can only approximate this style: blur and layered light, kept on panels.")
    head[-1] += " */"
    body = _layer(chosen.key)
    return "\n".join(head) + "\n" + (body if body else "")


def _layer(key: str) -> str:
    layer = _LAYERS[key].strip()
    return f"{layer}\n{GUARD.lstrip()}" if layer else ""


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
    its base, component and form styles on ``scope``. The component tokens at the top of
    ``components.css`` (``--card-bg: var(--color-surface)``...) land on ``scope`` too, so they
    are computed from the theme's colours, not the defaults. Style layers then apply on top, as
    in the kit."""
    styles = kits.KITS_ROOT / kits.FASTAPI_REACT / "frontend" / "src" / "styles"
    tokens = parse((styles / "tokens.css").read_text(encoding="utf-8"))
    rest = parse(
        "".join(
            (styles / name).read_text(encoding="utf-8")
            for name in ("base.css", "components.css", "forms.css")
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
    "BY_KEY",
    "DEFAULT_STYLE",
    "GUARD",
    "PREVIEW_SCOPE",
    "STYLES",
    "STYLE_FILE",
    "TOKENS_SCOPE",
    "Style",
    "css",
    "get",
    "guide",
    "parse",
    "preview_base_css",
    "preview_css",
]
