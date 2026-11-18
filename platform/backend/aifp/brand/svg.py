"""Logo images: an SVG keeps its drawing and nothing else.

An SVG is a document: it can run scripts, load other files and react to events. A logo needs
none of that, and the generated application serves its logo from its own origin, so
:func:`clean` rebuilds every SVG from an allowlist of drawing elements and attributes and
refuses the rest: scripts, event handlers, ``foreignObject``, images, animation and links
outside the document (only ``#id`` references). Styles stay (design tools export their colours
as CSS), without imports, fonts or external ``url()``. Metadata that editors leave behind is
dropped. Raster logos are checked by their signature (:func:`raster_type`).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # parsed only after DTDs and entities are refused

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"
XML_SPACE = f"{{{XML_NS}}}space"
MAX_BYTES = 256 * 1024
MAX_ELEMENTS = 3000

DRAWING = frozenset(
    {
        "svg", "g", "defs", "symbol", "use", "path", "circle", "ellipse", "rect", "line",
        "polyline", "polygon", "text", "tspan", "textPath", "linearGradient", "radialGradient",
        "stop", "pattern", "clipPath", "mask", "style", "switch",
        "filter", "feGaussianBlur", "feOffset", "feBlend", "feColorMatrix", "feComposite",
        "feFlood", "feMerge", "feMergeNode", "feDropShadow", "feMorphology",
    }
)  # fmt: skip
# Left out quietly: what editors and exporters add that draws nothing.
DROPPED = frozenset({"title", "desc", "metadata", "namedview", "sodipodi:namedview"})
ATTRIBUTES = frozenset(
    {
        "id", "class", "style", "viewBox", "width", "height", "x", "y", "x1", "y1", "x2", "y2",
        "cx", "cy", "r", "rx", "ry", "fx", "fy", "fr", "d", "points", "pathLength",
        "transform", "fill", "fill-opacity", "fill-rule", "clip-rule", "stroke",
        "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
        "stroke-dasharray", "stroke-dashoffset", "stroke-opacity", "opacity", "color",
        "offset", "stop-color", "stop-opacity", "gradientUnits", "gradientTransform",
        "spreadMethod", "patternUnits", "patternContentUnits", "patternTransform",
        "clipPathUnits", "maskUnits", "maskContentUnits", "clip-path", "mask", "filter",
        "filterUnits", "primitiveUnits", "in", "in2", "result", "stdDeviation", "dx", "dy",
        "mode", "operator", "k1", "k2", "k3", "k4", "type", "values", "flood-color",
        "flood-opacity", "radius", "preserveAspectRatio", "visibility", "display",
        "font-family", "font-size", "font-weight", "font-style", "letter-spacing",
        "text-anchor", "dominant-baseline", "alignment-baseline", "textLength",
        "lengthAdjust", "startOffset", "href", "version", "xml:space", "vector-effect",
        "shape-rendering", "paint-order", "mix-blend-mode", "isolation", "role",
        "aria-label", "aria-hidden", "focusable",
    }
)  # fmt: skip
TEXT_ELEMENTS = frozenset({"text", "tspan", "textPath", "style"})

_DECLARATIONS = re.compile(r"<!\s*(DOCTYPE|ENTITY|ELEMENT|ATTLIST)", re.IGNORECASE)
_DANGEROUS = re.compile(
    r"javascript:|vbscript:|data:|expression\s*\(|@import|@font-face|behavior\s*:|-moz-binding",
    re.IGNORECASE,
)
_URL = re.compile(r"url\s*\(([^)]*)\)", re.IGNORECASE)
_LOCAL_REF = re.compile(r"\s*['\"]?#[A-Za-z_][\w.:-]*['\"]?\s*")


class UnsafeSvgError(ValueError):
    """The file is not an SVG the platform will keep; the message says why."""


def _local(tag: str) -> tuple[str | None, str]:
    if tag.startswith("{"):
        namespace, _, name = tag[1:].partition("}")
        return namespace, name
    return None, tag


def _check_text(value: str, where: str) -> str:
    if _DANGEROUS.search(value):
        raise UnsafeSvgError(f"{where} loads or runs something")
    for match in _URL.finditer(value):
        if not _LOCAL_REF.fullmatch(match.group(1)):
            raise UnsafeSvgError(f"{where} refers to something outside the drawing")
    return value


def clean(raw: str | bytes, *, max_bytes: int = MAX_BYTES, max_elements: int = MAX_ELEMENTS) -> str:
    """The SVG rebuilt from its drawing only; raises :class:`UnsafeSvgError` with the reason."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UnsafeSvgError("the file is not UTF-8 text") from exc
    if len(raw.encode("utf-8")) > max_bytes:
        raise UnsafeSvgError(f"the drawing is larger than {max_bytes // 1024} KB")
    if _DECLARATIONS.search(raw):
        raise UnsafeSvgError("document type and entity declarations are not allowed")
    try:
        source = ET.fromstring(raw)  # noqa: S314 - no DTD or entity can reach the parser
    except ET.ParseError as exc:
        raise UnsafeSvgError(f"the file is not well-formed SVG ({exc})") from exc
    namespace, name = _local(source.tag)
    if name != "svg" or namespace not in (SVG_NS, None):
        raise UnsafeSvgError("the file is not an SVG drawing")

    count = 0

    def rebuild(element: ET.Element) -> ET.Element | None:
        nonlocal count
        element_ns, element_name = _local(element.tag)
        if element_ns not in (SVG_NS, None) or element_name in DROPPED:
            return None  # an editor's own markup (Inkscape, Illustrator) or metadata
        if element_name not in DRAWING:
            raise UnsafeSvgError(f"<{element_name}> is not allowed in a logo")
        count += 1
        if count > max_elements:
            raise UnsafeSvgError(f"the drawing has more than {max_elements} elements")
        attributes: dict[str, str] = {}
        for key, value in element.attrib.items():
            attr_ns, attr = _local(key)
            if attr.lower().startswith("on"):
                raise UnsafeSvgError(f"the {attr} attribute runs code")
            if attr_ns == XLINK_NS and attr == "href":
                attr_ns = None
            elif attr_ns == XML_NS:
                attr = f"xml:{attr}"
                attr_ns = None
            if attr_ns is not None or attr not in ATTRIBUTES:
                continue  # editor attributes (inkscape:label, data-name) draw nothing
            if attr == "href" and not value.startswith("#"):
                raise UnsafeSvgError("a link points outside the drawing")
            name_out = XML_SPACE if attr == "xml:space" else attr
            attributes[name_out] = _check_text(value, f"the {attr} attribute")
        copy = ET.Element(f"{{{SVG_NS}}}{element_name}", attributes)
        if element_name in TEXT_ELEMENTS and element.text:
            copy.text = _check_text(element.text, f"<{element_name}>")
        for child in element:
            rebuilt = rebuild(child)
            if rebuilt is not None:
                if element_name in TEXT_ELEMENTS and child.tail:
                    rebuilt.tail = _check_text(child.tail, f"<{element_name}>")
                copy.append(rebuilt)
        return copy

    root = rebuild(source)
    assert root is not None  # the root is <svg>
    if "viewBox" not in root.attrib:
        width, height = root.attrib.get("width", ""), root.attrib.get("height", "")
        if not (_number(width) and _number(height)):
            raise UnsafeSvgError("the drawing has no viewBox or size")
        root.set("viewBox", f"0 0 {_number(width)} {_number(height)}")
    ET.register_namespace("", SVG_NS)
    return ET.tostring(root, encoding="unicode")


def _number(value: str) -> str | None:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(px)?\s*", value)
    return match.group(1) if match else None


RASTER_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


def raster_type(data: bytes) -> str | None:
    """The media type of a PNG, JPEG or WebP image from its first bytes; None otherwise."""
    for signature, media_type in RASTER_SIGNATURES:
        if data.startswith(signature):
            return media_type
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


EXTENSIONS = {"image/svg+xml": "svg", "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


__all__ = ["EXTENSIONS", "MAX_BYTES", "UnsafeSvgError", "clean", "raster_type"]
