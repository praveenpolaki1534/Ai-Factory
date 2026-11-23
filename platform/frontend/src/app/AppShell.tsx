import { type ReactNode, useEffect, useMemo, useState } from "react";
import { Navigate, Outlet, useLocation, useMatch } from "react-router";

import {
  forgetLastProject,
  readLastProject,
  storeLastProject,
  useUrlProjectId,
} from "@/app/shell/current-project";
import { CommandPalette } from "@/app/shell/CommandPalette";
import { Sidebar } from "@/app/shell/Sidebar";
import { TopBar } from "@/app/shell/TopBar";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Toaster } from "@/components/toast";
import { ExecutionProvider } from "@/features/execution/ExecutionProvider";
import { useProject } from "@/features/projects/queries";
import {
  pickOrg,
  SessionContext,
  type SessionContextValue,
  storedOrgId,
  storeOrgId,
} from "@/features/session/org-context";
import { canCreateProjects, type Me, useMe } from "@/features/session/queries";
import { VerifyBanner } from "@/features/session/VerifyBanner";
import { useMediaQuery } from "@/lib/media";
import { cn } from "@/lib/utils";

export { ThemeSwitch } from "@/app/shell/TopBar";

const COLLAPSED_KEY = "aifp.sidebar.collapsed";

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSED_KEY) === "1";
  } catch {
    return false;
  }
}

/** Signed-in layout: navigation rail, top bar with run controls, page outlet (10 E1.8). */
export function AppShell() {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) {
    return (
      <div className="p-8">
        <Skeleton className="h-10 w-64" />
      </div>
    );
  }
  if (me.isError) {
    return (
      <div className="p-8">
        <ProblemAlert error={me.error} onRetry={() => void me.refetch()} />
      </div>
    );
  }
  if (!me.data) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <SignedIn me={me.data} />;
}

function SignedIn({ me }: { me: Me }) {
  const [orgId, setOrgId] = useState<string | null>(storedOrgId);
  const org = pickOrg(me, orgId);
  const session = useMemo<SessionContextValue>(
    () => ({
      me,
      org,
      selectOrg: (id) => {
        storeOrgId(id);
        setOrgId(id);
      },
    }),
    [me, org],
  );
  const urlProject = useUrlProjectId();
  useEffect(() => {
    if (urlProject) storeLastProject(urlProject);
  }, [urlProject]);

  // Workspace views (office, files, preview, …) are full-bleed; other pages are padded.
  const workspaceView = useMatch("/projects/:projectId/:view");
  const fullBleed = workspaceView !== null && workspaceView.params.projectId !== "new";
  const location = useLocation();

  const shell = (
    <Layout
      projectId={urlProject}
      fullBleed={fullBleed}
      canCreate={canCreateProjects(org?.role)}
      me={me}
    >
      <ErrorBoundary area="This page" resetKey={location.pathname}>
        <Outlet />
      </ErrorBoundary>
    </Layout>
  );

  return (
    <SessionContext.Provider value={session}>
      {urlProject ? (
        <ExecutionProvider key={urlProject} projectId={urlProject}>
          {shell}
        </ExecutionProvider>
      ) : (
        shell
      )}
      <Toaster />
    </SessionContext.Provider>
  );
}

interface LayoutProps {
  projectId: string | null;
  fullBleed: boolean;
  canCreate: boolean;
  me: Me;
  children: ReactNode;
}

function Layout({ projectId, fullBleed, canCreate, me, children }: LayoutProps) {
  const [collapsed, setCollapsed] = useState(readCollapsed);
  const [drawer, setDrawer] = useState(false);
  // Tablets (768-1023px) keep the icon rail so pages get the width; its expand button opens the
  // full navigation as a drawer instead of pushing the page aside.
  const tablet = useMediaQuery("(min-width: 768px) and (max-width: 1023px)");
  const sidebarProjectId = projectId ?? readLastProject();
  const sidebarProject = useProject(sidebarProjectId ?? "", sidebarProjectId !== null);
  useEffect(() => {
    if (sidebarProjectId && sidebarProject.isError) forgetLastProject(sidebarProjectId);
  }, [sidebarProjectId, sidebarProject.isError]);
  const knownProject = sidebarProject.data ? sidebarProjectId : projectId;

  const sidebarProps = {
    projectId: knownProject,
    projectName: sidebarProject.data?.name ?? null,
    canCreate,
  };

  return (
    <div className="flex h-dvh overflow-hidden">
      <CommandPalette {...sidebarProps} />
      <div className="hidden md:block">
        <Sidebar
          {...sidebarProps}
          collapsed={collapsed || tablet}
          onToggleCollapsed={() => {
            if (tablet) {
              setDrawer(true);
              return;
            }
            setCollapsed((value) => {
              try {
                window.localStorage.setItem(COLLAPSED_KEY, value ? "0" : "1");
              } catch {
                // preference applies for this page view
              }
              return !value;
            });
          }}
        />
      </div>
      {drawer ? (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <Sidebar
            {...sidebarProps}
            collapsed={false}
            onToggleCollapsed={() => undefined}
            drawer
            onClose={() => {
              setDrawer(false);
            }}
          />
          <button
            type="button"
            aria-label="Close navigation"
            className="flex-1 bg-black/40"
            onClick={() => {
              setDrawer(false);
            }}
          />
        </div>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar
          projectId={projectId}
          onOpenNavigation={() => {
            setDrawer(true);
          }}
        />
        <VerifyBanner me={me} />
        <main
          className={cn(
            // `relative`: screen-reader-only (absolute) elements stay inside the scroll area instead of
            // stretching the document.
            "relative min-h-0 flex-1",
            fullBleed ? "flex flex-col overflow-hidden" : "overflow-y-auto px-4 py-6 md:px-8",
          )}
        >
          {children}
        </main>
      </div>
    </div>
  );
}
