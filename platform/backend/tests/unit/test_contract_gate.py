"""The ``api_contract`` gate: the frontend's API calls against the backend's routes."""

from pathlib import Path

from aifp.gates.contract import (
    Call,
    Route,
    change_request,
    change_request_from_blockers,
    check,
    frontend_calls,
    missing,
    normalise,
    without_comments,
)

CLIENT = """
import { http } from './client';
export const listModules = (id: string) => http.get<ModuleOut[]>(`/courses/${id}/modules`);
export const addQuestion = (id: string, body: QIn) => http.post(`/courses/${id}/questions`, body);
export const me = () => http.get('/users/me');
export const removeLesson = (id: string) => http.del(`${API_BASE}/lessons/${id}`);
export const grade = (id: string) => fetch(`/api/v1/answers/${id}/grade`, { method: 'PUT' });
export const external = () => fetch('https://example.com/x');
export const dynamic = (path: string) => http.get(path);
"""


def test_paths_are_normalised_and_non_api_literals_left_out() -> None:
    assert normalise("`/courses/${id}/modules?page=${p}`") == "/courses/{}/modules"
    assert normalise("`${API}/lessons/${id}/`") == "/lessons/{}"
    assert normalise("'https://example.com/x'") is None
    assert normalise("'relative/path'") is None
    assert normalise("`${url}`") is None


def test_literal_calls_are_read_and_unresolvable_ones_left_out(tmp_path: Path) -> None:
    (tmp_path / "src" / "api").mkdir(parents=True)
    (tmp_path / "src" / "api" / "courses.ts").write_text(CLIENT)
    (tmp_path / "src" / "api" / "courses.test.ts").write_text("http.get('/never')")
    calls = {(c.method, c.path) for c in frontend_calls(tmp_path)}
    assert calls == {
        ("GET", "/courses/{}/modules"),
        ("POST", "/courses/{}/questions"),
        ("GET", "/users/me"),
        ("DELETE", "/lessons/{}"),
        ("PUT", "/api/v1/answers/{}/grade"),
    }


COMMENTED = """/**
 * The API client:
 *   await api.post('/courses', { title });
 */
// http.get('/old')
const BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\\/+$/, '');
export const me = () => http.get('/users/me'); // not http.get('/x')
export const url = 'http://host/a'; export const x = () => http.del(`/tasks/${id}`);
"""


def test_calls_in_comments_are_examples_not_calls(tmp_path: Path) -> None:
    assert without_comments(COMMENTED).count("\n") == COMMENTED.count("\n")  # lines hold
    (tmp_path / "client.ts").write_text(COMMENTED)
    calls = {(c.method, c.path, c.line) for c in frontend_calls(tmp_path)}
    assert calls == {("GET", "/users/me", 7), ("DELETE", "/tasks/{}", 8)}


def test_a_call_matches_a_route_with_a_prefix_or_a_parameter() -> None:
    routes = [
        Route("GET", "/api/v1/courses/{course_id}/modules"),
        Route("GET", "/api/v1/users/{user_id}"),  # /users/me reaches it at runtime
        Route("GET", "/api/v1/lessons/{lesson_id}"),  # GET only: the DELETE is missing
    ]
    calls = [
        Call("GET", "/courses/{}/modules", "a.ts", 1),
        Call("GET", "/users/me", "a.ts", 2),
        Call("DELETE", "/lessons/{}", "a.ts", 3),
        Call(None, "/courses/{}/modules", "a.ts", 4),
        Call("POST", "/courses/{}/questions", "a.ts", 5),
        Call("POST", "/courses/{}/questions", "b.ts", 9),  # reported once
    ]
    assert [(c.method, c.path) for c in missing(calls, routes)] == [
        ("DELETE", "/lessons/{}"),
        ("POST", "/courses/{}/questions"),
    ]


def test_missing_routes_go_to_the_nearest_module_or_a_new_one(tmp_path: Path) -> None:
    front = tmp_path / "frontend" / "src"
    front.mkdir(parents=True)
    (front / "api.ts").write_text(
        "http.post(`/courses/${id}/questions`);\nhttp.get('/ai/jobs');\nhttp.get('/courses');\n"
    )
    for module, prefix in (("courses", "/courses"), ("users", "/users")):
        package = tmp_path / "app" / "modules" / module
        package.mkdir(parents=True)
        (package / "router.py").write_text(
            f'router = APIRouter(prefix="{prefix}")\n@router.get("")\ndef x(): ...\n'
        )
    routes = [Route("GET", "/api/v1/courses"), Route("GET", "/api/v1/users")]
    gaps, checked = check(tmp_path / "frontend", routes, repo_root=tmp_path, front_prefix="")
    assert checked == 3
    assert [(g.label, g.target, g.call.file) for g in gaps] == [
        ("POST /courses/{}/questions", "app/modules/courses/**", "src/api.ts"),
        ("GET /ai/jobs", "app/modules/ai/**", "src/api.ts"),
    ]
    request = change_request(gaps)
    assert request["target_paths"] == ["app/modules/courses/**", "app/modules/ai/**"]
    assert "POST /courses/{}/questions is called by src/api.ts:1" in str(request["proposed_change"])
    blockers: list[dict[str, object]] = [
        {"summary": f"{g.label} has no backend route", "file": g.call.file,
         "line": g.call.line, "target": g.target}
        for g in gaps
    ]  # fmt: skip
    assert change_request_from_blockers(blockers) == request
