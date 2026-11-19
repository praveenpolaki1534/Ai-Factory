"""Golden cases recorded on the running source application (15 §5.8, runtime half).

Migration planning starts the imported application in its own sandbox image (P7: ``php83`` for
Laravel, ``dotnet8`` for ASP.NET Core), production settings, on a freshly migrated empty
database, and sends it the request of every static case (:mod:`aifp.migration.golden`) except the
``route`` ones, which are checked on the target's OpenAPI document. Each answer becomes the case's
expectation, ``origin = recorded``: what the source really does, not what static analysis
predicted. Where the two disagree the recording wins and the disagreement is reported.

The requests go out from inside the sandbox with ``curl``, which every image has: one curl
configuration file per case (:func:`curl_config`), written by the worker into the work directory,
so nothing taken from the source code (a path, a body) is ever part of a shell command.

Normalisation (15 §5.9), applied when recording; the replay on the target strips its own address
the same way:

- the server's own address (``http://127.0.0.1:<port>``) is removed from every string, so a
  paginator's ``first_page_url`` is ``/api/posts?page=1`` on either side;
- ISO-8601 timestamps become ``<any:string>``, and integer ids (``id``, ``*_id``, ``*Id``)
  ``<any:integer>``;
- an error answer's ``message`` (status 400 and above) is ``<any:string>``: message texts are not
  compared;
- where the static case already accepted anything for a key (``<any>``), the recording keeps a type
  check only (``<any:array>``), since the AppModel knows the key is framework detail.

The snapshot is the migrated schema with no rows (``snapshot_id = empty``): seed data, signed-in
users and DB effects come later (15 §5.8 steps 1-3).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from aifp.migration.golden import KINDS

ORIGIN = "recorded"
SNAPSHOT = "empty"
CASE_TIMEOUT_S = 20
# Run in the sandbox: sh -c RECORD_SCRIPT record <directory>. One curl per configuration file;
# a request that gets no answer leaves "000" (curl's code for none).
RECORD_SCRIPT = (
    'for c in "$1"/*.cfg; do [ -e "$c" ] || continue; '
    'curl -K "$c" > "${c%.cfg}.meta" 2>/dev/null || true; done'
)
# A sign-in case (golden.seeded) in the source's sandbox, where only sh, curl and sed are sure
# to exist: the login page fetched into a cookie jar (its form's hidden CSRF token kept), the
# credentials posted as JSON, then the probe that needs sign-in sent with the same session.
# Writes "<sign-in status> <probe status>" to $8. Arguments are positional: nothing taken from the
# source code is ever part of the command.
_SESSION = (
    "base=$1; page=$2; login=$3; creds=$4; pmethod=$5; ppath=$6; pbody=$7; out=$8; jar=$9; "
    'tfield="${10}"; token=""; '
    'if [ -n "$page" ]; then token=$(curl -s -c "$jar" -b "$jar" --max-time 20 '
    '-H "Accept: text/html" "$base$page" | '
    'sed -n \'s/.*name="_token"[^>]*value="\\([^"]*\\)".*/\\1/p\' | head -n 1); fi; '
    # The CSRF header for the next request: the current XSRF-TOKEN cookie when the server sets
    # one (it changes when a sign-in regenerates the session, as an SPA sees it), else the
    # page's token. Never both: Laravel reads X-CSRF-TOKEN first.
    'csrf() { x=$(awk \'$6=="XSRF-TOKEN"{v=$7} END{print v}\' "$jar" 2>/dev/null | '
    "sed 's/%3D/=/g; s/%2B/+/g; s/%2F/\\//g'); "
    'if [ -n "$x" ]; then hdr="X-XSRF-TOKEN: $x"; elif [ -n "$token" ]; '
    'then hdr="X-CSRF-TOKEN: $token"; else hdr="X-Aifp-Sign-In: 1"; fi; }; '
    "csrf; "
    'signed=$(curl -s -o "$out.login.json" -w \'%{http_code}\' -c "$jar" -b "$jar" '
    '--max-time 20 -X POST -H "Accept: application/json" -H "Content-Type: application/json" '
    '-H "$hdr" -H "Referer: $base$page" --data-binary "@$creds" "$base$login"); '
    # A bearer token the sign-in answered with ($10 names its field: ASP.NET Identity's API
    # answers {"accessToken": ...}), sent on every request that follows (P6 slice 15).
    'auth="X-Aifp-Auth: 1"; if [ -n "$tfield" ]; then '
    'tok=$(sed -n "s/.*\\"$tfield\\":\\"\\([^\\"]*\\)\\".*/\\1/p" "$out.login.json" | head -n 1); '
    '[ -n "$tok" ] && auth="Authorization: Bearer $tok"; fi; '
    "csrf; "
)
SIGN_IN_SCRIPT = _SESSION + (
    'probe=$(curl -s -o /dev/null -w \'%{http_code}\' -c "$jar" -b "$jar" --max-time 20 '
    '-X "$pmethod" -H "Accept: application/json" -H "Content-Type: application/json" '
    '-H "$hdr" -H "$auth" -H "Referer: $base/" -H "Origin: $base" '
    '--data-binary "@$pbody" "$base$ppath"); '
    'printf "%s %s\\n" "$signed" "$probe" > "$out"'
)
# A request made as the seeded user (golden.seeded ``signed_in``): the same sign-in, then the
# case's request in that session, its answer written as a plain case's (``$8.meta``, ``$8.body``).
SIGNED_SCRIPT = _SESSION + (
    'curl -s -o "$out.body" -w \'%{http_code} %{content_type}\' -c "$jar" -b "$jar" '
    '--max-time 20 -X "$pmethod" -H "Accept: application/json" '
    '-H "Content-Type: application/json" -H "$hdr" -H "$auth" -H "Referer: $base/" '
    '-H "Origin: $base" '
    '--data-binary "@$pbody" "$base$ppath" > "$out.meta"; '
    'printf "%s\n" "$signed" > "$out.login"'
)
SESSION_KINDS = frozenset({"sign_in", "signed_in"})  # the cases sent in a signed-in session
REFUSED = frozenset({401, 419})  # the probe's answers that mean "not signed in"


def sign_in_failed(case: dict[str, Any], answer: dict[str, Any]) -> bool:
    """Whether a session case's own sign-in did not go through (no answer to keep): a request
    made as a user whose sign-in was not accepted, or a sign-in refused for its CSRF token."""
    status = answer.get("login_status")
    if case.get("kind") == "signed_in":
        return not (isinstance(status, int) and 200 <= status < 400)
    return status == 419


def sign_in_answer(text: str) -> dict[str, Any]:
    """A sign-in case's answer from the script's "<sign-in status> <probe status>"."""
    signed, _, probe = text.strip().partition(" ")
    if not probe.isdigit() or probe == "000":
        return {"error": "the probe got no answer"}
    return {"login_status": int(signed) if signed.isdigit() else None,
            "probe_status": int(probe), "signed_in": int(probe) not in REFUSED}  # fmt: skip


_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")
_ID_KEY = re.compile(r"^(id|.+_id|.+Id)$")
_ANY = re.compile(r"^<any(?::\w+)?>$")
_TYPE_NAMES = (
    (bool, "boolean"), (int, "integer"), (float, "number"), (str, "string"), (list, "array"),
    (dict, "object"), (type(None), "null"),
)  # fmt: skip
MAX_BODY = 65536


def _quote(value: str) -> str:
    """A string in curl's configuration syntax: double-quoted, with ``\\`` and ``"`` escaped and
    no line breaks (``\\n``/``\\r``/``\\t`` escapes)."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def recordable(case: dict[str, Any]) -> bool:
    return case.get("kind") != "route" and "request" in case


def plain(case: dict[str, Any]) -> bool:
    """A case one request records (every recordable one but a sign-in)."""
    return recordable(case) and case.get("kind") not in SESSION_KINDS


def curl_config(
    case: dict[str, Any], base: str, directory: str, index: int
) -> tuple[str, bytes | None]:
    """The curl configuration that sends ``case``'s request, and the body file's content.
    ``directory`` is relative to the work directory, where the script runs."""
    request = case["request"]
    stem = f"{directory}/{index:04d}"
    lines = [
        f"url = {_quote(base + str(request['path']))}",
        f"request = {_quote(str(request['method']).upper())}",
        "globoff",  # [] and {} in a path are characters, not curl ranges
        "path-as-is",
        "silent",
        f"max-time = {CASE_TIMEOUT_S}",
        f"output = {_quote(stem + '.body')}",
        'write-out = "%{http_code} %{content_type}"',
    ]
    for name, value in (request.get("headers") or {}).items():
        lines.append(f"header = {_quote(f'{name}: {value}')}")
    body: bytes | None = None
    if "json" in request:
        body = json.dumps(request["json"]).encode("utf-8")
        lines.append(f"header = {_quote('Content-Type: application/json')}")
        lines.append(f"data-binary = {_quote('@' + stem + '.json')}")
    return "\n".join(lines) + "\n", body


def strip_base(value: Any, base: str) -> Any:
    """``value`` with the server's own address removed from every string."""
    if isinstance(value, str):
        return value.replace(base, "")
    if isinstance(value, list):
        return [strip_base(v, base) for v in value]
    if isinstance(value, dict):
        return {k: strip_base(v, base) for k, v in value.items()}
    return value


def answer_of(meta: str, raw: bytes, base: str) -> dict[str, Any]:
    """One answer from curl's ``"<status> <content type>"`` and the body it saved."""
    code, _, content_type = meta.strip().partition(" ")
    if not code.isdigit() or code == "000":
        return {"error": "the source gave no answer"}
    answer: dict[str, Any] = {"status": int(code), "content_type": content_type or None}
    text = raw[:MAX_BODY].decode("utf-8", "replace")
    if text.strip():
        try:
            answer["body"], answer["json"] = strip_base(json.loads(text), base), True
        except ValueError:
            answer["text"] = text[:500]
    return answer


def read_answers(folder: Path, cases: list[dict[str, Any]], base: str) -> dict[str, dict[str, Any]]:
    """What the source answered, by case id: ``{status, content_type, body|text, json}``, or
    ``{error}`` when no answer came. ``cases`` are the recorded ones in file order."""
    answers: dict[str, dict[str, Any]] = {}
    for index, case in enumerate(cases):
        meta_path = folder / f"{index:04d}.meta"
        meta = (
            meta_path.read_text(encoding="utf-8", errors="replace").strip()
            if meta_path.is_file()
            else ""
        )
        code, _, content_type = meta.partition(" ")
        if not code.isdigit() or code == "000":
            answers[case["case_id"]] = {"error": "the source gave no answer"}
            continue
        answer: dict[str, Any] = {"status": int(code), "content_type": content_type or None}
        body_path = folder / f"{index:04d}.body"
        raw = body_path.read_bytes()[:MAX_BODY] if body_path.is_file() else b""
        text = raw.decode("utf-8", "replace")
        if text.strip():
            try:
                answer["body"], answer["json"] = strip_base(json.loads(text), base), True
            except ValueError:
                answer["text"] = text[:500]
        answers[case["case_id"]] = answer
    return answers


def _type_name(value: Any) -> str:
    return next(name for kind, name in _TYPE_NAMES if isinstance(value, kind))


def normalize(
    value: Any, static: Any = None, key: str | None = None, *, error: bool = False
) -> Any:
    """An expectation from a recorded value (see the module docstring). ``static`` is the static
    case's expectation at the same place, when there is one."""
    if isinstance(static, str) and _ANY.match(static):
        return f"<any:{_type_name(value)}>" if static == "<any>" else static
    if error and key == "message" and isinstance(value, str):
        return "<any:string>"
    if isinstance(value, dict):
        nested = static if isinstance(static, dict) else {}
        return {k: normalize(v, nested.get(k), k, error=error) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize(v, None, None, error=error) for v in value]
    if isinstance(value, str) and _TIMESTAMP.match(value):
        return "<any:string>"
    if key and _ID_KEY.match(key) and isinstance(value, int) and not isinstance(value, bool):
        return "<any:integer>"
    return value


def merge(
    cases: list[dict[str, Any]],
    answers: dict[str, dict[str, Any]],
    snapshot_id: str = SNAPSHOT,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The cases with what the source answered: each answered case becomes ``recorded``, with the
    recorded status and body as its expectation; unanswered ones stay static. Returns the cases
    and the recording's summary (counts, and where static analysis disagreed with the source)."""
    out: list[dict[str, Any]] = []
    disagreed: list[dict[str, Any]] = []
    unanswered: list[str] = []
    source_errors: list[dict[str, Any]] = []
    for case in cases:
        answer = answers.get(case["case_id"])
        if not recordable(case) or answer is None:
            out.append(case)
            continue
        if "error" in answer:
            unanswered.append(case["case_id"])
            out.append(case)
            continue
        static = case["expected"]
        if case["kind"] == "sign_in":  # recorded by outcome (golden.seeded)
            signed = bool(answer.get("signed_in"))
            if signed != static.get("signed_in"):
                disagreed.append({"case_id": case["case_id"], "statement": case["statement"],
                                  "static_signed_in": static.get("signed_in"),
                                  "recorded_signed_in": signed})  # fmt: skip
            statuses = {k: answer.get(k) for k in ("login_status", "probe_status")}
            out.append({**case, "origin": ORIGIN, "snapshot_id": snapshot_id,
                        "expected": {"signed_in": signed}, "static_expected": static,
                        "recorded_statuses": statuses})  # fmt: skip
            continue
        status = int(answer["status"])
        if case["kind"] == "signed_in" and sign_in_failed(case, answer):
            # The user was never signed in: whatever came back says nothing about the request.
            reason = f"the sign-in answered {answer.get('login_status')}"
            source_errors.append({"case_id": case["case_id"], "statement": case["statement"],
                                  "status": status, "reason": reason})  # fmt: skip
            out.append(case)
            continue
        if status >= 500:
            # The source failing (a missing table, a bad setting) is no behaviour to preserve:
            # the case keeps its static expectation and the failure is reported.
            source_errors.append({"case_id": case["case_id"], "statement": case["statement"],
                                  "status": status})  # fmt: skip
            out.append(case)
            continue
        expected: dict[str, Any] = {"status": status}
        if answer.get("json"):
            expected["body"] = normalize(answer["body"], static.get("body"), error=status >= 400)
        if "db_effects" in answer:  # what the write did to the data (P6 slice 12)
            expected["db_effects"] = answer["db_effects"]
        if status != static.get("status"):
            disagreed.append({
                "case_id": case["case_id"],
                "statement": case["statement"],
                "static_status": static.get("status"),
                "recorded_status": status,
            })  # fmt: skip
        recorded = {**case, "origin": ORIGIN, "snapshot_id": snapshot_id, "expected": expected}
        if case["kind"] == "signed_in":  # evidence: how the sign-in went, the raw error message
            message = answer.get("body", {}).get("message") if answer.get("json") else None
            recorded["recorded_statuses"] = {
                "login_status": answer.get("login_status"),
                "message": message if status >= 400 and isinstance(message, str) else None,
            }
        recorded["static_expected"] = static
        out.append(recorded)
    order = {k: i for i, k in enumerate(KINDS)}
    out.sort(key=lambda c: order.get(c["kind"], len(order)))
    summary = {
        "recorded": sum(1 for c in out if c.get("origin") == ORIGIN),
        "unanswered": unanswered,
        "disagreed": disagreed,
        "source_errors": source_errors,
        "snapshot_id": snapshot_id,
    }
    return out, summary
