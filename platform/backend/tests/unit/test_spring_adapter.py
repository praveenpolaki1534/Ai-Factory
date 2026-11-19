"""The Spring Boot adapter (P5 slice 12): a Spring Boot application built with Maven, run as a
migration's source, and its route listing from Spring MVC's startup log."""

from __future__ import annotations

from pathlib import Path

from aifp.adapters import detect
from aifp.adapters.spring_boot import SpringBootAdapter
from aifp.analysis import introspection, spring

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
# As spring-mini's packaged jar logged its handler mappings in the jdk21 image (2026-11-19).
SPRING_LOG = (Path(__file__).parent / "data" / "spring_mini_routes.txt").read_text("utf-8")


def test_detects_maven_spring_web_projects(tmp_path: Path) -> None:
    assert isinstance(detect(FIXTURES / "spring-mini"), SpringBootAdapter)
    (tmp_path / "pom.xml").write_text(
        "<project><artifactId>plain</artifactId></project>", encoding="utf-8"
    )
    assert not SpringBootAdapter().detect(tmp_path)


def test_commands_and_database() -> None:
    adapter = SpringBootAdapter()
    assert adapter.install_cmd(FIXTURES / "spring-mini") == [
        "mvn",
        "-B",
        "-q",
        "-DskipTests",
        "package",
    ]
    assert adapter.image == "jdk21"
    assert adapter.egress_profile == "maven"
    assert adapter.migration(FIXTURES / "spring-mini") is None  # Flyway runs at startup
    start = adapter.prod_cmd(8123)
    assert start[:2] == ["sh", "-c"]
    assert start[-1] == "8123"
    assert "java -jar" in start[2]
    assert adapter.database_env("postgresql://app:s%40cret@db.internal:5433/run_42") == {
        "SPRING_DATASOURCE_URL": "jdbc:postgresql://db.internal:5433/run_42",
        "SPRING_DATASOURCE_USERNAME": "app",
        "SPRING_DATASOURCE_PASSWORD": "s@cret",
    }
    listing = adapter.introspect_cmd(".aifp-routes-x.json")
    assert listing[:2] == ["sh", "-c"]
    assert len(listing[2]) < 8192  # the sandbox-runner's argument limit
    assert adapter.introspect_with_database is True
    assert adapter.health_any_answer is True


def test_the_startup_log_lists_spring_minis_routes() -> None:
    routes = introspection.listed_routes(SPRING_LOG)
    assert len(routes) == 12  # /error, the framework's, is left out
    assert {
        "methods": ["PUT"],
        "path": "/api/patients/{id}",
        "name": None,
        "action": "PatientController.update",
    } in routes
    listing = introspection.coverage(
        spring.extract(FIXTURES / "spring-mini"), routes, "spring handler mappings"
    )
    assert (listing["routes"], listing["covered"], listing["complete"]) == (12, 12, True)
    assert (listing["missing"], listing["static_only"]) == ([], [])


def test_mappings_with_several_paths_or_no_method() -> None:
    raw = (
        "\tc.e.d.ItemController:\n"
        "\t{GET [/items, /things]}: list()\n"
        "\t{ [/any]}: any(HttpServletRequest)\n"
        "\t{POST [/items], consumes [application/json]}: make(Item)\n"
    )
    routes = introspection.listed_routes(raw)
    assert [(r["methods"], r["path"]) for r in routes] == [
        (["GET"], "/items"),
        (["GET"], "/things"),
        (["GET", "POST", "PUT", "PATCH", "DELETE"], "/any"),
        (["POST"], "/items"),
    ]
    assert introspection.listed_routes('[{"method": "GET|HEAD", "uri": "x"}]')[0]["path"] == "/x"
