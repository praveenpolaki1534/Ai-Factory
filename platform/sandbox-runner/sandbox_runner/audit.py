"""Accessibility and performance of a sandbox's running web app, measured in a real browser.

A browser companion (the runner's Playwright image, :func:`spec.companion_args`) joins the
sandbox's network namespace and runs :data:`AUDIT_SCRIPT`, the runner's own: it opens the sign-in
page, signs in as the administrator the application seeded, follows the links of the app's
navigation (its main routes, at most ``max_pages``) and, on every page,

- measures the load: navigation timing (TTFB, DOMContentLoaded, load), the largest contentful
  paint and the cumulative layout shift from ``PerformanceObserver``, and the JS and CSS the page
  transferred;
- runs axe-core on it: the WCAG 2.x A/AA and best-practice rules, violations only, each with its
  impact, help URL and the selectors of a few of the elements at fault.

axe-core is vendored (:data:`AXE_FILE`, MPL-2.0, its licence header kept and its licence next to
it): the companion never fetches anything, so the audit works offline. The runner writes the file
into ``out_dir`` through the sandbox before the companion starts (:meth:`SandboxManager.audit`);
the script injects it into each page. The page's own Content-Security-Policy is bypassed for the
audit only, or a strict ``script-src`` would refuse the injected script.

The script writes ``results.json`` in ``out_dir``: ``{signed_in, sign_in_error, pages_source,
pages: [{path, final_path, status, title, timing, axe_version, violations, error,
console_errors}]}``. Judging the numbers is the worker's (:mod:`aifp.gates.webaudit`).
"""

from __future__ import annotations

import json
import re
from functools import cache
from importlib import resources
from uuid import UUID

from pydantic import Field, field_validator

from sandbox_runner.settings import Settings
from sandbox_runner.spec import CreateSandbox, _Model, companion_args, relative_path

MAX_TIMEOUT_S = 1200
MAX_PAGES = 20
# Where the runner puts axe-core for the companion, inside the request's out_dir.
AXE_FILE = ".axe.min.js"
_PAGE_PATH = r"^/[A-Za-z0-9._~/%?=&-]*$"


@cache
def axe_source() -> bytes:
    """The vendored axe-core build (``sandbox_runner/vendor/axe.min.js``), read once."""
    return resources.files("sandbox_runner").joinpath("vendor", "axe.min.js").read_bytes()


class AuditRequest(_Model):
    """The web app the sandbox's service serves on ``port``, audited. The script is the
    runner's; the worker names the port, where the results go, the administrator the application
    seeded, the sign-in path, and the pages to audit (the navigation's links when empty)."""

    audit_id: UUID
    port: int = Field(ge=1024, le=65535)
    out_dir: str
    pages: list[str] = Field(default_factory=list, max_length=MAX_PAGES)
    max_pages: int = Field(default=10, ge=1, le=MAX_PAGES)
    login_path: str = Field(default="/login", max_length=200, pattern=_PAGE_PATH)
    admin_email: str = Field(default="", max_length=320)
    admin_password: str = Field(default="", max_length=200)
    timeout_s: int = Field(default=600, ge=30, le=MAX_TIMEOUT_S)

    @field_validator("out_dir")
    @classmethod
    def _relative(cls, value: str) -> str:
        return relative_path(value, allow_dot=False)

    @field_validator("pages")
    @classmethod
    def _pages(cls, value: list[str]) -> list[str]:
        for page in value:
            if len(page) > 300 or not re.fullmatch(_PAGE_PATH, page):
                raise ValueError(f"not a page path: {page[:60]!r}")
        return value


def audit_container(audit_id: UUID) -> str:
    return f"aifp-audit-{audit_id}"


def audit_args(
    spec: CreateSandbox,
    settings: Settings,
    request: AuditRequest,
    sandbox: str,
    *,
    expires_at: int,
) -> list[str]:
    options = json.dumps(
        {
            "pages": request.pages,
            "max_pages": request.max_pages,
            "login_path": request.login_path,
        },
        separators=(",", ":"),
    )
    return companion_args(
        spec,
        settings,
        sandbox,
        name=audit_container(request.audit_id),
        expires_at=expires_at,
        command=["python3", "-c", AUDIT_SCRIPT, str(request.port), request.out_dir, options],
        # The administrator the application seeded: test data, never a real account.
        env={
            "AIFP_AUDIT_ADMIN_EMAIL": request.admin_email,
            "AIFP_AUDIT_ADMIN_PASSWORD": request.admin_password,
        },
    )


# python3 -c AUDIT_SCRIPT <port> <out_dir> <options json>
AUDIT_SCRIPT = r"""
import json, os, pathlib, sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

port, out = int(sys.argv[1]), pathlib.Path(sys.argv[2])
options = json.loads(sys.argv[3])
base = "http://127.0.0.1:%d" % port
origin = "127.0.0.1:%d" % port
given = [str(p) for p in options.get("pages") or []]
max_pages = int(options.get("max_pages") or 10)
login_path = str(options.get("login_path") or "/login")
email = os.environ.get("AIFP_AUDIT_ADMIN_EMAIL", "")
password = os.environ.get("AIFP_AUDIT_ADMIN_PASSWORD", "")
VIEWPORT = {"width": 1280, "height": 800}
NAV_TIMEOUT_MS = 20000
IDLE_TIMEOUT_MS = 5000
SETTLE_MS = 1200  # late paints and layout shifts of a single-page app after its data arrives
AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]
SKIP = ("logout", "log-out", "signout", "sign-out")
axe_source = (out / ".axe.min.js").read_text(encoding="utf-8")

# Registered before any script of the page: the paints and shifts are buffered from the start.
PERF_INIT = '''(() => {
  const perf = {lcp: null, cls: 0};
  window.__aifpPerf = perf;
  try {
    new PerformanceObserver((list) => {
      const entries = list.getEntries();
      const last = entries[entries.length - 1];
      if (last) perf.lcp = last.renderTime || last.startTime;
    }).observe({type: "largest-contentful-paint", buffered: true});
  } catch (e) {}
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) if (!e.hadRecentInput) perf.cls += e.value;
    }).observe({type: "layout-shift", buffered: true});
  } catch (e) {}
})();'''

PERF_READ = '''() => {
  const round = (v) => (typeof v === "number" && isFinite(v) ? Math.round(v) : null);
  const nav = performance.getEntriesByType("navigation")[0];
  const sized = (r) => r.transferSize || r.encodedBodySize || 0;
  let js = 0, css = 0, jsFiles = 0, cssFiles = 0;
  for (const r of performance.getEntriesByType("resource")) {
    const path = r.name.split("?")[0].split("#")[0];
    if (r.initiatorType === "script" || /\.m?js$/.test(path)) { js += sized(r); jsFiles += 1; }
    else if (/\.css$/.test(path) || (r.initiatorType === "link" && /css/.test(path))) {
      css += sized(r); cssFiles += 1;
    }
  }
  const perf = window.__aifpPerf || {lcp: null, cls: null};
  return {
    ttfb_ms: nav ? round(nav.responseStart - nav.startTime) : null,
    dom_content_loaded_ms: nav ? round(nav.domContentLoadedEventEnd - nav.startTime) : null,
    load_ms: nav && nav.loadEventEnd > 0 ? round(nav.loadEventEnd - nav.startTime) : null,
    lcp_ms: round(perf.lcp),
    cls: typeof perf.cls === "number" ? Math.round(perf.cls * 1000) / 1000 : null,
    js_bytes: js, css_bytes: css, js_files: jsFiles, css_files: cssFiles,
  };
}'''

AXE_RUN = '''async (tags) => {
  const result = await axe.run(document, {
    runOnly: {type: "tag", values: tags}, resultTypes: ["violations"],
  });
  const target = (n) => n.target.map((t) => Array.isArray(t) ? t.join(" >>> ") : String(t))
    .join(" ").slice(0, 300);
  return {
    version: axe.version,
    violations: result.violations.map((v) => ({
      id: v.id, impact: v.impact || "minor", help: v.help, help_url: v.helpUrl,
      tags: v.tags.slice(0, 12), count: v.nodes.length,
      nodes: v.nodes.slice(0, 5).map((n) => ({
        target: target(n), summary: (n.failureSummary || "").slice(0, 400),
      })),
    })),
  };
}'''

NAV_LINKS = '''() => Array.from(document.querySelectorAll(
  "nav a[href], [role=navigation] a[href], header a[href], aside a[href]")).map((a) => a.href)'''
ALL_LINKS = '''() => Array.from(document.querySelectorAll("a[href]")).map((a) => a.href)'''


def short(exc):
    return ("%s: %s" % (type(exc).__name__, str(exc).strip()))[:500]


def route(url):
    # A link of this app to one of its screens: same origin, not the API, not signing out.
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or parts.netloc != origin:
        return None
    path = parts.path or "/"
    low = path.lower()
    if low.startswith("/api") or low in (login_path, "/register") or any(s in low for s in SKIP):
        return None
    return path


def audit(context, path):
    page = context.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text[:300])
            if m.type == "error" and len(errors) < 10 else None)
    entry = {"path": path, "violations": [], "timing": None, "error": None}
    try:
        response = page.goto(base + path, wait_until="load", timeout=NAV_TIMEOUT_MS)
        entry["status"] = response.status if response else None
        try:
            page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
        except Exception:
            pass
        page.wait_for_timeout(SETTLE_MS)
        entry["final_path"] = urlsplit(page.url).path or "/"
        entry["title"] = page.title()[:200]
        entry["timing"] = page.evaluate(PERF_READ)
        page.add_script_tag(content=axe_source)
        found = page.evaluate(AXE_RUN, AXE_TAGS)
        entry["axe_version"] = found.get("version")
        entry["violations"] = found.get("violations") or []
    except Exception as exc:
        entry["error"] = short(exc)
    entry["console_errors"] = errors
    page.close()
    return entry


result = {"signed_in": False, "sign_in_error": None, "pages_source": "given", "pages": []}
with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
    context = browser.new_context(viewport=VIEWPORT, bypass_csp=True)
    context.add_init_script(PERF_INIT)
    # The sign-in page first, as a visitor sees it.
    result["pages"].append(audit(context, login_path))
    page = context.new_page()
    if email and password:
        try:
            page.goto(base + login_path, wait_until="load", timeout=NAV_TIMEOUT_MS)
            page.get_by_label("Email").fill(email)
            page.get_by_label("Password").fill(password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            page.wait_for_url(lambda u: login_path not in u, timeout=15000)
            result["signed_in"] = True
        except Exception as exc:
            result["sign_in_error"] = short(exc)
    else:
        result["sign_in_error"] = "no administrator was given"
    paths = []
    if given:
        paths = given
    else:
        try:
            if not result["signed_in"]:
                page.goto(base + "/", wait_until="load", timeout=NAV_TIMEOUT_MS)
            try:
                page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
            except Exception:
                pass
            home = urlsplit(page.url).path or "/"
            links = page.evaluate(NAV_LINKS)
            result["pages_source"] = "navigation"
            if not links:
                links = page.evaluate(ALL_LINKS)
                result["pages_source"] = "links"
            paths = [home] + [r for r in map(route, links) if r]
        except Exception as exc:
            result["discovery_error"] = short(exc)
            paths = ["/"]
    page.close()
    seen = {login_path}
    for path in paths:
        if path in seen or len(seen) > max_pages:
            continue
        seen.add(path)
        result["pages"].append(audit(context, path))
    browser.close()
with open(out / "results.json", "w", encoding="utf-8") as f:
    json.dump(result, f)
"""
