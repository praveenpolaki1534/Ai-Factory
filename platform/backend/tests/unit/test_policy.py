"""SC-06/SC-07 policy, table-driven from the documented matrix (09 §7.2)."""

from __future__ import annotations

import pytest

from aifp.iam.policy import (
    ORG_MATRIX,
    PROJECT_MATRIX,
    OrgPermission,
    OrgRole,
    ProjectPermission,
    ProjectRole,
    Visibility,
    can_assign_org_role,
    effective_project_role,
    org_can,
    project_can,
)

OW, A, M, V = OrgRole.OWNER, OrgRole.ADMIN, OrgRole.MEMBER, OrgRole.VIEWER
PM, PE, PV = ProjectRole.MAINTAINER, ProjectRole.EDITOR, ProjectRole.VIEWER

# Transcribed independently from 09 SC-07 (org-level table): permission -> roles with a check mark.
SC07_ORG: dict[OrgPermission, set[OrgRole]] = {
    OrgPermission.VIEW: {OW, A, M, V},
    OrgPermission.CREATE_PROJECT: {OW, A, M},
    OrgPermission.MANAGE_MEMBERS: {OW, A},
    OrgPermission.GRANT_PRIVILEGED_ROLES: {OW},
    OrgPermission.MANAGE_PROVIDERS: {OW, A},
    OrgPermission.MANAGE_ROUTING: {OW, A},
    OrgPermission.MANAGE_BUDGETS: {OW, A},
    OrgPermission.VIEW_COSTS: {OW, A},
    OrgPermission.VIEW_AUDIT: {OW, A},
    OrgPermission.MANAGE_SECURITY: {OW, A},
    OrgPermission.MANAGE_SETTINGS: {OW, A},
    OrgPermission.RESTORE_PROJECT: {OW, A},
    OrgPermission.DELETE: {OW},
}

# 09 SC-07 project-level table.
SC07_PROJECT: dict[ProjectPermission, set[ProjectRole]] = {
    ProjectPermission.VIEW: {PM, PE, PV},
    ProjectPermission.VIEW_CODE: {PM, PE, PV},
    ProjectPermission.VIEW_LOGS: {PM, PE, PV},
    ProjectPermission.VIEW_COSTS: {PM, PE, PV},
    ProjectPermission.MANAGE_SOURCES: {PM, PE},
    ProjectPermission.START_RUN: {PM, PE},
    ProjectPermission.CONTROL_RUN: {PM, PE},
    ProjectPermission.APPROVE_PLAN: {PM, PE},
    ProjectPermission.APPROVE_BUDGET_OVERRUN: {PM},
    ProjectPermission.APPROVE_DESTRUCTIVE_DB_CHANGE: {PM},
    ProjectPermission.APPROVE_UPGRADE_OR_EGRESS: {PM},
    ProjectPermission.APPROVE_DEPLOYMENT: {PM},
    ProjectPermission.EDIT_CODE: {PM, PE},
    ProjectPermission.RESTORE: {PM},
    ProjectPermission.SKIP_TASK: {PM},
    ProjectPermission.CONTROL_PREVIEW: {PM, PE},
    ProjectPermission.VIEW_PREVIEW: {PM, PE, PV},
    ProjectPermission.TERMINAL: {PM, PE},
    ProjectPermission.MANAGE_BUDGET: {PM},
    ProjectPermission.MANAGE_ENV_SECRETS: {PM},
    ProjectPermission.EXPORT: {PM, PE},
    ProjectPermission.OVERRIDE_EXPORT_FINDING: {PM},
    ProjectPermission.RELEASE_QUARANTINE: {PM},
    ProjectPermission.MANAGE_MEMBERS: {PM},
    ProjectPermission.UPDATE: {PM},
    ProjectPermission.DELETE: {PM},
}


def test_matrices_cover_every_permission() -> None:
    assert set(ORG_MATRIX) == set(OrgPermission) == set(SC07_ORG)
    assert set(PROJECT_MATRIX) == set(ProjectPermission) == set(SC07_PROJECT)


@pytest.mark.parametrize("permission", list(OrgPermission))
@pytest.mark.parametrize("role", list(OrgRole))
def test_org_matrix(permission: OrgPermission, role: OrgRole) -> None:
    assert org_can(role, permission) is (role in SC07_ORG[permission])


@pytest.mark.parametrize("permission", list(ProjectPermission))
@pytest.mark.parametrize("role", list(ProjectRole))
def test_project_matrix(permission: ProjectPermission, role: ProjectRole) -> None:
    assert project_can(role, permission) is (role in SC07_PROJECT[permission])


def test_no_role_has_no_permission() -> None:
    assert not any(org_can(None, p) for p in OrgPermission)
    assert not any(project_can(None, p) for p in ProjectPermission)


PRIVATE, ORG_VISIBLE = Visibility.PRIVATE, Visibility.ORGANIZATION


@pytest.mark.parametrize(
    ("org_role", "explicit", "visibility", "expected"),
    [
        # 13 §1.3 rule 1: org owner/admin -> maintainer on every project
        (OW, None, PRIVATE, PM),
        (A, PV, PRIVATE, PM),
        # rule 2: explicit grant, capped at viewer for org viewers
        (M, PE, PRIVATE, PE),
        (M, PM, PRIVATE, PM),
        (V, PM, PRIVATE, PV),
        (V, PE, ORG_VISIBLE, PV),
        # rule 3: organization visibility -> viewer
        (M, None, ORG_VISIBLE, PV),
        (V, None, ORG_VISIBLE, PV),
        # rule 4: no access (404)
        (M, None, PRIVATE, None),
        (V, None, PRIVATE, None),
        (None, PM, ORG_VISIBLE, None),  # not an org member at all
    ],
)
def test_effective_project_role(
    org_role: OrgRole | None,
    explicit: ProjectRole | None,
    visibility: Visibility,
    expected: ProjectRole | None,
) -> None:
    assert effective_project_role(org_role, explicit, visibility) is expected


@pytest.mark.parametrize(
    ("actor", "current", "new", "allowed"),
    [
        (OW, M, A, True),  # owner grants admin
        (OW, A, M, True),  # owner revokes admin
        (OW, M, OW, True),
        (A, M, V, True),  # admin manages roles below admin
        (A, V, M, True),
        (A, M, A, False),  # only owners grant admin
        (A, A, M, False),  # ... or revoke it
        (A, OW, M, False),
        (A, M, None, True),  # admin removes a member
        (A, A, None, False),  # but not an admin
        (M, V, M, False),  # members cannot manage members
        (V, V, None, False),
    ],
)
def test_can_assign_org_role(
    actor: OrgRole, current: OrgRole, new: OrgRole | None, allowed: bool
) -> None:
    assert can_assign_org_role(actor, current, new) is allowed
