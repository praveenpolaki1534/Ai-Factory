"""Rich text that people type (lesson content, instructions, descriptions, comments) is HTML a
browser will run if it holds a script. Clean it on the way in, with an allowlist (nh3):

    from app.core.html import SafeHtml

    class AssignmentIn(BaseModel):
        title: str
        instructions: SafeHtml          # cleaned when the request is validated

Plain text never needs this: it is shown as text. On the frontend, rich text is shown only through
the ``SafeHtml`` component (DOMPurify), never with ``dangerouslySetInnerHTML``.
"""

from __future__ import annotations

from typing import Annotated

import nh3
from pydantic import AfterValidator

ALLOWED_TAGS = frozenset(
    {
        "p", "br", "hr", "strong", "b", "em", "i", "u", "s", "sub", "sup", "mark", "small",
        "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "code", "pre",
        "a", "img", "figure", "figcaption", "table", "thead", "tbody", "tr", "th", "td", "span",
        "div",
    }
)  # fmt: skip
ALLOWED_ATTRIBUTES = {
    "*": {"class"},
    "a": {"href", "title", "target"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"colspan", "rowspan", "scope"},
    "td": {"colspan", "rowspan"},
    "ol": {"start"},
}
URL_SCHEMES = frozenset({"http", "https", "mailto"})


def sanitize_html(value: str) -> str:
    """``value`` with only safe tags and attributes: no script, style, event handler, iframe or
    ``javascript:`` URL survives; links get ``rel="noopener noreferrer"``."""
    return nh3.clean(
        value,
        tags=set(ALLOWED_TAGS),
        attributes={tag: set(names) for tag, names in ALLOWED_ATTRIBUTES.items()},
        url_schemes=set(URL_SCHEMES),
        link_rel="noopener noreferrer",
    )


# A str field holding rich text, cleaned when a request or a model is validated.
SafeHtml = Annotated[str, AfterValidator(sanitize_html)]
