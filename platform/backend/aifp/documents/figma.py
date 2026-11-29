"""The Figma REST API, read-only: what a project's Figma references look like (design.view).

Three reads, each with the organization's Figma sign-in (an OAuth access token, sent as a
bearer token; a personal access token goes in ``X-Figma-Token``), never in a URL:

- :meth:`Figma.frames`: the file's name, its pages and each page's top-level frames;
- :meth:`Figma.node`: one node's layers (``/v1/files/:key/nodes``), for :func:`outline`;
- :meth:`Figma.render`: one node as a PNG (``/v1/images/:key``, then the rendered image's
  download URL), scaled so its long edge is at most :data:`MAX_EDGE_PX`.

Every call goes through the platform's outbound rules and connects only to the addresses they
checked (:mod:`aifp.core.netguard`, :mod:`aifp.core.pinned_http`); redirects are not followed and
answers are capped. :func:`outline` turns a node into a compact layer list (types, names, sizes,
auto layout, fills, strokes, radii, text and its font) plus the palette and type styles it uses.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

import httpx

from aifp.core.netguard import Resolver, UrlRejectedError, check_endpoint, system_resolver
from aifp.core.pinned_http import pinned_transport

API = "https://api.figma.com"
TIMEOUT_S = 30.0
MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_EDGE_PX = 1600
MAX_FRAMES = 60
MAX_LINES = 260
MAX_DEPTH = 8
FRAME_TYPES = frozenset({"FRAME", "COMPONENT", "COMPONENT_SET", "SECTION", "INSTANCE", "GROUP"})


class FigmaError(Exception):
    """A Figma read that failed; ``message`` is safe to show the agent (no token, no body)."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True, slots=True)
class Frame:
    node_id: str
    name: str
    type: str
    width: int | None
    height: int | None


@dataclass(frozen=True, slots=True)
class Page:
    node_id: str
    name: str
    frames: tuple[Frame, ...]


@dataclass(frozen=True, slots=True)
class FileFrames:
    name: str
    pages: tuple[Page, ...]


def _refusal(status: int) -> FigmaError:
    if status in {401, 403}:
        return FigmaError(
            f"Figma refused the token ({status}): the token's account cannot open this file",
            status=status,
        )
    if status == 404:
        return FigmaError("Figma found no such file or node (404)", status=status)
    if status == 429:
        return FigmaError("Figma is limiting requests (429): try again later", status=status)
    return FigmaError(f"Figma answered {status}", status=status)


def _size(node: dict[str, Any]) -> tuple[int | None, int | None]:
    box = node.get("absoluteBoundingBox") or {}
    width, height = box.get("width"), box.get("height")
    return (
        round(width) if isinstance(width, int | float) else None,
        round(height) if isinstance(height, int | float) else None,
    )


class Figma:
    """Figma reads with one token; ``transport`` replaces the network in tests."""

    def __init__(
        self,
        token: str,
        *,
        bearer: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver = system_resolver,
    ) -> None:
        self.token = token
        self.bearer = bearer  # an OAuth token; False: a personal access token
        self.transport = transport
        self.resolver = resolver

    async def _get(self, url: str, *, limit: int, token: bool) -> bytes:
        transport = self.transport
        if transport is None:
            try:
                checked = await check_endpoint(url, allow_private=False, resolver=self.resolver)
            except UrlRejectedError as exc:
                raise FigmaError(f"the address is not allowed: {exc.message}") from None
            transport = pinned_transport(checked)
        headers = {"User-Agent": "aifp-design/1"}
        if token:
            if self.bearer:
                headers["Authorization"] = f"Bearer {self.token}"
            else:
                headers["X-Figma-Token"] = self.token
        try:
            async with (
                httpx.AsyncClient(
                    timeout=TIMEOUT_S, follow_redirects=False, transport=transport
                ) as client,
                client.stream("GET", url, headers=headers) as answer,
            ):
                if not 200 <= answer.status_code < 300:
                    raise _refusal(answer.status_code)
                raw = bytearray()
                async for chunk in answer.aiter_bytes():
                    raw += chunk
                    if len(raw) > limit:
                        raise FigmaError("Figma's answer is too large")
        except httpx.TimeoutException:
            raise FigmaError("Figma did not answer in time") from None
        except httpx.HTTPError as exc:
            raise FigmaError(f"Figma could not be reached ({type(exc).__name__})") from None
        return bytes(raw)

    async def _json(self, path: str) -> dict[str, Any]:
        raw = await self._get(f"{API}{path}", limit=MAX_JSON_BYTES, token=True)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise FigmaError("Figma's answer is not JSON") from None
        if not isinstance(data, dict):
            raise FigmaError("Figma's answer is not an object")
        return data

    async def frames(self, file_key: str) -> FileFrames:
        """The file's pages and their top-level frames (``depth=2``)."""
        data = await self._json(f"/v1/files/{file_key}?depth=2")
        pages: list[Page] = []
        count = 0
        for page in (data.get("document") or {}).get("children") or []:
            frames: list[Frame] = []
            for child in page.get("children") or []:
                if child.get("type") not in FRAME_TYPES or count >= MAX_FRAMES:
                    continue
                width, height = _size(child)
                name = str(child.get("name") or "")[:120]
                kind = str(child.get("type"))
                frames.append(Frame(str(child.get("id")), name, kind, width, height))
                count += 1
            title = str(page.get("name") or "")[:120]
            pages.append(Page(str(page.get("id")), title, tuple(frames)))
        return FileFrames(str(data.get("name") or "")[:160], tuple(pages))

    async def node(self, file_key: str, node_id: str) -> dict[str, Any]:
        """One node's document, its layers to :data:`MAX_DEPTH`."""
        data = await self._json(f"/v1/files/{file_key}/nodes?ids={node_id}&depth={MAX_DEPTH}")
        found = (data.get("nodes") or {}).get(node_id) or {}
        document = found.get("document") if isinstance(found, dict) else None
        if not isinstance(document, dict):
            raise FigmaError(f"Figma has no node {node_id} in this file")
        return document

    async def render(self, file_key: str, node_id: str, node: dict[str, Any] | None) -> bytes:
        """The node as a PNG, its long edge at most :data:`MAX_EDGE_PX` (Figma scales 0.01-4)."""
        width, height = _size(node or {})
        edge = max(width or 0, height or 0)
        scale = min(2.0, MAX_EDGE_PX / edge) if edge else 1.0
        scale = max(0.05, round(scale, 3))
        data = await self._json(f"/v1/images/{file_key}?ids={node_id}&format=png&scale={scale}")
        if data.get("err"):
            raise FigmaError(f"Figma could not render the frame: {str(data['err'])[:200]}")
        url = (data.get("images") or {}).get(node_id)
        if not isinstance(url, str) or not url.startswith("https://"):
            raise FigmaError("Figma rendered nothing for this frame (it may be empty or hidden)")
        # The rendered image's own address: a signed download, no token sent.
        return await self._get(url, limit=MAX_IMAGE_BYTES, token=False)


def _hex(color: dict[str, Any], opacity: float | None = None) -> str:
    def channel(key: str) -> int:
        value = color.get(key, 0)
        return max(0, min(255, round(float(value) * 255))) if isinstance(value, int | float) else 0

    alpha = float(color.get("a", 1)) * (1.0 if opacity is None else float(opacity))
    out = f"#{channel('r'):02x}{channel('g'):02x}{channel('b'):02x}"
    return out if alpha >= 0.995 else f"{out}/{round(alpha * 100)}%"


def _paints(paints: Any) -> list[str]:
    out: list[str] = []
    for paint in paints or []:
        if not isinstance(paint, dict) or paint.get("visible") is False:
            continue
        kind = paint.get("type")
        if kind == "SOLID" and isinstance(paint.get("color"), dict):
            out.append(_hex(paint["color"], paint.get("opacity")))
        elif isinstance(kind, str) and kind.startswith("GRADIENT"):
            stops = [_hex(s["color"]) for s in paint.get("gradientStops") or [] if "color" in s]
            out.append(f"{kind.lower()}({', '.join(stops[:4])})")
        elif kind == "IMAGE":
            out.append("image")
    return out


def outline(node: dict[str, Any]) -> dict[str, Any]:
    """A node as an indented layer list, plus the colours and type styles it uses most."""
    lines: list[str] = []
    palette: Counter[str] = Counter()
    type_styles: Counter[str] = Counter()
    cut = False

    def walk(current: dict[str, Any], depth: int) -> None:
        nonlocal cut
        if current.get("visible") is False:
            return
        if len(lines) >= MAX_LINES:
            cut = True
            return
        kind = str(current.get("type") or "")
        parts = [f'{"  " * depth}{kind.lower()} "{str(current.get("name") or "")[:60]}"']
        width, height = _size(current)
        if width is not None and height is not None:
            parts.append(f"{width}x{height}")
        if current.get("layoutMode") in {"HORIZONTAL", "VERTICAL"}:
            pad = [current.get(k, 0) for k in
                   ("paddingTop", "paddingRight", "paddingBottom", "paddingLeft")]  # fmt: skip
            parts.append(
                f"auto-layout {current['layoutMode'].lower()} gap {current.get('itemSpacing', 0)}"
                f" pad {' '.join(str(round(p)) for p in pad if isinstance(p, int | float))}"
            )
        fills = _paints(current.get("fills"))
        if fills:
            parts.append("fill " + ", ".join(fills[:3]))
            palette.update(f for f in fills if f.startswith("#"))
        strokes = _paints(current.get("strokes"))
        if strokes:
            parts.append(f"stroke {strokes[0]} {current.get('strokeWeight', 1)}px")
        radius = current.get("cornerRadius")
        if isinstance(radius, int | float) and radius:
            parts.append(f"radius {round(radius)}")
        for effect in current.get("effects") or []:
            if isinstance(effect, dict) and effect.get("visible", True):
                parts.append(str(effect.get("type", "")).lower().replace("_", " "))
                break
        if kind == "TEXT":
            style = current.get("style") or {}
            font = (
                f"{style.get('fontFamily', '?')} {style.get('fontWeight', '')} "
                f"{style.get('fontSize', '')}px"
            ).strip()
            type_styles[font] += 1
            words = " ".join(str(current.get("characters") or "").split())
            parts.append(f"{font}: {words[:120]!r}")
        lines.append(" · ".join(parts))
        if kind in {"TEXT", "VECTOR", "BOOLEAN_OPERATION", "STAR", "LINE", "ELLIPSE"}:
            return
        for child in current.get("children") or []:
            if isinstance(child, dict):
                walk(child, depth + 1)

    walk(node, 0)
    return {
        "layers": "\n".join(lines),
        "layers_cut": cut,
        "palette": [c for c, _ in palette.most_common(16)],
        "type_styles": [t for t, _ in type_styles.most_common(12)],
    }


__all__ = ["Figma", "FigmaError", "FileFrames", "Frame", "Page", "outline"]
