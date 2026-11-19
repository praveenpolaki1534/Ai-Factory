"""Static analysis of Spring Boot sources (P5 slice 9, 15 §5.2): spring-mini against its expected
truth (``platform/fixtures/spring-mini/fixture.yaml``, 11 §5), its mapping to FastAPI (15 §7.4),
its golden cases and plan, and the constructs the fixture does not use."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from aifp.agents.planner import role_scopes
from aifp.analysis import spring
from aifp.analysis.extract import analyse
from aifp.migration import compat, golden, plan
from aifp.orchestrator.plan import validate

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
TRUTH: dict[str, Any] = yaml.safe_load((FIXTURES / "spring-mini" / "fixture.yaml").read_text())
JAVA = "src/main/java/com/example/clinic"


@pytest.fixture(scope="module")
def model() -> dict[str, Any]:
    result = analyse(FIXTURES / "spring-mini")
    assert result["stack"] == "spring"
    detected = result["detected"][0]
    assert (detected["version"], detected["spring_boot"], detected["java"]) == ("3", "3.3.5", "21")
    found: dict[str, Any] = result["app_model"]
    return found


def label(e: dict[str, Any]) -> str:
    return f"{e['method']} {e['path']}"


def by_label(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {label(e): e for e in model["endpoints"]}


# --- spring-mini -------------------------------------------------------------------------------


def test_controllers_and_the_security_rules(model: dict[str, Any]) -> None:
    assert [label(e) for e in model["endpoints"]] == TRUTH["endpoints"]
    assert len(model["endpoints"]) == TRUTH["endpoints_count"]
    # The filter chain's rules in order: GET /api/doctors/** is public, anything else signs in.
    assert [label(e) for e in model["endpoints"] if not e["auth"]["required"]] == sorted(
        TRUTH["public"]
    )
    assert sorted(label(e) for e in model["endpoints"] if e["roles"]) == sorted(TRUTH["admin_only"])
    eps = by_label(model)
    users = eps["GET /api/admin/users"]
    assert users["authorization"] == ["POL-request-matchers-api-admin-has-role-admin"]
    delete = eps["DELETE /api/patients/{id}"]
    assert delete["authorization"] == ["POL-has-role-admin"]  # @PreAuthorize
    assert delete["handler"] == "PatientController.delete"
    assert delete["provenance"]["source_refs"] == [f"{JAVA}/web/PatientController.java:53-61"]
    assert model["coverage"]["gaps"] == 0
    assert model["coverage"]["unmapped"] == []


def test_answers_from_types_entities_and_advice(model: dict[str, Any]) -> None:
    eps = by_label(model)
    assert eps["GET /api/health"]["responses"] == [{"status": 200, "literal": {"status": "ok"}}]
    assert eps["GET /api/doctors"]["responses"] == [{"status": 200, "shape": "list"}]
    assert eps["GET /api/appointments"]["responses"][0] == {
        "status": 200,
        "shape": "page",
        "per_page": 20,
    }
    create = eps["POST /api/patients"]["responses"]
    assert {"status": 201} in create  # @ResponseStatus(HttpStatus.CREATED)
    assert {"status": 400, "when": "invalid"} in create  # the advice's handler
    show = eps["GET /api/patients/{id}"]["responses"]
    # orElseThrow(() -> new NotFoundException(...)), answered by @ExceptionHandler.
    assert {"status": 404, "literal": {"error": "Not found"}, "when": "not_found"} in show
    book = eps["POST /api/appointments"]["responses"]
    assert {"status": 409, "literal": {"error": "Slot taken"}} in book
    assert {"status": 201} in book  # ResponseEntity.created(...)
    cancel = eps["POST /api/appointments/{id}/cancel"]["responses"]
    assert {"status": 204, "shape": "empty"} in cancel
    assert {"status": 404, "when": "not_found"} in cancel
    assert {"status": 204, "shape": "empty"} in eps["DELETE /api/patients/{id}"]["responses"]


def test_bean_validation_schemas(model: dict[str, Any]) -> None:
    schemas = {s["name"]: s["json_schema"] for s in model["schemas"]}
    assert sorted(schemas) == TRUTH["schemas"]
    patient = schemas["CreatePatient"]  # a record
    assert patient["properties"]["name"] == {"type": "string", "minLength": 1, "maxLength": 100}
    assert patient["properties"]["email"]["format"] == "email"
    assert patient["properties"]["birthDate"] == {
        "type": "string",
        "format": "date",
        "x-rules": ["@Past"],
    }
    assert patient["required"] == ["name", "email"]
    book = schemas["BookAppointment"]  # a class with fields
    assert book["properties"]["patientId"] == {"type": "integer", "minimum": 1}
    assert book["properties"]["fee"] == {"type": "number", "minimum": 0.0}
    assert book["required"] == ["patientId", "doctorId", "startsAt"]


def test_jpa_entities(model: dict[str, Any]) -> None:
    assert [e["name"] for e in model["entities"]] == TRUTH["entities"]
    assert [e["table"] for e in model["entities"]] == TRUTH["tables"]
    assert [t["table"] for t in model["framework_tables"]] == TRUTH["framework_tables"]
    entities = {e["name"]: e for e in model["entities"]}
    appointment = {f["name"]: f for f in entities["Appointment"]["fields"]}
    assert appointment["patient_id"]["references"] == {
        "table": "patients",
        "column": "id",
        "entity": "ENT-patient",
    }
    assert appointment["starts_at"]["property"] == "startsAt"  # Spring Boot's naming
    assert appointment["status"]["enum"] == ["BOOKED", "CANCELLED", "DONE"]
    assert (appointment["fee"]["precision"], appointment["fee"]["scale"]) == (8, 2)
    assert entities["Appointment"]["constraints"] == [
        {"kind": "unique", "fields": ["doctor_id", "starts_at"]}
    ]
    assert "existsByDoctorIdAndStartsAt" in entities["Appointment"]["queries"]
    patient = {f["name"]: f for f in entities["Patient"]["fields"]}
    assert patient["full_name"]["property"] == "name"  # @Column(name = "full_name")
    assert patient["birth_date"]["nullable"] is True
    assert entities["Patient"]["relations"] == [
        {
            "name": "appointments",
            "kind": "one_to_many",
            "target": "ENT-appointment",
            "fk": "patient_id",
        }
    ]
    user = {f["name"]: f for f in entities["AppUser"]["fields"]}
    assert user["password_hash"]["semantic"] == "password_hash"
    # The Flyway migration that creates each table is part of its provenance.
    assert any(
        "db/migration/V1__init.sql" in r for r in entities["Doctor"]["provenance"]["source_refs"]
    )


def test_auth_job_and_config(model: dict[str, Any]) -> None:
    [basic] = model["auth_schemes"]
    assert basic["kind"] == "basic"
    assert basic["sessions"] == "stateless"
    assert basic["password_hash"] == {
        "algorithm": TRUTH["password_hash"],
        "prefix": "$2a$",
        "cost": TRUTH["bcrypt_cost"],
    }
    assert [r["name"] for r in model["roles"]] == ["ADMIN"]
    [job] = model["jobs"]
    assert job["name"] == TRUTH["jobs"][0]
    assert (job["cron"], job["cron_format"]) == ("0 0 7 * * *", "spring")  # ${...} resolved
    config = {c["key"]: c for c in model["config"]}
    assert config["spring.datasource.password"] == {
        "key": "spring.datasource.password",
        "secret": True,
        "source_ref": "src/main/resources/application.yml",
        "env": "DATABASE_PASSWORD",
    }
    assert config["server.port"]["env"] == "PORT"
    assert config["server.port"]["default"] == "8080"


def test_use_cases(model: dict[str, Any]) -> None:
    modules = {
        m["name"]: {u["statement"]: u["actor"] for u in m["use_cases"]} for m in model["modules"]
    }
    assert modules["Patient"]["Delete a patient"] == "ADMIN"
    assert modules["Doctor"]["List appointments on a doctor"] == "anyone"
    assert modules["Appointment"]["Cancel"] == "signed-in user"


def test_catalogue_golden_cases_and_plan(model: dict[str, Any]) -> None:
    matrix = compat.classify(model, "spring")
    assert matrix is not None
    assert matrix["summary"]["complete"] is True
    rows = {r["name"]: r for r in matrix["rows"]}
    assert rows["GET /api/patients/{id}"]["rule_id"] == "SB-EP-PARAM"
    assert rows["AppUser.password_hash"]["rule_id"] == "SB-FLD-PASSWORD"
    assert rows["AUTH-basic"]["rule_id"] == "SB-AUTH-BASIC"
    assert rows["flyway_schema_history"]["rule_id"] == "SB-FW-FLYWAY"
    assert rows["ReminderJob.remindToday"]["rule_id"] == "SB-JOB-SCHEDULE"
    assert {r["mapping_status"] for r in matrix["rows"]} <= {"direct", "adapted"}
    cases = {c["case_id"]: c for c in golden.cases(model)}
    assert cases["GC-doctor-schedule-missing"]["expected"] == {
        "status": 404,
        "body": {"error": "Not found"},
    }
    assert cases["GC-patient-create-anonymous"]["expected"] == {"status": 401}
    assert cases["GC-patient-create-anonymous"]["request"]["json"] == {
        "name": "Golden case",
        "email": "golden.case@example.test",
    }
    assert cases["GC-health-health-route"]["expected"] == {"route": True}  # case-sensitive
    specs = plan.requirements(model, matrix)
    keys = {s.element_id: f"REQ-{n:04d}" for n, s in enumerate(specs, 1)}
    raw = plan.build(model, matrix, keys, source_stack="spring")
    validated = validate(raw, reviews=True, write_scopes=role_scopes())
    assert set(keys.values()) <= {k for t in validated.tasks for k in t.requirements}
    assert any("@RestControllerAdvice" in t.spec for t in validated.tasks)


# --- constructs the fixture does not use -------------------------------------------------------


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_gradle_request_mapping_ordinal_enums_and_unhandled_exceptions(tmp_path: Path) -> None:
    pkg = "src/main/java/demo"
    root = write(
        tmp_path,
        {
            "build.gradle": (
                "plugins { id 'org.springframework.boot' version '2.7.18' }\n"
                "dependencies { implementation 'org.springframework.boot:"
                "spring-boot-starter-web' }\n"
            ),
            f"{pkg}/ItemController.java": (
                "package demo;\n"
                "@RestController\n"
                '@RequestMapping({"/items", "/things"})\n'
                "public class ItemController {\n"
                '    @RequestMapping(value = "/{id}",\n'
                "                    method = {RequestMethod.GET, RequestMethod.HEAD})\n"
                "    public Item get(@PathVariable long id) { throw new GoneException(); }\n"
                "    @PostMapping\n"
                "    public ResponseEntity<Item> make(@RequestBody Unknown body) {\n"
                "        return new ResponseEntity<>(null, HttpStatus.ACCEPTED);\n"
                "    }\n"
                "    public void helper() {}\n"
                "}\n"
            ),
            f"{pkg}/GoneException.java": "package demo;\npublic class GoneException extends "
            "RuntimeException {}\n",
            f"{pkg}/Item.java": (
                "package demo;\n"
                "@Entity\n"
                "public class Item {\n"
                "    @Id private long id;\n"
                "    private Kind kind;\n"
                "    @Lob private String notes;\n"
                "    private static final int LIMIT = 3;\n"
                "}\n"
            ),
            f"{pkg}/Kind.java": "package demo;\npublic enum Kind { SMALL, LARGE }\n",
        },
    )
    detected = spring.detect(root)
    assert detected is not None
    assert (detected["package_manager"], detected["version"]) == ("gradle", "2")
    model = spring.extract(root)
    assert [label(e) for e in model["endpoints"]] == [
        "GET /items/{id}",
        "GET /things/{id}",
        "POST /items",
        "POST /things",
    ]
    assert model["endpoints"][2]["responses"] == [{"status": 202}]
    reasons = [g["reason"] for g in model["known_gaps"]]
    assert any("GoneException has no handler" in r for r in reasons)
    assert any("request body type Unknown" in r for r in reasons)
    assert model["coverage"]["unmapped"] == [
        f"{pkg}/ItemController.java:12 ItemController.helper (no mapping)"
    ]
    [item] = model["entities"]
    fields = {f["name"]: f for f in item["fields"]}
    assert item["table"] == "item"
    assert fields["kind"] == {
        "name": "kind",
        "type": "integer",
        "enum_ordinal": ["SMALL", "LARGE"],
        "nullable": True,
    }  # JPA's default: ORDINAL
    assert fields["notes"]["type"] == "text"
    assert fields["id"]["nullable"] is False  # a primitive
    assert "limit" not in fields  # static


def test_not_spring(tmp_path: Path) -> None:
    write(tmp_path, {"pom.xml": "<project><artifactId>plain-java</artifactId></project>"})
    assert spring.detect(tmp_path) is None
    assert spring._ant("/api/doctors/**").match("/api/doctors/1/appointments")
    assert spring._ant("/api/doctors/**").match("/api/doctors")
    assert not spring._ant("/api/*").match("/api/a/b")
