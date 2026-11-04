"""ETag / If-Match for mutable singletons (13 §1.8)."""

from __future__ import annotations

import hashlib
from datetime import datetime
from uuid import UUID

from aifp.core.errors import ProblemCode, problem


def etag_for(resource_id: UUID, updated_at: datetime) -> str:
    digest = hashlib.sha256(f"{resource_id}:{updated_at.isoformat()}".encode()).hexdigest()[:32]
    return f'"{digest}"'


def require_if_match(if_match: str | None, current: str) -> None:
    """``If-Match`` is optional (SHOULD); when sent it must equal the current ETag."""
    if if_match is None:
        return
    candidates = {tag.strip() for tag in if_match.split(",")}
    if "*" not in candidates and current not in candidates:
        raise problem(
            ProblemCode.PRECONDITION_FAILED, 412, "The resource changed since it was read"
        )
