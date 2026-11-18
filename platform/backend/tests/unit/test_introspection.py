"""Runtime route listings checked against the AppModel (15 §5.2), on laravel-mini's real
``php artisan route:list --json --except-vendor`` output."""

from __future__ import annotations

import json
from pathlib import Path

from aifp.adapters.laravel import LaravelAdapter
from aifp.analysis import introspection, laravel

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "laravel-mini"
# As Laravel 11 printed it for laravel-mini in the php83 image (2026-11-18).
ROUTE_LIST = json.dumps([
    {"domain": None, "method": "GET|HEAD", "uri": "api/posts", "name": "posts.index",
     "action": "App\\Http\\Controllers\\PostController@index", "middleware": ["api"]},
    {"domain": None, "method": "POST", "uri": "api/posts", "name": "posts.store",
     "action": "App\\Http\\Controllers\\PostController@store", "middleware": ["api"]},
    {"domain": None, "method": "GET|HEAD", "uri": "api/posts/{post}", "name": "posts.show",
     "action": "App\\Http\\Controllers\\PostController@show", "middleware": ["api"]},
    {"domain": None, "method": "PUT", "uri": "api/posts/{post}", "name": "posts.update",
     "action": "App\\Http\\Controllers\\PostController@update", "middleware": ["api"]},
    {"domain": None, "method": "DELETE", "uri": "api/posts/{post}", "name": "posts.destroy",
     "action": "App\\Http\\Controllers\\PostController@destroy", "middleware": ["api"]},
    {"domain": None, "method": "POST", "uri": "api/posts/{post}/comments",
     "name": "comments.store", "action": "App\\Http\\Controllers\\CommentController@store",
     "middleware": ["api"]},
    {"domain": None, "method": "GET|HEAD", "uri": "login", "name": "login",
     "action": "App\\Http\\Controllers\\AuthController@showLogin", "middleware": ["web"]},
    {"domain": None, "method": "POST", "uri": "login", "name": None,
     "action": "App\\Http\\Controllers\\AuthController@login", "middleware": ["web"]},
    {"domain": None, "method": "POST", "uri": "logout", "name": "logout",
     "action": "App\\Http\\Controllers\\AuthController@logout", "middleware": ["web"]},
])  # fmt: skip


def test_laravel_mini_matches_its_route_list_completely() -> None:
    """P5 exit criterion 2 on the recorded listing (the docker test runs Laravel itself)."""
    routes = introspection.laravel_routes(ROUTE_LIST)
    assert len(routes) == 9
    assert routes[0] == {
        "methods": ["GET"],  # HEAD is the framework's addition
        "path": "/api/posts",
        "name": "posts.index",
        "action": "App\\Http\\Controllers\\PostController@index",
    }
    listing = introspection.coverage(laravel.extract(FIXTURE), routes, "artisan route:list")
    assert listing == {
        "status": "checked", "tool": "artisan route:list", "routes": 9, "covered": 9,
        "missing": [], "static_only": [], "complete": True,
    }  # fmt: skip
    assert introspection.summary(listing)["complete"] is True


def test_a_route_only_the_running_code_knows_is_missing() -> None:
    model = {
        "endpoints": [
            {"id": "EP-a", "method": "GET", "path": "/api/items/{id}"},
            {"id": "EP-b", "method": "PATCH", "path": "/api/items/{id}"},
            {"id": "EP-c", "method": "GET", "path": "/api/old"},  # in a file nothing loads
        ]
    }
    raw = json.dumps([
        # Parameter names may differ; one of several methods is enough.
        {"method": "GET|HEAD", "uri": "api/items/{item}", "action": "ItemController@show"},
        {"method": "PUT|PATCH", "uri": "api/items/{item}", "action": "ItemController@update"},
        # Registered in a loop the static reader cannot follow.
        {"method": "POST", "uri": "api/reports/{kind}", "name": "reports.make",
         "action": "ReportController@make"},
        {"method": "HEAD", "uri": "ping"},  # nothing but HEAD: not a route to migrate
        {"uri": 7}, "junk",
    ])  # fmt: skip
    listing = introspection.coverage(model, introspection.laravel_routes(raw), "artisan")
    assert (listing["routes"], listing["covered"], listing["complete"]) == (3, 2, False)
    assert listing["missing"] == [{
        "method": "POST", "path": "/api/reports/{kind}", "action": "ReportController@make",
        "name": "reports.make",
    }]  # fmt: skip
    assert listing["static_only"] == [{"endpoint_id": "EP-c", "method": "GET", "path": "/api/old"}]
    assert introspection.summary(listing) == {
        "status": "checked", "tool": "artisan", "routes": 3, "covered": 2, "missing": 1,
        "static_only": 1, "complete": False,
    }  # fmt: skip


def test_output_that_is_not_a_route_list_reads_as_none() -> None:
    assert introspection.laravel_routes("Could not open input file: artisan") == []
    assert introspection.laravel_routes('{"message": "x"}') == []
    unchecked = introspection.not_checked("the route listing failed: boom")
    assert introspection.summary(unchecked) == {
        "status": "not_checked",
        "reason": "the route listing failed: boom",
    }


def test_the_laravel_adapter_lists_the_applications_own_routes() -> None:
    adapter = LaravelAdapter()
    assert adapter.introspection_tool == "artisan route:list"
    argv = adapter.introspect_cmd(".aifp-routes-1.json")
    assert argv[:2] == ["sh", "-c"]
    assert "route:list --json --except-vendor" in argv[2]
    assert argv[3:] == ["route-list", ".aifp-routes-1.json"]  # the file is "$1", never inline
