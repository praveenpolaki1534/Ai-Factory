"""The sign-in pages as the application's own: its layout, illustration, value points and preview.

Every generated application signs people in on pages made from its brief, not from a template:

- the layout comes from the UI style (:data:`aifp.brand.styles.AUTH_LAYOUTS`): a minimal column,
  bento tiles, a collage of the app's screens, a centred card, a split panel, an editorial spread
  or a colour-blocked poster;
- the illustration's motif (:func:`motif`) comes from the words of the product's domain, name,
  summary, description and modules: a café gets a cup, a clinic a clipboard with a pulse, a
  finance tracker coins and a rising chart, an events app a ticket stub. The kit draws it as
  inline SVG from simple shapes in the theme's colours (``src/auth/illustrations.tsx``);
- the value points (:func:`points`) are the sign-in highlights (the person's, else the product's
  first modules) with each module's purpose as the line under it;
- the preview (:func:`modules`) is a stylised mini dashboard made of the app's real module names.

:func:`brand_ts` writes it all to ``frontend/src/auth/brand.ts``. No model is called.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from aifp.brand.themes import _has, _words

BRAND_FILE = "frontend/src/auth/brand.ts"
MAX_POINTS = 3
MAX_MODULES = 6
MAX_TITLE = 60
MAX_DETAIL = 110
GENERIC = "generic"

# Motif: the words that call for it. A product scores each motif by the words its texts contain
# (the domain counts triple, the name and summary double); the best wins, ties keep this order.
# fmt: off
MOTIFS: dict[str, tuple[str, ...]] = {
    "finance": (
        "finance", "money", "budget", "expense", "invoice", "payment", "bank", "ledger",
        "accounting", "tax", "payroll", "wallet", "invest", "loan", "billing", "fintech",
        "insurance", "gst", "salary", "saving", "spend", "fund", "credit", "receipt", "cash",
    ),
    "calendar": (
        "appointment", "booking", "schedule", "reservation", "calendar", "salon", "barber",
        "spa", "beauty", "shift", "roster", "timesheet", "attendance", "slot", "agenda",
    ),
    "health": (
        "clinic", "patient", "doctor", "medical", "health", "healthcare", "hospital",
        "pharmacy", "dental", "therapy", "nurse", "telehealth", "prescription", "lab", "vet",
        "veterinary", "physio", "care",
    ),
    "cafe": (
        "cafe", "coffee", "restaurant", "food", "menu", "recipe", "kitchen", "bakery", "bake",
        "meal", "dining", "canteen", "catering", "pizza", "tea", "brew", "chef", "cuisine",
    ),
    "events": (
        "event", "ticket", "concert", "conference", "festival", "venue", "wedding", "party",
        "meetup", "webinar", "gig", "rsvp", "show", "theatre", "cinema",
    ),
    "books": (
        "library", "book", "reading", "reader", "author", "publish", "magazine", "blog",
        "journal", "writing", "notebook", "archive", "manuscript",
    ),
    "learning": (
        "course", "school", "student", "teacher", "class", "lesson", "quiz", "exam", "tutor",
        "learn", "education", "lms", "university", "college", "academy", "curriculum",
        "assignment", "grade",
    ),
    "commerce": (
        "shop", "store", "retail", "ecommerce", "cart", "product", "catalog", "catalogue",
        "inventory", "order", "marketplace", "sales", "pos", "grocery", "merchant",
        "wholesale", "stock", "checkout",
    ),
    "logistics": (
        "delivery", "shipping", "shipment", "fleet", "warehouse", "parcel", "courier",
        "logistics", "transport", "freight", "dispatch", "route", "supply", "truck",
    ),
    "fitness": (
        "fitness", "gym", "workout", "exercise", "yoga", "sport", "athlete", "wellness",
        "nutrition", "diet", "running", "coach", "pilates", "training",
    ),
    "travel": (
        "travel", "trip", "hotel", "flight", "tour", "tourism", "holiday", "vacation",
        "itinerary", "hostel", "airline", "destination", "resort",
    ),
    "property": (
        "property", "estate", "rent", "rental", "tenant", "landlord", "apartment", "lease",
        "housing", "realty", "facility", "maintenance", "building", "home",
    ),
    "people": (
        "hr", "recruit", "hiring", "employee", "team", "crm", "customer", "contact", "member",
        "community", "club", "volunteer", "staff", "people", "talent", "association",
        "network", "social", "chat", "support", "helpdesk", "client",
    ),
    "tasks": (
        "project", "task", "todo", "kanban", "workflow", "issue", "sprint", "productivity",
        "okr", "goal", "habit", "planner", "checklist", "milestone",
    ),
}
# fmt: on
_WEIGHTS = (3, 2, 2, 1, 1)  # domain, name, summary, description, modules
# Modules every product has: never a value point or a preview entry.
_TECHNICAL = re.compile(
    r"\b(auth\w*|sign[- ]?(in|up)|log[- ]?in|login|admin\w*|audit|users?|accounts?|settings|"
    r"notifications?|roles?|permissions?|profiles?|security|onboarding)\b",
    re.IGNORECASE,
)


def motif(
    domain: str | None = None,
    name: str | None = None,
    summary: str | None = None,
    description: str | None = None,
    modules: Iterable[str] = (),
) -> str:
    """The illustration's motif for a product, from the words of its brief; ``generic`` (an
    abstract composition) when nothing matches."""
    texts = [_words(t) for t in (domain, name, summary, description, " ".join(modules))]
    best, best_score = GENERIC, 0
    for key, terms in MOTIFS.items():
        score = sum(
            weight * sum(1 for term in terms if _has(found, term))
            for weight, found in zip(_WEIGHTS, texts, strict=True)
        )
        if score > best_score:
            best, best_score = key, score
    return best


def _clean(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{cut}…"


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0].rstrip(".")


def _ordered(raw: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The product's modules, the MVP's first, without the machinery every product has."""
    indexed = [(i, m) for i, m in enumerate(raw) if isinstance(m, Mapping)]
    indexed.sort(
        key=lambda pair: (
            r if isinstance(r := pair[1].get("release"), int) and not isinstance(r, bool) else 9,
            pair[0],
        )
    )
    return [
        m
        for _, m in indexed
        if (name := str(m.get("name") or "").strip()) and not _TECHNICAL.search(name)
    ]


def modules(raw: Iterable[Mapping[str, Any]], limit: int = MAX_MODULES) -> tuple[str, ...]:
    """The module names the sign-in page's preview shows."""
    out: list[str] = []
    for module in _ordered(raw):
        name = _clean(module.get("name"), 32)
        if name and name not in out:
            out.append(name)
        if len(out) == limit:
            break
    return tuple(out)


def points(
    highlights: Iterable[str], raw: Iterable[Mapping[str, Any]] = ()
) -> tuple[tuple[str, str], ...]:
    """The value points beside the form: each highlight as a title, with the purpose of the
    module of that name (its first sentence) as the line under it when the brief has one."""
    purposes = {
        str(m.get("name") or "").strip().lower(): _first_sentence(str(m.get("purpose") or ""))
        for m in _ordered(raw)
    }
    out: list[tuple[str, str]] = []
    for highlight in highlights:
        title = _clean(highlight, MAX_TITLE)
        if not title or any(title == t for t, _ in out):
            continue
        out.append((title, _clean(purposes.get(title.lower(), ""), MAX_DETAIL)))
        if len(out) == MAX_POINTS:
            break
    return tuple(out)


def brand_ts(
    layout: str,
    motif_key: str = GENERIC,
    value_points: Iterable[tuple[str, str]] = (),
    preview: Iterable[str] = (),
) -> str:
    """``frontend/src/auth/brand.ts``: the sign-in pages' layout and content. Empty points and
    modules make the pages fall back to ``APP_HIGHLIGHTS`` (``src/app/config.ts``)."""
    data = {
        "layout": layout,
        "motif": motif_key if motif_key in MOTIFS or motif_key == GENERIC else GENERIC,
        "points": [
            {"title": title, **({"detail": detail} if detail else {})}
            for title, detail in value_points
        ],
        "modules": list(preview),
    }
    body = json.dumps(data, indent=2, ensure_ascii=False)
    return (
        "// The sign-in pages' design, written by the platform from the brand (Look and feel\n"
        "// page) and the product's brief: the layout follows the UI style, the illustration's\n"
        "// motif the product's domain, the points and preview its modules. Edit freely.\n"
        "import type { AuthBrand } from './types';\n\n"
        f"export const AUTH_BRAND: AuthBrand = {body};\n"
    )


__all__ = ["BRAND_FILE", "GENERIC", "MOTIFS", "brand_ts", "modules", "motif", "points"]
