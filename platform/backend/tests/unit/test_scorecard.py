"""The production readiness scorecard (aifp.scorecard.assess): deterministic checks with the
files and lines that decided them. The starter kit scores well by construction; an application
with the usual production gaps fails the checks that name them."""

from __future__ import annotations

from typing import Any

from aifp.adapters import kits
from aifp.scorecard.assess import Check, _score, assess

# An application with the gaps a production review finds: raw HTML, an unlimited sign-in, one
# process that migrates at start, work in BackgroundTasks, paging in Python, no CI.
GAPS = {
    "app/main.py": (
        b"from fastapi import FastAPI\nimport logging\nlog = logging.getLogger(__name__)\n"
    ),
    "app/modules/auth/router.py": (
        b"from fastapi import APIRouter\nrouter = APIRouter()\n\n"
        b'@router.post("/login")\ndef login(): ...\n'
    ),
    "app/modules/documents/router.py": (
        b"from fastapi import APIRouter, BackgroundTasks, UploadFile\nrouter = APIRouter()\n\n"
        b"def upload(file: UploadFile, tasks: BackgroundTasks):\n    tasks.add_task(extract)\n"
    ),
    "app/modules/quizzes/router.py": (
        b"def list_attempts(db, offset: int, limit: int):\n"
        b"    rows = db.query(Attempt).all()\n"
        b"    return rows[offset:offset + limit]\n"
    ),
    "Dockerfile": (
        b"FROM python:3.12-slim\n"
        b'CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0"]\n'
    ),
    "frontend/package.json": b'{"dependencies": {"react": "^18.3.1"}}\n',
    "frontend/tsconfig.json": b'{"compilerOptions": {"strict": true}}\n',
    "frontend/src/QuizRunner.tsx": (
        b"export function Question({ q }: Props) {\n"
        b"  return <div dangerouslySetInnerHTML={{ __html: q.text }} />;\n}\n"
    ),
    "README.md": b"# Quiz\n\n## Run\n\n## Configure\n",
}


def checks_of(card: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["id"]: c for area in card["areas"] for c in area["checks"]}


def test_the_starter_kit_scores_well_and_fails_nothing() -> None:
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    card = assess(kits.render(kit, kits.variables("Academy LMS", "Courses", ["instructor"])))
    assert card["counts"]["fail"] == 0, [
        c["id"] for c in checks_of(card).values() if c["status"] == "fail"
    ]
    assert card["overall"] >= 9.0
    by_area = {a["key"]: a["score"] for a in card["areas"]}
    for area in ("scalability", "performance", "observability", "delivery"):
        assert by_area[area] == 10.0, area


def test_production_gaps_fail_the_checks_that_name_them() -> None:
    card = assess(GAPS)
    checks = checks_of(card)
    failing = {cid for cid, c in checks.items() if c["status"] == "fail"}
    assert {
        "xss",
        "rate_limits",
        "workers",
        "migrations",
        "background_work",
        "db_paging",
        "ci",
    } <= (failing)
    assert checks["xss"]["evidence"] == [{"file": "frontend/src/QuizRunner.tsx", "line": 2}]
    assert checks["rate_limits"]["evidence"] == [{"file": "app/modules/auth/router.py", "line": 4}]
    assert checks["db_paging"]["evidence"] == [{"file": "app/modules/quizzes/router.py", "line": 3}]
    assert checks["background_work"]["evidence"][0]["file"] == "app/modules/documents/router.py"
    assert checks["file_storage"]["status"] == "warn"  # uploads on the local disk
    assert checks["structured_logs"]["status"] == "fail"  # getLogger alone configures nothing
    # A failing check says how to fix it; a passing one does not. Details read as sentences: they
    # go into the change request the agents receive.
    assert checks["xss"]["fix"].startswith("Show rich text through a sanitizer")
    assert checks["xss"]["detail"] == (
        "HTML is set from data without a sanitizer (stored XSS) in 1 place"
    )
    assert "(s)" not in str(card)
    assert checks["ts_strict"]["status"] == "pass"
    assert checks["ts_strict"]["fix"] == ""
    assert card["overall"] < 6


def test_checks_that_do_not_apply_are_left_out() -> None:
    backend_only = {
        "app/main.py": b"from fastapi import FastAPI\nimport logging\nlogging.basicConfig()\n",
        "README.md": b"# API\n",
    }
    checks = checks_of(assess(backend_only))
    for frontend in (
        "xss",
        "lazy_routes",
        "fan_out",
        "frontend_tests",
        "ts_strict",
        "token_storage",
    ):
        assert frontend not in checks
    for container in ("workers", "migrations", "healthchecks", "compression"):
        assert container not in checks  # no Dockerfile, no nginx
    assert checks["structured_logs"]["status"] == "warn"  # configured, as plain text
    assert checks["readme"]["status"] == "warn"  # one heading
    assert checks["ci"]["status"] == "fail"


def test_an_area_scores_the_weighted_share_of_what_passed() -> None:
    def check(weight: int, status: str) -> Check:
        return Check("x", "security", "x", weight, status, "")  # type: ignore[arg-type]

    assert _score([check(2, "pass"), check(1, "warn"), check(3, "fail")]) == round(
        10 * (2 + 0.5) / 6, 1
    )
    assert _score([check(1, "pass")]) == 10.0
    assert _score([]) == 0.0


def test_a_migration_environment_needs_no_sized_pool() -> None:
    """Alembic migrates on one short-lived connection: only the application's engines count."""
    migrations_only = {
        "app/main.py": b"from fastapi import FastAPI\napp = FastAPI()\n",
        "migrations/env.py": b"from sqlalchemy import create_engine\nengine = create_engine(URL)\n",
    }
    assert "db_pool" not in checks_of(assess(migrations_only))
    app_engine = {
        **migrations_only,
        "app/db.py": b"from sqlalchemy import create_engine\nengine = create_engine(URL)\n",
    }
    pool = checks_of(assess(app_engine))["db_pool"]
    assert (pool["status"], pool["evidence"]) == ("warn", [{"file": "app/db.py", "line": 2}])
