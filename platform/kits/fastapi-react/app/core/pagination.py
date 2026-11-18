"""Lists are paged in the database, never in Python: a query with ``LIMIT``/``OFFSET`` and one
``COUNT``. Loading every row to slice a list works on test data and falls over in production.

    from app.core.pagination import Limit, Offset, Page, paginate

    @router.get("", response_model=Page[CourseOut])
    def list_courses(db: DbSession, user: CurrentUser, limit: Limit = 20, offset: Offset = 0):
        stmt = select(Course).where(Course.owner_id == user.id).order_by(Course.created_at.desc())
        items, total = paginate(db, stmt, limit=limit, offset=offset)
        return Page(items=items, total=total, limit=limit, offset=offset)

Order by an indexed column, with a unique tiebreaker (``id``) when values repeat.
"""

from __future__ import annotations

from typing import Annotated, Any, Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

MAX_PAGE_SIZE = 100

T = TypeVar("T")

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE, description="Items per page")]
Offset = Annotated[int, Query(ge=0, description="Items to skip")]


class Page(BaseModel, Generic[T]):
    model_config = ConfigDict(from_attributes=True)

    items: list[T]
    total: int
    limit: int
    offset: int


def paginate(db: Session, stmt: Select[Any], *, limit: int, offset: int) -> tuple[list[Any], int]:
    """One page of ``stmt`` and the total number of rows it matches, both counted by the database."""
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    items = list(db.scalars(stmt.limit(min(limit, MAX_PAGE_SIZE)).offset(offset)))
    return items, total
