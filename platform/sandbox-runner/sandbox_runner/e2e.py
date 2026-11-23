"""End-to-end tests of a sandbox's running application, and their recording as a demo.

A browser companion (the runner's Playwright image, :func:`spec.companion_args`) joins the
sandbox's network namespace and runs :data:`E2E_SCRIPT`, the runner's own harness, over the
project's ``e2e/test_*.py`` files (the contract is the starter kit's ``e2e/README.md``): each
``test_*`` function gets a ``page`` (1280 x 800), the ``app`` (its address, the administrator,
``sign_in``) and ``step(text)``, which starts the next acceptance criterion.

The harness writes, in ``out_dir`` of the workspace, ``results.json`` (per test: its file, story,
title, status, error, steps with the screenshot that ends each one, duration; and what went
wrong beside the steps: ``page_errors``, the exceptions no code of the page caught,
``server_errors``, the application's own answers of 500 and above, and ``mobile_overflow_px``, how
far the last screen of a passing test is wider than a phone) and, when asked to
record, one ``NNN.webm`` clip per test: a title card with the story, then the test at a person's
pace with each step as a caption. The caption lives in a closed shadow root, so no locator of a
test ever finds its text.
"""

from __future__ import annotations

import json
from uuid import UUID

from pydantic import Field, field_validator

from sandbox_runner.settings import Settings
from sandbox_runner.spec import CreateSandbox, _Model, companion_args, relative_path

MAX_TIMEOUT_S = 3600  # a recorded run plays every test at a person's pace


class E2ERequest(_Model):
    """The project's end-to-end tests against the sandbox's service on ``port``. The script is the
    runner's; the worker names the port, the tests' folder, where the results go, whether to
    record, the stories to run (all when empty) and the administrator the application seeded."""

    run_id: UUID
    port: int = Field(ge=1024, le=65535)
    tests_dir: str = "e2e"
    out_dir: str
    record: bool = False
    stories: list[str] = Field(default_factory=list, max_length=200)
    admin_email: str = Field(default="", max_length=320)
    admin_password: str = Field(default="", max_length=200)
    timeout_s: int = Field(default=900, ge=30, le=MAX_TIMEOUT_S)

    @field_validator("tests_dir", "out_dir")
    @classmethod
    def _relative(cls, value: str) -> str:
        return relative_path(value, allow_dot=False)

    @field_validator("stories")
    @classmethod
    def _stories(cls, value: list[str]) -> list[str]:
        return [s[:120] for s in value]


def e2e_container(run_id: UUID) -> str:
    return f"aifp-e2e-{run_id}"


def e2e_args(
    spec: CreateSandbox,
    settings: Settings,
    request: E2ERequest,
    sandbox: str,
    *,
    expires_at: int,
) -> list[str]:
    options = json.dumps(
        {"record": request.record, "stories": request.stories}, separators=(",", ":")
    )
    return companion_args(
        spec,
        settings,
        sandbox,
        name=e2e_container(request.run_id),
        expires_at=expires_at,
        command=[
            "python3",
            "-c",
            E2E_SCRIPT,
            str(request.port),
            request.tests_dir,
            request.out_dir,
            options,
        ],
        # The administrator the application seeded: test data, never a real account.
        env={
            "AIFP_E2E_ADMIN_EMAIL": request.admin_email,
            "AIFP_E2E_ADMIN_PASSWORD": request.admin_password,
        },
    )


# python3 -c E2E_SCRIPT <port> <tests_dir> <out_dir> <options json>
E2E_SCRIPT = r"""
import importlib.util, inspect, json, os, pathlib, shutil, sys, time, traceback
from playwright.sync_api import expect, sync_playwright
from playwright.sync_api import Frame, FrameLocator, Locator, Page

# A role's name matches exactly unless a test asks otherwise (exact=False or a regex): by
# default Playwright matches a substring, so the heading "Done" also found "No tasks in Done" and
# the link "Board" also found "Team Task Board", and such tests failed while the screens worked.
def _exact_names(original):
    def get_by_role(self, role, **kwargs):
        if isinstance(kwargs.get("name"), str) and "exact" not in kwargs:
            kwargs["exact"] = True
        return original(self, role, **kwargs)
    return get_by_role


for _cls in (Page, Frame, Locator, FrameLocator):
    _cls.get_by_role = _exact_names(_cls.get_by_role)

port, tests_dir, out = int(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3])
options = json.loads(sys.argv[4])
record, only = bool(options.get("record")), set(options.get("stories") or [])
base = "http://127.0.0.1:%d" % port
out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, os.getcwd())
STEP_TIMEOUT_MS = 10000
VIEWPORT = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
MAX_NOTED = 20

# The caption of a recording: a bar at the bottom, in a closed shadow root (no locator reaches
# it), shown again on every page the test opens.
CAPTION = '''(() => {
  let host = null, label = null;
  const show = (text) => {
    if (!document.documentElement) return;
    if (!host || !host.isConnected) {
      host = document.createElement("aifp-caption");
      host.style.cssText = "position:fixed;left:0;right:0;bottom:24px;z-index:2147483647;" +
        "display:flex;justify-content:center;pointer-events:none";
      const root = host.attachShadow({mode: "closed"});
      label = document.createElement("div");
      label.style.cssText = "max-width:80%;background:rgba(17,24,39,.9);color:#fff;" +
        "font:600 18px/1.4 system-ui,sans-serif;padding:10px 18px;border-radius:10px;" +
        "box-shadow:0 4px 16px rgba(0,0,0,.3);text-align:center";
      root.appendChild(label);
      document.documentElement.appendChild(host);
    }
    label.textContent = text;
    host.style.display = text ? "flex" : "none";
  };
  window.__aifpShowCaption = show;
  const init = async () => {
    try { show(await window.__aifpCaption()); } catch (e) {}
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();'''

SHOW = "t => window.__aifpShowCaption && window.__aifpShowCaption(t)"

TITLE = '''<html><body style="margin:0;height:100vh;display:flex;align-items:center;
justify-content:center;background:#0f172a;color:#fff;font-family:system-ui,sans-serif">
<div style="max-width:900px;padding:40px;text-align:center"><div style="font-size:22px;
opacity:.7;letter-spacing:.08em">%s</div><div style="font-size:44px;font-weight:700;
margin-top:16px">%s</div><div style="font-size:20px;opacity:.8;margin-top:20px">%s</div>
</div></body></html>'''


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


class App:
    def __init__(self):
        self.base_url = base
        self.admin_email = os.environ.get("AIFP_E2E_ADMIN_EMAIL", "")
        self.admin_password = os.environ.get("AIFP_E2E_ADMIN_PASSWORD", "")

    def url(self, path="/"):
        return base + (path if str(path).startswith("/") else "/" + str(path))

    def sign_in(self, page, email=None, password=None):
        page.goto(self.url("/login"))
        page.get_by_label("Email").fill(email or self.admin_email)
        page.get_by_label("Password").fill(password or self.admin_password)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url(lambda u: "/login" not in u, timeout=15000)


def load(path, n):
    spec = importlib.util.spec_from_file_location("aifp_e2e_%03d" % n, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def short(exc):
    text = "%s: %s" % (type(exc).__name__, str(exc).strip())
    return text[:1500]


app = App()
results = []
clip = 0


def save():
    # After every test, not only at the end: a run stopped by its time limit keeps the results
    # and clips of the tests that finished (the phase demo is recorded from them).
    part = out / "results.json.part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump(results, f)
    os.replace(part, out / "results.json")


expect.set_options(timeout=STEP_TIMEOUT_MS)
with sync_playwright() as p:
    browser = p.chromium.launch(
        args=["--no-sandbox", "--disable-dev-shm-usage"], slow_mo=250 if record else 0
    )
    for n, path in enumerate(sorted(pathlib.Path(tests_dir).glob("test_*.py"))):
        try:
            module = load(path, n)
        except Exception as exc:
            results.append({"file": str(path), "test": None, "story": "", "title": path.stem,
                            "status": "error", "error": "the file does not load: " + short(exc),
                            "steps": [], "duration_ms": 0})
            save()
            continue
        story = str(getattr(module, "STORY", "") or "")[:120]
        doc = (module.__doc__ or "").strip()
        title = (doc.splitlines()[0] if doc else path.stem)[:200]
        if only and story not in only:
            continue
        tests = [(k, v) for k, v in vars(module).items()
                 if k.startswith("test_") and inspect.isfunction(v)]
        for name, fn in tests:
            clip += 1
            stem = "%03d" % clip
            videos = out / (".video-" + stem)
            kwargs = {"viewport": VIEWPORT}
            if record:
                kwargs.update(record_video_dir=str(videos), record_video_size=VIEWPORT)
            context = browser.new_context(**kwargs)
            context.set_default_timeout(STEP_TIMEOUT_MS)
            caption = {"text": ""}
            if record:
                context.expose_binding("__aifpCaption", lambda source: caption["text"])
                context.add_init_script(CAPTION)
            page = context.new_page()
            console = []
            page.on("console", lambda m, c=console: c.append(m.text[:300])
                    if m.type == "error" and len(c) < 20 else None)
            # What a person would call broken although every step passed: an exception no
            # code of the page caught, and a 500 from the application itself.
            page_errors, server_errors = [], []
            # Listened to on each page: the context's own "weberror" event fails inside the
            # synchronous API of this Playwright version (found by running against a browser).
            def thrown(error, c=page_errors):
                if len(c) < MAX_NOTED:
                    c.append(str(error)[:300])

            page.on("pageerror", thrown)
            context.on("page", lambda opened, f=thrown: opened.on("pageerror", f))

            def answered(response, c=server_errors):
                if response.status >= 500 and response.url.startswith(base) and len(c) < MAX_NOTED:
                    c.append("%d %s %s" % (response.status, response.request.method,
                                           response.url[len(base):][:200]))

            context.on("response", answered)
            steps = []
            started = time.time()

            def shot(index, page=page, stem=stem):
                name = "%s-%02d.png" % (stem, index)
                try:
                    page.screenshot(path=str(out / name))
                    return name
                except Exception:
                    return None

            def step(text, page=page, steps=steps, caption=caption, started=started, shot=shot):
                text = str(text).strip()[:200]
                if steps:
                    steps[-1]["ok"] = True
                    steps[-1]["shot"] = shot(len(steps))
                steps.append({"text": text, "at_ms": round((time.time() - started) * 1000),
                              "ok": None, "shot": None})
                if record:
                    caption["text"] = (story + "  ·  " if story else "") + text
                    try:
                        page.evaluate(SHOW, caption["text"])
                    except Exception:
                        pass
                    page.wait_for_timeout(900)

            if record:
                page.set_content(TITLE % (esc(story), esc(title), esc(name.replace("_", " "))))
                page.wait_for_timeout(1800)
            entry = {"file": str(path), "test": name, "story": story, "title": title}
            try:
                wanted = inspect.signature(fn).parameters
                fn(**{k: v for k, v in (("page", page), ("app", app), ("step", step))
                      if k in wanted})
                entry["status"], entry["error"] = "pass", None
                if record:
                    caption["text"] = ""
                    page.wait_for_timeout(1200)
            except Exception as exc:
                entry["status"] = "fail"
                entry["error"] = short(exc)
                entry["trace"] = "".join(traceback.format_exception(exc))[-3000:]
            if steps:
                steps[-1]["ok"] = entry["status"] == "pass"
                steps[-1]["shot"] = shot(len(steps))
            else:
                entry["shot"] = shot(0)
            entry["steps"] = steps
            entry["console_errors"] = console
            entry["page_errors"] = page_errors
            entry["server_errors"] = server_errors
            if entry["status"] == "pass" and not record:
                # The screen the test ended on, at a phone's width: content wider than the
                # screen scrolls sideways there. Measured after the last screenshot.
                try:
                    page.set_viewport_size(PHONE)
                    page.wait_for_timeout(200)
                    entry["mobile_overflow_px"] = int(page.evaluate(
                        "() => Math.max(0, document.documentElement.scrollWidth - "
                        "window.innerWidth)"))
                except Exception:
                    pass
            entry["duration_ms"] = round((time.time() - started) * 1000)
            video = page.video if record else None
            context.close()
            if video is not None:
                try:
                    shutil.move(video.path(), str(out / (stem + ".webm")))
                    entry["video"] = stem + ".webm"
                except Exception as exc:
                    entry["video_error"] = short(exc)
            shutil.rmtree(videos, ignore_errors=True)
            results.append(entry)
            save()
    browser.close()
save()
"""
