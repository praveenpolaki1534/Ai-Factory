"""Screens read from server-rendered view templates (15 §6.1 ``screens``; 15 §11: "Screens
become ``UI-`` requirements either way").

A migration rebuilds the source's pages in the target's frontend, either as they are or
redesigned (``preservation``). Either way it needs to know what each page holds. The templates
say it statically: the page's title and heading, the layout it extends (and that layout's
navigation), its form fields with their labels and the browser-side checks, and its actions (a
form's method and target, a submit button's label). Nothing is rendered or run; screenshots of
the running source come separately.

Blade (Laravel) is read here: ``view('auth.login')`` is ``resources/views/auth/login.blade.php``,
``@extends('layouts.app')`` its layout, ``@section('title', '...')`` its title, ``@auth`` a part
only signed-in users see. The HTML parts are generic, for Razor later.
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from aifp.analysis.source import MAX_FILE_BYTES

VIEWS_DIR = "resources/views"
MAX_FIELDS = 60
MAX_ACTIONS = 30
MAX_LINKS = 30

_EXTENDS = re.compile(r"""@extends\(\s*['"]([\w.\-/]+)['"]""")
_TITLE = re.compile(r"""@section\(\s*['"]title['"]\s*,\s*['"]([^'"]{1,120})['"]\s*\)""")
_YIELD_TITLE = re.compile(r"""<title>\s*@yield\(\s*['"]title['"]\s*,\s*['"]([^'"]{1,120})['"]""")
_TAG = re.compile(r"<(input|select|textarea|button|form|a|label|h1|nav)\b([^>]*)>", re.I)
_ATTR = re.compile(r"""([:@\w-]+)\s*=\s*("([^"]*)"|'([^']*)')|([:@\w-]+)""")
_BLADE_ECHO = re.compile(r"\{\{.*?\}\}|\{!!.*?!!\}", re.S)
_BLADE_DIRECTIVE = re.compile(r"@\w+(\([^)]*\))?")
_TEXT_TAGS = ("label", "button", "a", "h1")
_ROUTE = re.compile(r"""route\(\s*['"]([\w.\-]+)['"]""")


def blade_template(root: Path, view: str) -> Path | None:
    """The template of a Blade view name (``auth.login``), if it exists."""
    if not re.fullmatch(r"[\w\-]+(\.[\w\-]+)*", view):
        return None
    path = root / VIEWS_DIR / (view.replace(".", "/") + ".blade.php")
    return path if path.is_file() and path.stat().st_size <= MAX_FILE_BYTES else None


def _attrs(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in _ATTR.finditer(raw):
        if m.group(1):
            out[m.group(1).lower()] = m.group(3) if m.group(3) is not None else (m.group(4) or "")
        elif m.group(5):
            out[m.group(5).lower()] = ""
    return out


def _text(fragment: str) -> str:
    """Visible text: tags, Blade echoes and directives removed, entities decoded."""
    fragment = _BLADE_ECHO.sub("", fragment)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    fragment = _BLADE_DIRECTIVE.sub("", fragment)
    return re.sub(r"\s+", " ", html.unescape(fragment)).strip()


def _inner(text: str, tag: str, start: int) -> str:
    """The content of the element opened at ``start`` up to its closing tag."""
    end = text.lower().find(f"</{tag}>", start)
    return text[start:end] if end != -1 else ""


def _target(value: str) -> str | None:
    """A form's or link's target: a literal path, or ``route:<name>`` for ``{{ route('x') }}``."""
    if not value:
        return None
    named = _ROUTE.search(value)
    if named:
        return f"route:{named.group(1)}"
    value = _BLADE_ECHO.sub("", value).strip()
    return value or None


def read(template: str) -> dict[str, Any]:
    """What a template shows: title, heading, fields, actions, links, and whether part of it is
    for signed-in users only."""
    labels: dict[str, str] = {}
    fields: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    links: list[dict[str, str]] = []
    heading: str | None = None
    form: dict[str, Any] | None = None
    for match in _TAG.finditer(template):
        tag, attrs = match.group(1).lower(), _attrs(match.group(2))
        body = _inner(template, tag, match.end()) if tag in _TEXT_TAGS else ""
        if tag == "label":
            text = _text(body)
            if attrs.get("for") and text:
                labels[attrs["for"]] = text
            # A label wrapping its input names it: <label><input name="remember"> Remember</label>
            inner = re.search(r"""<input\b[^>]*\bname\s*=\s*['"]([\w\-\[\]]+)['"]""", body)
            if inner and text:
                labels.setdefault(f"name:{inner.group(1)}", text)
        elif tag == "h1" and heading is None:
            heading = _text(body) or None
        elif tag == "form":
            method = attrs.get("method", "GET").upper()
            form = {"method": method, "target": _target(attrs.get("action", ""))}
        elif tag in {"input", "select", "textarea"} and attrs.get("name"):
            kind = attrs.get("type", "text" if tag == "input" else tag).lower()
            if kind in {"hidden", "submit", "button"}:
                continue
            fields.append({
                "name": attrs["name"], "type": kind, "id": attrs.get("id"),
                "required": "required" in attrs,
            })  # fmt: skip
        elif tag == "button" and attrs.get("type", "submit").lower() == "submit":
            action = {"label": _text(body) or "Submit"}
            if form is not None:
                action |= {"method": form["method"], "target": form["target"]}
            actions.append(action)
        elif tag == "a" and attrs.get("href"):
            target = _target(attrs["href"])
            label = _text(body)
            if target and label:
                links.append({"label": label, "target": target})
    for field in fields:
        field["label"] = labels.get(field.pop("id") or "", labels.get(f"name:{field['name']}"))
    title = _TITLE.search(template) or _YIELD_TITLE.search(template)
    return {
        "title": title.group(1) if title else None,
        "heading": heading,
        "extends": (m.group(1) if (m := _EXTENDS.search(template)) else None),
        "fields": fields[:MAX_FIELDS],
        "actions": actions[:MAX_ACTIONS],
        "links": links[:MAX_LINKS],
        "signed_in_parts": "@auth" in template,
    }
