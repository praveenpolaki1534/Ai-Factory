import { FileText, Plus, ShieldAlert, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link, useLocation, useParams } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Card, Input } from "@/components/ui/field";
import { BudgetCard } from "@/features/budgets/BudgetCard";
import { documentUrl } from "@/features/documents/queries";
import { useRefreshOn } from "@/features/execution/revisions";
import { useExecution } from "@/features/execution/store";
import { UsageCard } from "@/features/usage/UsageCard";
import { DropZone } from "@/features/projects/DocumentUploader";
import { ProjectMembersCard } from "@/features/projects/ProjectMembersCard";
import {
  type DocumentItem,
  documentTone,
  formatBytes,
  isRejected,
  type Project,
  projectKeys,
  scanSummary,
  type UploadItem,
  useDeleteDocument,
  useDocuments,
  useProject,
  useProjectList,
  useUploadDocuments,
} from "@/features/projects/queries";
import { useSession } from "@/features/session/org-context";
import { canCreateProjects } from "@/features/session/queries";
import { formatTime } from "@/lib/format";

const MAX_FILES = 20;
const RECENT_EVENTS = 8;

function ProjectStatusBadge({ status }: { status: Project["status"] }) {
  const label = status.replaceAll("_", " ");
  if (status === "completed") return <StatusBadge tone="ok" label={label} />;
  if (status === "failed") return <StatusBadge tone="fail" label={label} />;
  if (status === "paused") return <StatusBadge tone="warn" label={label} />;
  if (status === "created") return <StatusBadge tone="idle" label={label} />;
  return <StatusBadge tone="busy" label={label} />;
}

// --- list -------------------------------------------------------------------------------------

export function ProjectsPage() {
  const { org } = useSession();
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const list = useProjectList(org?.id ?? "", search);
  const items = list.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold tracking-tight">Projects</h1>
        {canCreateProjects(org?.role) ? (
          <Link to="/projects/new" className={buttonVariants()}>
            <Plus aria-hidden="true" className="size-4" /> Create New Project
          </Link>
        ) : null}
      </div>
      <form
        className="flex max-w-md gap-2"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          setSearch(q.trim());
        }}
      >
        <Input
          aria-label="Search projects"
          placeholder="Search by name"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
          }}
        />
        <Button type="submit" variant="outline">
          Search
        </Button>
      </form>
      {list.isPending ? (
        <Skeleton className="h-40" />
      ) : list.isError ? (
        <ProblemAlert error={list.error} onRetry={() => void list.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          title={search ? "No projects match this search" : "No projects yet"}
          action={
            !search && canCreateProjects(org?.role) ? (
              <Link to="/projects/new" className={buttonVariants()}>
                Create New Project
              </Link>
            ) : null
          }
        >
          {search ? null : "A project holds your requirements, documents and generated code."}
        </EmptyState>
      ) : (
        <ProjectTable projects={items} />
      )}
      {list.hasNextPage ? (
        <Button
          variant="outline"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {list.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </div>
  );
}

export function ProjectTable({ projects }: { projects: Project[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-left text-sm">
        <thead className="bg-muted/50 text-muted-foreground">
          <tr>
            <th className="px-4 py-2 font-medium">Name</th>
            <th className="px-4 py-2 font-medium">Mode</th>
            <th className="px-4 py-2 font-medium">Status</th>
            <th className="px-4 py-2 font-medium">Documents</th>
            <th className="px-4 py-2 font-medium">Your role</th>
            <th className="px-4 py-2 font-medium">Last activity</th>
          </tr>
        </thead>
        <tbody>
          {projects.map((project) => (
            <tr key={project.id} className="border-t border-border">
              <td className="px-4 py-2 font-medium">
                <Link className="underline-offset-4 hover:underline" to={`/projects/${project.id}`}>
                  {project.name}
                </Link>
              </td>
              <td className="px-4 py-2 capitalize">{project.mode}</td>
              <td className="px-4 py-2">
                <ProjectStatusBadge status={project.status} />
              </td>
              <td className="px-4 py-2">{project.stats.documents}</td>
              <td className="px-4 py-2 capitalize">{project.my_role}</td>
              <td className="px-4 py-2 text-muted-foreground">
                {new Date(project.last_activity_at).toLocaleString()}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// --- new project ------------------------------------------------------------------------------

/** Project creation workspace: three modes, real API steps (02 §8.2). */
export { CreateProjectPage as NewProjectPage } from "@/features/projects/creation/CreateProjectPage";

// --- project detail ---------------------------------------------------------------------------

function initialUploads(state: unknown): UploadItem[] {
  if (typeof state === "object" && state !== null && "uploads" in state) {
    const uploads = state.uploads;
    if (Array.isArray(uploads)) return uploads as UploadItem[];
  }
  return [];
}

export function ProjectPage() {
  const { projectId = "" } = useParams();
  // Keyed so switching projects starts a fresh view and a fresh event stream.
  return <ProjectView key={projectId} projectId={projectId} />;
}

function ProjectView({ projectId }: { projectId: string }) {
  const location = useLocation();
  const project = useProject(projectId);
  const documents = useDocuments(projectId);
  const upload = useUploadDocuments(projectId);
  const remove = useDeleteDocument(projectId);
  const [results, setResults] = useState<UploadItem[]>(() => initialUploads(location.state));
  // The workspace's single event stream: uploads, ingestion and releases refresh the list.
  useRefreshOn("documents", projectKeys.documents(projectId));

  if (project.isPending) return <Skeleton className="h-48" />;
  if (project.isError)
    return <ProblemAlert error={project.error} onRetry={() => void project.refetch()} />;
  const p = project.data;
  const canWrite = p.my_role === "maintainer" || p.my_role === "editor";
  const rejected = results.filter(isRejected);

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{p.name}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <ProjectStatusBadge status={p.status} /> <span className="capitalize">{p.mode}</span> ·{" "}
            <span className="capitalize">{p.visibility}</span> · you are{" "}
            <span className="capitalize">{p.my_role}</span>
          </p>
        </div>
      </header>

      {p.description ? (
        <Card>
          <h2 className="mb-2 text-sm font-medium text-muted-foreground">Requirements prompt</h2>
          <p className="text-sm whitespace-pre-wrap">{p.description}</p>
        </Card>
      ) : null}

      <BudgetCard projectId={p.id} canEdit={p.my_role === "maintainer"} />
      <UsageCard projectId={p.id} />

      <Card className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Documents</h2>
          <span className="text-sm text-muted-foreground">
            {documents.data
              ? `${String(documents.data.items.length)} ${documents.data.items.length === 1 ? "file" : "files"}`
              : ""}
          </span>
        </div>
        {canWrite ? (
          <DropZone
            disabled={upload.isPending}
            onFiles={(files) => {
              upload.mutate(files.slice(0, MAX_FILES), {
                onSuccess: (items) => {
                  setResults(items);
                },
              });
            }}
          />
        ) : null}
        {upload.isPending ? <StatusBadge tone="busy" label="Uploading…" /> : null}
        {upload.error ? <ProblemAlert error={upload.error} /> : null}
        {rejected.length ? (
          <div
            role="alert"
            className="space-y-1 rounded-md border border-destructive/40 p-3 text-sm"
          >
            <p className="font-medium text-destructive">
              {rejected.length} file{rejected.length === 1 ? " was" : "s were"} rejected
            </p>
            <ul className="list-inside list-disc">
              {rejected.map((item, index) => (
                <li key={`${item.filename}-${String(index)}`}>
                  {item.filename}: {describeRejection(item.error)}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {documents.isPending ? (
          <Skeleton className="h-24" />
        ) : documents.isError ? (
          <ProblemAlert error={documents.error} onRetry={() => void documents.refetch()} />
        ) : documents.data.items.length === 0 ? (
          <EmptyState title="No documents yet">
            Upload a PRD, specs, API definitions or screenshots for the factory to work from.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-border rounded-md border border-border text-sm">
            {documents.data.items.map((doc) => {
              const tone = documentTone(doc.status, doc.metadata);
              return (
                <li key={doc.id} className="flex flex-wrap items-center gap-3 px-3 py-2">
                  <FileText aria-hidden="true" className="size-4 text-muted-foreground" />
                  <Link
                    to={documentUrl(projectId, doc.id)}
                    className="min-w-40 flex-1 truncate font-medium underline-offset-4 hover:underline"
                  >
                    {doc.filename}
                  </Link>
                  <span className="text-muted-foreground">{doc.doc_kind}</span>
                  <span className="text-muted-foreground">{formatBytes(doc.size_bytes)}</span>
                  <ScanFlag doc={doc} />
                  <StatusBadge tone={tone.tone} label={tone.label} />
                  {canWrite ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Delete ${doc.filename}`}
                      disabled={remove.isPending}
                      onClick={() => {
                        remove.mutate(doc.id);
                      }}
                    >
                      <Trash2 aria-hidden="true" className="size-4" />
                    </Button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
        {remove.error ? <ProblemAlert error={remove.error} /> : null}
      </Card>

      <ProjectMembersCard projectId={p.id} canManage={p.my_role === "maintainer"} />
      <RecentActivity projectId={p.id} />
    </div>
  );
}

/** Injection-scan flag on a document row; the document page lists the findings. */
function ScanFlag({ doc }: { doc: DocumentItem }) {
  const scan = scanSummary(doc.injection_scan);
  if (!scan || scan.verdict === "clean") return null;
  const critical = scan.verdict === "critical";
  const label = critical
    ? `${String(scan.criticalChunks)} quarantined at scan`
    : `${String(scan.warningChunks)} with warnings`;
  return (
    <span
      className={
        critical
          ? "inline-flex items-center gap-1 text-xs font-medium text-destructive"
          : "inline-flex items-center gap-1 text-xs font-medium text-warning"
      }
      title="Prompt-injection scan: open the document to review the findings"
    >
      <ShieldAlert aria-hidden="true" className="size-3.5" />
      {label}
    </span>
  );
}

/** The latest entries of the run's timeline, from the workspace's event stream. */
function RecentActivity({ projectId }: { projectId: string }) {
  const timeline = useExecution((s) => s.timeline);
  const recent = timeline.slice(-RECENT_EVENTS).reverse();
  return (
    <Card className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Recent activity</h2>
        <Link to={projectUrl(projectId, "office")} className="text-sm text-accent hover:underline">
          Open the office
        </Link>
      </div>
      {recent.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Nothing yet. Uploads, ingestion, runs, tasks and gates appear here as they happen.
        </p>
      ) : (
        <ol className="space-y-1 text-sm" aria-live="polite">
          {recent.map((entry) => (
            <li key={entry.id} className="flex gap-3">
              <time
                className="tabular shrink-0 whitespace-nowrap text-muted-foreground"
                dateTime={entry.ts}
              >
                {formatTime(entry.ts)}
              </time>
              <span className="min-w-0 flex-1 truncate">{entry.text}</span>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function describeRejection(error: Record<string, unknown>): string {
  const detail = error.detail ?? error.message ?? error.code;
  return typeof detail === "string" ? detail : "rejected by the upload checks";
}
