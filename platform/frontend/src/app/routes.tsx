import type { ComponentType } from "react";
import type { RouteObject } from "react-router";

import { AppShell } from "@/app/AppShell";
import { NotFound } from "@/app/NotFound";
import { DashboardPage } from "@/features/dashboard/DashboardPage";
import { MembersPage } from "@/features/members/MembersPage";
import { ModelsPage } from "@/features/models/ModelsPage";
import { NewProjectPage, ProjectPage, ProjectsPage } from "@/features/projects/ProjectPages";
import { ProvidersPage } from "@/features/providers/ProvidersPage";
import {
  ForgotPasswordPage,
  InvitePage,
  ResetPasswordPage,
  VerifyEmailPage,
} from "@/features/session/AccountPages";
import { LoginPage, RegisterPage } from "@/features/session/AuthPages";
import { SettingsLayout } from "@/features/settings/SettingsLayout";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { TokensPage } from "@/features/tokens/TokensPage";
import { ProjectWorkspace } from "@/features/workspace/ProjectWorkspace";

/**
 * Workspace pages load on demand (their own chunks), so signing in and the dashboard do not
 * download the office, the editor or the charts.
 */
function page<M extends Record<string, unknown>>(load: () => Promise<M>, name: keyof M & string) {
  return async () => {
    const module = await load();
    return { Component: module[name] as ComponentType };
  };
}

export const routes: RouteObject[] = [
  { path: "/login", element: <LoginPage /> },
  { path: "/register", element: <RegisterPage /> },
  { path: "/forgot-password", element: <ForgotPasswordPage /> },
  { path: "/reset-password", element: <ResetPasswordPage /> },
  { path: "/verify-email", element: <VerifyEmailPage /> },
  { path: "/invite", element: <InvitePage /> },
  // The popup a plugin's sign-in comes back to: no app shell, it closes itself.
  {
    path: "/settings/plugins/oauth",
    lazy: page(() => import("@/features/plugins/SignInReturn"), "SignInReturn"),
  },
  // Isolated, clearly labelled simulated replay; never mixed with project data.
  {
    path: "/demo/office",
    lazy: page(() => import("@/features/demo/DemoOfficePage"), "DemoOfficePage"),
  },
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: "projects", element: <ProjectsPage /> },
      { path: "projects/new", element: <NewProjectPage /> },
      {
        path: "projects/:projectId",
        element: <ProjectWorkspace />,
        children: [
          { index: true, element: <ProjectPage /> },
          {
            path: "office",
            lazy: page(() => import("@/features/office/OfficePage"), "OfficePage"),
          },
          {
            path: "agents",
            lazy: page(() => import("@/features/agents/AgentWorkforcePage"), "AgentWorkforcePage"),
          },
          { path: "files", lazy: page(() => import("@/features/files/FilesPage"), "FilesPage") },
          {
            path: "analysis",
            lazy: page(() => import("@/features/analysis/AnalysisPage"), "AnalysisPage"),
          },
          {
            path: "transformation",
            lazy: page(
              () => import("@/features/transformation/TransformationPage"),
              "TransformationPage",
            ),
          },
          {
            path: "knowledge",
            lazy: page(() => import("@/features/knowledge/KnowledgePage"), "KnowledgePage"),
          },
          {
            path: "work-items",
            lazy: page(() => import("@/features/integrations/WorkItemsPage"), "WorkItemsPage"),
          },
          {
            path: "architecture",
            lazy: page(
              () => import("@/features/architecture/ArchitecturePage"),
              "ArchitecturePage",
            ),
          },
          {
            path: "scope",
            lazy: page(() => import("@/features/scope/ScopePage"), "ScopePage"),
          },
          {
            path: "brand",
            lazy: page(() => import("@/features/brand/BrandPage"), "BrandPage"),
          },
          {
            path: "requirements",
            lazy: page(
              () => import("@/features/requirements/RequirementsPage"),
              "RequirementsPage",
            ),
          },
          {
            path: "tasks",
            lazy: page(() => import("@/features/tasks/TaskManagerPage"), "TaskManagerPage"),
          },
          {
            path: "preview",
            lazy: page(() => import("@/features/preview/PreviewPage"), "PreviewPage"),
          },
          { path: "logs", lazy: page(() => import("@/features/logs/LogsPage"), "LogsPage") },
          {
            path: "tests",
            lazy: page(() => import("@/features/testing/TestingPage"), "TestingPage"),
          },
          {
            path: "usage",
            lazy: page(
              () => import("@/features/analytics/ProjectAnalyticsPage"),
              "ProjectAnalyticsPage",
            ),
          },
          {
            path: "versions",
            lazy: page(() => import("@/features/versions/VersionsPage"), "VersionsPage"),
          },
          {
            path: "delivery",
            lazy: page(() => import("@/features/delivery/DeliveryPage"), "DeliveryPage"),
          },
          {
            path: "documents/:documentId",
            lazy: page(() => import("@/features/documents/DocumentPage"), "DocumentPage"),
          },
        ],
      },
      {
        path: "analytics",
        lazy: page(() => import("@/features/analytics/OrgAnalyticsPage"), "OrgAnalyticsPage"),
      },
      {
        path: "settings",
        element: <SettingsLayout />,
        children: [
          { index: true, element: <SettingsPage /> },
          { path: "providers", element: <ProvidersPage /> },
          { path: "models", element: <ModelsPage /> },
          { path: "members", element: <MembersPage /> },
          { path: "tokens", element: <TokensPage /> },
          {
            path: "integrations",
            lazy: page(
              () => import("@/features/integrations/IntegrationsPage"),
              "IntegrationsPage",
            ),
          },
          {
            path: "integrations/trello",
            lazy: page(
              () => import("@/features/integrations/TrelloReturnPage"),
              "TrelloReturnPage",
            ),
          },
          {
            path: "routing",
            lazy: page(() => import("@/features/routing/RoutingPage"), "RoutingPage"),
          },
          {
            path: "budget",
            lazy: page(() => import("@/features/budgets/OrgBudgetPage"), "OrgBudgetPage"),
          },
          {
            path: "playbooks",
            lazy: page(() => import("@/features/playbooks/PlaybooksPage"), "PlaybooksPage"),
          },
          {
            path: "plugins",
            lazy: page(() => import("@/features/plugins/PluginsPage"), "PluginsPage"),
          },
          {
            path: "account",
            lazy: page(() => import("@/features/account/AccountPage"), "AccountPage"),
          },
        ],
      },
      {
        path: "admin/routing",
        lazy: page(() => import("@/features/routing/PlatformRoutingPage"), "PlatformRoutingPage"),
      },
      {
        path: "admin/integrity",
        lazy: page(() => import("@/features/admin/IntegrityPage"), "IntegrityPage"),
      },
      {
        path: "admin/organizations",
        lazy: page(() => import("@/features/admin/DeletedOrgsPage"), "DeletedOrgsPage"),
      },
      { path: "*", element: <NotFound /> },
    ],
  },
  { path: "*", element: <NotFound /> },
];
