"""The UI style catalog: how the application's surfaces look, on top of any colour theme.

A theme (:mod:`aifp.brand.themes`) decides colours, fonts and corners; a style decides what the
surfaces are made of: flat cards or frosted glass, soft extruded shapes or thick ink borders. The
two are independent, so any theme combines with any style: a style's CSS reads every colour from
the theme's tokens (``var(--color-*)``, ``var(--sidebar-*)``) and never names one of its own.

:func:`css` renders ``frontend/src/styles/style.css``, the layer the starter kit imports after its
components, targeting the kit's own class names (``.card``, ``.btn``, ``.input``, ``.table``,
``.sidebar``, ``.modal``...) in light and dark mode (``:root[data-theme='dark']``).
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
# Written against the kit's class names and tokens. Colours come only from the theme's tokens
# (directly or mixed with transparency); light rules first, then the dark ones.

_LAYERS: dict[str, str] = {
    "minimalism": "",
    "bento": """
body {
  background: var(--color-bg);
}
.card,
.stat-card {
  border: 1px solid var(--color-border);
  border-radius: calc(var(--radius-lg) + 10px);
  background: var(--color-surface);
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04);
}
.card-header {
  border-bottom: 0;
  padding: var(--space-5) var(--space-5) 0;
}
.card-title {
  font-size: 17px;
  letter-spacing: -0.01em;
}
.stat-card {
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
  min-height: 140px;
  padding: var(--space-5);
}
.stat-value {
  font-size: 30px;
  letter-spacing: -0.02em;
}
.stat-icon {
  border-radius: calc(var(--radius) + 4px);
}
.grid {
  gap: 14px;
}
.grid-stats {
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
}
.bento-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  grid-auto-rows: minmax(140px, auto);
  grid-auto-flow: dense;
  gap: 14px;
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
.btn {
  border-radius: calc(var(--radius) + 2px);
}
.input {
  border-radius: calc(var(--radius) + 2px);
  background: var(--color-surface-2);
}
.badge {
  border-radius: var(--radius-sm);
}
.nav-link {
  border-radius: calc(var(--radius) + 2px);
}
.table th {
  background: transparent;
}
.toolbar {
  border-bottom: 0;
}
.modal,
.menu,
.toast {
  border-radius: calc(var(--radius-lg) + 10px);
}
@media (max-width: 900px) {
  .bento-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 560px) {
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
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
}
""",
    "glassmorphism": """
body {
  background:
    radial-gradient(
      at 8% 4%,
      color-mix(in srgb, var(--color-primary) 30%, transparent) 0,
      transparent 42%
    ),
    radial-gradient(
      at 92% 10%,
      color-mix(in srgb, var(--color-accent) 26%, transparent) 0,
      transparent 46%
    ),
    radial-gradient(
      at 60% 100%,
      color-mix(in srgb, var(--color-primary) 18%, transparent) 0,
      transparent 50%
    ),
    var(--color-bg);
  background-attachment: fixed;
}
.card,
.stat-card,
.modal,
.menu,
.toast {
  background: color-mix(in srgb, var(--color-surface) 66%, transparent);
  border: 1px solid color-mix(in srgb, var(--color-border-strong) 75%, transparent);
  border-radius: calc(var(--radius-lg) + 6px);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), 0 8px 32px rgba(15, 23, 42, 0.1);
  backdrop-filter: blur(16px) saturate(140%);
  -webkit-backdrop-filter: blur(16px) saturate(140%);
}
.topbar {
  background: color-mix(in srgb, var(--color-surface) 60%, transparent);
  border-bottom-color: color-mix(in srgb, var(--color-border-strong) 60%, transparent);
  backdrop-filter: blur(16px) saturate(140%);
  -webkit-backdrop-filter: blur(16px) saturate(140%);
}
.card-header,
.toolbar,
.pagination,
.modal-header,
.modal-footer {
  border-color: color-mix(in srgb, var(--color-border-strong) 55%, transparent);
}
.table th {
  background: color-mix(in srgb, var(--color-surface-2) 55%, transparent);
}
.table td {
  border-top-color: color-mix(in srgb, var(--color-border) 80%, transparent);
}
.row-clickable:hover td {
  background: color-mix(in srgb, var(--color-surface-2) 60%, transparent);
}
.input {
  background: color-mix(in srgb, var(--color-surface) 78%, transparent);
  border-color: var(--color-border-strong);
}
.btn-secondary {
  background: color-mix(in srgb, var(--color-surface) 60%, transparent);
  border-color: var(--color-border-strong);
}
.btn-primary {
  box-shadow: 0 6px 18px -6px color-mix(in srgb, var(--color-primary) 60%, transparent);
}
.badge {
  border: 1px solid color-mix(in srgb, currentColor 22%, transparent);
}
.stat-icon {
  border: 1px solid color-mix(in srgb, currentColor 18%, transparent);
}
.modal-backdrop {
  background: rgba(10, 12, 20, 0.35);
}
:root[data-theme='dark'] body {
  background:
    radial-gradient(
      at 8% 4%,
      color-mix(in srgb, var(--color-primary) 20%, transparent) 0,
      transparent 42%
    ),
    radial-gradient(
      at 92% 10%,
      color-mix(in srgb, var(--color-accent) 16%, transparent) 0,
      transparent 46%
    ),
    radial-gradient(
      at 60% 100%,
      color-mix(in srgb, var(--color-primary) 12%, transparent) 0,
      transparent 50%
    ),
    var(--color-bg);
  background-attachment: fixed;
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card,
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  background: color-mix(in srgb, var(--color-surface) 58%, transparent);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 8px 32px rgba(0, 0, 0, 0.35);
}
/* Cards in a card (a board's cards, a list's items) never blur: one blur per panel. */
.card .card,
.card .stat-card {
  backdrop-filter: none;
  -webkit-backdrop-filter: none;
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .card,
  .stat-card,
  .modal,
  .menu,
  .toast,
  .topbar {
    background: color-mix(in srgb, var(--color-surface) 94%, transparent);
  }
}
@media (prefers-reduced-transparency: reduce) {
  .card,
  .stat-card,
  .modal,
  .menu,
  .toast,
  .topbar,
  .input,
  .btn-secondary {
    background: var(--color-surface);
    backdrop-filter: none;
    -webkit-backdrop-filter: none;
  }
}
""",
    "neumorphism": """
body {
  background: var(--color-bg);
}
.card,
.stat-card {
  background: var(--color-bg);
  border: 1px solid color-mix(in srgb, var(--color-border) 70%, transparent);
  border-radius: calc(var(--radius-lg) + 8px);
  box-shadow:
    8px 8px 18px color-mix(in srgb, var(--color-text) 13%, transparent),
    -8px -8px 18px rgba(255, 255, 255, 0.85);
}
.card-header,
.toolbar,
.pagination {
  border-color: color-mix(in srgb, var(--color-border) 70%, transparent);
}
.topbar {
  background: var(--color-bg);
  border-bottom: 1px solid var(--color-border);
}
.stat-icon,
.empty-icon {
  box-shadow:
    inset 3px 3px 6px color-mix(in srgb, var(--color-text) 12%, transparent),
    inset -3px -3px 6px rgba(255, 255, 255, 0.8);
}
.btn {
  border-radius: calc(var(--radius) + 4px);
  transition: box-shadow 0.15s, background 0.15s, color 0.15s;
}
.btn-primary,
.btn-secondary,
.btn-danger {
  box-shadow:
    4px 4px 10px color-mix(in srgb, var(--color-text) 16%, transparent),
    -4px -4px 10px rgba(255, 255, 255, 0.85);
}
.btn-secondary {
  background: var(--color-bg);
  border: 1px solid var(--color-border-strong);
}
.btn:active:not(:disabled) {
  box-shadow:
    inset 3px 3px 7px color-mix(in srgb, var(--color-text) 18%, transparent),
    inset -3px -3px 7px rgba(255, 255, 255, 0.7);
}
.input {
  background: var(--color-bg);
  border: 1px solid var(--color-border-strong);
  border-radius: calc(var(--radius) + 2px);
  box-shadow:
    inset 3px 3px 6px color-mix(in srgb, var(--color-text) 10%, transparent),
    inset -3px -3px 6px rgba(255, 255, 255, 0.8);
}
.badge {
  box-shadow:
    inset 1px 1px 3px color-mix(in srgb, var(--color-text) 12%, transparent),
    inset -1px -1px 3px rgba(255, 255, 255, 0.7);
}
.table th {
  background: transparent;
}
.nav-link {
  border-radius: calc(var(--radius) + 2px);
}
.nav-link-active {
  box-shadow: inset 2px 2px 5px rgba(0, 0, 0, 0.12), inset -2px -2px 5px rgba(255, 255, 255, 0.1);
}
.modal,
.menu,
.toast {
  background: var(--color-bg);
  border: 1px solid var(--color-border);
  border-radius: calc(var(--radius-lg) + 8px);
  box-shadow:
    12px 12px 28px color-mix(in srgb, var(--color-text) 18%, transparent),
    -10px -10px 24px rgba(255, 255, 255, 0.6);
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card {
  box-shadow: 8px 8px 18px rgba(0, 0, 0, 0.55), -6px -6px 16px rgba(255, 255, 255, 0.035);
}
:root[data-theme='dark'] .btn-primary,
:root[data-theme='dark'] .btn-secondary,
:root[data-theme='dark'] .btn-danger {
  box-shadow: 4px 4px 10px rgba(0, 0, 0, 0.55), -3px -3px 8px rgba(255, 255, 255, 0.04);
}
:root[data-theme='dark'] .btn:active:not(:disabled) {
  box-shadow: inset 3px 3px 7px rgba(0, 0, 0, 0.6), inset -2px -2px 6px rgba(255, 255, 255, 0.04);
}
:root[data-theme='dark'] .input,
:root[data-theme='dark'] .stat-icon,
:root[data-theme='dark'] .empty-icon,
:root[data-theme='dark'] .badge {
  box-shadow: inset 3px 3px 6px rgba(0, 0, 0, 0.5), inset -2px -2px 5px rgba(255, 255, 255, 0.04);
}
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  box-shadow: 12px 12px 28px rgba(0, 0, 0, 0.6), -8px -8px 20px rgba(255, 255, 255, 0.03);
}
""",
    "claymorphism": """
body {
  background: color-mix(in srgb, var(--color-primary-soft) 45%, var(--color-bg));
}
.card,
.stat-card {
  background: var(--color-surface);
  border: 1px solid color-mix(in srgb, var(--color-primary) 12%, var(--color-border));
  border-radius: calc(var(--radius-lg) + 14px);
  box-shadow:
    0 18px 36px -14px color-mix(in srgb, var(--color-primary) 30%, transparent),
    inset -6px -6px 14px color-mix(in srgb, var(--color-primary) 8%, transparent),
    inset 6px 6px 14px rgba(255, 255, 255, 0.75);
}
.card-header {
  border-bottom: 0;
}
.stat-card {
  transition: transform 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
}
.stat-card:hover {
  transform: translateY(-2px);
}
.stat-icon,
.empty-icon {
  border-radius: calc(var(--radius) + 8px);
  box-shadow: inset -3px -3px 6px rgba(0, 0, 0, 0.08), inset 3px 3px 6px rgba(255, 255, 255, 0.6);
}
h1,
h2,
h3 {
  font-weight: 750;
}
.btn {
  border-radius: 999px;
  transition: transform 0.2s cubic-bezier(0.34, 1.56, 0.64, 1), background 0.15s, box-shadow 0.15s;
}
.btn:hover:not(:disabled) {
  transform: translateY(-1px);
}
.btn:active:not(:disabled) {
  transform: translateY(1px) scale(0.98);
}
.btn-primary {
  box-shadow:
    0 8px 16px -6px color-mix(in srgb, var(--color-primary) 55%, transparent),
    inset 0 -3px 0 rgba(0, 0, 0, 0.16),
    inset 0 2px 0 rgba(255, 255, 255, 0.3);
}
.btn-secondary {
  border: 1px solid var(--color-border-strong);
  box-shadow: 0 6px 14px -8px rgba(15, 23, 42, 0.25), inset 0 -3px 0 rgba(0, 0, 0, 0.05);
}
.input {
  border-radius: calc(var(--radius) + 8px);
  border: 1px solid var(--color-border-strong);
  background: var(--color-surface);
  box-shadow: inset 2px 3px 6px rgba(15, 23, 42, 0.08);
}
.badge {
  padding: 3px 12px;
  box-shadow: inset 0 -2px 0 rgba(0, 0, 0, 0.06);
}
.table th {
  background: color-mix(in srgb, var(--color-primary-soft) 60%, var(--color-surface));
}
.nav-link {
  border-radius: 999px;
}
.topbar {
  border-bottom: 0;
  box-shadow: 0 8px 20px -16px rgba(15, 23, 42, 0.35);
}
.modal,
.menu,
.toast {
  border-radius: calc(var(--radius-lg) + 14px);
  border: 1px solid var(--color-border);
  box-shadow: 0 24px 48px -18px rgba(15, 23, 42, 0.4), inset 4px 4px 10px rgba(255, 255, 255, 0.6);
}
:root[data-theme='dark'] body {
  background: color-mix(in srgb, var(--color-primary-soft) 35%, var(--color-bg));
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card {
  box-shadow:
    0 18px 36px -14px rgba(0, 0, 0, 0.6),
    inset -6px -6px 14px rgba(0, 0, 0, 0.25),
    inset 6px 6px 14px rgba(255, 255, 255, 0.05);
}
:root[data-theme='dark'] .stat-icon,
:root[data-theme='dark'] .empty-icon {
  box-shadow: inset -3px -3px 6px rgba(0, 0, 0, 0.3), inset 3px 3px 6px rgba(255, 255, 255, 0.06);
}
:root[data-theme='dark'] .btn-primary {
  box-shadow:
    0 8px 16px -6px rgba(0, 0, 0, 0.6),
    inset 0 -3px 0 rgba(0, 0, 0, 0.2),
    inset 0 2px 0 rgba(255, 255, 255, 0.25);
}
:root[data-theme='dark'] .input {
  box-shadow: inset 2px 3px 6px rgba(0, 0, 0, 0.35);
}
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  box-shadow: 0 24px 48px -18px rgba(0, 0, 0, 0.7), inset 4px 4px 10px rgba(255, 255, 255, 0.04);
}
""",
    "brutalism": """
body {
  background: var(--color-bg);
}
h1,
h2,
h3 {
  font-weight: 800;
  letter-spacing: -0.02em;
}
.page-header h1 {
  font-size: 30px;
}
.card,
.stat-card {
  background: var(--color-surface);
  border: 2px solid var(--color-text);
  border-radius: 0;
  box-shadow: 6px 6px 0 var(--color-text);
}
.card-header,
.toolbar,
.pagination,
.modal-header,
.modal-footer {
  border-color: var(--color-text);
  border-width: 2px;
}
.stat-icon,
.empty-icon {
  border: 2px solid var(--color-text);
  border-radius: 0;
}
.btn,
.icon-button {
  border-radius: 0;
}
.btn {
  border: 2px solid var(--color-text);
  box-shadow: 3px 3px 0 var(--color-text);
  text-transform: uppercase;
  letter-spacing: 0.04em;
  font-weight: 800;
  transition: transform 0.1s, box-shadow 0.1s, background 0.15s;
}
.btn-ghost {
  border-color: transparent;
  box-shadow: none;
}
.btn:hover:not(:disabled) {
  transform: translate(-1px, -1px);
  box-shadow: 4px 4px 0 var(--color-text);
}
.btn-ghost:hover:not(:disabled) {
  box-shadow: none;
}
.btn:active:not(:disabled) {
  transform: translate(3px, 3px);
  box-shadow: none;
}
.input {
  border: 2px solid var(--color-text);
  border-radius: 0;
}
.badge {
  border: 2px solid currentColor;
  border-radius: 0;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.table th {
  background: var(--color-text);
  color: var(--color-surface);
}
.table td {
  border-top: 2px solid var(--color-border-strong);
}
.sidebar {
  border-right: 3px solid var(--color-text);
}
.topbar {
  border-bottom: 3px solid var(--color-text);
}
.nav-link {
  border-radius: 0;
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 4px 0 0 var(--sidebar-active-text);
}
.tab-active {
  border-bottom-width: 4px;
}
.user-button {
  border: 2px solid var(--color-text);
  border-radius: 0;
}
.modal,
.menu,
.toast {
  border: 3px solid var(--color-text);
  border-radius: 0;
  box-shadow: 8px 8px 0 var(--color-text);
}
.toast {
  border-left-width: 8px;
}
.form-error {
  border: 2px solid var(--color-danger);
  border-radius: 0;
}
""",
    "skeuomorphism": """
body {
  background-color: var(--color-bg);
  background-image:
    repeating-linear-gradient(0deg, rgba(0, 0, 0, 0.014) 0 1px, transparent 1px 3px),
    repeating-linear-gradient(90deg, rgba(0, 0, 0, 0.01) 0 1px, transparent 1px 4px);
}
.card,
.stat-card {
  background: linear-gradient(
      180deg,
      var(--color-surface),
      color-mix(in srgb, var(--color-surface) 96%, var(--color-text))
    );
  border: 1px solid var(--color-border-strong);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.8),
    0 1px 2px rgba(0, 0, 0, 0.12),
    0 6px 14px rgba(0, 0, 0, 0.08);
}
.card-header {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-bottom-color: var(--color-border-strong);
  box-shadow: inset 0 -1px 0 rgba(255, 255, 255, 0.7);
}
.card-title,
.page-header h1 {
  text-shadow: 0 1px 0 rgba(255, 255, 255, 0.7);
}
.stat-icon,
.empty-icon {
  background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.45), rgba(255, 255, 255, 0));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), 0 1px 2px rgba(0, 0, 0, 0.2);
}
.btn {
  border: 1px solid var(--color-border-strong);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6), 0 1px 2px rgba(0, 0, 0, 0.18);
}
.btn-primary {
  background: linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-primary) 90%, white),
      var(--color-primary) 55%,
      var(--color-primary-hover)
    );
  border-color: var(--color-primary-hover);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.35), 0 1px 2px rgba(0, 0, 0, 0.3);
}
.btn-primary:hover:not(:disabled) {
  background: linear-gradient(180deg, var(--color-primary), var(--color-primary-hover));
}
.btn-secondary {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
}
.btn-ghost {
  border-color: transparent;
  box-shadow: none;
}
.btn:active:not(:disabled) {
  box-shadow: inset 0 2px 4px rgba(0, 0, 0, 0.25);
}
.input {
  background: linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-surface) 94%, var(--color-text)),
      var(--color-surface) 40%
    );
  border-color: var(--color-border-strong);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.14), 0 1px 0 rgba(255, 255, 255, 0.7);
}
.badge {
  background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.5), rgba(255, 255, 255, 0));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.5), 0 1px 1px rgba(0, 0, 0, 0.12);
}
.table th {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-bottom: 1px solid var(--color-border-strong);
}
.topbar {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-bottom-color: var(--color-border-strong);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}
.sidebar {
  box-shadow: inset -1px 0 0 rgba(255, 255, 255, 0.05), 2px 0 8px rgba(0, 0, 0, 0.08);
}
.nav-link-active {
  box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.18);
}
.tabs {
  border-bottom-color: var(--color-border-strong);
}
.tab-active {
  background: linear-gradient(180deg, var(--color-surface), var(--color-surface-2));
  border-radius: var(--radius-sm) var(--radius-sm) 0 0;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7), 0 -1px 2px rgba(0, 0, 0, 0.06);
}
.modal,
.menu,
.toast {
  border: 1px solid var(--color-border-strong);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7), 0 18px 40px rgba(0, 0, 0, 0.25);
}
:root[data-theme='dark'] body {
  background-image:
    repeating-linear-gradient(0deg, rgba(255, 255, 255, 0.012) 0 1px, transparent 1px 3px),
    repeating-linear-gradient(90deg, rgba(255, 255, 255, 0.008) 0 1px, transparent 1px 4px);
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 1px 2px rgba(0, 0, 0, 0.5),
    0 6px 14px rgba(0, 0, 0, 0.35);
}
:root[data-theme='dark'] .card-header {
  box-shadow: inset 0 -1px 0 rgba(255, 255, 255, 0.03);
}
:root[data-theme='dark'] .card-title,
:root[data-theme='dark'] .page-header h1 {
  text-shadow: 0 1px 0 rgba(0, 0, 0, 0.6);
}
:root[data-theme='dark'] .btn {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 1px 2px rgba(0, 0, 0, 0.5);
}
:root[data-theme='dark'] .btn-ghost {
  box-shadow: none;
}
:root[data-theme='dark'] .input {
  box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.5), 0 1px 0 rgba(255, 255, 255, 0.04);
}
:root[data-theme='dark'] .stat-icon,
:root[data-theme='dark'] .empty-icon,
:root[data-theme='dark'] .badge {
  background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.1), rgba(255, 255, 255, 0));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08), 0 1px 1px rgba(0, 0, 0, 0.4);
}
:root[data-theme='dark'] .tab-active {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
}
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 18px 40px rgba(0, 0, 0, 0.6);
}
""",
    "maximalism": """
body {
  background:
    radial-gradient(
      color-mix(in srgb, var(--color-primary) 16%, transparent) 1.5px,
      transparent 1.6px
    ) 0 0 / 22px 22px,
    linear-gradient(
      135deg,
      color-mix(in srgb, var(--color-primary) 10%, var(--color-bg)),
      color-mix(in srgb, var(--color-accent) 12%, var(--color-bg))
    );
  background-attachment: fixed;
}
h1,
h2,
h3 {
  font-weight: 800;
  letter-spacing: -0.02em;
}
.page-header h1 {
  font-size: 34px;
  text-decoration: underline;
  text-decoration-color: var(--color-accent);
  text-decoration-thickness: 6px;
  text-underline-offset: 8px;
}
.card,
.stat-card {
  background: var(--color-surface);
  border: 2px solid color-mix(in srgb, var(--color-primary) 40%, var(--color-border));
  border-radius: calc(var(--radius-lg) + 6px);
  box-shadow:
    8px 8px 0 color-mix(in srgb, var(--color-accent) 40%, transparent),
    0 18px 40px -18px color-mix(in srgb, var(--color-primary) 45%, transparent);
}
.card-header {
  background: linear-gradient(
      90deg,
      var(--color-primary-soft),
      color-mix(in srgb, var(--color-accent) 12%, var(--color-surface))
    );
  border-bottom: 2px solid color-mix(in srgb, var(--color-primary) 30%, var(--color-border));
}
.stat-card {
  border-top-width: 8px;
}
.stat-card:nth-child(3n + 1) {
  border-top-color: var(--color-primary);
}
.stat-card:nth-child(3n + 2) {
  border-top-color: var(--color-accent);
}
.stat-card:nth-child(3n) {
  border-top-color: var(--color-warning);
}
.stat-value {
  font-size: 28px;
  font-weight: 800;
}
.stat-icon {
  border-radius: 50%;
  box-shadow: 3px 3px 0 color-mix(in srgb, var(--color-accent) 50%, transparent);
}
.btn {
  border-radius: calc(var(--radius) + 2px);
  font-weight: 800;
  transition: transform 0.15s, box-shadow 0.15s, background 0.15s;
}
.btn-primary {
  background: linear-gradient(135deg, var(--color-primary), var(--color-primary-hover));
  box-shadow: 4px 4px 0 var(--color-accent);
}
.btn-primary:hover:not(:disabled) {
  transform: translate(-1px, -1px);
  box-shadow: 6px 6px 0 var(--color-accent);
}
.btn-secondary {
  border: 2px solid var(--color-primary);
  color: var(--color-primary);
}
.input {
  border: 2px solid color-mix(in srgb, var(--color-primary) 35%, var(--color-border-strong));
  border-radius: calc(var(--radius) + 2px);
}
.badge {
  border: 2px solid currentColor;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.table th {
  background: var(--color-primary-soft);
  color: var(--color-primary);
}
.row-clickable:hover td {
  background: color-mix(in srgb, var(--color-accent) 10%, var(--color-surface));
}
.sidebar {
  background-image: linear-gradient(
      180deg,
      transparent 40%,
      color-mix(in srgb, var(--color-primary) 10%, transparent)
    );
}
.nav-link-active,
.nav-link-active:hover {
  box-shadow: inset 4px 0 0 var(--color-accent);
}
.topbar {
  border-bottom: 3px solid var(--color-primary);
}
.tab-active {
  border-bottom-width: 4px;
}
.modal,
.menu,
.toast {
  border: 2px solid var(--color-primary);
  box-shadow:
    10px 10px 0 color-mix(in srgb, var(--color-accent) 45%, transparent),
    0 24px 60px rgba(15, 23, 42, 0.3);
}
:root[data-theme='dark'] body {
  background:
    radial-gradient(
      color-mix(in srgb, var(--color-primary) 14%, transparent) 1.5px,
      transparent 1.6px
    ) 0 0 / 22px 22px,
    linear-gradient(
      135deg,
      color-mix(in srgb, var(--color-primary) 8%, var(--color-bg)),
      color-mix(in srgb, var(--color-accent) 8%, var(--color-bg))
    );
  background-attachment: fixed;
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card {
  box-shadow:
    8px 8px 0 color-mix(in srgb, var(--color-accent) 35%, transparent),
    0 18px 40px -18px rgba(0, 0, 0, 0.7);
}
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  box-shadow:
    10px 10px 0 color-mix(in srgb, var(--color-accent) 35%, transparent),
    0 24px 60px rgba(0, 0, 0, 0.6);
}
""",
    "liquid-glass": """
body {
  background:
    radial-gradient(
      at 0% 0%,
      color-mix(in srgb, var(--color-primary) 38%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 0%,
      color-mix(in srgb, var(--color-accent) 34%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 100%,
      color-mix(in srgb, var(--color-primary) 26%, transparent) 0,
      transparent 50%
    ),
    radial-gradient(
      at 0% 100%,
      color-mix(in srgb, var(--color-accent) 22%, transparent) 0,
      transparent 50%
    ),
    var(--color-bg);
  background-attachment: fixed;
}
.card,
.stat-card,
.modal,
.menu,
.toast {
  background: linear-gradient(
      135deg,
      color-mix(in srgb, var(--color-surface) 74%, transparent),
      color-mix(in srgb, var(--color-surface) 58%, transparent)
    );
  border: 1px solid color-mix(in srgb, var(--color-border-strong) 60%, rgba(255, 255, 255, 0.5));
  border-radius: calc(var(--radius-lg) + 12px);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.85),
    inset 1px 0 0 rgba(255, 255, 255, 0.4),
    inset 0 -1px 0 rgba(255, 255, 255, 0.2),
    inset 0 0 24px rgba(255, 255, 255, 0.18),
    0 12px 32px rgba(15, 23, 42, 0.14);
  backdrop-filter: blur(22px) saturate(180%);
  -webkit-backdrop-filter: blur(22px) saturate(180%);
}
.topbar {
  margin: var(--space-2) var(--space-3) 0;
  border: 1px solid color-mix(in srgb, var(--color-border-strong) 50%, rgba(255, 255, 255, 0.5));
  border-radius: 999px;
  background: color-mix(in srgb, var(--color-surface) 62%, transparent);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.8), 0 8px 24px rgba(15, 23, 42, 0.12);
  backdrop-filter: blur(22px) saturate(180%);
  -webkit-backdrop-filter: blur(22px) saturate(180%);
}
.card-header,
.toolbar,
.pagination,
.modal-header,
.modal-footer {
  border-color: color-mix(in srgb, var(--color-border-strong) 45%, transparent);
}
.table th {
  background: transparent;
}
.table td {
  border-top-color: color-mix(in srgb, var(--color-border) 70%, transparent);
}
.btn,
.icon-button,
.user-button,
.nav-link,
.badge {
  border-radius: 999px;
}
.btn-primary {
  background: linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-primary) 86%, white),
      var(--color-primary)
    );
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.45),
    0 6px 16px -6px color-mix(in srgb, var(--color-primary) 70%, transparent);
}
.btn-secondary {
  background: color-mix(in srgb, var(--color-surface) 60%, transparent);
  border-color: var(--color-border-strong);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7);
}
.input {
  border-radius: calc(var(--radius) + 6px);
  background: color-mix(in srgb, var(--color-surface) 72%, transparent);
  border-color: var(--color-border-strong);
  box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.08);
}
.stat-icon,
.empty-icon {
  border-radius: 50%;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.7);
}
.modal-backdrop {
  background: rgba(10, 12, 20, 0.3);
}
:root[data-theme='dark'] body {
  background:
    radial-gradient(
      at 0% 0%,
      color-mix(in srgb, var(--color-primary) 24%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 0%,
      color-mix(in srgb, var(--color-accent) 20%, transparent) 0,
      transparent 45%
    ),
    radial-gradient(
      at 100% 100%,
      color-mix(in srgb, var(--color-primary) 16%, transparent) 0,
      transparent 50%
    ),
    var(--color-bg);
  background-attachment: fixed;
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card,
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  background: linear-gradient(
      135deg,
      color-mix(in srgb, var(--color-surface) 66%, transparent),
      color-mix(in srgb, var(--color-surface) 50%, transparent)
    );
  border-color: color-mix(in srgb, var(--color-border-strong) 70%, rgba(255, 255, 255, 0.12));
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.16),
    inset 1px 0 0 rgba(255, 255, 255, 0.06),
    inset 0 0 24px rgba(255, 255, 255, 0.03),
    0 12px 32px rgba(0, 0, 0, 0.45);
}
:root[data-theme='dark'] .topbar {
  border-color: color-mix(in srgb, var(--color-border-strong) 70%, rgba(255, 255, 255, 0.12));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.12), 0 8px 24px rgba(0, 0, 0, 0.4);
}
:root[data-theme='dark'] .btn-primary {
  background: linear-gradient(
      180deg,
      color-mix(in srgb, var(--color-primary) 88%, white),
      var(--color-primary)
    );
}
:root[data-theme='dark'] .btn-secondary,
:root[data-theme='dark'] .stat-icon,
:root[data-theme='dark'] .empty-icon {
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.12);
}
/* Cards in a card (a board's cards, a list's items) never blur: one blur per panel. */
.card .card,
.card .stat-card {
  backdrop-filter: none;
  -webkit-backdrop-filter: none;
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .card,
  .stat-card,
  .modal,
  .menu,
  .toast,
  .topbar {
    background: color-mix(in srgb, var(--color-surface) 94%, transparent);
  }
}
@media (prefers-reduced-transparency: reduce) {
  .card,
  .stat-card,
  .modal,
  .menu,
  .toast,
  .topbar,
  .input,
  .btn-secondary {
    background: var(--color-surface);
    backdrop-filter: none;
    -webkit-backdrop-filter: none;
  }
}
@media (max-width: 900px) {
  .topbar {
    margin: 0;
    border-radius: 0;
  }
}
""",
    "spatial": """
body {
  background:
    radial-gradient(
      ellipse 80% 60% at 50% -10%,
      color-mix(in srgb, var(--color-primary) 22%, transparent),
      transparent 70%
    ),
    radial-gradient(
      ellipse 60% 50% at 100% 110%,
      color-mix(in srgb, var(--color-accent) 14%, transparent),
      transparent 70%
    ),
    var(--color-bg);
  background-attachment: fixed;
}
.card,
.stat-card {
  background: color-mix(in srgb, var(--color-surface) 82%, transparent);
  border: 1px solid color-mix(in srgb, var(--color-border-strong) 65%, transparent);
  border-radius: calc(var(--radius-lg) + 12px);
  box-shadow:
    0 1px 1px rgba(15, 23, 42, 0.04),
    0 4px 8px rgba(15, 23, 42, 0.05),
    0 16px 32px -8px rgba(15, 23, 42, 0.12),
    0 40px 64px -24px rgba(15, 23, 42, 0.2);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
}
.stat-card {
  transition: transform 0.25s ease, box-shadow 0.25s ease;
}
.stat-card:hover {
  transform: translateY(-3px);
  box-shadow:
    0 2px 2px rgba(15, 23, 42, 0.05),
    0 8px 16px rgba(15, 23, 42, 0.07),
    0 24px 44px -10px rgba(15, 23, 42, 0.16),
    0 56px 80px -28px rgba(15, 23, 42, 0.24);
}
.card-header,
.toolbar,
.pagination {
  border-color: color-mix(in srgb, var(--color-border-strong) 50%, transparent);
}
.table th {
  background: transparent;
}
.btn,
.icon-button,
.user-button,
.badge {
  border-radius: 999px;
}
.btn {
  transition: transform 0.2s ease, box-shadow 0.2s ease, background 0.15s;
}
.btn-primary {
  box-shadow:
    0 2px 4px rgba(15, 23, 42, 0.12),
    0 10px 22px -8px color-mix(in srgb, var(--color-primary) 65%, transparent);
}
.btn-primary:hover:not(:disabled) {
  transform: translateY(-1px);
}
.btn-secondary {
  background: color-mix(in srgb, var(--color-surface) 80%, transparent);
  border-color: var(--color-border-strong);
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
}
.input {
  border-radius: calc(var(--radius) + 6px);
  border-color: var(--color-border-strong);
  background: color-mix(in srgb, var(--color-surface) 88%, transparent);
}
.nav-link {
  border-radius: calc(var(--radius) + 4px);
}
.modal,
.menu,
.toast {
  border: 1px solid color-mix(in srgb, var(--color-border-strong) 65%, transparent);
  border-radius: calc(var(--radius-lg) + 12px);
  box-shadow:
    0 2px 4px rgba(15, 23, 42, 0.06),
    0 24px 48px -12px rgba(15, 23, 42, 0.25),
    0 64px 96px -32px rgba(15, 23, 42, 0.35);
}
@media (min-width: 901px) {
  .sidebar {
    top: var(--space-3);
    height: calc(100vh - 2 * var(--space-3));
    margin: var(--space-3) 0 var(--space-3) var(--space-3);
    border: 1px solid var(--sidebar-border);
    border-radius: calc(var(--radius-lg) + 10px);
    box-shadow: 0 16px 40px -12px rgba(15, 23, 42, 0.25), 0 2px 6px rgba(15, 23, 42, 0.06);
  }
  .topbar {
    top: var(--space-3);
    margin: var(--space-3) var(--space-3) 0;
    border: 1px solid color-mix(in srgb, var(--color-border-strong) 60%, transparent);
    border-radius: calc(var(--radius-lg) + 6px);
    background: color-mix(in srgb, var(--color-surface) 80%, transparent);
    box-shadow: 0 10px 30px -12px rgba(15, 23, 42, 0.2);
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
  }
}
:root[data-theme='dark'] .card,
:root[data-theme='dark'] .stat-card {
  background: color-mix(in srgb, var(--color-surface) 78%, transparent);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 4px 8px rgba(0, 0, 0, 0.25),
    0 16px 32px -8px rgba(0, 0, 0, 0.4),
    0 40px 64px -24px rgba(0, 0, 0, 0.55);
}
:root[data-theme='dark'] .stat-card:hover {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.08),
    0 8px 16px rgba(0, 0, 0, 0.3),
    0 24px 44px -10px rgba(0, 0, 0, 0.5),
    0 56px 80px -28px rgba(0, 0, 0, 0.6);
}
:root[data-theme='dark'] .modal,
:root[data-theme='dark'] .menu,
:root[data-theme='dark'] .toast {
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.06),
    0 24px 48px -12px rgba(0, 0, 0, 0.6),
    0 64px 96px -32px rgba(0, 0, 0, 0.7);
}
@media (min-width: 901px) {
  :root[data-theme='dark'] .sidebar,
  :root[data-theme='dark'] .topbar {
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 16px 40px -12px rgba(0, 0, 0, 0.6);
  }
}
/* Cards in a card (a board's cards, a list's items) never blur: one blur per panel. */
.card .card,
.card .stat-card {
  backdrop-filter: none;
  -webkit-backdrop-filter: none;
}
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .card,
  .stat-card,
  .topbar {
    background: var(--color-surface);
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
