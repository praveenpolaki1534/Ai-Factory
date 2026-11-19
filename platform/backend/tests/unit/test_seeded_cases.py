"""The golden cases only the seeded source can answer (P6 slice 10, 15 §5.8 step 2): how
laravel-mini signs a user in and whom its seeder creates, the cases built from its seed data, and
how their recorded and replayed answers are compared."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aifp.analysis.laravel import extract
from aifp.migration import golden, recording

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
TABLES: list[dict[str, Any]] = [
    {"table": "posts", "columns": ["id", "slug"], "key": ["id"], "total": 1,
     "rows": [{"id": 4, "slug": "hello"}], "truncated": False},
    {"table": "comments", "columns": ["id"], "key": ["id"], "total": 0, "rows": [],
     "truncated": False},
    {"table": "users", "columns": ["id", "email"], "key": ["id"], "total": 1,
     "rows": [{"id": 1, "email": "admin@example.test"}], "truncated": False},
]  # fmt: skip


def test_laravel_says_how_users_sign_in_and_whom_the_seeder_creates(tmp_path: Path) -> None:
    session = extract(FIXTURES / "laravel-mini")["auth_schemes"][0]
    assert session["sign_in"] == {
        "endpoint_id": "EP-auth-login", "path": "/login", "page": "/login",
        "fields": {"identity": "email", "password": "password"},
    }  # fmt: skip
    admin, writer = session["seed_users"]
    assert [(u["identity"], u["source_ref"]) for u in (admin, writer)] == [
        ("admin@example.test", "database/seeders/DatabaseSeeder.php:13"),
        ("writer@example.test", "database/seeders/DatabaseSeeder.php:21"),
    ]
    assert admin["password"].startswith("aifp_test_")  # the fixture's fake test values
    assert writer["password"].startswith("aifp_test_")


def test_seed_users_are_read_from_the_usual_seeder_forms(tmp_path: Path) -> None:
    from aifp.analysis.appmodel import AppModel
    from aifp.analysis.laravel import _sign_in

    seeders = tmp_path / "database" / "seeders"
    seeders.mkdir(parents=True)
    (seeders / "UserSeeder.php").write_text(
        "<?php\n"
        "User::factory()->create(['email' => 'a@x.test', 'password' => Hash::make('pw-a')]);\n"
        "User::create([\n  'name' => 'B',\n  \"email\" => \"b@x.test\",\n"
        "  'password' => bcrypt(\"pw-b\"),\n]);\n"
        "User::create(['email' => $faker->email, 'password' => 'x']);\n"  # not a literal
        "User::factory(10)->create();\n",
        encoding="utf-8",
    )
    model = AppModel(stack="laravel")
    model.auth_schemes.append({"id": "AUTH-session", "kind": "session"})
    _sign_in(tmp_path, model)
    assert [(u["identity"], u["password"], u["source_ref"]) for u in
            model.auth_schemes[0]["seed_users"]] == [
        ("a@x.test", "pw-a", "database/seeders/UserSeeder.php:2"),
        ("b@x.test", "pw-b", "database/seeders/UserSeeder.php:3"),
    ]  # fmt: skip
    assert "sign_in" not in model.auth_schemes[0]  # no action calls Auth::attempt


def test_the_cases_built_from_the_seed_data() -> None:
    model = extract(FIXTURES / "laravel-mini")
    built = {c["case_id"]: c for c in golden.seeded(model, TABLES) if c["kind"] != "signed_in"}
    assert set(built) == {"GC-post-show-existing", "GC-seeded-user-sign_in",
                          "GC-wrong-password-sign_in"}  # fmt: skip
    existing = built["GC-post-show-existing"]
    assert existing["request"]["path"] == "/api/posts/4"  # the first seeded post, by key
    good, wrong = built["GC-seeded-user-sign_in"], built["GC-wrong-password-sign_in"]
    assert (good["class"], good["as_user"], good["expected"]) == (
        "critical",
        "admin@example.test",
        {"signed_in": True},
    )
    assert good["request"]["page"] == "/login"
    assert good["request"]["json"]["email"] == "admin@example.test"
    assert wrong["request"]["json"]["password"].endswith("-wrong")
    assert wrong["expected"] == {"signed_in": False}
    # The probe: a write that needs sign-in, sent empty (a signed-in user gets a validation error).
    assert good["probe"] == {"method": "POST", "path": "/api/posts", "json": {}}
    assert good["requirement_element"] == "AUTH-session"
    # Without seed data, or without users in it, nothing is built.
    # Without seeded records only what needs none is built: the sign-ins, and a store as the user.
    assert [(c["kind"], c["request"]["path"]) for c in golden.seeded(model, [])] == [
        ("sign_in", "/login"), ("sign_in", "/login"),
        ("signed_in", "/api/posts"), ("signed_in", "/api/posts"),
    ]  # fmt: skip
    assert golden.seeded({**model, "auth_schemes": []}, []) == []


def test_sign_ins_are_recorded_and_compared_by_outcome() -> None:
    model = extract(FIXTURES / "laravel-mini")
    signing = [c for c in golden.seeded(model, TABLES) if c["kind"] == "sign_in"]
    answers = {
        "GC-seeded-user-sign_in": recording.sign_in_answer("302 422\n"),
        "GC-wrong-password-sign_in": recording.sign_in_answer("302 401\n"),
    }
    assert answers["GC-seeded-user-sign_in"] == {
        "login_status": 302, "probe_status": 422, "signed_in": True,
    }  # fmt: skip
    assert recording.sign_in_answer("302 000") == {"error": "the probe got no answer"}
    assert recording.sign_in_answer("") == {"error": "the probe got no answer"}
    merged, summary = recording.merge(signing, answers, "snap_1")
    assert [(c["origin"], c["snapshot_id"], c["expected"]) for c in merged] == [
        ("recorded", "snap_1", {"signed_in": True}),
        ("recorded", "snap_1", {"signed_in": False}),
    ]
    assert (summary["recorded"], summary["disagreed"], summary["snapshot_id"]) == (2, [], "snap_1")
    # A source that refuses its own seeded user disagrees with the prediction, and wins.
    refused, summary = recording.merge(
        signing[:1], {"GC-seeded-user-sign_in": recording.sign_in_answer("302 401")}, "snap_1"
    )
    assert refused[0]["expected"] == {"signed_in": False}
    assert summary["disagreed"][0]["recorded_signed_in"] is False

    # On the target: a JSON sign-in that answers 200 is as good as the source's redirect.
    replay = {"results": [
        {"case_id": "GC-seeded-user-sign_in", "login_status": 200, "probe_status": 422,
         "signed_in": True},
        {"case_id": "GC-wrong-password-sign_in", "login_status": 200, "probe_status": 422,
         "signed_in": True},
    ]}  # fmt: skip
    good, wrong = golden.evaluate(merged, replay)
    assert (good.equal, good.differences) == (True, [])
    assert wrong.equal is False
    assert wrong.differences == [
        "signed in: True (sign-in answered 200, the probe 422), expected False"
    ]
    assert not recording.plain(merged[0])
    assert recording.recordable(merged[0])


def test_requests_made_as_the_seeded_user() -> None:
    """P6 slice 11: every write that needs sign-in, made as the seeded user in a session of its
    own: an empty body where a schema is validated, then a valid one on the seeded records, the
    delete last (it removes the record the others use)."""
    model = extract(FIXTURES / "laravel-mini")
    signed = [c for c in golden.seeded(model, TABLES) if c["kind"] == "signed_in"]
    assert [(c["case_id"], c["request"]["method"], c["request"]["path"], c["expected"]) for c in
            signed] == [
        ("GC-post-store-invalid-signed_in", "POST", "/api/posts", {"status": 422}),
        ("GC-post-update-invalid-signed_in", "PUT", "/api/posts/4", {"status": 422}),
        ("GC-comment-store-invalid-signed_in", "POST", "/api/posts/4/comments", {"status": 422}),
        ("GC-post-store-valid-signed_in", "POST", "/api/posts", {"status": 201}),
        ("GC-post-update-valid-signed_in", "PUT", "/api/posts/4", {"status": 200}),
        ("GC-comment-store-valid-signed_in", "POST", "/api/posts/4/comments", {"status": 201}),
        ("GC-post-destroy-valid-signed_in", "DELETE", "/api/posts/4", {"status": 204}),
    ]  # fmt: skip
    store = signed[3]
    assert store["request"]["json"] == {"title": "Golden case", "body": "Golden case"}
    assert signed[0]["request"]["json"] == {}
    assert {c["class"] for c in signed[:-1]} == {"standard"}
    assert signed[-1]["class"] == "critical"  # data deletion (15 §5.8 step 4)
    assert {c["as_user"] for c in signed} == {"admin@example.test"}
    assert store["session"]["path"] == "/login"
    assert store["session"]["page"] == "/login"
    assert store["session"]["json"]["email"] == "admin@example.test"
    assert not recording.plain(store)
    # Recorded like a plain case: the answer's status and body become the expectation.
    answer = recording.answer_of(
        "201 application/json", b'{"id": 7, "title": "Golden case", "user_id": 1}', "http://h"
    )
    answer["login_status"] = 302  # the sign-in went through
    merged, _ = recording.merge([store], {store["case_id"]: answer}, "snap_1")
    assert merged[0]["expected"] == {
        "status": 201,
        "body": {"id": "<any:integer>", "title": "Golden case", "user_id": "<any:integer>"},
    }
    assert recording.answer_of("000 ", b"", "http://h") == {"error": "the source gave no answer"}


def test_a_source_that_fails_is_not_recorded_as_the_behaviour() -> None:
    """A 5xx from the source (a missing table, a wrong setting) is reported, never preserved."""
    model = extract(FIXTURES / "laravel-mini")
    store = next(
        c for c in golden.seeded(model, TABLES) if c["case_id"].endswith("store-valid-signed_in")
    )
    answer = recording.answer_of("500 application/json", b'{"message": "Server Error"}', "http://h")
    answer["login_status"] = 302
    merged, summary = recording.merge([store], {store["case_id"]: answer}, "snap_1")
    assert merged == [store]  # the static expectation stays
    assert summary["recorded"] == 0
    assert summary["source_errors"] == [
        {"case_id": store["case_id"], "statement": store["statement"], "status": 500}
    ]


def test_a_policy_guarded_write_by_a_user_who_does_not_own_the_record() -> None:
    """P6 slice 13: the update and the delete the post's policy guards, sent by the seeded user
    who does not own the seeded post, in that user's session; critical, traced to the policy, and
    before any valid write (they must change nothing)."""
    model = extract(FIXTURES / "laravel-mini")
    tables = [
        {"table": "posts", "columns": ["id", "user_id"], "key": ["id"], "total": 1,
         "rows": [{"id": 4, "user_id": 1}], "truncated": False},
        {"table": "users", "columns": ["id", "email"], "key": ["id"], "total": 2,
         "rows": [{"id": 1, "email": "admin@example.test"},
                  {"id": 2, "email": "writer@example.test"}], "truncated": False},
    ]  # fmt: skip
    signed = [c for c in golden.seeded(model, tables) if c["kind"] == "signed_in"]
    denied = [c for c in signed if c["case_id"].endswith("-denied-signed_in")]
    assert [(c["case_id"], c["request"]["method"], c["request"]["path"], c["expected"],
             c["as_user"], c["class"], c["requirement_element"]) for c in denied] == [
        ("GC-post-update-denied-signed_in", "PUT", "/api/posts/4", {"status": 403},
         "writer@example.test", "critical", "POL-post-update"),
        ("GC-post-destroy-denied-signed_in", "DELETE", "/api/posts/4", {"status": 403},
         "writer@example.test", "critical", "POL-post-delete"),
    ]  # fmt: skip
    assert denied[0]["session"]["json"]["email"] == "writer@example.test"
    assert denied[0]["request"]["json"] == {"title": "Golden case", "body": "Golden case"}
    order = [c["case_id"] for c in signed]
    first_valid = min(i for i, k in enumerate(order) if k.endswith("-valid-signed_in"))
    assert all(order.index(c["case_id"]) < first_valid for c in denied)
    # When the only other seeded user owns the record, nobody is there to be refused.
    owned = [{**tables[0], "rows": [{"id": 4, "user_id": 2}]}, tables[1]]
    assert not [
        c for c in golden.seeded(model, owned) if c["case_id"].endswith("-denied-signed_in")
    ]


def test_a_session_whose_sign_in_failed_is_no_answer() -> None:
    """A request made as a user the source did not sign in (a 419 from a lost session) is retried
    by the runner; if it stays so, it is reported, never recorded as the behaviour."""
    model = extract(FIXTURES / "laravel-mini")
    store = next(c for c in golden.seeded(model, TABLES)
                 if c["case_id"].endswith("store-valid-signed_in"))  # fmt: skip
    lost = {**recording.answer_of("419 application/json", b'{"message": "x"}', "h"),
            "login_status": 419}  # fmt: skip
    assert recording.sign_in_failed(store, lost)
    assert not recording.sign_in_failed(store, {**lost, "login_status": 302})
    merged, summary = recording.merge([store], {store["case_id"]: lost}, "snap_1")
    assert merged == [store]
    assert summary["source_errors"][0]["reason"] == "the sign-in answered 419"
    sign_in = next(c for c in golden.seeded(model, TABLES) if c["kind"] == "sign_in")
    assert recording.sign_in_failed(sign_in, {"login_status": 419, "signed_in": False})
    assert not recording.sign_in_failed(sign_in, {"login_status": 302, "signed_in": False})


def test_aspnet_identity_signs_in_with_a_bearer_token() -> None:
    """P6 slice 15: ASP.NET Identity's API signs in at POST /login with JSON and answers a bearer
    token; dotnet-mini's seeder creates its administrator through UserManager."""
    from aifp.analysis import aspnet

    model = aspnet.extract(FIXTURES / "dotnet-mini")
    identity = model["auth_schemes"][0]
    assert identity["sign_in"] == {
        "endpoint_id": "AUTH-identity", "path": "/login", "page": None,
        "fields": {"identity": "email", "password": "password"}, "token": "accessToken",
    }  # fmt: skip
    [admin] = identity["seed_users"]
    assert (admin["identity"], admin["source_ref"]) == ("admin@example.test", "Program.cs:35")
    assert admin["password"].lower().startswith("aifp_test_")  # the fixture's fake test value
    products = [{"table": "Products", "columns": ["Id"], "key": ["Id"], "total": 1,
                 "rows": [{"Id": 1}], "truncated": False}]  # fmt: skip
    built = {c["case_id"]: c for c in golden.seeded(model, products)}
    # ASP.NET's {id:int} names the entity by the segment before it.
    assert built["GC-get-api-products-id-int-existing"]["request"]["path"] == "/api/products/1"
    good = built["GC-seeded-user-sign_in"]
    assert (good["request"]["path"], good["request"]["token"]) == ("/login", "accessToken")
    assert "page" not in good["request"]
    assert good["probe"]["path"] == "/api/products"
    delete = built["GC-delete-api-products-id-int-valid-signed_in"]
    assert delete["session"]["token"] == "accessToken"
    assert delete["request"]["path"] == "/api/products/1"


def test_seed_users_from_csharp(tmp_path: Path) -> None:
    from aifp.analysis.aspnet import _seed_users
    from aifp.analysis.source import load

    (tmp_path / "Seed.cs").write_text(
        'var a = new AppUser { UserName = "a", Email = "a@x.test" };\n'
        'await users.CreateAsync(a, "Pw-a1!");\n'
        'var b = new AppUser { UserName = "b@x.test" };\n'
        'await users.CreateAsync(b, "Pw-b1!");\n'
        'var c = new AppUser { Email = "c@x.test" };\n'
        "await users.CreateAsync(c, password);\n",  # not a literal: skipped
        encoding="utf-8",
    )
    source = load(tmp_path, tmp_path / "Seed.cs")
    assert source is not None
    assert [(u["identity"], u["password"], u["source_ref"]) for u in _seed_users([source])] == [
        ("a@x.test", "Pw-a1!", "Seed.cs:1"),
        ("b@x.test", "Pw-b1!", "Seed.cs:3"),
    ]
