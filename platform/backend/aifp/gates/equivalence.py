"""The ``equivalence`` gate (15 §5.9): the migration's golden cases replayed on the target.

The cases are the run's ``golden_cases`` artifact, stored when the migration was planned
(:mod:`aifp.migration.golden`): the platform's copy, so no task can weaken them by editing the
copy committed under ``docs/migration/``. The gate starts the target backend on a freshly
migrated database, as the API contract gate does, and :data:`REPLAY_SCRIPT` (standard library
only, run in the sandbox) reads the target's OpenAPI document for the ``route`` cases and sends
every other case's request without following redirects. The worker compares the answers
(:func:`aifp.migration.golden.evaluate`).

- Any case that differs: ``fail``, one blocker per case (critical cases first), naming the
  module's files and the files where errors and sign-in are answered, so the debugging task may
  change them.
- Only static cases, all equal: ``warn``, "runtime equivalence not run". A static case can never
  make the gate pass (15 §5.8).
- Cases recorded on the running source (:mod:`aifp.migration.recording`), all equal: ``pass``;
  ``warn`` when some endpoint has no recorded case (15 §5.9: every in-scope endpoint needs one).

The replay removes the target's own address from every string of an answer, as the recording did
with the source's, so absolute URLs (a paginator's links) compare by path.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aifp.migration import effects
from aifp.migration.golden import ORIGIN, Verdict

MAX_BLOCKERS = 30
MAX_LISTED = 300
NOT_RUN_REASON = (
    "runtime equivalence not run: no case was recorded on the running source application, so "
    "only static cases from the AppModel were replayed"
)

# Run in the sandbox: python - <base url> <cases file> <out file> [<db url env key> <tables>]
REPLAY_SCRIPT = r"""
import json, os, sys, urllib.error, urllib.request
base, cases_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
read_key, read_tables = (sys.argv[4], json.loads(sys.argv[5])) if len(sys.argv) > 5 else (None, [])


def dump():
    # The entities' tables as rows (P6 slice 12), read with the target's own SQLAlchemy; values
    # as the source's snapshot gives them (ISO timestamps, numbers, hex bytes).
    if not read_key or not read_tables:
        return None
    try:
        import datetime, decimal, uuid
        from sqlalchemy import MetaData, create_engine, select
        engine = create_engine(os.environ[read_key])
        meta = MetaData()
        meta.reflect(engine)

        def plain(v):
            if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
                return v.isoformat()
            if isinstance(v, decimal.Decimal):
                return float(v)
            if isinstance(v, uuid.UUID):
                return str(v)
            if isinstance(v, (bytes, bytearray, memoryview)):
                return bytes(v).hex()
            return v

        out = {}
        with engine.connect() as c:
            for name in read_tables:
                table = meta.tables.get(name)
                if table is None:
                    continue
                found = c.execute(select(table))
                rows = [{k: plain(v) for k, v in r._mapping.items()} for r in found]
                out[name] = {"key": [k.name for k in table.primary_key.columns], "rows": rows}
        engine.dispose()
        return out
    except Exception as e:
        return {"__error__": (type(e).__name__ + ": " + str(e))[:300]}


with open(cases_path, encoding="utf-8") as f:
    cases = json.load(f)


class Keep(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def strip(value):
    # The target's own address out of every string, as the recording did with the source's.
    if isinstance(value, str):
        return value.replace(base, "")
    if isinstance(value, list):
        return [strip(v) for v in value]
    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items()}
    return value


opener = urllib.request.build_opener(Keep)
spec = None
for path in ("/openapi.json", "/api/openapi.json", "/api/v1/openapi.json"):
    try:
        with opener.open(base + path, timeout=10) as r:
            spec = json.load(r)
        break
    except Exception:
        spec = None
routes = [] if not isinstance(spec, dict) else [
    [m.upper(), p] for p, ops in (spec.get("paths") or {}).items() for m in (ops or {})
    if m in ("get", "post", "put", "patch", "delete")
]


def sign_in(case):
    # golden.seeded: the login page into a cookie jar (its hidden CSRF token and any XSRF cookie
    # kept), the credentials as JSON, then the probe that needs sign-in in the same session.
    import http.cookiejar, re, urllib.parse
    jar = http.cookiejar.CookieJar()
    session = urllib.request.build_opener(Keep, urllib.request.HTTPCookieProcessor(jar))
    req, token, bearer = case["request"], "", []

    def send(method, path, body, referer, accept="application/json"):
        headers = {"Accept": accept, "Referer": base + referer, "Origin": base}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if bearer:  # the token the sign-in answered with (ASP.NET Identity's API)
            headers["Authorization"] = "Bearer " + bearer[0]
        # The current CSRF cookie when the server sets one (a sign-in may renew it), else the
        # page's token; never both, as Laravel reads X-CSRF-TOKEN first.
        cookies = {c.name.lower(): urllib.parse.unquote(c.value) for c in jar}
        if "xsrf-token" in cookies:
            headers["X-XSRF-TOKEN"] = cookies["xsrf-token"]
        elif "csrftoken" in cookies or "csrf_token" in cookies:
            headers["X-CSRF-Token"] = cookies.get("csrftoken") or cookies["csrf_token"]
        elif token:
            headers["X-CSRF-TOKEN"] = token
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
        try:
            response = session.open(request, timeout=20)
        except urllib.error.HTTPError as e:
            response = e
        with response:
            raw = response.read(65536)
            kind = response.headers.get("content-type")
            return (getattr(response, "status", None) or response.code), raw, kind

    if case.get("kind") == "signed_in":  # sign in with the case's session, then its request
        req = case["session"]
    if req.get("page"):
        _, page, _ = send("GET", req["page"], None, req["page"], "text/html")
        found = re.search(r'name="_token"[^>]*value="([^"]*)"', page.decode("utf-8", "replace"))
        token = found.group(1) if found else ""
    signed, answered, _ = send("POST", req["path"], req.get("json") or {},
                               req.get("page") or "/")
    if req.get("token"):
        try:
            found = json.loads(answered.decode("utf-8", "replace")).get(req["token"])
        except (ValueError, AttributeError):
            found = None
        if isinstance(found, str) and found:
            bearer.append(found)
    if case.get("kind") == "signed_in":
        own = case["request"]
        status, raw, kind = send(own["method"], own["path"], own.get("json"), "/")
        result = {"case_id": case["case_id"], "status": status, "content_type": kind,
                  "login_status": signed}
        text = raw.decode("utf-8", "replace")
        if text.strip():
            try:
                result["body"], result["json"] = strip(json.loads(text)), True
            except ValueError:
                result["text"] = text[:500]
        return result
    probe = case["probe"]
    status, _, _ = send(probe["method"], probe["path"], probe.get("json") or {}, "/")
    return {"case_id": case["case_id"], "login_status": signed, "probe_status": status,
            "signed_in": status not in (401, 419)}


results = []
rows_before = dump()
for case in cases:
    if case.get("kind") == "route":
        continue
    if case.get("kind") in ("sign_in", "signed_in"):
        try:
            results.append(sign_in(case))
            if case.get("kind") == "signed_in" and rows_before is not None:
                results[-1]["rows_after"] = dump()
        except Exception as e:
            results.append({"case_id": case["case_id"],
                            "error": (type(e).__name__ + ": " + str(e))[:300]})
        continue
    req = case["request"]
    headers = dict(req.get("headers") or {})
    data = None
    if "json" in req:
        data = json.dumps(req["json"]).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + req["path"], data=data, method=req["method"],
                                     headers=headers)
    result = {"case_id": case["case_id"]}
    try:
        try:
            response = opener.open(request, timeout=20)
        except urllib.error.HTTPError as e:
            response = e
        with response:
            raw = response.read(65536)
            result["status"] = getattr(response, "status", None) or response.code
            result["content_type"] = response.headers.get("content-type")
    except Exception as e:
        result["error"] = (type(e).__name__ + ": " + str(e))[:300]
        results.append(result)
        continue
    text = raw.decode("utf-8", "replace")
    if text.strip():
        try:
            result["body"], result["json"] = strip(json.loads(text)), True
        except ValueError:
            result["text"] = text[:500]
    results.append(result)
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({"openapi": isinstance(spec, dict), "routes": routes, "results": results,
               "rows_before": rows_before}, f)
"""


def with_effects(replay: dict[str, Any]) -> None:
    """Each write made as the seeded user gets ``db_effects``: the difference between the
    target's tables before and after it (:func:`aifp.migration.effects.diff`, as the recording
    computed the source's), or none when the tables could not be read."""
    last = replay.pop("rows_before", None)
    if not isinstance(last, dict) or "__error__" in last:
        last = None
    for result in replay.get("results") or []:
        if "rows_after" not in result:
            continue
        now = result.pop("rows_after")
        if last is not None and isinstance(now, dict) and "__error__" not in now:
            result["db_effects"] = effects.diff(last, now)
        last = now if isinstance(now, dict) and "__error__" not in now else None


def _files(workdir: Path, case: dict[str, Any]) -> list[str]:
    """The target files a difference can come from: the module's router, service and schemas,
    and where the app answers errors and checks sign-in; only those that exist."""
    candidates: list[str] = []
    module = case.get("module")
    if module:
        candidates += [f"app/modules/{module}/{n}.py" for n in ("router", "service", "schemas")]
    if case["kind"] in {"anonymous", "missing", "constraint"} or not module:
        candidates += sorted(
            p.relative_to(workdir).as_posix()
            for directory in ("app/auth", "app/core")
            for p in (workdir / directory).glob("*.py")
            if p.name != "__init__.py"
        )[:6]
    candidates.append("app/main.py")
    return [c for c in dict.fromkeys(candidates) if (workdir / c).is_file()]


def _shown(result: dict[str, Any]) -> str:
    if result.get("error"):
        return str(result["error"])
    body = result.get("body") if result.get("json") else result.get("text")
    shown = json.dumps(body)[:300] if result.get("json") else repr(body)[:300]
    return f"{result.get('status')} {shown if body is not None else '(empty body)'}"


def blockers(verdicts: list[Verdict], workdir: Path) -> list[dict[str, Any]]:
    """One blocker per differing case, critical cases first."""
    failing = [v for v in verdicts if v.equal is False]
    failing.sort(key=lambda v: v.case["class"] != "critical")
    out: list[dict[str, Any]] = []
    for verdict in failing[:MAX_BLOCKERS]:
        case = verdict.case
        request, expected = case["request"], case["expected"]
        files = _files(workdir, case)
        lines = [f"Case {case['case_id']} ({case['class']}): {case['statement']}."]
        if case["kind"] == "route":
            lines.append(f"The target's OpenAPI has no {request['method']} {request['path']} "
                         "(path parameters may have other names).")  # fmt: skip
        else:
            sent = f"Request: {request['method']} {request['path']}"
            if "json" in request:
                sent += f" with {json.dumps(request['json'])[:200]}"
            lines += [sent, f"Expected: {expected.get('status')} "
                      f"{json.dumps(expected['body'])[:300] if 'body' in expected else ''}",
                      f"Answered: {_shown(verdict.actual)}"]  # fmt: skip
        lines.append("Differences: " + "; ".join(verdict.differences[:5]))
        if case.get("source_refs"):
            lines.append("Source: " + ", ".join(f"source/{r}" for r in case["source_refs"]))
        if files:
            lines.append("Target files: " + ", ".join(files))
        blocker: dict[str, Any] = {
            "id": f"eq-{case['case_id']}",
            "severity": "error",
            "summary": f"{case['statement']}: {verdict.differences[0]}"[:300],
            "excerpt": "\n".join(lines)[:2000],
            "case_id": case["case_id"],
            "endpoint_id": case["endpoint_id"],
        }
        if files:
            blocker["file"] = files[0]
        out.append(blocker)
    return out


def for_cutover(cases: list[dict[str, Any]], modules: list[str]) -> list[dict[str, Any]]:
    """The cases a cut-over checkpoint of an incremental migration replays (15 §10): those of
    the module being cut over and of every module cut over before it."""
    wanted = set(modules)
    return [c for c in cases if c.get("module") in wanted]


def waive(
    verdicts: list[Verdict], known: list[dict[str, Any]]
) -> tuple[list[Verdict], list[dict[str, Any]]]:
    """Take out the differing cases a person approved as known differences (18 §4.9): a case
    whose endpoint an approved dossier item names. They leave the counts and are reported with
    the item that accepts them. A case that answers the same stays counted as equal."""
    by_endpoint: dict[str, dict[str, Any]] = {}
    for difference in known:
        for endpoint in difference.get("endpoints") or []:
            by_endpoint.setdefault(str(endpoint), difference)
    if not by_endpoint:
        return verdicts, []
    kept: list[Verdict] = []
    waived: list[dict[str, Any]] = []
    for verdict in verdicts:
        accepted = by_endpoint.get(str(verdict.case.get("endpoint_id")))
        if verdict.equal is False and accepted is not None:
            waived.append(
                {
                    "case_id": verdict.case["case_id"],
                    "endpoint_id": verdict.case["endpoint_id"],
                    "statement": verdict.case.get("statement"),
                    "item": accepted.get("item"),
                    "title": accepted.get("title"),
                    "difference": verdict.differences[0] if verdict.differences else None,
                }
            )
        else:
            kept.append(verdict)
    return kept, waived[:MAX_LISTED]


def metrics(verdicts: list[Verdict]) -> dict[str, Any]:
    """Counts (15 §5.9 metrics) and each case's verdict."""
    static = [v for v in verdicts if v.case.get("origin") == ORIGIN]
    critical = [v for v in verdicts if v.case["class"] == "critical"]
    endpoints = {str(v.case["endpoint_id"]) for v in verdicts}
    recorded = {str(v.case["endpoint_id"]) for v in verdicts if v.case.get("origin") != ORIGIN}
    by_kind: dict[str, dict[str, int]] = {}
    for v in verdicts:
        entry = by_kind.setdefault(v.case["kind"], {"total": 0, "equal": 0})
        entry["total"] += 1
        entry["equal"] += 1 if v.equal else 0
    checked = [v for v in verdicts if v.equal is not None]
    equal = sum(1 for v in checked if v.equal)
    return {
        "cases_total": len(verdicts),
        "static_cases": len(static),
        "runtime_cases": len(verdicts) - len(static),
        "equal": equal,
        "different": sum(1 for v in checked if not v.equal),
        "unverified": len(verdicts) - len(checked),
        "critical_total": len(critical),
        "critical_equal": sum(1 for v in critical if v.equal),
        "equal_pct": round(equal / len(checked), 4) if checked else None,
        "endpoints_total": len(endpoints),
        "endpoints_recorded": len(recorded),
        "endpoints_without_recording": sorted(endpoints - recorded)[:50],
        "by_kind": by_kind,
        "cases": [
            {
                "case_id": v.case["case_id"],
                "kind": v.case["kind"],
                "class": v.case["class"],
                "equal": v.equal,
                "status": v.actual.get("status"),
                "difference": v.differences[0] if v.differences else None,
            }
            for v in verdicts[:MAX_LISTED]
        ],
    }
