"""Golden cases recorded on the running source (15 §5.8): the curl configurations, the answers,
normalisation and the merge with the static cases."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from aifp.migration import recording

BASE = "http://127.0.0.1:41999"


def case(
    case_id: str, kind: str, request: dict[str, Any], expected: dict[str, Any]
) -> dict[str, Any]:
    return {
        "case_id": case_id, "endpoint_id": f"EP-{case_id}", "kind": kind, "class": "standard",
        "origin": "static", "module": None, "statement": f"{case_id} statement",
        "request": request, "expected": expected, "source_refs": [],
    }  # fmt: skip


def test_a_curl_configuration_quotes_what_the_source_code_supplied() -> None:
    hostile = {
        "method": "post",
        "path": '/api/x"; rm -rf /\\n{id}[0]',
        "headers": {"Accept": "application/json"},
        "json": {"title": 'a"b'},
    }
    config, body = recording.curl_config(case("c1", "anonymous", hostile, {}), BASE, ".rec", 3)
    assert body == b'{"title": "a\\"b"}'
    lines = config.splitlines()
    # The path is one quoted value: its quote and backslash are escaped, nothing ends the line.
    assert lines[0] == 'url = "http://127.0.0.1:41999/api/x\\"; rm -rf /\\\\n{id}[0]"'
    assert 'request = "POST"' in lines
    assert "globoff" in lines  # [] and {} are characters
    assert 'output = ".rec/0003.body"' in lines
    assert 'data-binary = "@.rec/0003.json"' in lines
    assert 'header = "Content-Type: application/json"' in lines
    assert not recording.recordable(case("r", "route", {"method": "GET", "path": "/"}, {}))


class _Source(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(length).decode() if length else ""
        if self.path.startswith("/api/items"):
            own = (
                f"http://{self.headers.get('Host')}"  # the server's own address, as a paginator has
            )
            status, body = 200, {
                "data": [], "path": f"{own}/api/items", "created_at": "2026-11-18T09:00:00Z",
            }  # fmt: skip
        elif self.path == "/api/echo":
            status, body = 401, {"message": "Unauthenticated.", "sent": sent}
        else:
            status, body = 404, {"message": "Not found"}
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = _answer  # noqa: N815

    def log_message(self, *args: object) -> None:
        pass


def test_curl_sends_each_configuration_and_the_answers_are_read(tmp_path: Path) -> None:
    curl = shutil.which("curl")
    if curl is None:
        pytest.skip("needs curl, as every sandbox image has")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Source)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    cases = [
        case("list", "listing", {"method": "GET", "path": "/api/items", "headers": {}}, {}),
        case("anon", "anonymous", {"method": "POST", "path": "/api/echo", "json": {"a": 1}}, {}),
        case("gone", "missing", {"method": "GET", "path": "/api/none/{x}"}, {}),
    ]
    folder = tmp_path / ".rec"
    folder.mkdir()
    try:
        for index, one in enumerate(cases):
            config, body = recording.curl_config(one, base, ".rec", index)
            (folder / f"{index:04d}.cfg").write_text(config, encoding="utf-8")
            if body is not None:
                (folder / f"{index:04d}.json").write_bytes(body)
            meta = subprocess.run(  # what RECORD_SCRIPT does for each file
                [curl, "-K", f".rec/{index:04d}.cfg"], cwd=tmp_path, capture_output=True,
                check=False,
            ).stdout  # fmt: skip
            (folder / f"{index:04d}.meta").write_bytes(meta)
    finally:
        server.shutdown()
        server.server_close()
    answers = recording.read_answers(folder, cases, base)
    assert answers["list"]["status"] == 200
    assert answers["list"]["body"]["path"] == "/api/items"  # the server's address removed
    assert answers["list"]["content_type"] == "application/json"
    assert (answers["anon"]["status"], answers["anon"]["body"]["sent"]) == (401, '{"a": 1}')
    assert answers["gone"]["status"] == 404  # `{x}` went out as it is (globoff)


def test_no_answer_and_a_text_answer(tmp_path: Path) -> None:
    cases = [case("a", "missing", {}, {}), case("b", "literal", {}, {})]
    (tmp_path / "0000.meta").write_text("000 ", encoding="utf-8")
    (tmp_path / "0001.meta").write_text("200 text/html", encoding="utf-8")
    (tmp_path / "0001.body").write_text("<p>hi</p>", encoding="utf-8")
    answers = recording.read_answers(tmp_path, cases, BASE)
    assert answers["a"] == {"error": "the source gave no answer"}
    assert answers["b"] == {"status": 200, "content_type": "text/html", "text": "<p>hi</p>"}


def test_normalisation_keeps_what_must_be_equal() -> None:
    body = {
        "id": 7, "post_id": 3, "authorId": 4, "title": "Hello", "count": 2,
        "created_at": "2026-11-18T09:00:00.000000Z", "links": [{"url": None}],
        "nested": {"updated_at": "2026-11-18 09:00:00"}, "flag": True,
    }  # fmt: skip
    assert recording.normalize(body, {"links": "<any>"}) == {
        "id": "<any:integer>", "post_id": "<any:integer>", "authorId": "<any:integer>",
        "title": "Hello", "count": 2, "created_at": "<any:string>", "links": "<any:array>",
        "nested": {"updated_at": "<any:string>"}, "flag": True,
    }  # fmt: skip
    # An error's message text is not compared (15 §5.9); its other fields are.
    assert recording.normalize({"message": "Unauthenticated.", "code": 3}, error=True) == {
        "message": "<any:string>",
        "code": 3,
    }
    assert recording.normalize({"message": "Saved"}) == {"message": "Saved"}
    assert recording.normalize([], "<any:array>") == "<any:array>"


def test_merge_records_answers_and_reports_disagreements() -> None:
    cases = [
        case("route", "route", {"method": "GET", "path": "/api/x"}, {"route": True}),
        case("anon", "anonymous", {"method": "POST", "path": "/api/x"},
             {"status": 401, "body": {"message": "<any:string>"}}),
        case("gone", "missing", {"method": "GET", "path": "/api/x/9"}, {"status": 404}),
        case("quiet", "literal", {"method": "GET", "path": "/up"}, {"status": 200}),
    ]  # fmt: skip
    answers: dict[str, dict[str, Any]] = {
        "anon": {"status": 401, "body": {"message": "Unauthenticated."}, "json": True},
        "gone": {"status": 401, "content_type": None},  # the source asks for sign-in first
        "quiet": {"error": "the source gave no answer"},
    }
    merged, summary = recording.merge(cases, answers)
    by_id = {c["case_id"]: c for c in merged}
    assert by_id["route"]["origin"] == "static"  # checked on the target's OpenAPI document
    assert by_id["quiet"]["origin"] == "static"  # no answer: the static case stays
    anon = by_id["anon"]
    assert (anon["origin"], anon["snapshot_id"]) == ("recorded", "empty")
    assert anon["expected"] == {"status": 401, "body": {"message": "<any:string>"}}
    assert anon["static_expected"]["status"] == 401
    assert by_id["gone"]["expected"] == {"status": 401}  # the recording wins
    assert summary["recorded"] == 2
    assert summary["unanswered"] == ["quiet"]
    assert summary["disagreed"] == [
        {"case_id": "gone", "statement": "gone statement", "static_status": 404,
         "recorded_status": 401},
    ]  # fmt: skip
    assert [c["kind"] for c in merged] == ["route", "literal", "missing", "anonymous"]
