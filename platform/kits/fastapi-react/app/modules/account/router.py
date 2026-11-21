"""The signed-in person's own account: ``/api/v1/account``.

- ``GET /account``: profile, picture, regional formats and preferences in one answer.
- ``PATCH /account/profile`` and ``PATCH /account/preferences``: change some of them.
- ``PUT /account/avatar`` (a PNG, JPEG, GIF or WebP up to AVATAR_MAX_BYTES) and
  ``DELETE /account/avatar``; ``GET /account/avatars/<user id>/<file>`` serves pictures to
  ``<img>`` tags, which send no token: the file name is random and changes with every upload.
- ``GET /account/activity``: the account's audit trail, newest first.

Sessions (list, end one, end the others) are under ``/auth/sessions``, where the refresh cookie
tells which one is this browser's.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import CurrentUser, DbSession
from app.core.pagination import Limit, Offset, Page
from app.core.storage import StorageError, get_storage
from app.modules.account import service
from app.modules.account.schemas import AccountOut, ActivityOut, PreferencesUpdate, ProfileUpdate
from app.modules.audit import service as audit
from app.modules.users.models import User

router = APIRouter(prefix="/account", tags=["account"])
_AVATAR_FILE = re.compile(r"^[0-9a-f]{32}\.(png|jpg|gif|webp)$")


@router.get("", response_model=AccountOut)
def get_account(user: CurrentUser) -> AccountOut:
    return service.account_out(user)


@router.patch("/profile", response_model=AccountOut)
def update_profile(body: ProfileUpdate, db: DbSession, user: CurrentUser, request: Request) -> AccountOut:
    changes = body.model_dump(exclude_unset=True)
    if "full_name" in changes and not changes["full_name"]:
        raise HTTPException(status_code=422, detail="Enter your full name")
    changed = service.apply(user, changes)
    if changed:
        # Which fields changed, never their values: the trail is not a copy of personal data.
        audit.record(db, user, "account.profile_updated", request=request, detail={"fields": changed})
        db.commit()
        db.refresh(user)
    return service.account_out(user)


@router.patch("/preferences", response_model=AccountOut)
def update_preferences(
    body: PreferencesUpdate, db: DbSession, user: CurrentUser, request: Request
) -> AccountOut:
    changes = body.model_dump(exclude_unset=True, exclude={"notifications"})
    changed = service.apply(user, {name: value for name, value in changes.items() if value is not None})
    if body.notifications:
        changed += [f"notifications.{key}" for key in service.set_notifications(user, body.notifications)]
    if changed:
        audit.record(db, user, "account.preferences_updated", request=request, detail={"fields": changed})
        db.commit()
        db.refresh(user)
    return service.account_out(user)


@router.put("/avatar", response_model=AccountOut)
def upload_avatar(
    file: Annotated[UploadFile, File(description="A PNG, JPEG, GIF or WebP image")],
    db: DbSession,
    user: CurrentUser,
    request: Request,
) -> AccountOut:
    data = file.file.read(settings.AVATAR_MAX_BYTES + 1)
    if len(data) > settings.AVATAR_MAX_BYTES:
        limit_mb = settings.AVATAR_MAX_BYTES / (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"The picture is larger than {limit_mb:g} MB",
        )
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty")
    try:
        previous = service.save_avatar(user, data)
    except service.NotAnImage:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Choose a PNG, JPEG, GIF or WebP image",
        ) from None
    audit.record(db, user, "account.avatar_changed", request=request)
    db.commit()
    db.refresh(user)
    service.delete_file(previous)
    return service.account_out(user)


@router.delete("/avatar", response_model=AccountOut)
def remove_avatar(db: DbSession, user: CurrentUser, request: Request) -> AccountOut:
    previous = user.avatar_key
    if previous:
        user.avatar_key = None
        audit.record(db, user, "account.avatar_removed", request=request)
        db.commit()
        db.refresh(user)
        service.delete_file(previous)
    return service.account_out(user)


@router.get("/avatars/{user_id}/{name}", include_in_schema=False)
def avatar(user_id: uuid.UUID, name: str, db: DbSession) -> Response:
    """A current profile picture; a replaced or removed one is gone (404)."""
    key = f"avatars/{user_id}/{name}"
    if not _AVATAR_FILE.match(name) or db.scalar(select(User.id).where(User.avatar_key == key)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such picture")
    try:
        data = get_storage().read(key)
    except StorageError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such picture") from None
    return Response(
        content=data,
        media_type=service.CONTENT_TYPES[name.rsplit(".", 1)[1]],
        # The name changes with every upload: browsers and proxies may keep it for good.
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get("/activity", response_model=Page[ActivityOut])
def get_activity(
    db: DbSession, user: CurrentUser, limit: Limit = 20, offset: Offset = 0
) -> Page[ActivityOut]:
    events, total = audit.activity(db, user, limit=limit, offset=offset)
    return Page(items=service.activity(db, events), total=total, limit=limit, offset=offset)
