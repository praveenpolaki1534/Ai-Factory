"""Generated documentation (G-17, :mod:`aifp.exports.appdocs`): the API reference, the data
model and the environment check, read from a commit's files without running its code; and the
release notes kept per run."""

from __future__ import annotations

import json

from aifp.adapters import kits
from aifp.exports import appdocs
from aifp.workspace.projection import GENERATED_PATHS


def kit_files() -> dict[str, bytes]:
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    return kits.render(kit, kits.variables("Academy LMS", "Courses", ["instructor"]))


ROUTER = b'''\
from typing import Annotated
from fastapi import APIRouter, Depends, Query
from app.core.deps import CurrentUser, DbSession, require_roles
from app.modules.courses.schemas import CourseCreate, CourseOut, CoursePage

router = APIRouter(prefix="/courses", tags=["courses"])
Instructor = Annotated[User, Depends(require_roles("admin", "instructor"))]


@router.get("", response_model=CoursePage)
def list_courses(db: DbSession, q: Annotated[str | None, Query()] = None) -> CoursePage:
    """Every published course."""


@router.post("", response_model=CourseOut, status_code=201, summary="Create a course")
def create_course(body: CourseCreate, db: DbSession, _: Instructor) -> Course:
    ...


@router.get("/{course_id}")
def get_course(course_id: int, db: DbSession, user: CurrentUser) -> CourseOut:
    ...


@router.delete("/{course_id}", dependencies=[Depends(require_csrf_header)])
def delete_course(course_id: int, db: DbSession) -> None:
    ...


@router.get("/internal/ping", include_in_schema=False)
def ping() -> dict:
    ...
'''
DEPS = b"""\
from typing import Annotated
from fastapi import Depends
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
"""
MAIN = b"""\
from fastapi import FastAPI
API_PREFIX = "/api/v1"
def include(application, router):
    application.include_router(router, prefix=API_PREFIX)
"""
MODELS = b"""\
from sqlalchemy import Column, ForeignKey, Integer, String, Table
from sqlalchemy.orm import Mapped, mapped_column, relationship


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Course(TimestampMixin, Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    title: Mapped[str]
    lessons: Mapped[list["Lesson"]] = relationship(back_populates="course")


class Lesson(Base):
    __tablename__ = "lessons"
    id = Column(Integer, primary_key=True)
    course_id = Column(Integer, ForeignKey("courses.id"), nullable=False)
    body = Column(String)


enrolments = Table(
    "enrolments",
    Base.metadata,
    Column("course_id", ForeignKey("courses.id"), primary_key=True),
    Column("user_id", Integer, primary_key=True),
)
"""
APP = {
    "app/main.py": MAIN,
    "app/core/deps.py": DEPS,
    "app/modules/courses/router.py": ROUTER,
    "app/modules/courses/models.py": MODELS,
}


def rows(text: str) -> list[list[str]]:
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in text.splitlines()
        if line.startswith("| ") and not line.startswith("| Method") and "---" not in line
    ]


# --- docs/API.md ------------------------------------------------------------------------------


def test_fastapi_routes_are_read_with_their_prefix_models_and_sign_in_requirement() -> None:
    doc = appdocs.api_reference(APP)
    assert doc.path == "docs/API.md"
    assert doc.text is not None
    assert doc.text.startswith(appdocs.MARKER)
    assert "## courses" in doc.text
    assert rows(doc.text) == [
        ["GET", "`/api/v1/courses`", "List Courses", "-", "`CoursePage`", "none declared"],
        [
            "POST",
            "`/api/v1/courses`",
            "Create a course",
            "`CourseCreate`",
            "`CourseOut`",
            "role: admin, instructor",
        ],
        [
            "GET",
            "`/api/v1/courses/{course_id}`",
            "Get Course",
            "-",
            "`CourseOut`",
            "signed-in user",
        ],
        # A CSRF header is a dependency, not an identity: no sign-in requirement is claimed.
        ["DELETE", "`/api/v1/courses/{course_id}`", "Delete Course", "-", "-", "none declared"],
    ]
    assert "ping" not in doc.text  # include_in_schema=False
    assert doc.count == 4
    assert "read, not run" in (doc.source or "")


def test_a_committed_openapi_document_is_preferred_and_grouped_by_tag() -> None:
    document = {
        "openapi": "3.1.0",
        "info": {"title": "Shop API", "version": "1"},
        "security": [{"bearerAuth": []}],
        "paths": {
            "/orders": {
                "get": {
                    "tags": ["orders"],
                    "summary": "List orders",
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {"$ref": "#/components/schemas/Order"},
                                    }
                                }
                            }
                        }
                    },
                },
                "post": {
                    "tags": ["orders"],
                    "summary": "Place an order",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/OrderCreate"}
                            }
                        }
                    },
                    "responses": {
                        "201": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Order"}
                                }
                            }
                        }
                    },
                },
            },
            "/health": {"get": {"summary": "Health", "security": [], "responses": {"200": {}}}},
        },
    }
    doc = appdocs.api_reference({**APP, "openapi.json": json.dumps(document).encode()})
    assert doc.text is not None
    assert "the OpenAPI document `openapi.json`" in doc.text
    assert "**Shop API**" in doc.text
    assert doc.text.index("## default") < doc.text.index("## orders")
    assert rows(doc.text) == [
        ["GET", "`/health`", "Health", "-", "-", "none declared"],
        ["GET", "`/orders`", "List orders", "-", "`Order[]`", "bearerAuth"],
        ["POST", "`/orders`", "Place an order", "`OrderCreate`", "`Order`", "bearerAuth"],
    ]


def test_routers_mounted_under_several_prefixes_keep_their_own_paths_and_say_so() -> None:
    main = b"""\
app.include_router(public, prefix="/public")
app.include_router(admin, prefix="/admin")
"""
    doc = appdocs.api_reference({**APP, "app/main.py": main})
    assert doc.text is not None
    assert "more than one prefix" in doc.text
    assert "`/courses/{course_id}`" in doc.text
    assert "/api/v1" not in doc.text


def test_a_stack_without_routes_gets_no_document_and_a_reason() -> None:
    doc = appdocs.api_reference({"src/index.ts": b"app.get('/x', handler)\n"})
    assert doc.text is None
    assert "no FastAPI routes were found" in (doc.reason or "")
    broken = appdocs.api_reference({"app/router.py": b"def (:\n", "openapi.json": b"{not json"})
    assert broken.text is None


def test_the_starter_kit_gets_its_api_reference() -> None:
    doc = appdocs.api_reference(kit_files())
    assert doc.text is not None
    assert (
        "| POST | `/api/v1/auth/login` | Login | `LoginIn` | `TokenOut` | none declared |"
        in doc.text
    )
    assert "| GET | `/api/v1/users` | List Users | - | `UserPage` | role: ADMIN |" in doc.text
    assert appdocs.api_reference(kit_files()).text == doc.text  # deterministic


# --- docs/DATA_MODEL.md -----------------------------------------------------------------------


def test_models_become_an_entity_diagram_and_a_table_per_entity() -> None:
    doc = appdocs.data_model(APP)
    assert doc.text is not None
    assert doc.count == 3
    diagram = doc.text.split("```mermaid\n")[1].split("```")[0]
    assert diagram.startswith("erDiagram\n")
    assert "    courses {\n        Integer id PK\n        String slug UK\n" in diagram
    assert "        ForeignKey owner_id" not in diagram  # the type is the mapped one
    assert "        int owner_id FK\n" in diagram
    assert "        DateTime created_at\n" in diagram  # from the mixin
    assert "lessons" in diagram
    assert "relationship" not in diagram
    # Foreign keys between known tables are edges; one to a table outside the code is not.
    assert '    lessons }o--|| courses : "course_id"' in diagram
    assert '    enrolments }o--|| courses : "course_id"' in diagram
    assert "users" not in diagram.replace("user_id", "")
    assert "## courses" in doc.text
    assert "Defined in `app/modules/courses/models.py`." in doc.text
    assert "| `slug` | `String(80)` | no | unique | - |" in doc.text
    assert "| `owner_id` | `int` | yes | - | `users.id` |" in doc.text
    assert "| `title` | `str` | no | - | - |" in doc.text
    assert "| `body` | `String` | yes | - | - |" in doc.text  # a classic Column is nullable
    assert "| `course_id` | `Integer` | no | - | `courses.id` |" in doc.text


def test_no_models_no_document() -> None:
    doc = appdocs.data_model({"app/main.py": MAIN})
    assert doc.text is None
    assert "no SQLAlchemy model" in (doc.reason or "")


def test_the_starter_kit_gets_its_data_model() -> None:
    doc = appdocs.data_model(kit_files())
    assert doc.text is not None
    assert '    refresh_tokens }o--|| users : "user_id"' in doc.text
    assert '    audit_events }o--o| users : "actor_id"' in doc.text  # a nullable reference
    assert "| `email` | `String(320)` | no | unique | - |" in doc.text


# --- the environment check ----------------------------------------------------------------------

SETTINGS = b"""\
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SHOP_")

    database_url: str = "sqlite:///./app.db"
    secret_key: str
    smtp_host: str | None = None
    stripe: str = Field(default="", alias="STRIPE_API_KEY")
    _cache: dict = {}
"""


def test_settings_variables_missing_from_the_example_file_are_named() -> None:
    files = {
        "backend/app/config.py": SETTINGS,
        "backend/.env.example": b"# Copy to .env\nSHOP_DATABASE_URL=\nshop_secret_key=change-me\n",
        ".env.example": b"SHOP_SMTP_HOST=\n",  # another stack's: the nearest file decides
    }
    assert appdocs.env_check(files) == {
        "covered": True,
        "stack": "Python with pydantic-settings",
        "settings_file": "backend/app/config.py",
        "example_file": "backend/.env.example",
        "variables": 4,
        "missing": ["SHOP_SMTP_HOST", "STRIPE_API_KEY"],
    }
    without = appdocs.env_check({"app/config.py": SETTINGS})
    assert without["example_file"] is None
    assert len(without["missing"]) == 4


def test_a_stack_the_check_does_not_cover_says_so() -> None:
    answer = appdocs.env_check({"src/config.ts": b"export const url = process.env.API_URL\n"})
    assert answer["covered"] is False
    assert "pydantic-settings" in answer["reason"]


def test_the_starter_kit_lists_every_setting_in_its_example_file() -> None:
    answer = appdocs.env_check(kit_files())
    assert answer["covered"] is True
    assert answer["missing"] == []
    assert answer["variables"] > 20


# --- docs/RELEASE_NOTES.md ----------------------------------------------------------------------


def test_a_runs_section_lists_features_fixes_and_open_items_one_line_each() -> None:
    section = appdocs.release_section(
        7,
        "2026-11-23",
        features=[("US-001 Sign in", "People sign in with email and password. Sessions last.")],
        fixes=["The order total ignored discounts.\nNow it subtracts them."],
        open_items=["Story US-004 is not verified: its browser test did not pass"],
    )
    assert section == (
        "## Run 7 (2026-11-23)\n\n"
        "### Features\n\n- **US-001 Sign in**: People sign in with email and password.\n\n"
        "### Fixes\n\n- The order total ignored discounts.\n\n"
        "### Known open items\n\n"
        "- Story US-004 is not verified: its browser test did not pass\n"
    )
    empty = appdocs.release_section(8, "2026-11-24", features=[], fixes=[], open_items=[])
    assert empty == "## Run 8 (2026-11-24)\n\nNothing to list.\n"


def test_notes_are_appended_per_run_newest_first_and_rewriting_a_run_changes_nothing_else() -> None:
    first = appdocs.release_section(1, "2026-11-01", features=[("A", "")], fixes=[], open_items=[])
    second = appdocs.release_section(2, "2026-11-08", features=[("B", "")], fixes=[], open_items=[])
    notes = appdocs.release_notes(None, 1, first)
    assert notes.startswith(appdocs.MARKER + "\n\n# Release notes\n")
    both = appdocs.release_notes(notes, 2, second)
    assert both.index("## Run 2") < both.index("## Run 1")
    assert "- **A**" in both
    assert "- **B**" in both
    # The same run written again (a later attempt of its final checkpoint) is byte-identical.
    assert appdocs.release_notes(both, 2, second) == both
    # Its section is replaced, not added twice; the earlier run's stays as it was.
    again = appdocs.release_section(2, "2026-11-08", features=[("C", "")], fixes=[], open_items=[])
    rewritten = appdocs.release_notes(both, 2, again)
    assert rewritten.count("## Run 2") == 1
    assert "- **B**" not in rewritten
    assert "- **A**" in rewritten
    # A file someone wrote by hand is not parsed as the platform's.
    assert "My notes" not in appdocs.release_notes("# My notes\n\n## Run 9\nmine\n", 1, first)


def test_the_generated_paths_are_the_ones_the_workspace_may_write() -> None:
    assert (appdocs.API_PATH, appdocs.DATA_MODEL_PATH, appdocs.RELEASE_NOTES_PATH) == (
        "docs/API.md",
        "docs/DATA_MODEL.md",
        "docs/RELEASE_NOTES.md",
    )
    # The release report is not a file of the repository: it travels in the export's delivery
    # folder, so main, the final tag and the version stay one commit.
    assert {"docs/API.md", "docs/DATA_MODEL.md", "docs/RELEASE_NOTES.md"} == GENERATED_PATHS
