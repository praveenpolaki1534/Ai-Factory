"""Static source analysis into the AppModel (P5, 15 §5.2) against the fixtures' expected truth
(``platform/fixtures/<name>/fixture.yaml``, 11 §5), plus the constructs the fixtures do not use."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from aifp.analysis import aspnet, laravel
from aifp.analysis.appmodel import laravel_rules_schema, use_case
from aifp.analysis.extract import analyse
from aifp.analysis.source import blank_comments, literal, split_top

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def truth(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((FIXTURES / name / "fixture.yaml").read_text())
    return data


def endpoints(model: dict[str, Any]) -> set[str]:
    return {f"{e['method']} {e['path']}" for e in model["endpoints"]}


# --- laravel-mini ------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def laravel_model() -> dict[str, Any]:
    result = analyse(FIXTURES / "laravel-mini")
    assert result["stack"] == "laravel"
    model: dict[str, Any] = result["app_model"]
    return model


def test_laravel_mini_endpoints_and_auth_match_the_fixture(laravel_model: dict[str, Any]) -> None:
    expected = truth("laravel-mini")
    assert endpoints(laravel_model) == set(expected["endpoints"])
    assert len(laravel_model["endpoints"]) == expected["endpoints_count"]
    authenticated = {f"{e['method']} {e['path']}" for e in laravel_model["endpoints"]
                     if e["auth"]["required"]}  # fmt: skip
    assert authenticated == set(expected["authenticated"])
    store = next(e for e in laravel_model["endpoints"] if e["id"] == "EP-post-store")
    assert store["auth"]["scheme"] == "AUTH-sanctum"
    assert store["handler"] == "App\\Http\\Controllers\\PostController@store"
    assert store["provenance"]["source_refs"][0] == "routes/api.php:14"
    assert store["side_effects"] == ["JOB-send-post-digest"]


def test_laravel_mini_entities_relations_and_tables(laravel_model: dict[str, Any]) -> None:
    expected = truth("laravel-mini")
    assert {e["name"] for e in laravel_model["entities"]} == set(expected["entities"])
    assert {t["table"] for t in laravel_model["framework_tables"]} == set(
        expected["framework_tables"]
    )
    post = next(e for e in laravel_model["entities"] if e["name"] == "Post")
    fields = {f["name"]: f for f in post["fields"]}
    assert fields["slug"]["unique"] is True
    assert fields["title"] == {"name": "title", "nullable": False, "type": "string",
                               "max_length": 255, "fillable": True}  # fmt: skip
    assert fields["deleted_at"]["semantic"] == "soft_delete"
    assert fields["user_id"]["references"] == {"table": "users", "column": "id",
                                               "on_delete": "cascade"}  # fmt: skip
    assert post["indexes"] == [{"fields": ["user_id", "published_at"]}]
    assert {r["name"]: (r["kind"], r["target"]) for r in post["relations"]} == {
        "author": ("many_to_one", "ENT-user"),
        "comments": ("one_to_many", "ENT-comment"),
    }
    user = {f["name"]: f for f in next(e for e in laravel_model["entities"]
                                       if e["name"] == "User")["fields"]}  # fmt: skip
    assert user["password"]["semantic"] == "password_hash"
    assert user["password"]["hidden"] is True
    comment = next(e for e in laravel_model["entities"] if e["name"] == "Comment")
    assert {f["name"]: f.get("max_length") for f in comment["fields"]}["body"] == 2000


def test_laravel_mini_validation_policies_jobs_and_auth(laravel_model: dict[str, Any]) -> None:
    expected = truth("laravel-mini")
    schemas = {s["name"]: s["json_schema"] for s in laravel_model["schemas"]}
    assert schemas["StorePostRequest"] == {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 255},
            "body": {"type": "string"},
            "published_at": {"type": ["string", "null"], "format": "date-time"},
        },
        "required": ["title", "body"],
    }
    assert schemas["CommentController.store"]["properties"]["body"]["maxLength"] == 2000
    policies = {f"{p['subject'].removeprefix('ENT-').title()}.{p['action']}"
                for p in laravel_model["policies"]}  # fmt: skip
    assert policies == set(expected["policies"])
    update = next(e for e in laravel_model["endpoints"] if e["id"] == "EP-post-update")
    assert update["authorization"] == ["POL-post-update"]
    [job] = laravel_model["jobs"]
    assert (job["name"], job["trigger"], job["cron"]) == ("SendPostDigest", "schedule",
                                                          "0 7 * * *")  # fmt: skip
    assert job["dispatched_by"] == ["POST /api/posts"]
    sanctum = next(a for a in laravel_model["auth_schemes"] if a["id"] == "AUTH-sanctum")
    assert sanctum["password_hash"] == {"algorithm": expected["password_hash"], "prefix": "$2y$",
                                        "cost": 12}  # fmt: skip
    assert {c["key"]: c["secret"] for c in laravel_model["config"]}["DB_PASSWORD"] is True


def test_laravel_mini_use_cases_and_coverage(laravel_model: dict[str, Any]) -> None:
    statements = {u["statement"]: u for m in laravel_model["modules"] for u in m["use_cases"]}
    assert set(statements) >= {
        "Login",
        "Logout",
        "List posts",
        "Show a post",
        "Create a post",
        "Update a post",
        "Delete a post",
        "Create a comment on a post",
    }
    assert statements["Update a post"]["authorization"] == ["POL-post-update"]
    assert statements["List posts"]["actor"] == "anyone"
    assert laravel_model["coverage"]["unmapped"] == []
    assert laravel_model["known_gaps"] == []


# --- dotnet-mini -------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def dotnet_model() -> dict[str, Any]:
    result = analyse(FIXTURES / "dotnet-mini")
    assert result["stack"] == "aspnetcore"
    assert result["detected"][0]["version"] == "8"
    model: dict[str, Any] = result["app_model"]
    return model


def test_dotnet_mini_endpoints_and_auth_match_the_fixture(dotnet_model: dict[str, Any]) -> None:
    expected = truth("dotnet-mini")
    assert endpoints(dotnet_model) == set(expected["endpoints"])
    authenticated = {f"{e['method']} {e['path']}" for e in dotnet_model["endpoints"]
                     if e["auth"]["required"]}  # fmt: skip
    assert authenticated == set(expected["authenticated"])
    delete = next(e for e in dotnet_model["endpoints"] if e["method"] == "DELETE")
    assert delete["authorization"] == ["POL-admin"]
    create = next(e for e in dotnet_model["endpoints"] if e["id"] == "EP-orders-create")
    assert create["handler"] == "OrdersController.Create"
    identity = dotnet_model["auth_schemes"][0]
    assert identity["password_hash"]["format"] == expected["password_hash"]
    assert "POST /login" in identity["provided_endpoints"]


def test_dotnet_mini_entities_and_schemas(dotnet_model: dict[str, Any]) -> None:
    expected = truth("dotnet-mini")
    assert {e["name"] for e in dotnet_model["entities"]} == set(expected["entities"])
    product = next(e for e in dotnet_model["entities"] if e["name"] == "Product")
    fields = {f["name"]: f for f in product["fields"]}
    assert (product["table"], fields["Name"]["max_length"]) == ("Products", 100)
    assert (fields["Price"]["precision"], fields["Price"]["scale"]) == (10, 2)
    assert fields["Id"]["generated"] == "auto_increment"
    assert product["constraints"] == [{"kind": "unique", "fields": ["Name"]}]
    assert product["relations"] == [
        {"name": "Orders", "kind": "one_to_many", "target": "ENT-order", "fk": "ProductId"}
    ]
    order = {f["name"]: f for f in next(e for e in dotnet_model["entities"]
                                        if e["name"] == "Order")["fields"]}  # fmt: skip
    assert order["ProductId"]["references"] == {"entity": "ENT-product", "column": "Id"}
    user = next(e for e in dotnet_model["entities"] if e["name"] == "AppUser")
    assert user["table"] == "AspNetUsers"
    names = {f["name"] for f in user["fields"]}
    assert {"PasswordHash", "NormalizedEmail", "DisplayName"} <= names
    schemas = {s["name"]: s["json_schema"] for s in dotnet_model["schemas"]}
    assert schemas["CreateProduct"]["properties"]["Name"] == {"type": "string", "maxLength": 100}
    assert schemas["CreateProduct"]["required"] == ["Name"]
    assert schemas["CreateOrder"]["properties"]["Quantity"] == {"type": "integer", "minimum": 1,
                                                                "maximum": 100}  # fmt: skip


def test_dotnet_mini_use_cases_name_the_role(dotnet_model: dict[str, Any]) -> None:
    cases = {u["statement"]: u["actor"] for m in dotnet_model["modules"] for u in m["use_cases"]}
    assert cases["Delete a product"] == "Admin"
    assert cases["Create an order"] == "signed-in user"
    assert cases["List products"] == "anyone"
    assert dotnet_model["coverage"]["unmapped"] == []


# --- constructs the fixtures do not use --------------------------------------------------------


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


LARAVEL_COMPOSER = '{"require": {"laravel/framework": "^10.0"}}'


def test_laravel_groups_resources_and_gaps(tmp_path: Path) -> None:
    root = write(tmp_path, {
        "composer.json": LARAVEL_COMPOSER,
        "routes/api.php": """<?php
use App\\Http\\Controllers\\Admin\\UserController;
Route::prefix('v1')->middleware(['auth:sanctum'])->group(function () {
    Route::apiResource('users', UserController::class)->only(['index', 'show']);
    Route::group(['prefix' => 'admin', 'middleware' => 'can:manage'], function () {
        Route::match(['get', 'post'], '/report',
            'App\\\\Http\\\\Controllers\\\\ReportController@run');
    });
});
foreach ($modules as $m) { Route::get($m, fn () => 1); }
# Route::get('/commented-out', fn () => 1);
""",
        "routes/admin.php": "<?php\n",
        "app/Http/Controllers/Admin/UserController.php": """<?php
namespace App\\Http\\Controllers\\Admin;
class UserController { public function index() {} public function show($id) {}
    public function export() {} }
""",
    })  # fmt: skip
    model = laravel.extract(root)
    assert endpoints(model) == {
        "GET /api/v1/users",
        "GET /api/v1/users/{user}",
        "GET /api/v1/admin/report",
        "POST /api/v1/admin/report",
    }
    report = next(e for e in model["endpoints"] if e["path"].endswith("report"))
    assert report["middleware"] == ["auth:sanctum", "can:manage"]
    reasons = {g["reason"] for g in model["known_gaps"]}
    assert "a route whose path is not a literal string" in reasons
    assert "a route file Laravel does not load by default" in reasons
    assert any("ReportController@run was not found" in r for r in reasons)
    assert model["coverage"]["unmapped"] == [
        "app/Http/Controllers/Admin/UserController.php:4 export (no route reaches it)"
    ]


def test_aspnet_nested_groups_and_controller_tokens(tmp_path: Path) -> None:
    root = write(tmp_path, {
        "Api.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup>'
                      "<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>",
        "Program.cs": """
var api = app.MapGroup("/api").RequireAuthorization();
var v1 = api.MapGroup("v1");
v1.MapGet("/ping", () => "pong").AllowAnonymous();
v1.MapGet($"/{prefix}/x", () => 1);
// v1.MapGet("/commented", () => 1);
""",
        "Controllers/ReportsController.cs": """
[ApiController]
[Route("api/[controller]/[action]")]
public class ReportsController : ControllerBase
{
    [HttpGet] [Authorize(Roles = "Auditor")] public IActionResult Daily() => Ok();
    [HttpGet("~/status")] [AllowAnonymous] public IActionResult Status() => Ok();
    public IActionResult Helper() => Ok();
}
""",
    })  # fmt: skip
    model = aspnet.extract(root)
    assert endpoints(model) == {"GET /api/v1/ping", "GET /api/Reports/Daily", "GET /status"}
    by = {e["path"]: e for e in model["endpoints"]}
    assert by["/api/v1/ping"]["auth"]["required"] is False
    assert by["/api/Reports/Daily"]["roles"] == ["Auditor"]
    assert by["/status"]["auth"]["required"] is False
    assert any("not a literal" in g["reason"] for g in model["known_gaps"])
    [unrouted] = model["coverage"]["unmapped"]
    assert unrouted.endswith("ReportsController.Helper (no Http* attribute)")
    cases = {u["statement"]: u["actor"] for m in model["modules"] for u in m["use_cases"]}
    assert cases["Daily"] == "Auditor"


def test_nothing_detected_is_unsupported(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<p>hi</p>")
    assert analyse(tmp_path) == {"detected": [], "stack": None, "app_model": None}


# --- the pieces ---------------------------------------------------------------------------------


def test_comments_are_blanked_with_line_numbers_kept() -> None:
    text = "a // x\n'http://k' /* y\nz */ b # c\n#[Attr] d"
    blanked = blank_comments(text, hash_comments=True)
    assert blanked.count("\n") == text.count("\n")
    assert "x" not in blanked
    assert "y" not in blanked
    assert " c" not in blanked
    assert "'http://k'" in blanked
    assert "#[Attr] d" in blanked


def test_literals_and_top_level_splitting() -> None:
    assert literal("'a\\'b'") == "a'b"
    assert literal('"/posts/{post}"') == "/posts/{post}"
    assert literal('"Hello $name"') is None
    assert literal('$"/x/{id}"') is None
    assert split_top("a, f(b, c), [d, e], 'x,y',") == ["a", "f(b, c)", "[d, e]", "'x,y'"]


def test_laravel_rules_keep_what_a_json_schema_cannot_say() -> None:
    schema, unexpressed = laravel_rules_schema(
        {"email": ["required", "email", "unique:users,email"], "qty": ["integer", "min:1"],
         "tags.*": ["string"], "kind": ["in:a,b"]}
    )  # fmt: skip
    assert schema["properties"]["email"] == {"type": "string", "format": "email",
                                             "x-rules": ["unique:users,email"]}  # fmt: skip
    assert schema["properties"]["qty"] == {"type": "integer", "minimum": 1}
    assert schema["properties"]["kind"] == {"enum": ["a", "b"]}
    assert unexpressed == ["tags.*: string"]


@pytest.mark.parametrize(
    ("method", "path", "handler", "statement"),
    [
        ("GET", "/api/categories", None, "List categories"),
        ("GET", "/api/categories/{category}", None, "Show a category"),
        ("POST", "/api/orders", None, "Create an order"),
        ("PATCH", "/api/posts/{post}/comments/{comment}", None, "Update a comment on a post"),
        ("GET", "/", "App\\Http\\Controllers\\HomeController@index", "Index"),
        ("GET", "/health", "lambda", "Health"),
    ],
)
def test_use_case_statements(method: str, path: str, handler: str | None, statement: str) -> None:
    assert use_case({"method": method, "path": path, "handler": handler}) == statement
