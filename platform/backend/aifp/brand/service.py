"""Project brands: the application's name, tagline, theme, UI style and logo (``project_brands``).

Everything is optional and has a default, so a build never waits for a decision: the project's
name, the first sentence of the product's summary, the theme the catalog suggests for the
product's domain (:func:`aifp.brand.themes.suggest`), the minimalist UI style (the kit's own look)
and a monogram of the initials. The UI style is kept with the person's own colours in the
``custom`` JSON (``custom.style``): no column of its own. A person
changes any of it on the Look and feel page; the starter kit applies the result to a new
application (:func:`look`, :mod:`aifp.brand.look`) and the agents that build screens get it as
their design brief (:func:`design_brief`).

Logos are uploaded (an SVG is rebuilt from its drawing, a PNG, JPEG or WebP image is checked
by its signature) or chosen from the logo designer's ideas (:mod:`aifp.brand.designer`).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.brand import custom as custom_colors
from aifp.brand import look as looks
from aifp.brand import signin, styles, themes
from aifp.brand.svg import UnsafeSvgError, clean, raster_type
from aifp.core.errors import field_error, not_found
from aifp.events.service import emit
from aifp.iam.policy import ProjectPermission
from aifp.projects.models import Project
from aifp.projects.service import ProjectAccess, require

MAX_LOGO_BYTES = 512 * 1024
MAX_NAME = 60
MAX_TAGLINE = 160
SVG = looks.SVG
_KEEP: Any = object()  # a field the request leaves as it is

_COLUMNS = (
    "project_id, app_name, tagline, theme_key, logo_kind, logo_media_type, logo_sha256, "
    "ideas_status, ideas, ideas_error, ideas_cost_usd::text, updated_at, custom"
)
MAX_HIGHLIGHTS = 3
MAX_HIGHLIGHT = 60
# Modules a sign-in page never advertises: the machinery every product has.
_TECHNICAL = re.compile(
    r"\b(auth\w*|access|log ?in|security|audit\w*|admin\w*|platform|settings?|accounts?|"
    r"tenants?|subscriptions?|infrastructure|integrations?|api|notifications?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Brand:
    project_id: UUID
    app_name: str | None = None
    tagline: str | None = None
    theme_key: str | None = None
    logo_kind: str = "none"
    logo_media_type: str | None = None
    logo_sha256: str | None = None
    ideas_status: str = "none"
    ideas: list[dict[str, Any]] = field(default_factory=list)
    ideas_error: str | None = None
    ideas_cost_usd: str | None = None
    updated_at: datetime | None = None
    custom: dict[str, Any] = field(default_factory=dict)

    @property
    def stored(self) -> bool:
        return self.updated_at is not None

    @property
    def colors(self) -> custom_colors.Custom | None:
        """The person's own colours, when set and usable."""
        raw = self.custom.get("colors")
        if not isinstance(raw, dict):
            return None
        try:
            chosen = custom_colors.Custom(**raw)
        except TypeError:
            return None
        return chosen if not custom_colors.validate(chosen) else None

    @property
    def style_key(self) -> str | None:
        """The UI style the person chose, when it is still in the catalog."""
        raw = self.custom.get("style")
        return raw if isinstance(raw, str) and raw in styles.BY_KEY else None

    @property
    def highlights(self) -> tuple[str, ...]:
        raw = self.custom.get("highlights")
        return tuple(h for h in raw if isinstance(h, str) and h) if isinstance(raw, list) else ()


@dataclass(frozen=True, slots=True)
class Product:
    """What the platform knows about the product, for defaults and suggestions."""

    name: str
    description: str | None
    domain: str | None
    summary: str | None
    roles: list[str]
    modules: list[dict[str, Any]] = field(default_factory=list)

    def suggestions(self) -> list[str]:
        return themes.suggest(self.domain, self.summary, self.name, self.description)

    def highlights(self) -> tuple[str, ...]:
        """What the product does, for its sign-in page: the names of its first modules (the
        MVP's first), leaving out the machinery every product has (sign-in, admin, audit)."""
        ordered = sorted(
            enumerate(self.modules),
            key=lambda pair: (
                pair[1].get("release") if isinstance(pair[1].get("release"), int) else 9,
                pair[0],
            ),
        )
        picked: list[str] = []
        for _, module in ordered:
            name = _line(str(module.get("name") or ""), MAX_HIGHLIGHT)
            if name and not _TECHNICAL.search(name) and name not in picked:
                picked.append(name)
            if len(picked) == MAX_HIGHLIGHTS:
                break
        return tuple(picked)

    def motif(self) -> str:
        """The sign-in illustration's motif, from the words of the brief."""
        names = [str(m.get("name") or "") for m in self.modules]
        return signin.motif(self.domain, self.name, self.summary, self.description, names)

    def module_purposes(self) -> tuple[tuple[str, str], ...]:
        """The modules' names and purposes (the MVP's first), for the sign-in page's points
        and preview."""

        def release(module: dict[str, Any]) -> int:
            value = module.get("release")
            return value if isinstance(value, int) else 9

        return tuple(
            (str(m.get("name") or "").strip(), str(m.get("purpose") or "").strip())
            for m in sorted(self.modules, key=release)
            if str(m.get("name") or "").strip()
        )

    def tagline(self) -> str | None:
        """The summary's first sentence, when it is short enough to be a tagline."""
        first = re.split(r"(?<=[.!?])\s", (self.summary or "").strip(), maxsplit=1)[0]
        return first if 0 < len(first) <= MAX_TAGLINE else None


def _line(value: str | None, limit: int) -> str | None:
    cleaned = " ".join(str(value or "").split())[:limit].strip()
    return cleaned or None


async def get(session: AsyncSession, project_id: UUID) -> Brand:
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM project_brands WHERE project_id = :p"),  # noqa: S608
            {"p": project_id},
        )
    ).first()
    return Brand(project_id) if row is None else Brand(*row)


async def product(session: AsyncSession, project_id: UUID) -> Product:
    name, description = (
        await session.execute(
            text("SELECT name, description FROM projects WHERE id = :p"), {"p": project_id}
        )
    ).one()
    scope = (
        await session.execute(
            text(
                "SELECT domain, summary, roles, modules FROM project_scopes WHERE project_id = :p "
                "AND status IN ('approved', 'proposed') "
                "ORDER BY (status = 'approved') DESC, version DESC LIMIT 1"
            ),
            {"p": project_id},
        )
    ).first()
    roles = (
        [str(r["name"]) for r in scope[2] if isinstance(r, dict) and r.get("name")]
        if scope is not None
        else []
    )
    return Product(
        name=name,
        description=description,
        domain=scope[0] if scope is not None else None,
        summary=scope[1] if scope is not None else None,
        roles=roles,
        modules=[m for m in scope[3] if isinstance(m, dict)] if scope is not None else [],
    )


async def _ensure(session: AsyncSession, project: Project) -> None:
    await session.execute(
        text(
            "INSERT INTO project_brands (organization_id, project_id) VALUES (:o, :p) "
            "ON CONFLICT (project_id) DO NOTHING"
        ),
        {"o": project.organization_id, "p": project.id},
    )


async def _changed(session: AsyncSession, project: Project, what: str) -> Brand:
    await emit(
        session,
        organization_id=project.organization_id,
        project_id=project.id,
        type="project.updated",
        data={"brand": what},
    )
    return await get(session, project.id)


async def update(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    user_id: UUID,
    app_name: str | None = _KEEP,
    tagline: str | None = _KEEP,
    theme_key: str | None = _KEEP,
    colors: custom_colors.Custom | None = _KEEP,
    highlights: list[str] | None = _KEEP,
    style_key: str | None = _KEEP,
) -> Brand:
    """Set the name, tagline, theme, UI style, own colours or sign-in highlights; a field left
    out stays, None goes back to the default."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    values: dict[str, Any] = {}
    if app_name is not _KEEP:
        values["app_name"] = _line(app_name, MAX_NAME)
    if tagline is not _KEEP:
        values["tagline"] = _line(tagline, MAX_TAGLINE)
    if theme_key is not _KEEP:
        if theme_key is not None and theme_key not in themes.BY_KEY:
            raise field_error("theme_key", f"The platform has no theme {theme_key!r}")
        values["theme_key"] = theme_key
    if style_key is not _KEEP and style_key is not None and style_key not in styles.BY_KEY:
        raise field_error("style_key", f"The platform has no UI style {style_key!r}")
    await _ensure(session, project)
    if colors is not _KEEP or highlights is not _KEEP or style_key is not _KEEP:
        current = dict((await get(session, project.id)).custom)
        if colors is not _KEEP:
            if colors is None:
                current.pop("colors", None)
            else:
                problems = custom_colors.validate(colors)
                if problems:
                    raise field_error("colors", "; ".join(problems).capitalize())
                current["colors"] = asdict(colors)
        if highlights is not _KEEP:
            lines = [
                line
                for line in (_line(h, MAX_HIGHLIGHT) for h in highlights or [])
                if line is not None
            ][:MAX_HIGHLIGHTS]
            if lines:
                current["highlights"] = lines
            else:
                current.pop("highlights", None)
        if style_key is not _KEEP:
            if style_key is None:
                current.pop("style", None)
            else:
                current["style"] = style_key
        values["custom"] = json.dumps(current)
    if values:
        assignments = ", ".join(  # fixed column names
            f"{column} = CAST(:{column} AS jsonb)"
            if column == "custom"
            else f"{column} = :{column}"
            for column in values
        )
        await session.execute(
            text(
                f"UPDATE project_brands SET {assignments}, updated_by = :u "  # noqa: S608
                "WHERE project_id = :p"
            ),
            {**values, "u": user_id, "p": project.id},
        )
    return await _changed(session, project, "updated")


def read_logo(data: bytes) -> tuple[bytes, str]:
    """An uploaded logo as the platform keeps it: (bytes, media type). Raises a field error
    that says what is wrong."""
    if not data:
        raise field_error("file", "The file is empty")
    if len(data) > MAX_LOGO_BYTES:
        raise field_error("file", f"A logo is at most {MAX_LOGO_BYTES // 1024} KB")
    media_type = raster_type(data)
    if media_type is not None:
        return data, media_type
    if b"<svg" not in data[:4096].lower():
        raise field_error("file", "Upload an SVG, PNG, JPEG or WebP image")
    try:
        return clean(data).encode("utf-8"), SVG
    except UnsafeSvgError as exc:
        raise field_error("file", f"This SVG cannot be used as a logo: {exc}") from exc


async def _store_logo(
    session: AsyncSession, project: Project, data: bytes, media_type: str, kind: str, user: UUID
) -> Brand:
    await _ensure(session, project)
    await session.execute(
        text(
            "UPDATE project_brands SET logo = :d, logo_media_type = :m, logo_kind = :k, "
            "logo_sha256 = :s, updated_by = :u WHERE project_id = :p"
        ),
        {
            "d": data,
            "m": media_type,
            "k": kind,
            "s": hashlib.sha256(data).hexdigest(),
            "u": user,
            "p": project.id,
        },
    )
    return await _changed(session, project, "logo")


async def set_logo(
    session: AsyncSession, access: ProjectAccess, data: bytes, *, user_id: UUID
) -> Brand:
    require(access, ProjectPermission.MANAGE_SOURCES)
    kept, media_type = read_logo(data)
    return await _store_logo(session, access.project, kept, media_type, "upload", user_id)


async def clear_logo(session: AsyncSession, access: ProjectAccess, *, user_id: UUID) -> Brand:
    """Back to the monogram."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    await _ensure(session, project)
    await session.execute(
        text(
            "UPDATE project_brands SET logo = NULL, logo_media_type = NULL, logo_kind = 'none', "
            "logo_sha256 = NULL, updated_by = :u WHERE project_id = :p"
        ),
        {"u": user_id, "p": project.id},
    )
    return await _changed(session, project, "logo")


async def stored_logo(session: AsyncSession, project_id: UUID) -> tuple[bytes, str] | None:
    row = (
        await session.execute(
            text(
                "SELECT logo, logo_media_type FROM project_brands WHERE project_id = :p "
                "AND logo IS NOT NULL"
            ),
            {"p": project_id},
        )
    ).first()
    return None if row is None else (bytes(row[0]), str(row[1]))


async def request_ideas(session: AsyncSession, access: ProjectAccess, *, user_id: UUID) -> Brand:
    """Mark the logo ideas as being designed; the caller queues the designer. Ideas being
    designed already are not asked for twice."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    await _ensure(session, project)
    await session.execute(
        text(
            "UPDATE project_brands SET ideas_status = 'generating', ideas_error = NULL, "
            "updated_by = :u WHERE project_id = :p AND ideas_status <> 'generating'"
        ),
        {"u": user_id, "p": project.id},
    )
    return await _changed(session, project, "ideas")


async def store_ideas(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    ideas: list[dict[str, str]],
    cost_usd: float,
) -> None:
    await session.execute(
        text(
            "UPDATE project_brands SET ideas_status = 'ready', ideas = CAST(:i AS jsonb), "
            "ideas_error = NULL, ideas_cost_usd = :c WHERE project_id = :p "
            "AND ideas_status = 'generating'"
        ),
        {"i": json.dumps(ideas), "c": round(cost_usd, 6), "p": project_id},
    )
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="project.updated",
        data={"brand": "ideas"},
    )


async def fail_ideas(
    session: AsyncSession, *, organization_id: UUID, project_id: UUID, error: str
) -> None:
    await session.execute(
        text(
            "UPDATE project_brands SET ideas_status = 'failed', ideas_error = :e "
            "WHERE project_id = :p AND ideas_status = 'generating'"
        ),
        {"e": error[:2000], "p": project_id},
    )
    await emit(
        session,
        organization_id=organization_id,
        project_id=project_id,
        type="project.updated",
        data={"brand": "ideas"},
    )


async def use_idea(
    session: AsyncSession, access: ProjectAccess, idea_id: str, *, user_id: UUID
) -> Brand:
    """Make one of the designer's ideas the logo."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    brand = await get(session, access.project.id)
    idea = next((i for i in brand.ideas if i.get("id") == idea_id), None)
    if idea is None:
        raise not_found()
    try:
        svg = clean(str(idea.get("svg") or ""))
    except UnsafeSvgError as exc:  # stored ideas are clean already; never trust them blindly
        raise field_error("idea", f"This idea cannot be used: {exc}") from exc
    return await _store_logo(session, access.project, svg.encode("utf-8"), SVG, "ai", user_id)


async def look(
    session: AsyncSession, project_id: UUID, *, name: str = "", tagline: str = ""
) -> looks.Look:
    """The brand as an application is built with it, every default filled in: ``name`` and
    ``tagline`` come before the project's own when the brand sets none."""
    brand = await get(session, project_id)
    about = await product(session, project_id)
    theme = effective_theme(brand, about)
    app_name = brand.app_name or _line(name, MAX_NAME) or about.name
    stored = await stored_logo(session, project_id)
    if stored is not None:
        logo, media_type, kind = stored[0], stored[1], brand.logo_kind
    else:
        logo, media_type, kind = looks.monogram(app_name, theme).encode("utf-8"), SVG, "monogram"
    return looks.Look(
        app_name=app_name,
        tagline=brand.tagline or _line(tagline, MAX_TAGLINE) or about.tagline(),
        theme=theme,
        theme_chosen=brand.theme_key is not None,
        logo=logo,
        logo_media_type=media_type,
        logo_kind=kind,
        highlights=brand.highlights or about.highlights(),
        customized=brand.colors is not None,
        style=styles.get(brand.style_key),
        style_chosen=brand.style_key is not None,
        fonts_chosen=brand.colors is not None and brand.colors.fonts is not None,
        motif=about.motif(),
        modules=about.module_purposes(),
    )


def effective_theme(brand: Brand, about: Product) -> themes.Theme:
    """The chosen theme (else the best suggestion), in the person's own colours when set."""
    theme = themes.get(brand.theme_key or about.suggestions()[0])
    colors = brand.colors
    return custom_colors.customize(theme, colors) if colors is not None else theme


def design_brief(look: looks.Look, *, follows_references: bool = False) -> str:
    """What the agents that build screens must know about the look (a few hundred tokens).
    With design references the references decide the look: only the name and logo are said."""
    if follows_references:
        return "\n".join(
            [
                "The application's name and logo (from the platform's Look and feel page); its "
                "look comes from the design references:",
                f"- Name: {look.app_name}." + (f" Tagline: {look.tagline}" if look.tagline else ""),
                f"- Logo: frontend/public{look.logo_path} (APP_LOGO in "
                "frontend/src/app/config.ts), unless the references show the product's own logo.",
            ]
        )
    theme, light, dark = look.theme, look.theme.light, look.theme.dark
    typography = looks.typography(look)
    fonts = (
        typography.describe()
        if look.style_chosen and not look.fonts_chosen
        else f"{theme.heading.label} for every text"
        if theme.heading == theme.body
        else f"{theme.heading.label} for headings, {theme.body.label} for body text"
    )
    lines = [
        "The application's look (chosen on the platform's Look and feel page):",
        f"- Name: {look.app_name}." + (f" Tagline: {look.tagline}" if look.tagline else ""),
        f"- Theme: {theme.name}. {theme.mood}",
        f"- Fonts: {fonts}, self-hosted from npm.",
        f"- Colours, light / dark: primary {light.primary} / {dark.primary}, accent "
        f"{light.accent} / {dark.accent}, background {light.bg} / {dark.bg}, sidebar "
        f"{light.sidebar_bg} / {dark.sidebar_bg}.",
        f"- Corners: {theme.radius} px radius. Default appearance: {theme.default_mode}.",
        f"- UI style: {look.style.name}"
        + (" (a browser approximation)" if look.style.approximate else "")
        + f". {look.style.summary} It governs the surfaces (cards, panels, buttons, inputs, "
        "shadows, borders, blur, backgrounds), the type roles, the icon stroke, the chart "
        "palette (var(--chart-1..6)) and the motion; follow its guide. Sign-in pages: the "
        f"{look.style.auth_layout} layout of frontend/src/auth/ (keep it).",
        f"- Logo: frontend/public{look.logo_path} (APP_LOGO in frontend/src/app/config.ts).",
        "Rules: style every screen with the design tokens (the CSS variables of "
        "frontend/src/styles/tokens.css and theme.css) and the components of "
        "frontend/src/components; never hard-code a colour, font or radius in a component. "
        "When the project has frontend/src/styles/theme.css, the theme lives there: a change "
        "of look changes that file. A project without it applies these colours and fonts "
        "through its own theme or token file, never screen by screen. The UI style's surfaces "
        "live in frontend/src/styles/style.css (imported after the components): change "
        "surfaces there or in shared components, with theme tokens only.",
    ]
    return "\n".join(lines)


__all__ = [
    "MAX_LOGO_BYTES",
    "Brand",
    "Product",
    "clear_logo",
    "design_brief",
    "fail_ideas",
    "get",
    "look",
    "product",
    "read_logo",
    "request_ideas",
    "set_logo",
    "store_ideas",
    "stored_logo",
    "update",
    "use_idea",
]
