"""Role-based access policy (09 SC-06/SC-07, 13 §1.3). Pure functions, no I/O.

The matrices below are a direct transcription of SC-07; tests are generated from the same tables.
Settings-dependent footnotes (cost visibility for viewers, two-person deployment approval, terminal
for editors) are applied by the callers that own those settings.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum


class OrgRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"


class ProjectRole(StrEnum):
    MAINTAINER = "maintainer"
    EDITOR = "editor"
    VIEWER = "viewer"


class Visibility(StrEnum):
    PRIVATE = "private"
    ORGANIZATION = "organization"


class OrgPermission(StrEnum):
    VIEW = "org:view"
    CREATE_PROJECT = "org:create_project"
    MANAGE_MEMBERS = "org:manage_members"
    GRANT_PRIVILEGED_ROLES = "org:grant_privileged_roles"  # grant/revoke owner or admin
    MANAGE_PROVIDERS = "org:manage_providers"
    MANAGE_ROUTING = "org:manage_routing"
    MANAGE_BUDGETS = "org:manage_budgets"
    VIEW_COSTS = "org:view_costs"
    VIEW_AUDIT = "org:view_audit"
    MANAGE_SECURITY = "org:manage_security"
    MANAGE_SETTINGS = "org:manage_settings"
    RESTORE_PROJECT = "org:restore_project"
    DELETE = "org:delete"


class ProjectPermission(StrEnum):
    VIEW = "project:view"
    VIEW_CODE = "project:view_code"
    VIEW_LOGS = "project:view_logs"
    VIEW_COSTS = "project:view_costs"
    MANAGE_SOURCES = "project:manage_sources"
    START_RUN = "project:start_run"
    CONTROL_RUN = "project:control_run"
    SKIP_TASK = "project:skip_task"
    APPROVE_PLAN = "project:approve_plan"
    APPROVE_BUDGET_OVERRUN = "project:approve_budget_overrun"
    APPROVE_DESTRUCTIVE_DB_CHANGE = "project:approve_destructive_db_change"
    APPROVE_UPGRADE_OR_EGRESS = "project:approve_upgrade_or_egress"
    APPROVE_DEPLOYMENT = "project:approve_deployment"
    EDIT_CODE = "project:edit_code"
    RESTORE = "project:restore"
    CONTROL_PREVIEW = "project:control_preview"
    VIEW_PREVIEW = "project:view_preview"
    TERMINAL = "project:terminal"
    MANAGE_BUDGET = "project:manage_budget"
    MANAGE_ENV_SECRETS = "project:manage_env_secrets"
    EXPORT = "project:export"
    OVERRIDE_EXPORT_FINDING = "project:override_export_finding"
    RELEASE_QUARANTINE = "project:release_quarantine"
    MANAGE_MEMBERS = "project:manage_members"
    UPDATE = "project:update"
    DELETE = "project:delete"


_O, _A, _M, _V = OrgRole.OWNER, OrgRole.ADMIN, OrgRole.MEMBER, OrgRole.VIEWER

ORG_MATRIX: dict[OrgPermission, frozenset[OrgRole]] = {
    OrgPermission.VIEW: frozenset({_O, _A, _M, _V}),
    OrgPermission.CREATE_PROJECT: frozenset({_O, _A, _M}),
    OrgPermission.MANAGE_MEMBERS: frozenset({_O, _A}),
    OrgPermission.GRANT_PRIVILEGED_ROLES: frozenset({_O}),
    OrgPermission.MANAGE_PROVIDERS: frozenset({_O, _A}),
    OrgPermission.MANAGE_ROUTING: frozenset({_O, _A}),
    OrgPermission.MANAGE_BUDGETS: frozenset({_O, _A}),
    OrgPermission.VIEW_COSTS: frozenset({_O, _A}),
    OrgPermission.VIEW_AUDIT: frozenset({_O, _A}),
    OrgPermission.MANAGE_SECURITY: frozenset({_O, _A}),
    OrgPermission.MANAGE_SETTINGS: frozenset({_O, _A}),  # PATCH /orgs/{id} is org:admin (13 §2.2)
    OrgPermission.RESTORE_PROJECT: frozenset({_O, _A}),  # POST /projects/{id}/restore (13 §2.5)
    OrgPermission.DELETE: frozenset({_O}),
}

_PM, _PE, _PV = ProjectRole.MAINTAINER, ProjectRole.EDITOR, ProjectRole.VIEWER
_ALL = frozenset({_PM, _PE, _PV})
_WRITERS = frozenset({_PM, _PE})
_MAINTAINER = frozenset({_PM})

PROJECT_MATRIX: dict[ProjectPermission, frozenset[ProjectRole]] = {
    ProjectPermission.VIEW: _ALL,
    ProjectPermission.VIEW_CODE: _ALL,
    ProjectPermission.VIEW_LOGS: _ALL,
    ProjectPermission.VIEW_COSTS: _ALL,  # footnote 1: org may hide costs from viewers
    ProjectPermission.MANAGE_SOURCES: _WRITERS,
    ProjectPermission.START_RUN: _WRITERS,
    ProjectPermission.CONTROL_RUN: _WRITERS,
    ProjectPermission.SKIP_TASK: _MAINTAINER,  # 13 §2.11 skip is proj:maintainer
    ProjectPermission.APPROVE_PLAN: _WRITERS,
    ProjectPermission.APPROVE_BUDGET_OVERRUN: _MAINTAINER,
    ProjectPermission.APPROVE_DESTRUCTIVE_DB_CHANGE: _MAINTAINER,
    ProjectPermission.APPROVE_UPGRADE_OR_EGRESS: _MAINTAINER,
    ProjectPermission.APPROVE_DEPLOYMENT: _MAINTAINER,  # footnote 2: + org admin when enabled
    ProjectPermission.EDIT_CODE: _WRITERS,
    ProjectPermission.RESTORE: _MAINTAINER,
    ProjectPermission.CONTROL_PREVIEW: _WRITERS,
    ProjectPermission.VIEW_PREVIEW: _ALL,
    ProjectPermission.TERMINAL: _WRITERS,  # footnote 3: org may require maintainer
    ProjectPermission.MANAGE_BUDGET: _MAINTAINER,
    ProjectPermission.MANAGE_ENV_SECRETS: _MAINTAINER,
    ProjectPermission.EXPORT: _WRITERS,
    ProjectPermission.OVERRIDE_EXPORT_FINDING: _MAINTAINER,
    ProjectPermission.RELEASE_QUARANTINE: _MAINTAINER,
    ProjectPermission.MANAGE_MEMBERS: _MAINTAINER,
    ProjectPermission.UPDATE: _MAINTAINER,  # PATCH /projects/{id} is proj:maintainer (13 §2.5)
    ProjectPermission.DELETE: _MAINTAINER,
}


def org_can(role: OrgRole | None, permission: OrgPermission) -> bool:
    return role is not None and role in ORG_MATRIX[permission]


def project_can(role: ProjectRole | None, permission: ProjectPermission) -> bool:
    return role is not None and role in PROJECT_MATRIX[permission]


class TokenScope(StrEnum):
    """Personal API token scopes (09 SC-03). Each includes the ones before it."""

    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


_SCOPE_ORDER = (TokenScope.READ, TokenScope.WRITE, TokenScope.ADMIN)
_ORG_ORDER = (OrgRole.VIEWER, OrgRole.MEMBER, OrgRole.ADMIN, OrgRole.OWNER)
_PROJECT_ORDER = (ProjectRole.VIEWER, ProjectRole.EDITOR, ProjectRole.MAINTAINER)

# 13 §1.3: "read → at most viewer; write → at most editor; admin → no cap". The org-level cap for
# ``write`` is ``member``: it may create projects but not manage the organization.
ORG_ROLE_CAP: dict[TokenScope, OrgRole | None] = {
    TokenScope.READ: OrgRole.VIEWER,
    TokenScope.WRITE: OrgRole.MEMBER,
    TokenScope.ADMIN: None,
}
PROJECT_ROLE_CAP: dict[TokenScope, ProjectRole | None] = {
    TokenScope.READ: ProjectRole.VIEWER,
    TokenScope.WRITE: ProjectRole.EDITOR,
    TokenScope.ADMIN: None,
}
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def highest_scope(scopes: Iterable[str]) -> TokenScope:
    """The broadest scope in a token's list; raises ValueError for an empty or unknown list."""
    parsed = [TokenScope(s) for s in scopes]
    if not parsed:
        raise ValueError("a token needs at least one scope")
    return max(parsed, key=_SCOPE_ORDER.index)


def cap_org_role(role: OrgRole | None, scope: TokenScope | None) -> OrgRole | None:
    cap = ORG_ROLE_CAP[scope] if scope is not None else None
    if role is None or cap is None:
        return role
    return min(role, cap, key=_ORG_ORDER.index)


def cap_project_role(role: ProjectRole | None, scope: TokenScope | None) -> ProjectRole | None:
    cap = PROJECT_ROLE_CAP[scope] if scope is not None else None
    if role is None or cap is None:
        return role
    return min(role, cap, key=_PROJECT_ORDER.index)


def scope_allows_method(scope: TokenScope, method: str) -> bool:
    """A ``read`` token can only make safe requests, whatever the route would allow its role."""
    return scope is not TokenScope.READ or method.upper() in SAFE_METHODS


def effective_project_role(
    org_role: OrgRole | None,
    explicit_role: ProjectRole | None,
    visibility: Visibility,
    scope: TokenScope | None = None,
) -> ProjectRole | None:
    """13 §1.3: the role a user holds on a project, or None (respond 404, never 403).

    ``org_role`` is the uncapped membership role; an API token's ``scope`` caps the result, so an
    org admin's ``write`` token is ``editor`` on every project rather than losing visibility.
    """
    if org_role is None:
        return None
    role: ProjectRole | None
    if org_role in {OrgRole.OWNER, OrgRole.ADMIN}:
        role = ProjectRole.MAINTAINER
    elif explicit_role is not None:
        role = ProjectRole.VIEWER if org_role is OrgRole.VIEWER else explicit_role
    elif visibility is Visibility.ORGANIZATION:
        role = ProjectRole.VIEWER
    else:
        role = None
    return cap_project_role(role, scope)


def can_assign_org_role(actor: OrgRole, current: OrgRole | None, new: OrgRole | None) -> bool:
    """Admins manage roles below admin; only owners grant or revoke owner/admin (SC-07)."""
    privileged = {OrgRole.OWNER, OrgRole.ADMIN}
    if not org_can(actor, OrgPermission.MANAGE_MEMBERS):
        return False
    touches_privileged = current in privileged or new in privileged
    return not touches_privileged or org_can(actor, OrgPermission.GRANT_PRIVILEGED_ROLES)
