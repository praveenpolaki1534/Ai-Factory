"""The ``equivalence`` gate (15 §5.9) in the gate runner: a migration's golden cases (from the
laravel-mini AppModel) replayed on a started FastAPI target by the local process sandbox. A
target with mistakes fails the gate with one blocker per difference; a faithful one gets
``warn``, never ``pass``, because only static cases exist (15 §5.8). The result reaches the
migration job and the golden-cases API. Real PostgreSQL; no model call."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from aifp.agents.analysis import store_report
from aifp.analysis import laravel
from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import GateOutcome, GateRunner
from aifp.migration import effects, golden, recording, snapshot
from aifp.migration import progress as migration_progress
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from tests.integration.conftest import OBJECT_ROOT, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"

COMMON = """from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()


def signed_in(request: Request) -> bool:
    return request.headers.get("authorization", "").startswith("Bearer ")


def unauthenticated() -> JSONResponse:
    return JSONResponse({"message": "Unauthenticated."}, 401)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/login")
def login() -> dict[str, str]:
    return {}


@app.post("/logout")
def logout(request: Request) -> JSONResponse:
    return JSONResponse({}) if signed_in(request) else unauthenticated()


@app.get("/api/posts/{post_id}")
def show(post_id: int) -> JSONResponse:
    return JSONResponse({"message": f"No query results for model [Post] {post_id}"}, 404)


@app.post("/api/posts")
def store(request: Request) -> JSONResponse:
    return JSONResponse({}, 201) if signed_in(request) else unauthenticated()


def page(per_page: int) -> dict[str, object]:
    return {"current_page": 1, "data": [], "first_page_url": "/api/posts?page=1", "from": None,
            "last_page": 1, "last_page_url": "/api/posts?page=1", "links": [],
            "next_page_url": None, "path": "/api/posts", "per_page": per_page,
            "prev_page_url": None, "to": None, "total": 0}
"""

# Ten per page, FastAPI's own 401 body on update, no delete, comments without sign-in.
WRONG = (
    COMMON
    + """

@app.get("/api/posts")
def index() -> dict[str, object]:
    return page(10)


@app.put("/api/posts/{post_id}")
def update(post_id: int, request: Request) -> JSONResponse:
    if not signed_in(request):
        return JSONResponse({"detail": "Not authenticated"}, 401)
    return JSONResponse({"id": post_id})


@app.post("/api/posts/{post_id}/comments")
def comment(post_id: int) -> JSONResponse:
    return JSONResponse({"post_id": post_id}, 201)
"""
)

RIGHT = (
    COMMON
    + """

@app.get("/api/posts")
def index() -> dict[str, object]:
    return page(15)


@app.put("/api/posts/{post_id}")
def update(post_id: int, request: Request) -> JSONResponse:
    return JSONResponse({"id": post_id}) if signed_in(request) else unauthenticated()


@app.delete("/api/posts/{post_id}")
def destroy(post_id: int, request: Request) -> JSONResponse:
    return JSONResponse(None, 204) if signed_in(request) else unauthenticated()


@app.post("/api/posts/{post_id}/comments")
def comment(post_id: int, request: Request) -> JSONResponse:
    return JSONResponse({"post_id": post_id}, 201) if signed_in(request) else unauthenticated()
"""
)


async def test_the_golden_cases_fail_a_wrong_target_and_warn_on_a_faithful_one(
    world: World,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    w = world
    assert w.user is not None
    store = LocalObjectStore(OBJECT_ROOT)
    cases = golden.cases(laravel.extract(FIXTURES / "laravel-mini"))
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, golden.to_jsonl(cases),
        golden.summary(cases), kind="golden_cases", name="golden-cases.jsonl",
        media_type="application/x-ndjson",
    )  # fmt: skip
    job_id = uuid7()
    await owner_sql(
        w.owner_url,
        "INSERT INTO migration_jobs (id, organization_id, project_id, run_id, target_stack, "
        "strategy, equivalence_summary) VALUES (:id, :o, :p, :r, '{}', 'complete', "
        "CAST(:s AS jsonb))",
        {"id": job_id, "o": w.org, "p": w.project, "r": w.run_id,
         "s": '{"status": "planned"}'},
    )  # fmt: skip
    base = f"/api/v1/projects/{w.project}/migrations/{job_id}"
    before = (await w.user.get(f"{base}/golden-cases")).json()
    assert (len(before["items"]), before["replay"]) == (14, None)
    assert before["items"][0]["class"] == "critical"
    assert before["summary"]["cases"] == 14

    head = "5" * 40  # the commit the result is bound to; the target is a plain directory here
    target = tmp_path / "target"
    (target / "app").mkdir(parents=True)
    (target / "app" / "__init__.py").write_text("", encoding="utf-8")
    runner = GateRunner(
        w.sessions,
        SandboxService(w.sessions, LocalProcessSandbox()),
        probe_timeout_s=60,
        store=store,
    )

    async def replay(app: str) -> GateOutcome:
        (target / "app" / "main.py").write_text(app, encoding="utf-8")
        [outcome] = await runner.run(
            organization_id=w.org,
            project_id=w.project,
            run_id=w.run_id,
            task_id=None,
            gates=["equivalence"],
            workdir=target,
            commit_sha=head,
            scope="final",
        )
        return outcome

    wrong = await replay(WRONG)
    assert wrong.status == "fail", wrong.reason
    ids = [b["id"] for b in wrong.blockers]
    assert set(ids) == {
        "eq-GC-post-destroy-route", "eq-GC-post-destroy-anonymous", "eq-GC-post-index-listing",
        "eq-GC-post-update-anonymous", "eq-GC-comment-store-anonymous",
    }  # fmt: skip
    assert ids[-1] == "eq-GC-post-index-listing"  # the standard case after the critical ones
    metrics = wrong.metrics
    assert (metrics["equal"], metrics["different"], metrics["critical_equal"]) == (9, 5, 8)
    job = (await w.user.get(base)).json()
    assert (job["equivalence_summary"]["status"], job["equivalence_summary"]["different"]) == (
        "fail",
        5,
    )

    right = await replay(RIGHT)
    assert right.status == "warn", right.blockers
    assert (right.reason or "").startswith("runtime equivalence not run")
    assert right.metrics["equal"] == 14

    stored = await owner_sql(
        w.owner_url,
        "SELECT status, blocking, cardinality(evidence_exec_ids) > 1 FROM quality_gate_results "
        "WHERE run_id = :r AND gate_type = 'equivalence' ORDER BY created_at",
        {"r": w.run_id},
    )
    assert [tuple(r) for r in stored] == [("fail", True, True), ("warn", False, True)]
    after = (await w.user.get(f"{base}/golden-cases")).json()
    assert after["replay"]["status"] == "warn"
    assert {c["verdict"]["equal"] for c in after["items"]} == {True}
    job = (await w.user.get(base)).json()
    summary = job["equivalence_summary"]
    assert (summary["status"], summary["equal"], summary["runtime_cases"]) == ("warn", 14, 0)
    # Nothing the replay wrote is left in the work directory.
    assert sorted(p.name for p in target.iterdir()) == ["app"]

    # The report shows the replay (15 §12 section 5).
    report = (await w.user.get(f"{base}/report")).json()
    assert (report["body"]["equivalence"]["status"], report["body"]["equivalence"]["equal"]) == (
        "warn",
        14,
    )
    assert "14 of 14 cases equal; critical 12 of 12; runtime cases 0." in report["markdown"]

    # 15 §5.8: the cases recorded on a running source, then replayed. The faithful app stands in
    # for the source (the local sandbox has no PHP; the docker tests run Laravel itself): it is
    # started with its production command, every non-route case's request goes out with curl,
    # and the answers become the expectations.
    source = tmp_path / "source"
    (source / "app").mkdir(parents=True)
    (source / "app" / "__init__.py").write_text("", encoding="utf-8")
    (source / "app" / "main.py").write_text(RIGHT, encoding="utf-8")
    ran = await runner.run_source(
        organization_id=w.org, project_id=w.project, run_id=w.run_id, workdir=source,
        cases=cases, introspect=True,
    )  # fmt: skip
    assert ran.answers is not None, ran.reason
    # FastAPI has no route listing the platform reads (Laravel's is checked in the docker test).
    assert ran.routes is None
    assert ran.routes_reason == "the framework's route listing is not available for this stack"
    recorded, recording_summary = recording.merge(cases, ran.answers)
    assert (recording_summary["recorded"], recording_summary["unanswered"]) == (6, [])
    assert recording_summary["disagreed"] == []  # the stand-in answers as Laravel does
    listing = next(c for c in recorded if c["kind"] == "listing")
    assert listing["origin"] == "recorded"
    assert listing["expected"]["body"]["per_page"] == 15
    assert listing["expected"]["body"]["first_page_url"] == "<any:string>"  # framework detail
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, golden.to_jsonl(recorded),
        golden.summary(recorded), kind="golden_cases", name="golden-cases.jsonl",
        media_type="application/x-ndjson",
    )  # fmt: skip
    assert golden.summary(recorded)["origin"] == "recorded"
    faithful = await replay(RIGHT)
    # Recorded cases can pass; here two endpoints (the web routes /login and /logout) have
    # only static cases, so the gate says so instead of passing.
    assert faithful.status == "warn", faithful.blockers
    assert faithful.metrics["runtime_cases"] == 6
    missing = faithful.metrics["endpoints_total"] - faithful.metrics["endpoints_recorded"]
    assert (faithful.reason or "").startswith(f"{missing} of ")
    assert "have no case recorded on the source" in (faithful.reason or "")
    assert (await replay(WRONG)).status == "fail"
    assert sorted(p.name for p in source.iterdir()) == ["app"]  # nothing left by the recording

    # The run completing moves the job to `done` and queues its final report, once.
    async def finish() -> None:
        async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
            await migration_progress.sync(
                s,
                run_id=w.run_id,
                tasks=[("migrate_module", "completed", "plan")],
                completed=True,
                summary={"checkpoints": {"final": {"status": "passed"}}},
            )

    await finish()
    await finish()
    job = (await w.user.get(base)).json()
    assert (job["stage"], job["modules_done"]) == ("done", 1)
    assert job["completed_at"] is not None
    queued = await owner_sql(
        w.owner_url,
        "SELECT payload->>'migration_job_id' FROM jobs WHERE job_type = 'migration_report'",
    )
    assert [r[0] for r in queued] == [str(job_id)]


ALEMBIC_INI = "[alembic]\nscript_location = migrations\n"
ENV_PY = """import os

from alembic import context
from sqlalchemy import create_engine

with create_engine(os.environ["DATABASE_URL"]).connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
"""
REVISION = """import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        {password}
        sa.Column("is_admin", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime),
    )
    op.create_table(
        "posts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("slug", sa.String(255), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("posts")
    op.drop_table("users")
"""
SEEDED = [
    {"table": "migrations", "columns": ["id", "migration"], "key": ["id"], "total": 1,
     "rows": [{"id": 1, "migration": "0001_01_01_000000_create_users_table"}],
     "truncated": False},
    {"table": "posts", "columns": ["id", "user_id", "slug"], "key": ["id"], "total": 1,
     "rows": [{"id": 1, "user_id": 1, "slug": "hello"}], "truncated": False},
    {"table": "users", "columns": ["id", "email", "password", "is_admin", "created_at"],
     "key": ["id"], "total": 1,
     "rows": [{"id": 1, "email": "admin@example.test", "password": "$2y$12$seeded",
               "is_admin": True, "created_at": "2026-11-19T10:00:00"}],
     "truncated": False},
]  # fmt: skip


async def test_the_source_seed_data_is_loaded_into_the_target_and_verified(
    world: World,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    """P6 slice 9 (15 §5.6 steps 3a and 4): before the target starts, the gate loads the seed
    data the run kept into its migrated database, the entities' tables only, and verifies the
    copy; a target whose schema cannot hold the source's data fails with that blocker."""
    w = world
    store = LocalObjectStore(OBJECT_ROOT)
    cases = golden.cases(laravel.extract(FIXTURES / "laravel-mini"))
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, golden.to_jsonl(cases),
        golden.summary(cases), kind="golden_cases", name="golden-cases.jsonl",
        media_type="application/x-ndjson",
    )  # fmt: skip
    meta = {**snapshot.summary(SEEDED), "entity_tables": ["comments", "posts", "users"]}
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, snapshot.to_json(SEEDED), meta,
        kind=snapshot.ARTIFACT_KIND, name=snapshot.ARTIFACT_NAME,
    )  # fmt: skip
    target = tmp_path / "target"
    (target / "app").mkdir(parents=True)
    (target / "app" / "__init__.py").write_text("", encoding="utf-8")
    (target / "app" / "main.py").write_text(RIGHT, encoding="utf-8")
    (target / "alembic.ini").write_text(ALEMBIC_INI, encoding="utf-8")
    (target / "migrations" / "versions").mkdir(parents=True)
    (target / "migrations" / "env.py").write_text(ENV_PY, encoding="utf-8")
    runner = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60,
        store=store,
    )  # fmt: skip

    async def replay(password: str) -> GateOutcome:
        revision = REVISION.replace("{password}", password)
        (target / "migrations" / "versions" / "0001.py").write_text(revision, encoding="utf-8")
        [outcome] = await runner.run(
            organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
            gates=["equivalence"], workdir=target, commit_sha="6" * 40, scope="final",
        )  # fmt: skip
        return outcome

    faithful = await replay('sa.Column("password", sa.String(255), nullable=False),')
    assert faithful.status == "warn", faithful.blockers  # the cases are still static
    data = faithful.metrics["data"]
    assert (data["snapshot_id"], data["verified"], data["rows"]) == (meta["snapshot_id"], True, 2)
    assert data["per_table"]["users"] == {
        "source_rows": 1, "carried": 1, "target_rows": 1, "checksum_equal": True, "orphans": 0,
        "truncated": False, "missing_columns": [],
    }  # fmt: skip
    assert sorted(data["per_table"]) == ["posts", "users"]  # Laravel's `migrations` stays behind
    assert data["dialect"] == "sqlite"

    lossy = await replay("")
    assert lossy.status == "fail"
    assert [b["id"] for b in lossy.blockers] == ["data-users-columns"]
    assert lossy.blockers[0]["summary"] == "`users` lacks the source's `password`"
    assert lossy.metrics["data"]["verified"] is False
    # The loader's files and the target's database are gone; the report reads the verification.
    assert sorted(p.name for p in target.iterdir()) == ["alembic.ini", "app", "migrations"]


SIGN_IN_TARGET = """
import hashlib, os, secrets, sqlite3

SESSIONS: dict[str, int] = {}


def _user(email: str):
    path = os.environ["DATABASE_URL"].removeprefix("sqlite:///")
    with sqlite3.connect(path) as db:
        return db.execute("SELECT id, password FROM users WHERE email = ?", (email,)).fetchone()


def verify(password: str, stored: str) -> bool:
    return CHECK
"""


def signing_target(check: str, *, saves: bool = True) -> str:
    """RIGHT, with a session sign-in against the users the gate loaded (a stdlib hash here: the
    local sandbox's Python has no bcrypt; the Laravel docker test signs in with `$2y$`)."""
    app = RIGHT.replace(
        'return request.headers.get("authorization", "").startswith("Bearer ")',
        'return request.headers.get("authorization", "").startswith("Bearer ") or '
        'request.cookies.get("session") in SESSIONS',
    ).replace(
        '@app.post("/login")\ndef login() -> dict[str, str]:\n    return {}',
        '@app.post("/login")\nasync def login(request: Request) -> JSONResponse:\n'
        "    body = await request.json()\n"
        '    user = _user(str(body.get("email")))\n'
        '    if user is None or not verify(str(body.get("password")), user[1]):\n'
        '        return JSONResponse({"message": "These credentials do not match."}, 422)\n'
        "    token = secrets.token_hex(16)\n"
        "    SESSIONS[token] = user[0]\n"
        '    answer = JSONResponse({"id": user[0]})\n'
        '    answer.set_cookie("session", token, httponly=True)\n'
        "    return answer",
    )
    # P6 slice 11: a signed-in store validates its body as the source's StorePostRequest does.
    app = app.replace(
        '@app.post("/api/posts")\ndef store(request: Request) -> JSONResponse:\n'
        "    return JSONResponse({}, 201) if signed_in(request) else unauthenticated()",
        '@app.post("/api/posts")\nasync def store(request: Request) -> JSONResponse:\n'
        "    if not signed_in(request):\n"
        "        return unauthenticated()\n"
        "    body = await request.json()\n"
        '    missing = [f for f in ("title", "body") if not body.get(f)]\n'
        "    if missing:\n"
        '        errors = {f: [f"The {f} field is required."] for f in missing}\n'
        '        return JSONResponse({"message": "Invalid.", "errors": errors}, 422)\n'
        + (
            # P6 slice 12: the post is saved, as the source saves it (its db_effects).
            "    path = os.environ['DATABASE_URL'].removeprefix('sqlite:///')\n"
            "    with sqlite3.connect(path) as db:\n"
            "        db.execute('INSERT INTO posts (user_id, slug) VALUES (?, ?)',\n"
            "                   (SESSIONS[request.cookies['session']], 'golden-case'))\n"
            if saves
            else ""
        )
        + '    return JSONResponse({"id": 2, "title": body["title"], "user_id": 1}, 201)',
    )
    assert "SESSIONS" in app
    assert "async def login" in app
    assert "async def store" in app
    return app + SIGN_IN_TARGET.replace("CHECK", check)


async def test_the_seeded_user_signs_in_on_the_target_as_on_the_source(
    world: World,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    """P6 slice 10: the sign-in cases recorded on the seeded source (golden.seeded), replayed on
    a target that loaded the same users: compared by outcome (the probe refused or not), so the
    target's JSON sign-in matches the source's redirecting form login. A target that signs anyone
    in fails the wrong-password case."""
    w = world
    store = LocalObjectStore(OBJECT_ROOT)
    model = laravel.extract(FIXTURES / "laravel-mini")
    secret = model["auth_schemes"][0]["seed_users"][0]["password"]
    users = {
        "table": "users", "columns": ["id", "email", "password", "is_admin", "created_at"],
        "key": ["id"], "total": 1, "truncated": False,
        "rows": [{"id": 1, "email": "admin@example.test", "is_admin": True,
                  "created_at": "2026-11-19T10:00:00",
                  "password": "sha256$" + hashlib.sha256(secret.encode()).hexdigest()}],
    }  # fmt: skip
    posts: dict[str, Any] = {
        "table": "posts", "columns": ["id", "user_id", "slug"], "key": ["id"], "total": 1,
        "rows": [{"id": 1, "user_id": 1, "slug": "hello"}], "truncated": False,
    }  # fmt: skip
    tables = [posts, users]
    signing = [c for c in golden.seeded(model, tables) if c["kind"] == "sign_in"]
    stores = [c for c in golden.seeded(model, tables)
              if c["kind"] == "signed_in" and c["endpoint_id"] == "EP-post-store"]  # fmt: skip
    # As the source answered them (the Laravel docker test records exactly these outcomes).
    answers = {c["case_id"]: {"signed_in": c["expected"]["signed_in"], "login_status": 302,
                              "probe_status": 422 if c["expected"]["signed_in"] else 401}
               for c in signing}  # fmt: skip
    # The store as the seeded user, as Laravel answered it (P6 slice 11).
    errors = {"title": ["The title field is required."], "body": ["The body field is required."]}
    answers["GC-post-store-invalid-signed_in"] = {
        "status": 422, "json": True, "login_status": 302,
        "body": {"message": "The title field is required. (and 1 more error)", "errors": errors},
    }  # fmt: skip
    answers["GC-post-store-valid-signed_in"] = {
        "status": 201, "json": True, "login_status": 302,
        "body": {"id": 2, "title": "Golden case", "user_id": 1},
    }  # fmt: skip
    # What the recorder read around each write (P6 slice 12): nothing for the refused one, the new
    # post for the valid one.
    seeded_rows = effects.reading(tables, ["posts", "users"])
    added = {**seeded_rows, "posts": {"key": ["id"], "rows": [
        *posts["rows"], {"id": 2, "user_id": 1, "slug": "golden-case"}]}}  # fmt: skip
    answers["GC-post-store-invalid-signed_in"]["db_effects"] = {}
    answers["GC-post-store-valid-signed_in"]["db_effects"] = effects.diff(seeded_rows, added)
    cases, recorded = recording.merge(
        [*golden.cases(model), *signing, *stores], answers, snapshot.snapshot_id(tables)
    )
    assert recorded["recorded"] == 4
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, golden.to_jsonl(cases),
        golden.summary(cases), kind="golden_cases", name="golden-cases.jsonl",
        media_type="application/x-ndjson",
    )  # fmt: skip
    meta = {**snapshot.summary(tables), "entity_tables": ["posts", "users"]}
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, snapshot.to_json(tables), meta,
        kind=snapshot.ARTIFACT_KIND, name=snapshot.ARTIFACT_NAME,
    )  # fmt: skip
    target = tmp_path / "target"
    (target / "app").mkdir(parents=True)
    (target / "app" / "__init__.py").write_text("", encoding="utf-8")
    (target / "alembic.ini").write_text(ALEMBIC_INI, encoding="utf-8")
    (target / "migrations" / "versions").mkdir(parents=True)
    (target / "migrations" / "env.py").write_text(ENV_PY, encoding="utf-8")
    revision = REVISION.replace(
        "{password}", 'sa.Column("password", sa.String(255), nullable=False),'
    )
    (target / "migrations" / "versions" / "0001.py").write_text(revision, encoding="utf-8")
    runner = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60,
        store=store,
    )  # fmt: skip

    async def replay(app: str) -> GateOutcome:
        (target / "app" / "main.py").write_text(app, encoding="utf-8")
        [outcome] = await runner.run(
            organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
            gates=["equivalence"], workdir=target, commit_sha="7" * 40, scope="final",
        )  # fmt: skip
        return outcome

    faithful = await replay(
        signing_target('stored == "sha256$" + hashlib.sha256(password.encode()).hexdigest()')
    )
    assert faithful.metrics["data"]["verified"] is True
    assert not faithful.blockers, faithful.blockers
    assert faithful.status == "warn"  # the other endpoints still have static cases only
    assert faithful.metrics["runtime_cases"] == 4
    careless = await replay(signing_target("True"))
    assert careless.status == "fail"
    [blocker] = careless.blockers
    assert blocker["id"] == "eq-GC-wrong-password-sign_in"
    assert "signed in: True" in str(blocker)  # the target let a wrong password in
    # A target that answers 201 without saving the post differs on the data (P6 slice 12).
    unsaved = await replay(
        signing_target(
            'stored == "sha256$" + hashlib.sha256(password.encode()).hexdigest()', saves=False
        )
    )
    assert unsaved.status == "fail"
    [blocker] = unsaved.blockers
    assert blocker["id"] == "eq-GC-post-store-valid-signed_in"
    assert "data changed: {}" in str(blocker)


async def test_a_bearer_token_from_the_sign_in_is_sent_on(
    world: World,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    """P6 slice 15: a sign-in whose answer carries a bearer token (ASP.NET Identity's API answers
    {"accessToken": ...}) is replayed with that token on what follows; the target below accepts
    nothing else (no session cookie), so the seeded user gets in only through it."""
    w = world
    store = LocalObjectStore(OBJECT_ROOT)
    model = laravel.extract(FIXTURES / "laravel-mini")
    secret = model["auth_schemes"][0]["seed_users"][0]["password"]
    users = {
        "table": "users", "columns": ["id", "email", "password", "is_admin", "created_at"],
        "key": ["id"], "total": 1, "truncated": False,
        "rows": [{"id": 1, "email": "admin@example.test", "is_admin": True,
                  "created_at": "2026-11-19T10:00:00",
                  "password": "sha256$" + hashlib.sha256(secret.encode()).hexdigest()}],
    }  # fmt: skip
    tables = [users]
    signing = [c for c in golden.seeded(model, tables) if c["kind"] == "sign_in"]
    for case in signing:
        case["request"].pop("page", None)
        case["request"]["token"] = "accessToken"
    answers = {c["case_id"]: {"signed_in": c["expected"]["signed_in"], "login_status": 200,
                              "probe_status": 422 if c["expected"]["signed_in"] else 401}
               for c in signing}  # fmt: skip
    cases, _ = recording.merge(signing, answers, snapshot.snapshot_id(tables))
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, golden.to_jsonl(cases),
        golden.summary(cases), kind="golden_cases", name="golden-cases.jsonl",
        media_type="application/x-ndjson",
    )  # fmt: skip
    meta = {**snapshot.summary(tables), "entity_tables": ["users"]}
    await store_report(
        w.sessions, store, w.org, w.project, w.run_id, snapshot.to_json(tables), meta,
        kind=snapshot.ARTIFACT_KIND, name=snapshot.ARTIFACT_NAME,
    )  # fmt: skip
    target = tmp_path / "target"
    (target / "app").mkdir(parents=True)
    (target / "app" / "__init__.py").write_text("", encoding="utf-8")
    (target / "alembic.ini").write_text(ALEMBIC_INI, encoding="utf-8")
    (target / "migrations" / "versions").mkdir(parents=True)
    (target / "migrations" / "env.py").write_text(ENV_PY, encoding="utf-8")
    revision = REVISION.replace(
        "{password}", 'sa.Column("password", sa.String(255), nullable=False),'
    )
    (target / "migrations" / "versions" / "0001.py").write_text(revision, encoding="utf-8")
    app = (
        signing_target('stored == "sha256$" + hashlib.sha256(password.encode()).hexdigest()')
        # Tokens only: the sign-in answers {"accessToken": ...} and sets no cookie.
        .replace(
            'request.cookies.get("session") in SESSIONS',
            'request.headers.get("authorization", "").removeprefix("Bearer ") in SESSIONS',
        )
        .replace('return request.headers.get("authorization", "").startswith("Bearer ") or ',
                 "return ")
        .replace('    answer = JSONResponse({"id": user[0]})\n'
                 '    answer.set_cookie("session", token, httponly=True)\n',
                 '    answer = JSONResponse({"tokenType": "Bearer", "accessToken": token})\n')
    )  # fmt: skip
    assert 'JSONResponse({"tokenType": "Bearer"' in app
    (target / "app" / "main.py").write_text(app, encoding="utf-8")
    runner = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60,
        store=store,
    )  # fmt: skip
    [outcome] = await runner.run(
        organization_id=w.org, project_id=w.project, run_id=w.run_id, task_id=None,
        gates=["equivalence"], workdir=target, commit_sha="8" * 40, scope="final",
    )  # fmt: skip
    assert not outcome.blockers, outcome.blockers
    assert outcome.metrics["runtime_cases"] == 2
