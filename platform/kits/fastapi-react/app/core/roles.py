"""The application's user roles. ``admin`` manages users; every other role gets its rights from
the features, which guard their routes with ``require_roles`` (app/core/deps.py)."""

from __future__ import annotations

ADMIN = "admin"
ROLES: tuple[str, ...] = __ROLES_PY__
# The role a person who signs up gets.
DEFAULT_ROLE = "__DEFAULT_ROLE__"
