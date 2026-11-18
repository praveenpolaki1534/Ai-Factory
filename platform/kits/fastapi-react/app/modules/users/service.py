"""Accounts: lookup, creation, listing, updates, and the first administrator."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.roles import ADMIN
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.modules.users.models import User

log = logging.getLogger(__name__)


class EmailTaken(Exception):
    """Another account already uses this email address."""


def normalize_email(email: str) -> str:
    return email.strip().lower()


def get_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == normalize_email(email)))


def get(db: Session, user_id: uuid.UUID) -> User | None:
    return db.get(User, user_id)


def create_user(db: Session, *, email: str, full_name: str, password: str, role: str) -> User:
    if get_by_email(db, email) is not None:
        raise EmailTaken(email)
    user = User(
        email=normalize_email(email),
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def list_users(
    db: Session, *, search: str | None, role: str | None, page: int, size: int
) -> tuple[list[User], int]:
    query = select(User)
    if search:
        pattern = f"%{search.strip().lower()}%"
        query = query.where(
            or_(func.lower(User.email).like(pattern), func.lower(User.full_name).like(pattern))
        )
    if role:
        query = query.where(User.role == role)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(User.created_at.desc(), User.email).offset((page - 1) * size).limit(size)
    )
    return list(rows), total


def update_user(
    db: Session,
    user: User,
    *,
    full_name: str | None = None,
    role: str | None = None,
    is_active: bool | None = None,
) -> User:
    if full_name is not None:
        user.full_name = full_name.strip()
    if role is not None:
        user.role = role
    if is_active is not None:
        user.is_active = is_active
    db.commit()
    db.refresh(user)
    return user


def seed_admin() -> None:
    """Create the first administrator from ADMIN_EMAIL and ADMIN_PASSWORD when the account does
    not exist yet. Before the first migration there is no table: that is logged, not raised."""
    if not settings.ADMIN_EMAIL or not settings.ADMIN_PASSWORD:
        return
    try:
        with SessionLocal() as db:
            if get_by_email(db, settings.ADMIN_EMAIL) is None:
                create_user(
                    db,
                    email=settings.ADMIN_EMAIL,
                    full_name=settings.ADMIN_NAME,
                    password=settings.ADMIN_PASSWORD,
                    role=ADMIN,
                )
                log.info("created the administrator account %s", settings.ADMIN_EMAIL)
    except SQLAlchemyError as exc:
        log.warning("could not create the administrator (run the migrations first): %s", exc)
