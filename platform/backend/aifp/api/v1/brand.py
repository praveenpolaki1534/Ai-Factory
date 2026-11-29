"""Look and feel routes: the generated application's name, tagline, theme, UI style and logo.

- ``GET    /projects/{id}/brand``: the brand with every default filled in, the theme and UI
  style catalogs with the themes suggested for the product, and the logo designer's ideas
  (``project:view``).
- ``PATCH  /projects/{id}/brand``: the name, tagline, theme or UI style; a field left out stays,
  null goes back to the default (``project:manage_sources``, as the scope).
- ``GET    /projects/{id}/brand/styles``: the UI styles with the CSS their previews are drawn
  with: the kit's own design system and each style's layer, scoped (``project:view``).
- ``PUT    /projects/{id}/brand/logo``: upload a logo (multipart field ``file``: SVG, PNG,
  JPEG or WebP, at most 512 KiB; an SVG is rebuilt from its drawing). ``DELETE`` goes back to
  the monogram. ``GET`` serves the logo the application is built with.
- ``POST   /projects/{id}/brand/logo/ideas``: the logo designer proposes four logos (a worker
  job, one model call); ``POST .../ideas/{idea_id}`` makes one of them the logo.

The starter kit applies the brand to a new application (:mod:`aifp.brand.look`).
"""

from __future__ import annotations

import hashlib
import tempfile
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from pydantic import Field

from aifp.api.deps import DbDep, PrincipalDep
from aifp.api.uploads import receive_multipart
from aifp.api.v1.schemas import RequestModel, ResponseModel
from aifp.brand import custom, designer, service, styles, themes
from aifp.brand.look import SVG
from aifp.core.db import tenant_transaction
from aifp.core.errors import field_error
from aifp.documents import design_references
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require

router = APIRouter(tags=["brand"])

MAX_UPLOAD_BYTES = service.MAX_LOGO_BYTES + 64 * 1024  # the multipart framing around the file


class FontOut(ResponseModel):
    label: str
    family: str
    serif: bool


class PaletteOut(ResponseModel):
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
    hero_from: str
    hero_to: str
    on_hero: str


class ThemeOut(ResponseModel):
    key: str
    name: str
    mood: str
    best_for: list[str]
    heading: FontOut
    body: FontOut
    radius: int
    default_mode: Literal["light", "dark", "system"]
    light: PaletteOut
    dark: PaletteOut


class LogoOut(ResponseModel):
    kind: Literal["monogram", "upload", "ai"]
    media_type: str
    url: str = Field(description="Where the logo is served; changes when the logo does.")


class IdeaOut(ResponseModel):
    id: str
    name: str
    concept: str
    svg: str


class IdeasOut(ResponseModel):
    status: Literal["none", "generating", "ready", "failed"]
    items: list[IdeaOut]
    error: str | None
    cost_usd: str | None


HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class ColorsIn(RequestModel):
    """A person's own colours on top of the chosen theme; every text stays readable."""

    primary: HexColor
    accent: HexColor | None = None
    sidebar: Literal["light", "dark", "brand"] = "light"
    corners: Literal["sharp", "rounded", "soft"] | None = None
    fonts: str | None = Field(default=None, max_length=40)

    def chosen(self) -> custom.Custom:
        return custom.Custom(
            primary=self.primary.lower(),
            accent=self.accent.lower() if self.accent else None,
            sidebar=self.sidebar,
            corners=self.corners,
            fonts=self.fonts,
        )


class ColorsOut(ResponseModel):
    primary: str
    accent: str | None
    sidebar: Literal["light", "dark", "brand"]
    corners: Literal["sharp", "rounded", "soft"] | None
    fonts: str | None


class PairingOut(ResponseModel):
    key: str
    label: str
    heading: FontOut
    body: FontOut


class StyleOut(ResponseModel):
    key: str
    name: str
    summary: str
    suits: str
    approximate: bool = Field(description="Only approximated in a browser (blur, layered light).")


class StylePreviewOut(StyleOut):
    css: str = Field(
        description="The style's layer scoped to .ui-style-preview[data-style=<key>], minimalism "
        "(the kit's own look) included."
    )


class StylePreviewsOut(ResponseModel):
    base_css: str = Field(
        description="The kit's tokens (on .ui-style-tokens) and components (in "
        ".ui-style-preview), scoped: the preview's base, under every style's layer."
    )
    styles: list[StylePreviewOut]


class DesignReferenceOut(ResponseModel):
    kind: Literal["figma", "link", "image"] = Field(
        description="A Figma design, a site the person likes, or an attached screenshot."
    )
    label: str
    url: str | None = Field(description="The link; null for a screenshot.")


class BrandOut(ResponseModel):
    app_name: str
    app_name_set: bool = Field(description="False: the project's name is used.")
    tagline: str | None
    tagline_set: bool = Field(description="False: the product summary's first sentence.")
    theme_key: str
    theme_chosen: bool = Field(description="False: the best suggestion is used.")
    style_key: str = Field(description="The UI style the application is built in.")
    style_chosen: bool = Field(description="False: minimalism, the starter kit's own look.")
    suggested: list[str] = Field(description="Theme keys that suit the product, best first.")
    domain: str | None
    colors: ColorsOut | None = Field(description="The person's own colours, when set.")
    effective: ThemeOut = Field(description="The theme the application is built with.")
    highlights: list[str] = Field(description="The sign-in page's lines beside the form.")
    highlights_set: bool = Field(description="False: the product's main modules.")
    logo: LogoOut
    ideas: IdeasOut
    themes: list[ThemeOut]
    styles: list[StyleOut]
    font_pairings: list[PairingOut]
    references: list[DesignReferenceOut] = Field(
        description="The project's design references. When there are any, the application is "
        "built to look like them: the theme and UI style here do not apply to its screens."
    )
    updated_at: datetime | None


class BrandIn(RequestModel):
    """Fields left out stay as they are; null goes back to the default."""

    app_name: str | None = Field(default=None, max_length=service.MAX_NAME)
    tagline: str | None = Field(default=None, max_length=service.MAX_TAGLINE)
    theme_key: str | None = Field(default=None, max_length=40)
    style_key: str | None = Field(default=None, max_length=40)
    colors: ColorsIn | None = None
    highlights: list[Annotated[str, Field(max_length=service.MAX_HIGHLIGHT)]] | None = Field(
        default=None, max_length=service.MAX_HIGHLIGHTS
    )


class PreviewIn(RequestModel):
    theme_key: str = Field(max_length=40)
    colors: ColorsIn | None = None


def _theme(theme: themes.Theme) -> ThemeOut:
    def font(f: themes.Font) -> FontOut:
        return FontOut(label=f.label, family=f.family, serif=f.serif)

    def palette(p: themes.Palette) -> PaletteOut:
        return PaletteOut.model_validate(p)

    return ThemeOut(
        key=theme.key,
        name=theme.name,
        mood=theme.mood,
        best_for=list(theme.best_for),
        heading=font(theme.heading),
        body=font(theme.body),
        radius=theme.radius,
        default_mode=theme.default_mode,
        light=palette(theme.light),
        dark=palette(theme.dark),
    )


CATALOG = [_theme(theme) for theme in themes.THEMES]
STYLES = [
    StyleOut(
        key=style.key,
        name=style.name,
        summary=style.summary,
        suits=style.suits,
        approximate=style.approximate,
    )
    for style in styles.STYLES
]
PAIRINGS = [
    PairingOut(
        key=key,
        label=label,
        heading=FontOut(label=heading.label, family=heading.family, serif=heading.serif),
        body=FontOut(label=body.label, family=body.family, serif=body.serif),
    )
    for key, (label, heading, body) in custom.FONT_PAIRINGS.items()
]


@cache
def _style_previews() -> StylePreviewsOut:
    """The same for every project: rendered once, on first use (it reads the kit's files)."""
    return StylePreviewsOut(
        base_css=styles.preview_base_css(),
        styles=[
            StylePreviewOut(**out.model_dump(), css=styles.preview_css(out.key)) for out in STYLES
        ],
    )


async def _out(db: DbDep, project_id: UUID, brand: service.Brand) -> BrandOut:
    about = await service.product(db, project_id)
    look = await service.look(db, project_id)
    refs = await design_references.get(db, project_id)
    version = hashlib.sha256(look.logo).hexdigest()[:16]
    colors = brand.colors
    return BrandOut(
        app_name=look.app_name,
        app_name_set=brand.app_name is not None,
        tagline=look.tagline,
        tagline_set=brand.tagline is not None,
        theme_key=look.theme.key,
        theme_chosen=look.theme_chosen,
        style_key=look.style.key,
        style_chosen=look.style_chosen,
        suggested=about.suggestions(),
        domain=about.domain,
        colors=ColorsOut.model_validate(colors) if colors is not None else None,
        effective=_theme(look.theme),
        highlights=list(look.highlights),
        highlights_set=bool(brand.highlights),
        logo=LogoOut(
            kind=look.logo_kind,  # type: ignore[arg-type]
            media_type=look.logo_media_type,
            url=f"/api/v1/projects/{project_id}/brand/logo?v={version}",
        ),
        ideas=IdeasOut(
            status=brand.ideas_status,  # type: ignore[arg-type]
            items=[IdeaOut.model_validate(i) for i in brand.ideas if isinstance(i, dict)],
            error=brand.ideas_error,
            cost_usd=brand.ideas_cost_usd,
        ),
        themes=CATALOG,
        styles=STYLES,
        font_pairings=PAIRINGS,
        references=[DesignReferenceOut(kind=r.kind, label=r.label, url=r.url) for r in refs.items],
        updated_at=brand.updated_at,
    )


@router.get("/projects/{project_id}/brand", response_model=BrandOut)
async def get_brand(project_id: UUID, db: DbDep, principal: PrincipalDep) -> BrandOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        return await _out(db, project_id, await service.get(db, project_id))


@router.patch("/projects/{project_id}/brand", response_model=BrandOut)
async def update_brand(
    project_id: UUID, body: BrandIn, db: DbDep, principal: PrincipalDep
) -> BrandOut:
    given: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if "colors" in given:
        given["colors"] = body.colors.chosen() if body.colors is not None else None
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        brand = await service.update(db, access, user_id=principal.user_id, **given)
        return await _out(db, project_id, brand)


@router.get("/projects/{project_id}/brand/styles", response_model=StylePreviewsOut)
async def style_previews(
    project_id: UUID, response: Response, db: DbDep, principal: PrincipalDep
) -> StylePreviewsOut:
    """The UI styles with the CSS the Look and feel page draws their previews with: exactly the
    rules the application gets (``style.css``), scoped, on the kit's own components. The colours
    come from the theme the page sets on the preview, so one answer serves every theme."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
    response.headers["Cache-Control"] = "private, max-age=3600"
    return _style_previews()


@router.post("/projects/{project_id}/brand/preview-theme", response_model=ThemeOut)
async def preview_theme(
    project_id: UUID, body: PreviewIn, db: DbDep, principal: PrincipalDep
) -> ThemeOut:
    """A theme in the person's colours as the platform would build it, without saving: what
    the Look and feel page previews while the colours are being chosen."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
    if body.theme_key not in themes.BY_KEY:
        raise field_error("theme_key", f"The platform has no theme {body.theme_key!r}")
    base = themes.BY_KEY[body.theme_key]
    if body.colors is None:
        return _theme(base)
    chosen = body.colors.chosen()
    problems = custom.validate(chosen)
    if problems:
        raise field_error("colors", "; ".join(problems).capitalize())
    return _theme(custom.customize(base, chosen))


@router.put("/projects/{project_id}/brand/logo", response_model=BrandOut)
async def upload_logo(
    project_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> BrandOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.MANAGE_SOURCES)
    with tempfile.TemporaryDirectory(prefix="aifp-logo-") as tmp:
        form = await receive_multipart(
            request,
            Path(tmp),
            file_field="file",
            max_files=1,
            max_file_bytes=service.MAX_LOGO_BYTES,
            max_total_bytes=MAX_UPLOAD_BYTES,
        )
        received = form.files[0]
        if received.too_large:
            raise field_error("file", f"A logo is at most {service.MAX_LOGO_BYTES // 1024} KB")
        data = received.path.read_bytes()
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        brand = await service.set_logo(db, access, data, user_id=principal.user_id)
        return await _out(db, project_id, brand)


@router.delete("/projects/{project_id}/brand/logo", response_model=BrandOut)
async def remove_logo(project_id: UUID, db: DbDep, principal: PrincipalDep) -> BrandOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        brand = await service.clear_logo(db, access, user_id=principal.user_id)
        return await _out(db, project_id, brand)


@router.get(
    "/projects/{project_id}/brand/logo",
    response_class=Response,
    responses={200: {"content": {"image/svg+xml": {}, "image/png": {}}}},
)
async def get_logo(project_id: UUID, db: DbDep, principal: PrincipalDep) -> Response:
    """The logo the application is built with: the stored one, else the monogram."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        look = await service.look(db, project_id)
    headers = {
        "Cache-Control": "private, max-age=3600",
        "ETag": f'"{hashlib.sha256(look.logo).hexdigest()}"',
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline",
    }
    if look.logo_media_type == SVG:
        # Opened on its own, the drawing still runs nothing and loads nothing.
        headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"
        )
    return Response(content=look.logo, media_type=look.logo_media_type, headers=headers)


@router.post(
    "/projects/{project_id}/brand/logo/ideas",
    response_model=BrandOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def propose_logos(project_id: UUID, db: DbDep, principal: PrincipalDep) -> BrandOut:
    """The logo designer proposes four logos from the brand and the product (one model call
    in a worker; ``ideas.status`` is ``generating`` until they are in)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        brand = await service.request_ideas(db, access, user_id=principal.user_id)
        if brand.ideas_status == "generating":
            await designer.request(
                db, organization_id=access.project.organization_id, project_id=project_id
            )
        return await _out(db, project_id, brand)


@router.post("/projects/{project_id}/brand/logo/ideas/{idea_id}", response_model=BrandOut)
async def use_logo_idea(
    project_id: UUID, idea_id: str, db: DbDep, principal: PrincipalDep
) -> BrandOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        brand = await service.use_idea(db, access, idea_id, user_id=principal.user_id)
        return await _out(db, project_id, brand)


__all__ = ["router"]
