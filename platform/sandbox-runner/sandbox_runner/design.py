"""A person's public Figma prototype, opened for the agents that build its screens.

Figma's REST API answers no request without a token, even for a file anyone with the link may
view; its prototype viewer does. A design companion (the runner's Playwright image, run once
and removed, :func:`design_args`) opens ``https://www.figma.com/proto/<file key>`` through the
egress proxy's design port, which reaches ``*.figma.com`` and nothing else, and turns on the
viewer's screen-reader support: the frame is then mirrored in the page as an accessibility
tree, with its name, its text, and a link for every hotspot that leads somewhere.

Two modes:

- ``frame``: one screen (``node_id``, else the prototype's start), after following the link
  named ``follow`` when one is given. Writes its node id and name, the outline (the tree as
  lines), the links on it, the prototype's flows and a picture of the frame.
- ``map``: the screens the prototype reaches, found by following every link from its start and
  from each flow's start, until ``max_frames`` or the time runs out. Each screen with its node
  id, name, a little of its text and where its links lead; no pictures.

The answer is one line on standard output, ``AIFP-DESIGN <json>``: the runner keeps 1 MiB of a
companion's output, and a frame's picture is a JPEG small enough to fit. Names and text are the
design's, untrusted: the worker marks and scans them. Nothing is signed in, nothing is kept.
"""

from __future__ import annotations

import json
from typing import Literal
from uuid import UUID

from pydantic import Field

from sandbox_runner.settings import Settings
from sandbox_runner.spec import SANDBOX_USER, _Model

MAX_TIMEOUT_S = 1800
MAX_FRAMES = 60
DESIGN_VIEWS_AT_ONCE = 2
MARKER = "AIFP-DESIGN "
Mode = Literal["frame", "map"]


class DesignRequest(_Model):
    view_id: UUID
    file_key: str = Field(pattern=r"^[A-Za-z0-9]{10,64}$")
    mode: Mode = "frame"
    node_id: str | None = Field(default=None, pattern=r"^\d{1,10}[-:]\d{1,10}$")
    follow: str | None = Field(default=None, min_length=1, max_length=120)
    max_frames: int = Field(default=40, ge=1, le=MAX_FRAMES)
    timeout_s: int = Field(default=120, ge=30, le=MAX_TIMEOUT_S)


def design_container(view_id: UUID) -> str:
    return f"aifp-design-{view_id}"


def design_args(settings: Settings, request: DesignRequest, *, expires_at: int) -> list[str]:
    """``docker run`` arguments for a design companion: the egress network only (the proxy's
    design port decides what it reaches), never root, no capabilities, a read-only root, no
    mount, removed when it ends."""
    image = settings.sandbox_images.get("playwright")
    if image is None:
        raise ValueError("no playwright image is configured")
    if settings.egress_network is None:
        raise ValueError("the runner has no egress network")
    options = json.dumps(
        {
            "file_key": request.file_key,
            "mode": request.mode,
            "node_id": request.node_id.replace(":", "-") if request.node_id else None,
            "follow": request.follow,
            "max_frames": request.max_frames,
            # The script stops looking for more screens this long before the runner kills it.
            "budget_s": max(request.timeout_s - 25, 20),
            "proxy": settings.design_proxy_url,
        },
        separators=(",", ":"),
    )
    return [
        "run",
        "--rm",
        "--name",
        design_container(request.view_id),
        "--network",
        settings.egress_network,
        "--user",
        SANDBOX_USER,
        "--read-only",
        "--tmpfs",
        "/tmp:rw,exec,nosuid,nodev,size=512m",  # noqa: S108 - the companion's own tmpfs
        "--env",
        "HOME=/tmp/home",
        "--workdir",
        "/tmp",  # noqa: S108 - nothing is mounted
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=256",
        f"--memory={settings.design_memory_mb}m",
        f"--memory-swap={settings.design_memory_mb}m",
        "--cpus=2",
        "--shm-size=512m",
        "--label",
        "aifp.sandbox=design",
        "--label",
        "aifp.kind=design",
        "--label",
        f"aifp.expires_at={expires_at}",
        image,
        "python3",
        "-c",
        DESIGN_SCRIPT,
        options,
    ]


def parse(stdout: bytes) -> dict[str, object] | None:
    """The script's answer from its output, or None when it wrote none."""
    for line in reversed(stdout.decode("utf-8", "replace").splitlines()):
        if line.startswith(MARKER):
            try:
                found = json.loads(line[len(MARKER) :])
            except ValueError:
                return None
            return found if isinstance(found, dict) else None
    return None


# python3 -c DESIGN_SCRIPT <options json>
#
#   options  file_key, mode ("frame" or "map"), node_id ("12-34" or null), follow (a link's
#            name or null), max_frames, budget_s (seconds for the map), proxy (the proxy URL)
#
# Prints one line, MARKER + {ok, error, node_id, name, outline, links, flows, picture} for a
# frame or {ok, error, start, flows, frames: [{node_id, name, text, links: [{label, to}]}],
# complete} for a map.
DESIGN_SCRIPT = r'''
import base64, json, sys, time
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright

o = json.loads(sys.argv[1])
MARK = "AIFP-DESIGN "
started = time.monotonic()
result = {"ok": False, "error": None, "timings": {}}

def mark(step):
    result["timings"][step] = round(time.monotonic() - started, 1)

def emit():
    sys.stdout.write(MARK + json.dumps(result, separators=(",", ":")) + "\n")
    sys.stdout.flush()

def node_of(page):
    found = parse_qs(urlparse(page.url).query).get("node-id")
    return found[0] if found else None

def quiet(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception:
        return None

ARTICLE = "main article"  # the first: the frame (nested deeper after a move)
LINKS = "main [role=link], main a"
NAME_JS = (
    "els => els.map(e => (e.getAttribute('aria-label') || e.innerText || '')"
    ".replace(/\\s+/g, ' ').trim())"
)
# The mirrored tree as lines (Playwright's own snapshot of it is empty in the image's version):
# named groups, text, and the links a hotspot makes, nested as in the frame.
OUTLINE_JS = """m => {
  const out = [];
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  const walk = (el, depth) => {
    for (const c of el.children) {
      if (out.length > 700) return;
      const tag = c.tagName.toLowerCase(), role = c.getAttribute('role');
      const label = clean(c.getAttribute('aria-label'));
      let line = null, inside = true;
      if (role === 'link' || tag === 'a') {
        line = 'link "' + (label || clean(c.innerText)) + '"'; inside = false;
      } else if (tag === 'button' || role === 'button') {
        line = 'button "' + (label || clean(c.innerText)) + '"'; inside = false;
      } else if (tag === 'p' || tag === 'span') {
        const t = clean(c.innerText); if (t) line = 'text: ' + t; inside = false;
      } else if (tag === 'article' && label && !/^icon\\b/i.test(label)) {
        line = label;
      }
      if (line) out.push('  '.repeat(depth) + '- ' + line);
      if (inside) walk(c, line ? depth + 1 : depth);
    }
  };
  walk(m, 0);
  return out.join('\\n');
}"""

NAME_OF_FRAME_JS = (
    "m => { const a = m.querySelector('article'); return a ? a.getAttribute('aria-label') : null }"
)

def frame_name(page, other=None, want=None):
    """The frame's name, once the tree mirrors it: it is rebuilt a moment after each move, so
    after one the name is awaited until it is no longer ``other`` (the screen left) or is
    ``want`` (the screen returned to)."""
    end = time.monotonic() + 6
    name = None
    while time.monotonic() < end:
        name = quiet(lambda: page.locator("main").first.evaluate(NAME_OF_FRAME_JS))
        if name and name != other and (want is None or name == want):
            break
        page.wait_for_timeout(250)
    return name[:160] if name else None

def flow_links(page):
    return page.get_by_role("navigation", name="Flows").locator("a, [role=link]")

def link_names(page):
    names = quiet(lambda: page.locator(LINKS).evaluate_all(NAME_JS)) or []
    return [n[:120] for n in names]

def wait_node_change(page, before, limit_s=4.0):
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        page.wait_for_timeout(150)
        now = node_of(page)
        if now and now != before:
            page.wait_for_timeout(700)  # the transition and the mirrored tree
            return now
    return node_of(page)

def activate(page, index):
    el = page.locator(LINKS).nth(index)
    quiet(lambda: el.focus(timeout=2000))
    page.keyboard.press("Enter")

def open_viewer(page, node):
    url = f"https://www.figma.com/proto/{o['file_key']}/design?scaling=contain&content-scaling=fixed&show-proto-sidebar=1"
    if node:
        url += f"&node-id={node}"
    response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if response is not None and response.status in (403, 404):
        raise RuntimeError("the prototype is not shared with anyone who has the link")
    page.locator('[aria-label="Options"]').first.wait_for(state="attached", timeout=90000)
    page.wait_for_timeout(2500)
    quiet(lambda: page.get_by_role("button", name="Do not allow cookies").click(timeout=3000))
    text = quiet(lambda: page.locator("body").inner_text(timeout=3000)) or ""
    if "Log in" in text and "to view this" in text:
        raise RuntimeError("the prototype is not shared with anyone who has the link")

def screen_reader_once(page):
    page.keyboard.press("Escape")
    page.mouse.move(700, 20)
    page.wait_for_timeout(400)
    page.locator('[aria-label="Options"]').first.click(force=True, timeout=8000)
    page.wait_for_timeout(600)
    page.get_by_role("menuitem", name="Advanced settings").hover(timeout=5000)
    page.wait_for_timeout(600)
    page.get_by_role("menuitemcheckbox", name="Accessibility settings").click(timeout=5000)
    page.wait_for_timeout(1000)
    box = page.locator('[role="dialog"] input[type="checkbox"]').first
    if not box.is_checked():
        box.check(force=True, timeout=5000)
    page.wait_for_timeout(500)
    page.keyboard.press("Escape")
    page.locator(ARTICLE).first.wait_for(state="attached", timeout=15000)
    page.wait_for_timeout(800)

def screen_reader(page):
    """Options > Advanced settings > Accessibility settings > Adapt content for screen readers.
    The viewer's toolbar is sometimes still settling: tried three times."""
    for attempt in range(3):
        try:
            return screen_reader_once(page)
        except Exception:
            if attempt == 2:
                raise
            page.wait_for_timeout(2500)

def flows(page):
    found = quiet(lambda: flow_links(page).all_inner_texts()) or []
    return [f.strip()[:120] for f in found if f.strip()]

def outline(page):
    tree = quiet(lambda: page.locator("main").first.evaluate(OUTLINE_JS)) or ""
    return tree[:16000]

def picture(page):
    quiet(lambda: page.get_by_role("button", name="Close flows list").click(timeout=2000))
    page.mouse.move(5, 450)
    page.wait_for_timeout(900)
    for label in ("Dismiss", "Close"):
        found = page.locator(f'[role="alert"] button[aria-label="{label}"]')
        for b in quiet(found.all) or []:
            quiet(lambda: b.click(timeout=1000))
    box = quiet(lambda: page.locator(ARTICLE).first.bounding_box(timeout=3000))
    view = page.viewport_size
    clip = None
    if box and box["width"] > 50 and box["height"] > 50:
        x, y = max(box["x"], 0), max(box["y"], 0)
        clip = {"x": x, "y": y, "width": min(box["width"], view["width"] - x),
                "height": min(box["height"], view["height"] - y)}
    for quality in (85, 70, 55):
        shot = page.screenshot(type="jpeg", quality=quality, clip=clip)
        if len(shot) < 600 * 1024:
            break
    return {"type": "image/jpeg", "data": base64.b64encode(shot).decode("ascii")}

def frame(page):
    if o.get("follow"):
        want = o["follow"].strip().lower()
        names = link_names(page)
        index = next((i for i, n in enumerate(names) if n.lower() == want), None)
        if index is None:
            index = next((i for i, n in enumerate(names) if want in n.lower()), None)
        if index is None:
            result["error"] = "no link on this screen is named like that"
            result["links"] = sorted(set(names))[:80]
            result["node_id"] = node_of(page)
            result["name"] = frame_name(page)
            return
        before, left = node_of(page), frame_name(page)
        activate(page, index)
        after = wait_node_change(page, before)
        result["followed"] = names[index]
        if after == before:
            result["note"] = "the link led to no other screen (an overlay or a state change)"
        else:
            frame_name(page, other=left)
    mark("followed")
    result["node_id"] = node_of(page)
    result["name"] = frame_name(page)
    result["outline"] = outline(page)
    result["links"] = sorted({n for n in link_names(page) if n})[:80]
    result["flows"] = flows(page)
    mark("read")
    result["picture"] = picture(page)
    mark("picture")
    result["ok"] = True

def reopen(page, node):
    """The viewer loaded again on ``node``; screen-reader support kept, or turned on again."""
    open_viewer(page, node)
    try:
        page.locator(ARTICLE).first.wait_for(state="attached", timeout=8000)
        page.wait_for_timeout(800)
    except Exception:
        screen_reader(page)

def text_of(page):
    words = quiet(lambda: page.locator("main p").all_inner_texts()) or []
    return " · ".join(w.strip() for w in words if w.strip())[:700]

def map_(page):
    budget = o["budget_s"]
    limit = o["max_frames"]
    frames, order = {}, []
    resolved = {}  # a link's name -> where it led, from every screen seen so far
    agree = {}  # a link's name -> how many screens it led to the same place from

    def over():
        return time.monotonic() - started > budget or len(frames) >= limit

    def back_to(node):
        page.go_back()
        page.wait_for_timeout(300)
        if node_of(page) != node:
            page.wait_for_timeout(1200)
        if node_of(page) != node:
            reopen(page, node)
        if node_of(page) != node:
            return False
        frame_name(page, want=frames[node]["name"])
        return True

    def visit(node, left=None):
        if node in frames or over():
            return
        name = frame_name(page, other=left)
        names = link_names(page)
        entry = {"node_id": node, "name": name, "text": text_of(page), "links": []}
        frames[node] = entry
        order.append(node)
        tried = {}
        for i, label in enumerate(names):
            if over():
                break
            if label in tried:
                to = tried[label]
            elif agree.get(label, 0) >= 2:
                to = resolved[label]  # the same place from two screens: a navigation link
            else:
                if node_of(page) != node and not back_to(node):
                    break
                activate(page, i)
                to = wait_node_change(page, node)
                if to == node:
                    to = None
                tried[label] = to
                if to is not None:
                    agree[label] = agree.get(label, 0) + 1 if resolved.get(label) == to else 1
                    resolved[label] = to
                    if to not in frames:
                        visit(to, left=entry["name"])
                    if not over() and node_of(page) != node and not back_to(node):
                        break
            if to is not None:
                entry["links"].append({"label": label, "to": to})

    start = node_of(page)
    result["start"] = start
    names = flows(page)
    starts = []
    for i, name in enumerate(names):
        link = flow_links(page).nth(i)
        before = node_of(page)
        quiet(lambda: link.click(timeout=3000))
        to = wait_node_change(page, before, 6.0)
        starts.append({"name": name, "node_id": to if to != before or i == 0 else None})
    result["flows"] = starts
    for root in [start] + [s["node_id"] for s in starts]:
        if root and root not in frames and not over():
            if node_of(page) != root:
                reopen(page, root)
            visit(root)
    result["frames"] = [frames[n] for n in order]
    result["complete"] = not over()
    result["ok"] = True

try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"], proxy={"server": o["proxy"]})
        page = browser.new_page(viewport={"width": 1600, "height": 1200})
        page.on("dialog", lambda d: quiet(d.dismiss))
        page.on("download", lambda d: quiet(d.cancel))
        open_viewer(page, o.get("node_id"))
        mark("opened")
        try:
            screen_reader(page)
            mark("screen_reader")
        except Exception as exc:
            why = (str(exc).splitlines() or ["failed"])[0][:200]
            result["error"] = "the screen could not be read as text: " + why
            if o["mode"] == "frame":
                result["node_id"] = node_of(page)
                result["picture"] = picture(page)
                result["ok"] = True
            emit()
            sys.exit(0)
        if o["mode"] == "map":
            map_(page)
        else:
            frame(page)
        browser.close()
except Exception as exc:
    result["ok"] = False
    result["error"] = (str(exc).splitlines() or ["failed"])[0][:300]
emit()
'''
