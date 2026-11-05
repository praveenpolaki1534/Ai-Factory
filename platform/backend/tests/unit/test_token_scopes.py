"""API token scope caps (13 §1.3) and token format (09 SC-03). Pure functions only."""

from __future__ import annotations

import pytest

from aifp.core.security import new_token
from aifp.iam.api_tokens import TOKEN_FORMAT, display_prefix, generate, normalize_scopes
from aifp.iam.policy import (
    OrgRole,
    ProjectRole,
    TokenScope,
    Visibility,
    cap_org_role,
    cap_project_role,
    effective_project_role,
    highest_scope,
    scope_allows_method,
)

R, W, A = TokenScope.READ, TokenScope.WRITE, TokenScope.ADMIN


@pytest.mark.parametrize(
    ("scopes", "expected"),
    [(["read"], R), (["read", "write"], W), (["write", "read"], W), (["admin", "read"], A)],
)
def test_highest_scope(scopes: list[str], expected: TokenScope) -> None:
    assert highest_scope(scopes) is expected


@pytest.mark.parametrize("scopes", [[], ["root"]])
def test_highest_scope_rejects_empty_or_unknown(scopes: list[str]) -> None:
    with pytest.raises(ValueError, match=r"scope|not a valid"):
        highest_scope(scopes)


@pytest.mark.parametrize(
    ("role", "scope", "expected"),
    [
        (OrgRole.OWNER, None, OrgRole.OWNER),
        (OrgRole.OWNER, R, OrgRole.VIEWER),
        (OrgRole.OWNER, W, OrgRole.MEMBER),
        (OrgRole.OWNER, A, OrgRole.OWNER),
        (OrgRole.ADMIN, W, OrgRole.MEMBER),
        (OrgRole.MEMBER, W, OrgRole.MEMBER),
        (OrgRole.VIEWER, W, OrgRole.VIEWER),  # a cap never raises a role
        (OrgRole.VIEWER, A, OrgRole.VIEWER),
        (None, R, None),
    ],
)
def test_cap_org_role(role: OrgRole | None, scope: TokenScope | None, expected: OrgRole) -> None:
    assert cap_org_role(role, scope) == expected


@pytest.mark.parametrize(
    ("role", "scope", "expected"),
    [
        (ProjectRole.MAINTAINER, R, ProjectRole.VIEWER),
        (ProjectRole.MAINTAINER, W, ProjectRole.EDITOR),
        (ProjectRole.MAINTAINER, A, ProjectRole.MAINTAINER),
        (ProjectRole.EDITOR, W, ProjectRole.EDITOR),
        (ProjectRole.VIEWER, W, ProjectRole.VIEWER),
        (None, A, None),
    ],
)
def test_cap_project_role(
    role: ProjectRole | None, scope: TokenScope, expected: ProjectRole | None
) -> None:
    assert cap_project_role(role, scope) == expected


def test_project_role_derives_from_the_uncapped_membership() -> None:
    """An org admin's write token is editor on private projects, not locked out of them."""
    private = Visibility.PRIVATE
    assert effective_project_role(OrgRole.ADMIN, None, private, W) is ProjectRole.EDITOR
    assert effective_project_role(OrgRole.ADMIN, None, private, R) is ProjectRole.VIEWER
    assert effective_project_role(OrgRole.MEMBER, None, private, A) is None
    assert (
        effective_project_role(OrgRole.MEMBER, ProjectRole.MAINTAINER, private, W)
        is ProjectRole.EDITOR
    )


@pytest.mark.parametrize(
    ("scope", "method", "allowed"),
    [
        (R, "GET", True),
        (R, "head", True),
        (R, "POST", False),
        (R, "DELETE", False),
        (W, "PATCH", True),
        (A, "DELETE", True),
    ],
)
def test_read_scope_allows_only_safe_methods(scope: TokenScope, method: str, allowed: bool) -> None:
    assert scope_allows_method(scope, method) is allowed


def test_token_format_and_display_prefix() -> None:
    plain, digest = generate()
    assert TOKEN_FORMAT.fullmatch(plain)
    assert len(digest) == 32
    assert display_prefix(plain) == plain[:15]
    assert plain[:15].startswith("aifp_pat_")
    # A session cookie value (no prefix) is never accepted as a bearer token.
    session_value, _ = new_token()
    assert not TOKEN_FORMAT.fullmatch(session_value)
    assert generate()[0] != plain


def test_normalize_scopes_deduplicates_and_orders() -> None:
    assert normalize_scopes([A, R, R]) == ["read", "admin"]
