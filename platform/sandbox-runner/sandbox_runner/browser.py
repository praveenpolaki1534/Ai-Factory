"""A look at a sandbox's running application for an agent: ``browser.check``.

The testing, debugging and design roles reasoned about screens they could not see. A browser
companion (the runner's Playwright image, :func:`spec.companion_args`) joins the sandbox's network
namespace and runs :data:`BROWSER_SCRIPT`, the runner's own, once: it opens the application
(signed in as the seeded administrator when asked), carries out a short list of steps (open a
path, click, fill, note the screen, take a picture) and writes what the screen is at the end.
One container per call and nothing kept between calls: a later call that wants the same screen
repeats the steps, on an application the worker started on a new database, so the same steps
give the same screen.

What the agent may do is the script's, not the agent's: there is no step that evaluates
JavaScript, reads a file, uploads one or leaves the application's origin (a request to any other
origin is aborted and noted; the sandbox has no route out anyway). Downloads are refused and
dialogs dismissed.

**The outline.** A screen is reported as lines, one per thing a person meets, nested under the
landmarks, dialogs, tables and rows that hold them::

    - main
      - heading "Orders" [level=1]
      - button "Create order" [ref=e3]
      - textbox "Search orders" [ref=e4] value=""
      - text "No orders yet"

``role "name"`` is what a test's ``get_by_role(role, name=name, exact=True)`` would look for
(computed by the script's own reading of the page: explicit ``role``, else the element's;
``aria-labelledby``, ``aria-label``, a field's label, else its text). Every control has a
``ref``, numbered in document order each time the screen is read, so the same screen numbers the
same way; a step names its target by ``ref`` or by ``role`` and ``name`` (found as a test would
find it, and refused when it matches no element or several). Shadow roots and frames are not
read. A password field's value is never reported.

The script writes ``result.json`` in ``out_dir``: ``{ok, error, viewport, signed_in,
sign_in_error, steps: [{n, action, ok, error, role, name, snapshot}], url, title, snapshot,
snapshot_truncated, overflow_px, console_errors, page_errors, failed_requests, server_errors,
blocked_requests, dialogs, screenshot}`` and, when a step asked for a picture, ``shot.png``: the
viewport as it was then (never the whole page), one per call. Page text is the application's
and so untrusted: the worker marks and scans it (:mod:`aifp.tools.browser_tools`).
"""

from __future__ import annotations

import json
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from sandbox_runner.settings import Settings
from sandbox_runner.spec import CreateSandbox, _Model, companion_args, relative_path

MAX_TIMEOUT_S = 300
MAX_STEPS = 12
RESULT_FILE = "result.json"
SHOT_FILE = "shot.png"
# A path of the application: no scheme, no host (``//host``), no backslash, no whitespace.
_PATH_CHARS = r"A-Za-z0-9._~%?=&#:@,+;!$'()*\[\]-"
PAGE_PATH = rf"^/([{_PATH_CHARS}][/{_PATH_CHARS}]*)?$"
Viewport = Literal["desktop", "tablet", "phone"]
Action = Literal["open", "click", "fill", "snapshot", "screenshot"]


class BrowserStep(_Model):
    """One thing the browser does. ``open`` takes ``path``; ``click`` and ``fill`` take a target
    (``ref`` from the last outline, or ``role`` with ``name``, or a field's ``label``) and
    ``fill`` the ``text``; ``snapshot`` and ``screenshot`` take nothing."""

    action: Action
    path: str | None = Field(default=None, max_length=300, pattern=PAGE_PATH)
    ref: str | None = Field(default=None, pattern=r"^e[0-9]{1,4}$")
    role: str | None = Field(default=None, pattern=r"^[a-z]{2,30}$")
    name: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _shape(self) -> BrowserStep:
        targets = sum(
            1 for t in (self.ref, self.role, self.label) if t is not None
        )  # one way to name the element
        if self.action == "open":
            if self.path is None or targets or self.text is not None:
                raise ValueError("open takes a path and nothing else")
            return self
        if self.path is not None:
            raise ValueError(f"{self.action} takes no path")
        if self.action in {"snapshot", "screenshot"}:
            if targets or self.name is not None or self.text is not None:
                raise ValueError(f"{self.action} takes no target and no text")
            return self
        if targets != 1:
            raise ValueError(f"{self.action} needs one target: ref, role with name, or label")
        if (self.role is None) != (self.name is None):
            raise ValueError("role and name go together")
        if (self.action == "fill") != (self.text is not None):
            raise ValueError("fill takes text; click takes none")
        return self


class BrowserRequest(_Model):
    """The steps of one ``browser.check`` against the sandbox's service on ``port``. The script
    is the runner's; the worker names the port, where the result goes, the viewport, whether to
    sign in first (as the administrator the application seeded) and the steps."""

    check_id: UUID
    port: int = Field(ge=1024, le=65535)
    out_dir: str
    steps: list[BrowserStep] = Field(min_length=1, max_length=MAX_STEPS)
    viewport: Viewport = "desktop"
    sign_in: bool = False
    login_path: str = Field(default="/login", max_length=200, pattern=PAGE_PATH)
    admin_email: str = Field(default="", max_length=320)
    admin_password: str = Field(default="", max_length=200)
    timeout_s: int = Field(default=120, ge=20, le=MAX_TIMEOUT_S)

    @field_validator("out_dir")
    @classmethod
    def _relative(cls, value: str) -> str:
        return relative_path(value, allow_dot=False)

    @model_validator(mode="after")
    def _opens_first(self) -> BrowserRequest:
        if self.steps[0].action != "open":
            raise ValueError("the first step opens a path of the application")
        return self


def browser_container(check_id: UUID) -> str:
    return f"aifp-browser-{check_id}"


def browser_args(
    spec: CreateSandbox,
    settings: Settings,
    request: BrowserRequest,
    sandbox: str,
    *,
    expires_at: int,
) -> list[str]:
    options = json.dumps(
        {
            "viewport": request.viewport,
            "sign_in": request.sign_in,
            "login_path": request.login_path,
            "steps": [step.model_dump(exclude_none=True) for step in request.steps],
        },
        separators=(",", ":"),
    )
    return companion_args(
        spec,
        settings,
        sandbox,
        name=browser_container(request.check_id),
        expires_at=expires_at,
        command=["python3", "-c", BROWSER_SCRIPT, str(request.port), request.out_dir, options],
        # The administrator the application seeded: test data, never a real account.
        env={
            "AIFP_E2E_ADMIN_EMAIL": request.admin_email,
            "AIFP_E2E_ADMIN_PASSWORD": request.admin_password,
        },
    )


# python3 -c BROWSER_SCRIPT <port> <out_dir> <options json>
#
#   port     the application's port on 127.0.0.1 (the sandbox's network namespace)
#   out_dir  an existing folder, written to: result.json, and shot.png when a step asks for one
#   options  an object: viewport ("desktop", "tablet" or "phone"), sign_in (true to sign in
#            first), login_path ("/login") and steps, a list of objects with an "action" each:
#            open with a path ("/orders"); click with one target; fill with one target and a
#            text; snapshot; screenshot. A target is a ref ("e4"), a role with its name
#            ("button", "Save") or a label ("Remember me"): :class:`BrowserStep`'s fields.
#   env      AIFP_E2E_ADMIN_EMAIL, AIFP_E2E_ADMIN_PASSWORD: who sign_in signs in as.
#            AIFP_BROWSER_BASE_URL (the origin instead of http://127.0.0.1:<port>) and
#            AIFP_BROWSER_CHANNEL (a system browser, "msedge") are for scripts/smoke_browser.py
#            only: the runner never sets them.
#
# Always exits 0 with a result.json when the browser could start; "ok" is false with "error"
# when it could not open the application at all. A step that fails ends the steps: its entry
# says why, and the screen as it then is is still reported.
BROWSER_SCRIPT = r"""
import json, os, pathlib, sys

port, out = int(sys.argv[1]), pathlib.Path(sys.argv[2])
options = json.loads(sys.argv[3])
base = (os.environ.get("AIFP_BROWSER_BASE_URL") or "http://127.0.0.1:%d" % port).rstrip("/")
channel = os.environ.get("AIFP_BROWSER_CHANNEL") or None
VIEWPORTS = {
    "desktop": {"width": 1280, "height": 800},
    "tablet": {"width": 820, "height": 1180},
    "phone": {"width": 390, "height": 844},
}
viewport = VIEWPORTS.get(options.get("viewport") or "desktop", VIEWPORTS["desktop"])
STEP_TIMEOUT_MS = 8000
SETTLE_MS = 4000
MAX_NOTED = 30
MAX_NODES = 400
MAX_STEP_NODES = 120

# The screen as an outline (the module's docstring): every control gets data-aifp-ref="eN" in
# document order, so a step can name it. Reads the page; changes nothing but that attribute.
OUTLINE = '''(max) => {
  const TAGS = {A: "link", BUTTON: "button", SELECT: "combobox", TEXTAREA: "textbox",
    H1: "heading", H2: "heading", H3: "heading", H4: "heading", H5: "heading", H6: "heading",
    NAV: "navigation", MAIN: "main", HEADER: "banner", FOOTER: "contentinfo",
    ASIDE: "complementary", FORM: "form", TABLE: "table", TR: "row", IMG: "img",
    DIALOG: "dialog", SECTION: "region", PROGRESS: "progressbar", SUMMARY: "button"};
  const INPUTS = {checkbox: "checkbox", radio: "radio", range: "slider", number: "spinbutton",
    button: "button", submit: "button", reset: "button", image: "button", search: "searchbox"};
  const CONTROLS = new Set(["link", "button", "textbox", "searchbox", "combobox", "checkbox",
    "radio", "switch", "slider", "spinbutton", "tab", "menuitem", "menuitemcheckbox",
    "menuitemradio", "option", "treeitem"]);
  const HOLDERS = new Set(["navigation", "main", "banner", "contentinfo", "complementary",
    "dialog", "alertdialog", "table", "row", "tablist", "tabpanel", "menu", "toolbar",
    "alert", "status", "listbox"]);
  const NAMED_HOLDERS = new Set(["form", "region", "group", "radiogroup"]);
  const LEAVES = new Set(["heading", "img", "progressbar"]);
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "OPTION", "OPTGROUP"]);
  const squash = (s) => (s || "").replace(/\\s+/g, " ").trim();
  const cut = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const textOf = (node, except) => {
    if (node === except) return "";
    if (node.nodeType === 3) return node.nodeValue || "";
    if (node.nodeType !== 1 || SKIP.has(node.tagName)) return "";
    if (node.getAttribute("aria-hidden") === "true") return "";
    let found = "";
    for (const child of node.childNodes) found += " " + textOf(child, except);
    return found;
  };
  const roleOf = (el) => {
    const given = squash(el.getAttribute("role")).split(" ")[0];
    if (given) return given === "presentation" || given === "none" ? "" : given;
    const tag = el.tagName;
    if (tag === "INPUT") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      return type === "hidden" ? "" : INPUTS[type] || "textbox";
    }
    if (tag === "A") return el.hasAttribute("href") ? "link" : "";
    return TAGS[tag] || "";
  };
  const nameOf = (el, role) => {
    const by = squash(el.getAttribute("aria-labelledby"));
    if (by) {
      const parts = by.split(" ").map((id) => document.getElementById(id))
        .filter(Boolean).map((n) => squash(textOf(n, null)));
      if (parts.join("")) return squash(parts.join(" "));
    }
    const label = squash(el.getAttribute("aria-label"));
    if (label) return label;
    const tag = el.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") {
      const type = (el.getAttribute("type") || "").toLowerCase();
      if (tag === "INPUT" && ["button", "submit", "reset"].includes(type) && el.value)
        return squash(el.value);
      const labels = Array.from(el.labels || []).map((l) => squash(textOf(l, el)));
      if (labels.join("")) return squash(labels.join(" "));
      return squash(el.getAttribute("placeholder") || el.getAttribute("title")
        || el.getAttribute("alt"));
    }
    if (tag === "IMG") return squash(el.getAttribute("alt") || el.getAttribute("title"));
    if (HOLDERS.has(role) || NAMED_HOLDERS.has(role)) return "";
    const text = squash(textOf(el, null));
    if (text) return text;
    const inner = el.querySelector("[aria-label], img[alt], svg title");
    if (inner) return squash(inner.getAttribute("aria-label") || inner.getAttribute("alt")
      || inner.textContent);
    return squash(el.getAttribute("title"));
  };
  for (const old of document.querySelectorAll("[data-aifp-ref]"))
    old.removeAttribute("data-aifp-ref");
  const nodes = [];
  let refs = 0, truncated = false;
  const push = (node) => {
    if (nodes.length >= max) { truncated = true; return false; }
    nodes.push(node);
    return true;
  };
  const walk = (el, depth) => {
    if (truncated || SKIP.has(el.tagName)) return;
    if (el.hidden || el.getAttribute("aria-hidden") === "true") return;
    const style = getComputedStyle(el);
    if (style.display === "none") return;
    const shown = style.visibility !== "hidden" && style.visibility !== "collapse";
    if (el.tagName.toLowerCase() === "svg") {
      const label = squash(el.getAttribute("aria-label"));
      if (shown && label) push({depth, role: "img", name: cut(label, 120)});
      return;
    }
    const role = roleOf(el);
    if (shown && CONTROLS.has(role)) {
      refs += 1;
      const node = {depth, role, name: cut(nameOf(el, role), 120), ref: "e" + refs};
      el.setAttribute("data-aifp-ref", node.ref);
      const tag = el.tagName;
      const type = (el.getAttribute("type") || "").toLowerCase();
      if (tag === "SELECT") {
        const picked = el.selectedOptions && el.selectedOptions[0];
        node.value = cut(squash(picked ? picked.textContent : ""), 80);
        node.options = Array.from(el.options).slice(0, 12)
          .map((o) => cut(squash(o.textContent), 40));
      } else if ((tag === "INPUT" || tag === "TEXTAREA") && type !== "password"
          && ["textbox", "searchbox", "spinbutton", "slider"].includes(role)) {
        node.value = cut(String(el.value || ""), 80);
      }
      if (["checkbox", "radio", "switch"].includes(role))
        node.checked = el.checked === true || el.getAttribute("aria-checked") === "true";
      if (el.disabled === true || el.getAttribute("aria-disabled") === "true") node.disabled = true;
      if (el.required === true || el.getAttribute("aria-required") === "true") node.required = true;
      if (el.getAttribute("aria-invalid") === "true") node.invalid = true;
      if (el.getAttribute("aria-selected") === "true") node.selected = true;
      if (el.hasAttribute("aria-expanded"))
        node.expanded = el.getAttribute("aria-expanded") === "true";
      if (role === "link" && tag === "A") {
        const href = el.getAttribute("href") || "";
        if (href.startsWith("/")) node.url = cut(href, 120);
      }
      push(node);
      return;
    }
    if (shown && LEAVES.has(role)) {
      const name = cut(nameOf(el, role), 160);
      if (role === "heading") {
        const level = Number(el.getAttribute("aria-level") || el.tagName.slice(1)) || 2;
        if (name) push({depth, role, name, level});
      } else if (name) {
        push({depth, role, name});
      }
      return;
    }
    let inner = depth;
    if (shown && role) {
      const named = cut(squash(el.getAttribute("aria-label")) || (() => {
        const by = squash(el.getAttribute("aria-labelledby"));
        return by ? squash(by.split(" ").map((id) => document.getElementById(id))
          .filter(Boolean).map((n) => textOf(n, null)).join(" ")) : "";
      })(), 120);
      if (HOLDERS.has(role) || (NAMED_HOLDERS.has(role) && named)) {
        if (!push({depth, role, name: named})) return;
        inner = depth + 1;
      }
    }
    const inLabel = el.tagName === "LABEL";
    for (const child of el.childNodes) {
      if (truncated) return;
      if (child.nodeType === 3) {
        const text = squash(child.nodeValue);
        if (shown && text && !inLabel) push({depth: inner, role: "text", name: cut(text, 200)});
      } else if (child.nodeType === 1) {
        walk(child, inner);
      }
    }
  };
  if (document.body) walk(document.body, 0);
  return {nodes, truncated,
    overflow: Math.max(0, document.documentElement.scrollWidth - window.innerWidth)};
}'''

FLAGS = ("checked", "disabled", "required", "invalid", "selected")


def quoted(text):
    return json.dumps(str(text), ensure_ascii=False)


def line(node):
    # One node of the outline as text: `- role "name" [ref=e3] [level=2] value="..."`.
    parts = ["  " * int(node.get("depth") or 0) + "- " + str(node.get("role") or "text")]
    if node.get("name") or node.get("ref"):
        parts.append(quoted(node.get("name") or ""))
    if node.get("ref"):
        parts.append("[ref=%s]" % node["ref"])
    if node.get("level"):
        parts.append("[level=%d]" % int(node["level"]))
    if "checked" in node and not node["checked"]:
        parts.append("[unchecked]")
    parts += ["[%s]" % flag for flag in FLAGS if node.get(flag)]
    if "expanded" in node:
        parts.append("[expanded]" if node["expanded"] else "[collapsed]")
    if "value" in node:
        parts.append("value=" + quoted(node["value"]))
    if node.get("options"):
        parts.append("options=" + quoted(" | ".join(node["options"])))
    if node.get("url"):
        parts.append("url=" + quoted(node["url"]))
    return " ".join(parts)


def short(exc):
    text = "%s: %s" % (type(exc).__name__, str(exc).strip())
    return text[:600]


def run():
    from playwright.sync_api import sync_playwright

    result = {
        "ok": False, "error": None, "viewport": viewport, "signed_in": None,
        "sign_in_error": None, "steps": [], "url": None, "title": None, "snapshot": [],
        "snapshot_truncated": False, "overflow_px": None, "console_errors": [],
        "page_errors": [], "failed_requests": [], "server_errors": [], "blocked_requests": [],
        "dialogs": [], "screenshot": None,
    }

    def note(key, text):
        if len(result[key]) < MAX_NOTED:
            result[key].append(str(text)[:300])

    def local(url):
        return url[len(base):] if url.startswith(base) else url

    with sync_playwright() as p:
        launch = {"args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if channel:
            launch["channel"] = channel
        browser = p.chromium.launch(**launch)
        context = browser.new_context(viewport=viewport, accept_downloads=False)
        context.set_default_timeout(STEP_TIMEOUT_MS)

        def guard(route):
            # The application's own origin only (and what a page embeds in itself).
            url = route.request.url
            if url.startswith(base + "/") or url == base or url.startswith(("data:", "blob:")):
                route.continue_()
            else:
                note("blocked_requests", "%s %s" % (route.request.method, url[:200]))
                route.abort()

        context.route("**/*", guard)
        page = context.new_page()
        page.on("console", lambda m: note("console_errors", m.text) if m.type == "error" else None)
        # On each page: the context's own "weberror" event fails inside the synchronous API of
        # this Playwright version (found by running against a browser).
        page.on("pageerror", lambda e: note("page_errors", e))
        context.on("page", lambda p: p.on("pageerror", lambda e: note("page_errors", e)))
        page.on("dialog", lambda d: (note("dialogs", "%s: %s" % (d.type, d.message)), d.dismiss()))

        def failed(request):
            if request.url.startswith(base):
                note("failed_requests", "%s %s %s" % (
                    request.method, local(request.url)[:200], request.failure or ""))

        def answered(response):
            if response.status >= 500 and response.url.startswith(base):
                note("server_errors", "%d %s %s" % (
                    response.status, response.request.method, local(response.url)[:200]))

        page.on("requestfailed", failed)
        page.on("response", answered)

        def settle():
            try:
                page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
            except Exception:
                pass
            page.wait_for_timeout(150)

        def outline(limit):
            read = page.evaluate(OUTLINE, limit)
            return [line(n) for n in read["nodes"]], bool(read["truncated"]), read, read["nodes"]

        def goto(path):
            path = str(path)
            if not path.startswith("/") or path.startswith("//") or "\\" in path:
                raise ValueError("not a path of the application: %r" % path[:80])
            page.goto(base + path, wait_until="domcontentloaded", timeout=20000)
            settle()

        def target(step, entry):
            # The one element a step names, as a locator, with its role and name noted.
            if step.get("ref"):
                _, _, _, nodes = outline(MAX_NODES)
                found = page.locator('[data-aifp-ref="%s"]' % step["ref"])
                if found.count() != 1:
                    raise LookupError("no element %s on this screen: read the outline again"
                                      % step["ref"])
                node = next((n for n in nodes if n.get("ref") == step["ref"]), {})
                entry["role"], entry["name"] = node.get("role"), node.get("name")
                return found
            if step.get("role"):
                found = page.get_by_role(step["role"], name=step["name"], exact=True)
                what = "%s %s" % (step["role"], quoted(step["name"]))
            else:
                found = page.get_by_label(step["label"], exact=True)
                what = "field labelled %s" % quoted(step["label"])
            try:
                found.first.wait_for(state="attached", timeout=STEP_TIMEOUT_MS)
            except Exception:
                pass
            count = found.count()
            if count != 1:
                raise LookupError("%s matches %d elements on this screen" % (what, count))
            return found

        def act(step, entry):
            action = step["action"]
            if action == "open":
                goto(step["path"])
            elif action == "click":
                target(step, entry).click()
                settle()
            elif action == "fill":
                found = target(step, entry)
                if found.evaluate("el => el.tagName") == "SELECT":
                    found.select_option(label=step["text"])
                else:
                    found.fill(step["text"])
                settle()
            elif action == "snapshot":
                lines, cut, _, _ = outline(MAX_STEP_NODES)
                entry["url"], entry["snapshot"] = local(page.url), lines
                if cut:
                    entry["snapshot_truncated"] = True
            elif action == "screenshot":
                page.screenshot(path=str(out / "shot.png"), full_page=False)
                result["screenshot"] = "shot.png"
            else:
                raise ValueError("unknown action %r" % action)

        try:
            if options.get("sign_in"):
                try:
                    goto(options.get("login_path") or "/login")
                    page.get_by_label("Email").fill(os.environ.get("AIFP_E2E_ADMIN_EMAIL", ""))
                    page.get_by_label("Password").fill(
                        os.environ.get("AIFP_E2E_ADMIN_PASSWORD", ""))
                    page.get_by_role("button", name="Sign in").click()
                    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
                    settle()
                    result["signed_in"] = True
                except Exception as exc:
                    result["signed_in"], result["sign_in_error"] = False, short(exc)
            if result["signed_in"] is not False:
                for n, step in enumerate(options.get("steps") or [], start=1):
                    entry = {"n": n, "action": step.get("action"), "ok": True}
                    result["steps"].append(entry)
                    try:
                        act(step, entry)
                    except Exception as exc:
                        entry["ok"], entry["error"] = False, short(exc)
                        break
            result["ok"] = True
        except Exception as exc:
            result["error"] = short(exc)
        try:
            lines, cut, read, _ = outline(MAX_NODES)
            result["url"], result["title"] = local(page.url), page.title()[:200]
            result["snapshot"], result["snapshot_truncated"] = lines, cut
            result["overflow_px"] = int(read.get("overflow") or 0)
        except Exception as exc:
            result["error"] = result["error"] or ("the screen could not be read: " + short(exc))
        context.close()
        browser.close()
    return result


if __name__ == "__main__":
    out.mkdir(parents=True, exist_ok=True)
    try:
        answer = run()
    except Exception as exc:
        answer = {"ok": False, "error": "the browser did not start: " + short(exc), "steps": []}
    part = out / "result.json.part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump(answer, f)
    os.replace(part, out / "result.json")
"""
