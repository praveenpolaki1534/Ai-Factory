"""The theme catalog: the looks an application can be built with.

A theme is a complete visual identity for the starter kit's design system: two palettes (light
and dark), a heading and a body font, a corner radius and the colour of the sign-in page's brand
panel. The kit's components read nothing but these tokens, so choosing a theme restyles the
whole application without a model writing a line of CSS (:func:`css` renders
``frontend/src/styles/theme.css``).

The catalog keeps to the restraint of professional software: one brand colour on calm neutrals,
solid colours rather than multi-colour gradients, and accents used sparingly. Every palette is
checked for contrast by the unit tests (WCAG AA: 4.5:1 for text, including the buttons' text,
the links and the sidebar labels). A person can start from any theme and set their own colours
(:mod:`aifp.brand.custom`).

:func:`suggest` ranks the themes for a product from its domain and summary (no model call).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from typing import Literal

Mode = Literal["light", "dark", "system"]


@dataclass(frozen=True, slots=True)
class Palette:
    bg: str
    surface: str
    surface_2: str
    border: str
    border_strong: str
    text: str
    text_muted: str
    text_faint: str
    primary: str
    primary_hover: str
    primary_soft: str
    on_primary: str
    accent: str
    sidebar_bg: str
    sidebar_border: str
    sidebar_text: str
    sidebar_text_strong: str
    sidebar_section: str
    sidebar_hover_bg: str
    sidebar_active_bg: str
    sidebar_active_text: str
    hero_from: str  # the sign-in page's brand panel: one colour, a shade deeper at its corner
    hero_to: str
    on_hero: str = "#ffffff"


@dataclass(frozen=True, slots=True)
class Font:
    label: str  # as people know it: "IBM Plex Sans"
    family: str  # the CSS family the package declares: "IBM Plex Sans Variable"
    package: str  # the npm package that self-hosts it
    serif: bool = False
    mono: bool = False


@dataclass(frozen=True, slots=True)
class Theme:
    key: str
    name: str
    mood: str
    best_for: tuple[str, ...]  # words of a product's domain this look suits
    heading: Font
    body: Font
    radius: int  # px; small and large radii follow from it
    light: Palette
    dark: Palette
    default_mode: Mode = "system"

    def fonts(self) -> list[Font]:
        return [self.heading] if self.heading == self.body else [self.heading, self.body]


FONT_VERSION = "^5.3.0"  # every @fontsource package of the catalog has a 5.3 release

INTER = Font("Inter", "Inter Variable", "@fontsource-variable/inter")
IBM_PLEX = Font("IBM Plex Sans", "IBM Plex Sans Variable", "@fontsource-variable/ibm-plex-sans")
JAKARTA = Font(
    "Plus Jakarta Sans", "Plus Jakarta Sans Variable", "@fontsource-variable/plus-jakarta-sans"
)
MANROPE = Font("Manrope", "Manrope Variable", "@fontsource-variable/manrope")
FRAUNCES = Font("Fraunces", "Fraunces Variable", "@fontsource-variable/fraunces", serif=True)
DM_SANS = Font("DM Sans", "DM Sans Variable", "@fontsource-variable/dm-sans")
SPACE_GROTESK = Font(
    "Space Grotesk", "Space Grotesk Variable", "@fontsource-variable/space-grotesk"
)
SOURCE_SERIF = Font(
    "Source Serif 4", "Source Serif 4 Variable", "@fontsource-variable/source-serif-4", serif=True
)
LEXEND = Font("Lexend", "Lexend Variable", "@fontsource-variable/lexend")
FIGTREE = Font("Figtree", "Figtree Variable", "@fontsource-variable/figtree")
DM_SERIF = Font("DM Serif Display", "DM Serif Display", "@fontsource/dm-serif-display", serif=True)
RUBIK = Font("Rubik", "Rubik Variable", "@fontsource-variable/rubik")
# The UI styles' typography (aifp.brand.styles): every one OFL-licensed, self-hosted from npm.
GEIST = Font("Geist", "Geist Variable", "@fontsource-variable/geist")
GEIST_MONO = Font("Geist Mono", "Geist Mono Variable", "@fontsource-variable/geist-mono", mono=True)
OUTFIT = Font("Outfit", "Outfit Variable", "@fontsource-variable/outfit")
SORA = Font("Sora", "Sora Variable", "@fontsource-variable/sora")
BALOO = Font("Baloo 2", "Baloo 2 Variable", "@fontsource-variable/baloo-2")
NUNITO = Font("Nunito", "Nunito Variable", "@fontsource-variable/nunito")
JETBRAINS_MONO = Font(
    "JetBrains Mono", "JetBrains Mono Variable", "@fontsource-variable/jetbrains-mono", mono=True
)
SOURCE_SANS = Font("Source Sans 3", "Source Sans 3 Variable", "@fontsource-variable/source-sans-3")
BRICOLAGE = Font(
    "Bricolage Grotesque",
    "Bricolage Grotesque Variable",
    "@fontsource-variable/bricolage-grotesque",
)
INSTRUMENT_SERIF = Font(
    "Instrument Serif", "Instrument Serif", "@fontsource/instrument-serif", serif=True
)
INTER_TIGHT = Font("Inter Tight", "Inter Tight Variable", "@fontsource-variable/inter-tight")

SANS_FALLBACK = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
SERIF_FALLBACK = "Georgia, Cambria, 'Times New Roman', serif"
MONO_FALLBACK = "ui-monospace, 'SFMono-Regular', Menlo, Consolas, monospace"

# A palette reads as a table: several tokens per line, the formatter leaves it as it is.
# fmt: off
THEMES: tuple[Theme, ...] = (
    Theme(
        key="indigo",
        name="Indigo",
        mood="Calm indigo on clean white: the familiar, focused look of business software.",
        best_for=(
            "saas", "b2b", "platform", "management", "crm", "project", "task", "workflow",
            "internal", "tool", "productivity", "erp",
        ),
        heading=INTER,
        body=INTER,
        radius=8,
        light=Palette(
            bg="#f7f8fa", surface="#ffffff", surface_2="#f1f3f7", border="#e4e7ec",
            border_strong="#cdd3dd", text="#111827", text_muted="#4b5563", text_faint="#6b7280",
            primary="#4338ca", primary_hover="#3730a3", primary_soft="#eef0fd",
            on_primary="#ffffff", accent="#0e7490",
            sidebar_bg="#ffffff", sidebar_border="#e4e7ec", sidebar_text="#4b5563",
            sidebar_text_strong="#111827", sidebar_section="#6b7280", sidebar_hover_bg="#f3f4f6",
            sidebar_active_bg="#eef0fd", sidebar_active_text="#3730a3",
            hero_from="#312e81", hero_to="#3730a3",
        ),
        dark=Palette(
            bg="#0b0d12", surface="#12151c", surface_2="#181c25", border="#262b36",
            border_strong="#343b4a", text="#e7e9ee", text_muted="#a1a8b5", text_faint="#6f7684",
            primary="#a5b4fc", primary_hover="#c7d2fe", primary_soft="#22264a",
            on_primary="#11132b", accent="#56b6c2",
            sidebar_bg="#0e1117", sidebar_border="#262b36", sidebar_text="#a1a8b5",
            sidebar_text_strong="#f3f4f6", sidebar_section="#8b93a1", sidebar_hover_bg="#181c25",
            sidebar_active_bg="#22264a", sidebar_active_text="#c7d2fe",
            hero_from="#1e1b4b", hero_to="#272463",
        ),
    ),
    Theme(
        key="corporate",
        name="Corporate Blue",
        mood="Clear blue on neutral greys with IBM Plex: precise, dependable enterprise software.",
        best_for=(
            "enterprise", "corporate", "hr", "recruitment", "payroll", "compliance", "operations",
            "procurement", "inventory", "warehouse", "manufacturing", "telecom", "utility",
            "consulting", "b2b", "admin",
        ),
        heading=IBM_PLEX,
        body=IBM_PLEX,
        radius=4,
        light=Palette(
            bg="#f4f6f8", surface="#ffffff", surface_2="#eef1f4", border="#dde2e8",
            border_strong="#c3cbd5", text="#161a1f", text_muted="#4d5662", text_faint="#6e7783",
            primary="#0f62fe", primary_hover="#0043ce", primary_soft="#edf4ff",
            on_primary="#ffffff", accent="#007d79",
            sidebar_bg="#ffffff", sidebar_border="#dde2e8", sidebar_text="#4d5662",
            sidebar_text_strong="#161a1f", sidebar_section="#5f6873", sidebar_hover_bg="#eef1f4",
            sidebar_active_bg="#edf4ff", sidebar_active_text="#0043ce",
            hero_from="#002d9c", hero_to="#0043ce",
        ),
        dark=Palette(
            bg="#0d0f12", surface="#15181d", surface_2="#1c2026", border="#2a2f37",
            border_strong="#3a414b", text="#eceef1", text_muted="#a5adb8", text_faint="#737b86",
            primary="#78a9ff", primary_hover="#a6c8ff", primary_soft="#0f2a55",
            on_primary="#001141", accent="#2fb5b2",
            sidebar_bg="#111317", sidebar_border="#2a2f37", sidebar_text="#a5adb8",
            sidebar_text_strong="#f2f4f7", sidebar_section="#8d95a0", sidebar_hover_bg="#1c2026",
            sidebar_active_bg="#0f2a55", sidebar_active_text="#a6c8ff",
            hero_from="#001d6c", hero_to="#002d9c",
        ),
    ),
    Theme(
        key="ocean",
        name="Navy",
        mood="Deep navy sidebar and a steady blue: serious, structured and enterprise-ready.",
        best_for=(
            "logistics", "transport", "shipping", "fleet", "insurance", "government", "public",
            "travel", "booking", "real estate", "property", "maritime", "aviation", "legal",
            "defense", "municipal",
        ),
        heading=MANROPE,
        body=MANROPE,
        radius=8,
        light=Palette(
            bg="#f5f7fa", surface="#ffffff", surface_2="#eef2f7", border="#dce3ec",
            border_strong="#c2cdda", text="#0f1b2d", text_muted="#4a5a70", text_faint="#6f7f95",
            primary="#1d4ed8", primary_hover="#1e40af", primary_soft="#e8eefc",
            on_primary="#ffffff", accent="#0f766e",
            sidebar_bg="#0f1e3d", sidebar_border="#1b2d52", sidebar_text="#b9c6dd",
            sidebar_text_strong="#ffffff", sidebar_section="#8ea2c4", sidebar_hover_bg="#1b2d52",
            sidebar_active_bg="#1e3a75", sidebar_active_text="#ffffff",
            hero_from="#0f1e3d", hero_to="#16295a",
        ),
        dark=Palette(
            bg="#070d19", surface="#0d1526", surface_2="#131d31", border="#1f2c45",
            border_strong="#2c3c5a", text="#e4eaf4", text_muted="#9fb0ca", text_faint="#6d7f9c",
            primary="#7fa6f5", primary_hover="#a8c2f8", primary_soft="#13264d",
            on_primary="#06122b", accent="#45b7ac",
            sidebar_bg="#08111f", sidebar_border="#18253d", sidebar_text="#a9b8d0",
            sidebar_text_strong="#ffffff", sidebar_section="#8295b4", sidebar_hover_bg="#111c30",
            sidebar_active_bg="#17305e", sidebar_active_text="#dce6fb",
            hero_from="#0b1730", hero_to="#13264d",
        ),
    ),
    Theme(
        key="scholar",
        name="Royal Scholar",
        mood="Deep navy and muted gold with serif headings: classic, trusted and academic.",
        best_for=(
            "education", "school", "university", "college", "learning", "lms", "course",
            "academy", "training", "student", "exam", "library", "research", "tutoring",
            "institution", "campus",
        ),
        heading=SOURCE_SERIF,
        body=LEXEND,
        radius=6,
        light=Palette(
            bg="#f6f5f1", surface="#ffffff", surface_2="#f0eee7", border="#e2dfd3",
            border_strong="#cfcab8", text="#141b2d", text_muted="#535a6b", text_faint="#858a98",
            primary="#1e3a8a", primary_hover="#172f6e", primary_soft="#e8edf9",
            on_primary="#ffffff", accent="#8a6a2e",
            sidebar_bg="#14213d", sidebar_border="#1f2f52", sidebar_text="#c4cde0",
            sidebar_text_strong="#ffffff", sidebar_section="#cdb07a", sidebar_hover_bg="#1f2f52",
            sidebar_active_bg="#263a66", sidebar_active_text="#f1d9a8",
            hero_from="#14213d", hero_to="#1c2d55",
        ),
        dark=Palette(
            bg="#0b1020", surface="#121a2e", surface_2="#18223a", border="#24304d",
            border_strong="#33416a", text="#e8ebf3", text_muted="#a5adc2", text_faint="#737c95",
            primary="#93b4ff", primary_hover="#b5cbff", primary_soft="#1c2a4f",
            on_primary="#0b1020", accent="#d2b47a",
            sidebar_bg="#0a1124", sidebar_border="#1c2847", sidebar_text="#b1bbd3",
            sidebar_text_strong="#ffffff", sidebar_section="#cdb07a", sidebar_hover_bg="#16213f",
            sidebar_active_bg="#1e2d57", sidebar_active_text="#f1d9a8",
            hero_from="#0f1a33", hero_to="#172a52",
        ),
    ),
    Theme(
        key="clinic",
        name="Clinical",
        mood="Clean white, medical teal and clear type: calm, precise and reassuring.",
        best_for=(
            "health", "healthcare", "hospital", "clinic", "medical", "patient", "doctor",
            "pharmacy", "lab", "laboratory", "dental", "nursing", "appointment", "telehealth",
            "therapy", "care home",
        ),
        heading=FIGTREE,
        body=FIGTREE,
        radius=10,
        light=Palette(
            bg="#f5f9f9", surface="#ffffff", surface_2="#edf5f5", border="#d9e7e7",
            border_strong="#c1d6d6", text="#0f2526", text_muted="#4b6364", text_faint="#7c9394",
            primary="#0f766e", primary_hover="#115e59", primary_soft="#e0f2f1",
            on_primary="#ffffff", accent="#1d5fa8",
            sidebar_bg="#ffffff", sidebar_border="#d9e7e7", sidebar_text="#4b6364",
            sidebar_text_strong="#0f2526", sidebar_section="#567071", sidebar_hover_bg="#edf5f5",
            sidebar_active_bg="#dcf0ee", sidebar_active_text="#115e59",
            hero_from="#0b4f4a", hero_to="#115e59",
        ),
        dark=Palette(
            bg="#071314", surface="#0d1c1d", surface_2="#132627", border="#1d3537",
            border_strong="#2a4749", text="#e2f0f0", text_muted="#9db8b8", text_faint="#6c8889",
            primary="#2dd4bf", primary_hover="#5eead4", primary_soft="#0f3532",
            on_primary="#04201d", accent="#7fb2e5",
            sidebar_bg="#0a1718", sidebar_border="#1d3537", sidebar_text="#9db8b8",
            sidebar_text_strong="#e2f0f0", sidebar_section="#82a2a2", sidebar_hover_bg="#132627",
            sidebar_active_bg="#113b37", sidebar_active_text="#99f6e4",
            hero_from="#083b37", hero_to="#0b4f4a",
        ),
    ),
    Theme(
        key="emerald",
        name="Emerald Finance",
        mood="Emerald on slate with precise numbers: secure, modern money.",
        best_for=(
            "finance", "fintech", "bank", "banking", "payment", "invoice", "accounting",
            "billing", "wallet", "loan", "lending", "investment", "budget", "expense", "tax",
            "fees", "treasury",
        ),
        heading=INTER,
        body=INTER,
        radius=8,
        light=Palette(
            bg="#f4f7f6", surface="#ffffff", surface_2="#edf2f0", border="#dbe4e0",
            border_strong="#c3d1cb", text="#0f1d19", text_muted="#4c5e58", text_faint="#7d8f89",
            primary="#047857", primary_hover="#065f46", primary_soft="#e2f5ee",
            on_primary="#ffffff", accent="#33536b",
            sidebar_bg="#0f172a", sidebar_border="#1e293b", sidebar_text="#a7b4c6",
            sidebar_text_strong="#ffffff", sidebar_section="#7fcdb0", sidebar_hover_bg="#1e293b",
            sidebar_active_bg="#0b3b2f", sidebar_active_text="#a7f3d0",
            hero_from="#0f172a", hero_to="#162238",
        ),
        dark=Palette(
            bg="#070d0c", surface="#0e1614", surface_2="#141f1c", border="#1f2e2a",
            border_strong="#2c3f3a", text="#e4efeb", text_muted="#a1b5ae", text_faint="#6e837c",
            primary="#34d399", primary_hover="#6ee7b7", primary_soft="#0c3328",
            on_primary="#03140f", accent="#8fb0c9",
            sidebar_bg="#0b1120", sidebar_border="#1e293b", sidebar_text="#9fb0c5",
            sidebar_text_strong="#ffffff", sidebar_section="#7fcdb0", sidebar_hover_bg="#162033",
            sidebar_active_bg="#0c3328", sidebar_active_text="#a7f3d0",
            hero_from="#0b1120", hero_to="#121b30",
        ),
    ),
    Theme(
        key="slate",
        name="Slate",
        mood="Cool slate greys with one sky-blue accent: modern, quiet and technical.",
        best_for=(
            "ai", "assistant", "startup", "analytics", "data", "dashboard", "software", "tech",
            "content", "media", "chat", "community", "marketing", "automation", "ml",
        ),
        heading=JAKARTA,
        body=JAKARTA,
        radius=10,
        light=Palette(
            bg="#f6f7f9", surface="#ffffff", surface_2="#f0f2f5", border="#e2e6eb",
            border_strong="#c9d0d9", text="#0f172a", text_muted="#475569", text_faint="#64748b",
            primary="#0369a1", primary_hover="#075985", primary_soft="#e8f3fa",
            on_primary="#ffffff", accent="#475569",
            sidebar_bg="#1e293b", sidebar_border="#2b3648", sidebar_text="#b4bfcd",
            sidebar_text_strong="#ffffff", sidebar_section="#8a97a8", sidebar_hover_bg="#2b3648",
            sidebar_active_bg="#334155", sidebar_active_text="#ffffff",
            hero_from="#1e293b", hero_to="#263347",
        ),
        dark=Palette(
            bg="#0a0f17", surface="#111827", surface_2="#172031", border="#243044",
            border_strong="#334156", text="#e2e8f0", text_muted="#9aa8bb", text_faint="#6b7a90",
            primary="#7dd3fc", primary_hover="#bae6fd", primary_soft="#0c2e44",
            on_primary="#04192a", accent="#94a3b8",
            sidebar_bg="#0b1220", sidebar_border="#1e293b", sidebar_text="#a5b1c2",
            sidebar_text_strong="#f8fafc", sidebar_section="#8392a6", sidebar_hover_bg="#16202f",
            sidebar_active_bg="#1e2d42", sidebar_active_text="#e0f2fe",
            hero_from="#0f172a", hero_to="#172235",
        ),
    ),
    Theme(
        key="graphite",
        name="Graphite",
        mood="Monochrome and editorial with one amber accent: confident and minimal.",
        best_for=(
            "agency", "studio", "portfolio", "architecture", "publishing", "magazine", "news",
            "photography", "law firm", "firm", "documents", "writing", "design", "creative",
        ),
        heading=DM_SERIF,
        body=DM_SANS,
        radius=4,
        light=Palette(
            bg="#f7f7f5", surface="#ffffff", surface_2="#f0f0ed", border="#e2e2de",
            border_strong="#c9c9c3", text="#111111", text_muted="#55554f", text_faint="#85857e",
            primary="#18181b", primary_hover="#000000", primary_soft="#ececea",
            on_primary="#ffffff", accent="#b45309",
            sidebar_bg="#111111", sidebar_border="#222222", sidebar_text="#b5b5ad",
            sidebar_text_strong="#ffffff", sidebar_section="#c99a3c", sidebar_hover_bg="#1f1f1f",
            sidebar_active_bg="#2a2a2a", sidebar_active_text="#f5c46a",
            hero_from="#111111", hero_to="#1f1f1f",
        ),
        dark=Palette(
            bg="#0c0c0c", surface="#151515", surface_2="#1c1c1c", border="#2a2a2a",
            border_strong="#3a3a3a", text="#f2f2ef", text_muted="#b0b0a8", text_faint="#7d7d76",
            primary="#f5f5f4", primary_hover="#ffffff", primary_soft="#262626",
            on_primary="#111111", accent="#e2a64a",
            sidebar_bg="#080808", sidebar_border="#222222", sidebar_text="#a8a8a0",
            sidebar_text_strong="#fafaf9", sidebar_section="#c99a3c", sidebar_hover_bg="#191919",
            sidebar_active_bg="#262626", sidebar_active_text="#f5c46a",
            hero_from="#111111", hero_to="#1c1c1c",
        ),
    ),
    Theme(
        key="burgundy",
        name="Burgundy",
        mood="Deep burgundy on warm greys with a serif voice: established, discreet and premium.",
        best_for=(
            "law", "lawyer", "attorney", "consulting", "wealth", "luxury", "fashion",
            "boutique", "beauty", "salon", "spa", "wedding", "wine", "hotel", "jewelry",
            "cosmetics", "advisory",
        ),
        heading=SOURCE_SERIF,
        body=DM_SANS,
        radius=6,
        light=Palette(
            bg="#f8f6f4", surface="#ffffff", surface_2="#f2efec", border="#e5dfda",
            border_strong="#d1c8c0", text="#1f1a17", text_muted="#5c534d", text_faint="#857b74",
            primary="#8b1e3f", primary_hover="#701632", primary_soft="#f8eaee",
            on_primary="#ffffff", accent="#7a6033",
            sidebar_bg="#fbf9f7", sidebar_border="#e5dfda", sidebar_text="#5c534d",
            sidebar_text_strong="#1f1a17", sidebar_section="#6b615a", sidebar_hover_bg="#f2efec",
            sidebar_active_bg="#f8eaee", sidebar_active_text="#701632",
            hero_from="#4a1022", hero_to="#5c1429",
        ),
        dark=Palette(
            bg="#120d0e", surface="#1a1315", surface_2="#22191c", border="#33262a",
            border_strong="#45343a", text="#f1e9ea", text_muted="#bba9ad", text_faint="#8a777c",
            primary="#e5869e", primary_hover="#f0aabb", primary_soft="#3a1823",
            on_primary="#1e0a10", accent="#c9a66b",
            sidebar_bg="#150f11", sidebar_border="#33262a", sidebar_text="#bba9ad",
            sidebar_text_strong="#f7f0f1", sidebar_section="#a08e93", sidebar_hover_bg="#22191c",
            sidebar_active_bg="#3a1823", sidebar_active_text="#f6c9d4",
            hero_from="#3a0e1b", hero_to="#4a1022",
        ),
    ),
    Theme(
        key="evergreen",
        name="Evergreen",
        mood="Forest green on warm sand with a serif voice: calm, grounded and natural.",
        best_for=(
            "agriculture", "farm", "garden", "sustainability", "environment", "climate",
            "energy", "wellness", "yoga", "nonprofit", "charity", "outdoor", "organic",
            "veterinary", "conservation",
        ),
        heading=FRAUNCES,
        body=DM_SANS,
        radius=10,
        light=Palette(
            bg="#f7f5ef", surface="#fffdf8", surface_2="#f1eee4", border="#e4dfd0",
            border_strong="#d2cbb6", text="#1f2a22", text_muted="#5a6458", text_faint="#8a9285",
            primary="#2f6b4f", primary_hover="#24553e", primary_soft="#e8f2ec",
            on_primary="#ffffff", accent="#8a6a2e",
            sidebar_bg="#f1eee4", sidebar_border="#e4dfd0", sidebar_text="#4d574b",
            sidebar_text_strong="#1f2a22", sidebar_section="#56604f", sidebar_hover_bg="#e6e1d2",
            sidebar_active_bg="#dcebe2", sidebar_active_text="#24553e",
            hero_from="#1f4d3a", hero_to="#24553e",
        ),
        dark=Palette(
            bg="#0f1411", surface="#161d18", surface_2="#1d2620", border="#29352c",
            border_strong="#36463a", text="#e7ede6", text_muted="#a8b5a8", text_faint="#7b897c",
            primary="#7fc49b", primary_hover="#9dd4b3", primary_soft="#1c3326",
            on_primary="#0d1a12", accent="#d2b47a",
            sidebar_bg="#121813", sidebar_border="#29352c", sidebar_text="#a8b5a8",
            sidebar_text_strong="#e7ede6", sidebar_section="#8c9a8d", sidebar_hover_bg="#1d2620",
            sidebar_active_bg="#1f3a2b", sidebar_active_text="#cdebd9",
            hero_from="#163828", hero_to="#1b4332",
        ),
    ),
    Theme(
        key="terracotta",
        name="Terracotta",
        mood="Warm terracotta on stone: welcoming and grounded, for businesses that serve people.",
        best_for=(
            "restaurant", "food", "recipe", "delivery", "hospitality", "events", "tickets",
            "bake", "cafe", "coffee", "catering", "kitchen", "retail", "shop", "shopping",
            "store", "ecommerce", "e-commerce", "marketplace", "grocery", "order", "products",
            "family", "kids", "fitness",
        ),
        heading=RUBIK,
        body=RUBIK,
        radius=12,
        light=Palette(
            bg="#faf7f4", surface="#ffffff", surface_2="#f4efea", border="#e8e0d8",
            border_strong="#d6cabe", text="#221a15", text_muted="#5e5249", text_faint="#887b71",
            primary="#a8432a", primary_hover="#8c3622", primary_soft="#fbede8",
            on_primary="#ffffff", accent="#3f6b5e",
            sidebar_bg="#fcfaf8", sidebar_border="#e8e0d8", sidebar_text="#5e5249",
            sidebar_text_strong="#221a15", sidebar_section="#6e6157", sidebar_hover_bg="#f4efea",
            sidebar_active_bg="#fbede8", sidebar_active_text="#8c3622",
            hero_from="#5a2416", hero_to="#6e2c1b",
        ),
        dark=Palette(
            bg="#14100d", surface="#1c1612", surface_2="#241d18", border="#352b24",
            border_strong="#483b31", text="#f3ece6", text_muted="#bdaea2", text_faint="#8d7e72",
            primary="#ee9a7e", primary_hover="#f5b9a5", primary_soft="#3d2117",
            on_primary="#200d07", accent="#8dbfae",
            sidebar_bg="#17120f", sidebar_border="#352b24", sidebar_text="#bdaea2",
            sidebar_text_strong="#faf4ef", sidebar_section="#a39385", sidebar_hover_bg="#241d18",
            sidebar_active_bg="#3d2117", sidebar_active_text="#f8cfc1",
            hero_from="#3a170e", hero_to="#4a1e12",
        ),
    ),
    Theme(
        key="midnight",
        name="Midnight",
        mood="Dark first, in the quiet greys and clear blue of developer tools.",
        best_for=(
            "developer", "devops", "api", "monitoring", "observability", "security", "cyber",
            "gaming", "crypto", "blockchain", "iot", "infrastructure", "cloud", "hosting",
        ),
        heading=SPACE_GROTESK,
        body=INTER,
        radius=6,
        default_mode="dark",
        light=Palette(
            bg="#f6f8fa", surface="#ffffff", surface_2="#eff2f5", border="#d8dee4",
            border_strong="#c1c9d2", text="#1f2328", text_muted="#59636e", text_faint="#6e7781",
            primary="#0969da", primary_hover="#0550ae", primary_soft="#ddf4ff",
            on_primary="#ffffff", accent="#1a7f37",
            sidebar_bg="#0d1117", sidebar_border="#21262d", sidebar_text="#9da7b3",
            sidebar_text_strong="#ffffff", sidebar_section="#7d8590", sidebar_hover_bg="#161b22",
            sidebar_active_bg="#1c2a3e", sidebar_active_text="#79c0ff",
            hero_from="#0d1117", hero_to="#161b22",
        ),
        dark=Palette(
            bg="#0d1117", surface="#161b22", surface_2="#1c2129", border="#30363d",
            border_strong="#3d444d", text="#e6edf3", text_muted="#9198a1", text_faint="#6e7681",
            primary="#4493f8", primary_hover="#79c0ff", primary_soft="#121d2f",
            on_primary="#0d1117", accent="#3fb950",
            sidebar_bg="#010409", sidebar_border="#21262d", sidebar_text="#9198a1",
            sidebar_text_strong="#f0f6fc", sidebar_section="#7d8590", sidebar_hover_bg="#10161d",
            sidebar_active_bg="#172a45", sidebar_active_text="#a5d6ff",
            hero_from="#0d1117", hero_to="#161b22",
        ),
    ),
)
# fmt: on

BY_KEY = {theme.key: theme for theme in THEMES}
DEFAULT_THEME = "indigo"
SUGGESTIONS = 3
FALLBACK_SUGGESTIONS = (DEFAULT_THEME, "corporate", "slate")


def get(key: str | None) -> Theme:
    """The theme called ``key``; the default one for an unknown or missing key."""
    return BY_KEY.get(key or "", BY_KEY[DEFAULT_THEME])


def suggest(*texts: str | None, limit: int = SUGGESTIONS) -> list[str]:
    """The themes that suit a product best, from words of its domain and summary: each theme
    scores the words of its ``best_for`` list that the texts contain (a word in the domain
    counts double). Ties keep the catalog's order; the default themes fill in."""
    words = [_words(text) for text in texts]
    scores: list[tuple[int, int, str]] = []
    for position, theme in enumerate(THEMES):
        score = 0
        for weight, found in zip((2, 1, 1, 1), words, strict=False):
            score += weight * sum(1 for term in theme.best_for if _has(found, term))
        scores.append((-score, position, theme.key))
    ranked = [key for score, _, key in sorted(scores) if score < 0]
    for key in FALLBACK_SUGGESTIONS:
        if key not in ranked:
            ranked.append(key)
    return ranked[:limit]


def _words(text: str | None) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").lower())) + " "


_ENDINGS = "(?:s|es|r|rs|ry|ies|ing|ed|er|ers|ery)?"


def _has(words: str, term: str) -> bool:
    """``term`` as whole words (``ai`` is not in ``maintain``), plurals included. A term of four
    letters or more also takes the usual endings: ``order`` finds ``ordering``, ``bake`` finds
    ``bakery`` and ``bakes``."""
    tail = _ENDINGS if len(term) >= 4 else "s?"
    return re.search(rf" {re.escape(term)}{tail} ", words) is not None


# ---------------------------------------------------------------- the kit's theme.css


def _rgb(hex_color: str) -> tuple[int, int, int]:
    value = hex_color.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _stack(font: Font) -> str:
    fallback = MONO_FALLBACK if font.mono else SERIF_FALLBACK if font.serif else SANS_FALLBACK
    return f"'{font.family}', {fallback}"


def _tokens(palette: Palette) -> list[str]:
    r, g, b = _rgb(palette.primary)
    names = {f.name: getattr(palette, f.name) for f in fields(palette)}
    lines = [
        f"  --color-{name.replace('_', '-')}: {value};"
        for name, value in names.items()
        if not name.startswith(("sidebar_", "hero_", "on_hero"))
    ]
    lines += [
        f"  --{name.replace('_', '-')}: {value};"
        for name, value in names.items()
        if name.startswith("sidebar_")
    ]
    lines += [
        # One colour, a shade deeper at the far corner: depth without a two-colour gradient.
        f"  --gradient-brand: linear-gradient(135deg, {palette.primary}, {palette.primary_hover});",
        f"  --gradient-hero: linear-gradient(160deg, {palette.hero_from}, {palette.hero_to});",
        f"  --color-on-hero: {palette.on_hero};",
        f"  --focus: 0 0 0 3px rgba({r}, {g}, {b}, 0.35);",
    ]
    return lines


def css(
    theme: Theme,
    mono: Font | None = None,
    accent: Font | None = None,
    *,
    mono_labels: bool = False,
) -> str:
    """``frontend/src/styles/theme.css`` for ``theme``: fonts, radii and both palettes. A UI
    style's typography may add a monospaced face (figures, code; labels too with
    ``mono_labels``) and a display accent."""
    small = max(2, round(theme.radius * 0.6))
    large = round(theme.radius * 1.4)
    extra = [f"  --font-mono: {_stack(mono)};"] if mono is not None else []
    if mono is not None and mono_labels:
        extra.append("  --font-label: var(--font-mono);")
    if accent is not None:
        extra.append(f"  --font-accent: {_stack(accent)};")
    lines = [
        f"/* Theme: {theme.name}. {theme.mood}",
        "   Chosen on the platform's Look and feel page. The design system reads only these",
        "   tokens (and tokens.css): change the look here, never in the components. */",
        ":root {",
        f"  --font-sans: {_stack(theme.body)};",
        f"  --font-heading: {_stack(theme.heading)};",
        *extra,
        f"  --radius-sm: {small}px;",
        f"  --radius: {theme.radius}px;",
        f"  --radius-lg: {large}px;",
        *_tokens(theme.light),
        "}",
        "",
        ":root[data-theme='dark'] {",
        *_tokens(theme.dark),
        "}",
        "",
    ]
    return "\n".join(lines)


def font_imports(theme: Theme, fonts: list[Font] | None = None, owner: str = "") -> str:
    """``frontend/src/styles/fonts.ts``: the theme's self-hosted fonts, or ``fonts`` (a UI
    style's typography, ``owner`` naming whose they are)."""
    whose = owner or f"the {theme.name} theme"
    lines = [f"// The fonts of {whose}, self-hosted from npm (no external calls)."]
    lines += [f"import '{font.package}';" for font in (fonts or theme.fonts())]
    return "\n".join(lines) + "\n"


def font_packages(theme: Theme, fonts: list[Font] | None = None) -> dict[str, str]:
    """The npm packages of the theme's fonts (or ``fonts``), for the frontend's
    ``package.json``."""
    return {font.package: FONT_VERSION for font in (fonts or theme.fonts())}


__all__ = [
    "BY_KEY",
    "DEFAULT_THEME",
    "THEMES",
    "Font",
    "Palette",
    "Theme",
    "css",
    "font_imports",
    "font_packages",
    "get",
    "suggest",
]
