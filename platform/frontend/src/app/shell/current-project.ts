import { useMatch } from "react-router";

const LAST_PROJECT_KEY = "aifp.lastProject";

/** Project-scoped workspace views, in sidebar order. */
export const PROJECT_VIEWS = [
  "office",
  "agents",
  "files",
  "analysis",
  "transformation",
  "knowledge",
  "work-items",
  "architecture",
  "scope",
  "brand",
  "requirements",
  "tasks",
  "preview",
  "logs",
  "tests",
  "usage",
  "versions",
  "delivery",
] as const;

export type ProjectView = (typeof PROJECT_VIEWS)[number];

export function projectUrl(projectId: string, view?: ProjectView): string {
  const base = `/projects/${encodeURIComponent(projectId)}`;
  return view ? `${base}/${view}` : base;
}

/** The project in the URL (`/projects/:id/...`), excluding `/projects/new`. */
export function useUrlProjectId(): string | null {
  const match = useMatch("/projects/:projectId/*");
  const id = match?.params.projectId;
  return id && id !== "new" ? id : null;
}

export function readLastProject(): string | null {
  try {
    return window.localStorage.getItem(LAST_PROJECT_KEY);
  } catch {
    return null;
  }
}

export function storeLastProject(projectId: string) {
  try {
    window.localStorage.setItem(LAST_PROJECT_KEY, projectId);
  } catch {
    // navigation still works for this page view
  }
}

export function forgetLastProject(projectId: string) {
  try {
    if (window.localStorage.getItem(LAST_PROJECT_KEY) === projectId) {
      window.localStorage.removeItem(LAST_PROJECT_KEY);
    }
  } catch {
    // nothing stored
  }
}
