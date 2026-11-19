"""The brace-language extractor of the code index (P5 slice 15): PHP, C# and Java symbols."""

from __future__ import annotations

from pathlib import Path

from aifp.indexing.braces import mask, parse_csharp, parse_java, parse_php
from aifp.indexing.extract import analyse, parseable
from aifp.indexing.symbols import Symbol

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def table(symbols: list[Symbol]) -> list[tuple[str, str, int, int]]:
    return [(s.kind, s.qualified_name, s.start_line, s.end_line) for s in symbols[1:]]


def by_name(symbols: list[Symbol]) -> dict[str, Symbol]:
    return {s.qualified_name: s for s in symbols}


PHP = """<html>{ not code }</html>
<?php

namespace App\\Http\\Controllers;

use App\\Models\\Post;

/**
 * Posts, over JSON.
 * @package App
 */
#[Middleware('auth')]
final class PostController extends Controller implements HasRoutes
{
    use Paginates;

    private string $note = "a { brace";

    public function __construct(private readonly Feed $feed) {}

    // public function commented() {}
    public function index(Request $request): JsonResponse
    {
        $map = Post::class;
        $anon = new class { public function hidden() {} };
        $text = <<<EOT
        class Fake { function nope() {} }
        EOT;
        return response()->json(['data' => $map]);
    }

    abstract protected static function make(int $n): self;
}

interface HasRoutes { public function routes(): array; }

trait Paginates
{
    public function page(): int { return 1; }
}

enum Status: string
{
    case Draft = 'draft';
}

function helper($x) { return array_map(function ($y) { return $y; }, $x); }
"""


def test_php_classes_methods_and_functions() -> None:
    found = parse_php("app/Http/Controllers/PostController.php", PHP).symbols
    assert found[0].kind == "module"
    assert table(found) == [
        ("class", "App.Http.Controllers.PostController", 12, 33),
        ("method", "App.Http.Controllers.PostController.__construct", 19, 19),
        ("method", "App.Http.Controllers.PostController.index", 22, 30),
        ("method", "App.Http.Controllers.PostController.make", 32, 32),
        ("interface", "App.Http.Controllers.HasRoutes", 35, 35),
        ("method", "App.Http.Controllers.HasRoutes.routes", 35, 35),
        ("class", "App.Http.Controllers.Paginates", 37, 40),
        ("method", "App.Http.Controllers.Paginates.page", 39, 39),
        ("type", "App.Http.Controllers.Status", 42, 45),
        ("function", "App.Http.Controllers.helper", 47, 47),
    ]
    named = by_name(found)
    controller = named["App.Http.Controllers.PostController"]
    assert controller.signature == (
        "final class PostController extends Controller implements HasRoutes"
    )
    assert controller.docstring == "Posts, over JSON."
    assert named["App.Http.Controllers.PostController.__construct"].metadata == {
        "visibility": "public",
        "constructor": True,
    }
    index = named["App.Http.Controllers.PostController.index"]
    assert index.signature == "public function index(Request $request): JsonResponse"
    assert index.parent == controller.key
    assert named["App.Http.Controllers.PostController.make"].metadata == {
        "visibility": "protected",
        "static": True,
        "abstract": True,
    }
    assert named["App.Http.Controllers.Paginates"].metadata == {"declared": "trait"}
    assert named["App.Http.Controllers.Status"].metadata == {"declared": "enum"}


CSHARP = """using System;

#nullable disable
#region Things

namespace Shop.Api
{
    /// <summary>Orders over HTTP.</summary>
    [ApiController]
    [Route("api/{id}")]
    public sealed class OrdersController : ControllerBase
    {
        private readonly Func<int> _next = () => Compute();
        private string _text = @"a ""{"" brace";
        private string _hole = $"{_text} }}";

        public OrdersController(IStore store) { }

        public int Count { get; set; }

        public int Total => Compute();

        [HttpGet("{id}")]
        public async Task<IActionResult> Get<T>(int id, CancellationToken ct = default)
        {
            if (id < 0) { return NotFound(); }
            return Ok(new { id });
        }

        public int Add(int a, int b) => a + b;

        public static Foo operator +(Foo a, Foo b) => a;
    }

    public interface IStore { Order Find(int id); }

    public record Line(int Product, int Quantity);

    public readonly record struct Money(decimal Amount);

    internal struct Point { public int X; }
}
"""


def test_csharp_types_members_and_namespaces() -> None:
    found = parse_csharp("Controllers/OrdersController.cs", CSHARP).symbols
    assert table(found) == [
        ("class", "Shop.Api.OrdersController", 9, 33),
        ("method", "Shop.Api.OrdersController.OrdersController", 17, 17),
        ("method", "Shop.Api.OrdersController.Get", 23, 28),
        ("method", "Shop.Api.OrdersController.Add", 30, 30),
        ("interface", "Shop.Api.IStore", 35, 35),
        ("method", "Shop.Api.IStore.Find", 35, 35),
        ("class", "Shop.Api.Line", 37, 37),
        ("class", "Shop.Api.Money", 39, 39),
        ("class", "Shop.Api.Point", 41, 41),
    ]
    named = by_name(found)
    controller = named["Shop.Api.OrdersController"]
    assert controller.signature == "public sealed class OrdersController : ControllerBase"
    assert controller.docstring == "Orders over HTTP."
    get = named["Shop.Api.OrdersController.Get"]
    assert get.signature == (
        "public async Task<IActionResult> Get<T>(int id, CancellationToken ct = default)"
    )
    assert get.metadata == {"visibility": "public", "async": True}
    assert named["Shop.Api.OrdersController.Add"].signature == "public int Add(int a, int b)"
    assert named["Shop.Api.OrdersController.OrdersController"].metadata["constructor"] is True
    assert named["Shop.Api.Line"].metadata == {"declared": "record", "visibility": "public"}
    assert named["Shop.Api.Point"].metadata == {"declared": "struct", "visibility": "internal"}


def test_csharp_file_scoped_namespace() -> None:
    found = parse_csharp("Models/Order.cs", "namespace Shop.Models;\n\npublic class Order { }\n")
    assert table(found.symbols) == [("class", "Shop.Models.Order", 3, 3)]


JAVA = """package com.example.clinic.web;

import java.util.List;

/**
 * Patients.
 *
 * @author nobody
 */
@RestController
@RequestMapping("/api/{x}")
@SuppressWarnings({"unchecked", "rawtypes"})
public class PatientController {
    private final Runnable task = () -> { run(); };
    private final Object anon = new Object() { public String toString() { return ""; } };
    private static final String BLOCK = \"\"\"
        class Fake { void nope() {} }
        \"\"\";

    static { init(); }

    PatientController(PatientRepository patients) {
        this.patients = patients;
    }

    @GetMapping("/{id}")
    public <T> List<T> show(@PathVariable("id") long id) throws NotFoundException {
        return List.of();
    }

    enum Kind {
        NEW("n"), OLD("o");

        private final String code;

        Kind(String code) { this.code = code; }

        String code() { return code; }
    }
}

interface Repo { List<Patient> findAll(); default int size() { return 0; } }

@interface Audited { String value() default ""; }
"""


def test_java_classes_annotations_and_enums() -> None:
    found = parse_java("src/main/java/com/example/clinic/web/PatientController.java", JAVA).symbols
    assert table(found) == [
        ("class", "com.example.clinic.web.PatientController", 10, 40),
        ("method", "com.example.clinic.web.PatientController.PatientController", 22, 24),
        ("method", "com.example.clinic.web.PatientController.show", 26, 29),
        ("type", "com.example.clinic.web.PatientController.Kind", 31, 39),
        ("method", "com.example.clinic.web.PatientController.Kind.Kind", 36, 36),
        ("method", "com.example.clinic.web.PatientController.Kind.code", 38, 38),
        ("interface", "com.example.clinic.web.Repo", 42, 42),
        ("method", "com.example.clinic.web.Repo.findAll", 42, 42),
        ("method", "com.example.clinic.web.Repo.size", 42, 42),
        ("interface", "com.example.clinic.web.Audited", 44, 44),
        ("method", "com.example.clinic.web.Audited.value", 44, 44),
    ]
    named = by_name(found)
    controller = named["com.example.clinic.web.PatientController"]
    assert controller.signature == "public class PatientController"
    assert controller.docstring == "Patients."
    show = named["com.example.clinic.web.PatientController.show"]
    assert show.signature == (
        'public <T> List<T> show(@PathVariable("id") long id) throws NotFoundException'
    )
    assert named["com.example.clinic.web.Audited"].metadata == {"declared": "annotation"}


def test_the_mask_keeps_offsets_and_blanks_literals() -> None:
    php = "<?php $a = \"{\"; # x { \n$b = '}'; #[Attr] class A {}"
    masked = mask(php, "php")
    assert len(masked) == len(php)
    assert "{" not in masked[: masked.index("class")]
    assert "#[Attr]" in masked
    java = 'String s = """\n  { \n  """; char c = \'{\';'
    assert "{" not in mask(java, "java")
    csharp = 'var s = @"a""{"; var t = $@"{x}"; // {\n#if DEBUG\nint x;'
    masked = mask(csharp, "csharp")
    assert "{" not in masked
    assert "int x;" in masked
    assert "#if" not in masked


def test_the_index_parses_the_fixture_sources() -> None:
    php = FIXTURES / "laravel-mini/app/Http/Controllers/PostController.php"
    facts = analyse("app/Http/Controllers/PostController.php", php.read_bytes())
    assert (facts.language, facts.parse_status) == ("php", "parsed")
    assert facts.public_signature_hash is not None
    assert [s.name for s in facts.symbols if s.kind == "method"] == [
        "index",
        "show",
        "store",
        "update",
        "destroy",
    ]
    migration = FIXTURES / "dotnet-mini/Migrations/20261118085713_Initial.cs"
    names = {s.qualified_name for s in parse_csharp("m.cs", migration.read_text("utf-8")).symbols}
    assert {"DotnetMini.Migrations.Initial", "DotnetMini.Migrations.Initial.Up"} <= names
    java = FIXTURES / "spring-mini/src/main/java/com/example/clinic/repo/AppointmentRepository.java"
    repo = parse_java("r.java", java.read_text("utf-8")).symbols
    assert repo[1].kind == "interface"
    assert [s.name for s in repo[2:]] == [
        "existsByDoctorIdAndStartsAt",
        "findByDoctorIdOrderByStartsAt",
        "findByStartsAtBetween",
    ]
    assert parseable("app/Models/Post.php")
    assert parseable("Controllers/A.cs")
    assert parseable("src/main/java/A.java")
    assert not parseable("vendor/laravel/framework/src/Foo.php")
