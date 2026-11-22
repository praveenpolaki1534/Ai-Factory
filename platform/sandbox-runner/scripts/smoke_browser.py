"""Run ``browser.check``'s script against a real browser, outside Docker.

The runner's tests cannot start a browser, so :data:`sandbox_runner.browser.BROWSER_SCRIPT` is
only compiled there. This runs it for real against an application that is already running, with
a Playwright installed in the interpreter that runs this file, and prints the result::

    python scripts/smoke_browser.py http://127.0.0.1:5173 --channel msedge \
        --open /login --fill-label Email admin@example.test --snapshot --screenshot

    python scripts/smoke_browser.py http://127.0.0.1:8000 --channel msedge --sign-in \
        --email admin@example.test --password secret --viewport phone \
        --steps '[{"action":"open","path":"/"},{"action":"click","ref":"e2"}]'

Steps are carried out in the order given; ``--steps`` takes the same JSON the runner passes and
replaces the single-step flags. Exit code 0 when every step passed, 1 otherwise. The result and
the picture (``shot.png``) are left in ``--out`` (a new temporary folder by default).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sandbox_runner.browser import BROWSER_SCRIPT, BrowserStep


class _Step(argparse.Action):
    """Keeps the single-step flags in the order they were given."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        steps = getattr(namespace, "ordered", None) or []
        flag = (option_string or "").lstrip("-")
        given = [str(v) for v in values or []]
        if flag == "open":
            steps.append({"action": "open", "path": given[0]})
        elif flag == "click-ref":
            steps.append({"action": "click", "ref": given[0]})
        elif flag == "click-role":
            steps.append({"action": "click", "role": given[0], "name": given[1]})
        elif flag == "fill-ref":
            steps.append({"action": "fill", "ref": given[0], "text": given[1]})
        elif flag == "fill-label":
            steps.append({"action": "fill", "label": given[0], "text": given[1]})
        else:
            steps.append({"action": flag})
        namespace.ordered = steps


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("url", help="the running application's origin, e.g. http://127.0.0.1:8000")
    parser.add_argument("--channel", default="", help='a system browser, e.g. "msedge"')
    parser.add_argument("--viewport", default="desktop", choices=["desktop", "tablet", "phone"])
    parser.add_argument("--sign-in", action="store_true")
    parser.add_argument("--login-path", default="/login")
    parser.add_argument("--email", default="")
    parser.add_argument("--password", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--steps", default="", help="the steps as JSON (replaces the flags below)")
    parser.add_argument("--open", nargs=1, action=_Step, metavar="PATH")
    parser.add_argument("--click-ref", nargs=1, action=_Step, metavar="REF")
    parser.add_argument("--click-role", nargs=2, action=_Step, metavar=("ROLE", "NAME"))
    parser.add_argument("--fill-ref", nargs=2, action=_Step, metavar=("REF", "TEXT"))
    parser.add_argument("--fill-label", nargs=2, action=_Step, metavar=("LABEL", "TEXT"))
    parser.add_argument("--snapshot", nargs=0, action=_Step)
    parser.add_argument("--screenshot", nargs=0, action=_Step)
    args = parser.parse_args()

    steps = json.loads(args.steps) if args.steps else getattr(args, "ordered", None)
    steps = steps or [{"action": "open", "path": "/"}]
    # The same validation the runner applies to a request's steps.
    steps = [BrowserStep.model_validate(s).model_dump(exclude_none=True) for s in steps]
    url = urlsplit(args.url)
    if url.scheme not in {"http", "https"} or not url.hostname:
        parser.error("the url must be http(s)://host[:port]")
    port = url.port or (443 if url.scheme == "https" else 80)
    out = Path(args.out or tempfile.mkdtemp(prefix="aifp-browser-smoke-"))
    out.mkdir(parents=True, exist_ok=True)
    options = {
        "viewport": args.viewport,
        "sign_in": args.sign_in,
        "login_path": args.login_path,
        "steps": steps,
    }
    env = {
        **os.environ,
        "AIFP_BROWSER_BASE_URL": f"{url.scheme}://{url.netloc}",
        "AIFP_E2E_ADMIN_EMAIL": args.email,
        "AIFP_E2E_ADMIN_PASSWORD": args.password,
        "PYTHONUTF8": "1",
    }
    if args.channel:
        env["AIFP_BROWSER_CHANNEL"] = args.channel
    done = subprocess.run(  # noqa: S603 - this interpreter, the runner's own script
        [sys.executable, "-c", BROWSER_SCRIPT, str(port), str(out), json.dumps(options)],
        env=env,
        check=False,
    )
    result_file = out / "result.json"
    if not result_file.is_file():
        sys.stderr.write(f"the script wrote no result (exit code {done.returncode})\n")
        return 1
    result = json.loads(result_file.read_text(encoding="utf-8"))
    outline = result.pop("snapshot", [])
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    lines = [
        json.dumps(result, indent=2, ensure_ascii=False),
        "",
        "--- the screen ---",
        *outline,
        "",
        f"result: {result_file}",
    ]
    if result.get("screenshot"):
        lines.append(f"picture: {out / result['screenshot']}")
    sys.stdout.write("\n".join(lines) + "\n")
    passed = bool(result.get("ok")) and all(s.get("ok") for s in result.get("steps") or [])
    return 0 if passed and result.get("signed_in") is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
