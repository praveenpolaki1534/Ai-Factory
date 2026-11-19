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
    [admin] = session["seed_users"]
    assert (admin["identity"], admin["source_ref"]) == (
        "admin@example.test",
        "database/seeders/DatabaseSeeder.php:13",
    )
    assert admin["password"].startswith("aifp_test_")  # the fixture's fake test value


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
    built = {c["case_id"]: c for c in golden.seeded(model, TABLES)}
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
    assert [c["kind"] for c in golden.seeded(model, [])] == ["sign_in", "sign_in"]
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
