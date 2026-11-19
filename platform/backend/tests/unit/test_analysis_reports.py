"""The analysis reports of 15 §15 that need no model (P5 slice 13): each fixture's reports
against its ``fixture.yaml``, and the findings on constructs the fixtures do not have."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from aifp.analysis import reports
from aifp.analysis.extract import analyse

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def built(name: str) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    root = FIXTURES / name
    truth: dict[str, Any] = yaml.safe_load((root / "fixture.yaml").read_text(encoding="utf-8"))
    return reports.build(root, analyse(root), []), truth


@pytest.mark.parametrize(
    ("name", "ecosystem", "tables"),
    [
        ("laravel-mini", "composer", 3),
        ("dotnet-mini", "nuget", 3),
        ("express-mini", "npm", 3),
        ("flask-mini", "pip", 3),
        ("spring-mini", "maven", 4),
    ],
)
def test_every_fixture_gets_every_report(name: str, ecosystem: str, tables: int) -> None:
    found, truth = built(name)
    assert list(found) == list(reports.REPORT_TYPES)
    for kind, report in found.items():
        assert report["report_type"] == kind
        assert "summary" in report
        assert "not_checked" in report
    # TS-D: the feature inventory covers >= 90% of the fixture's features, by evidence path.
    covered = reports.covered_features(found["feature_inventory"], truth["features"])
    assert covered == [f["id"] for f in truth["features"]]
    assert found["api_inventory"]["summary"]["endpoints"] == len(truth["endpoints"])
    assert found["db_inventory"]["summary"]["tables"] == tables
    dependencies = found["dependency_inventory"]["summary"]
    assert dependencies["ecosystems"] == [ecosystem]
    assert dependencies["without_locked_version"] == 0  # lockfiles, pins or a managing parent
    assert found["code_quality_report"]["summary"]["tests"] == truth["tests"]
    assert found["architecture_report"]["entry_points"]
    assert found["architecture_report"]["violations"] == []


def test_laravel_minis_findings() -> None:
    found, _ = built("laravel-mini")
    db = found["db_inventory"]
    assert {f["finding"].split(" (")[0] for f in db["findings"]} == {
        "foreign key post_id has no index",
        "foreign key user_id has no index",
    }
    assert db["migrations"] == sorted(db["migrations"])
    assert len(db["migrations"]) == 3
    security = found["security_report"]["findings"]
    seeded = [f for f in security if f["category"] == "secrets"]
    assert [(f["severity"], f["source_ref"]) for f in seeded] == [
        ("low", "database/seeders/DatabaseSeeder.php:16"),
        ("low", "database/seeders/DatabaseSeeder.php:24"),  # the writer (P6 slice 13)
    ]  # test passwords, marked as such
    assert any(f["finding"].startswith("the example settings turn debug mode on") for f in security)
    locked = {d["name"]: d for m in found["dependency_inventory"]["manifests"] for d in m["direct"]}
    assert locked["laravel/framework"]["locked"].startswith("v11")
    assert locked["laravel/framework"]["licence"] == "MIT"


def test_express_and_spring_minis_findings() -> None:
    express, _ = built("express-mini")
    [fallback] = [f for f in express["security_report"]["findings"] if f["category"] == "secrets"]
    assert (fallback["severity"], fallback["source_ref"]) == ("low", "config.js:5")
    npm = express["dependency_inventory"]["manifests"][0]
    # Versions and licences from package-lock.json.
    locked = {d["name"]: (d["locked"], d["licence"]) for d in npm["direct"]}
    assert locked["express"] == ("4.22.3", "MIT")
    assert locked["ejs"] == ("3.1.10", "Apache-2.0")
    assert npm["transitive"] == 120
    spring, _ = built("spring-mini")
    assert [f["finding"] for f in spring["security_report"]["findings"]] == [
        "CSRF protection disabled",
        "HTTP Basic: credentials travel with every request (needs TLS everywhere)",
    ]
    maven = spring["dependency_inventory"]["manifests"][0]
    web = next(d for d in maven["direct"] if d["name"].endswith("spring-boot-starter-web"))
    assert web["declared"] == "managed by spring-boot-starter-parent 3.3.5"


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


LONG = "\n".join(f"    total += {n}" for n in range(70))
BRANCHY = "\n".join(f"  if (x === {n}) {{ y += {n}; }}" for n in range(20))
REPEATED = "\n".join(f"  const value{n} = compute({n}, 'label');" for n in range(8))


def test_debt_security_and_architecture_on_constructs_the_fixtures_lack(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "package.json": '{"dependencies": {"express": "^4.19.0"}}',
            "app/services/report.py": f"def build(rows):\n    total = 0\n{LONG}\n    return total\n"
            "# TODO: page the rows\n",
            "src/models/order.js": "const view = require('../controllers/orders');\n"
            f"function branchy(x) {{\n  let y = 0;\n{BRANCHY}\n  return y;\n}}\n"
            f"function a() {{\n{REPEATED}\n}}\nfunction b() {{\n{REPEATED}\n}}\n"
            "module.exports = { branchy, view };\n",
            "src/controllers/orders.js": "const db = require('../db');\n"
            "exports.find = (req) =>\n"
            "  db.query('SELECT * FROM orders WHERE id = ' + req.params.id);\n"
            "app.use(cors({ origin: '*' }));\n",
            "src/db.js": "module.exports = { query: () => null };\n",
            "keys/deploy.pem": "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n"
            "-----END RSA PRIVATE KEY-----\n",
            ".env": "SECRET=1\n",
            "server.py": "app.run(host='0.0.0.0', debug=True)\n",
        },
    )
    found = reports.build(
        root,
        {"app_model": {}, "detected": []},
        [{"path": "AGENTS.md", "verdict": "critical", "findings": []}],
    )
    debt = found["tech_debt_report"]
    assert [f["function"] for f in debt["long_functions"]] == ["build"]
    assert debt["long_functions"][0]["source_ref"] == "app/services/report.py:1"
    assert [f["function"] for f in debt["complex_functions"]] == ["branchy"]
    assert [m["kind"] for m in debt["markers"]] == ["TODO"]
    assert debt["duplicated_blocks"]  # a() and b() share their bodies
    findings = {
        (f["category"], f["finding"].split(" (")[0]) for f in found["security_report"]["findings"]
    }
    assert {
        ("secrets", "a private key"),
        ("secrets", "an environment file with real settings is committed"),
        ("injection", "SQL built by concatenation or interpolation"),
        ("configuration", "CORS allows every origin"),
        ("configuration", "debug mode enabled in code"),
        ("prompt injection", "an instruction file for AI tools tries to steer them"),
    } <= findings
    # A model file that imports a controller breaks the layering.
    [violation] = found["architecture_report"]["violations"]
    assert (violation["from"], violation["to"]) == (
        "src/models/order.js",
        "src/controllers/orders.js",
    )
    assert violation["rule"] == "domain must not depend on presentation"
