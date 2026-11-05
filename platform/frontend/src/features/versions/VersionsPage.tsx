import { useQueryClient } from "@tanstack/react-query";
import {
  Download,
  GitCommitHorizontal,
  GitCompare,
  History,
  Package,
  RotateCcw,
  Save,
} from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import type { Commit, Version } from "@/api/contract";
import { ApiProblem } from "@/api/http";
import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select, Textarea } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import { humanize, roleInfo } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { useProject } from "@/features/projects/queries";
import {
  exportDownloadUrl,
  type ExportOptions,
  isExportPending,
  useCommits,
  useCompareVersions,
  useCreateCheckpoint,
  useCreateExport,
  useExports,
  useRestoreVersion,
  useVersions,
  VERSION_OPS,
  versionKeys,
} from "@/features/versions/queries";
import { blockedPaths, type ExportJobDetail, parseCommitMessage } from "@/features/versions/types";
import { formatBytes } from "@/features/projects/queries";
import { formatDateTime, formatRelative, shortId } from "@/lib/format";

/** Checkpoints, commit history, compare/restore and source ZIP export (FR-UI-06, FR-UI-08). */
export function VersionsPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);
  const role = project.data?.my_role ?? null;
  const canEdit = role === "editor" || role === "maintainer";
  const canRestore = role === "maintainer";

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 md:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <header>
          <h1 className="text-2xl font-bold tracking-tight">Version history</h1>
          <p className="text-sm text-muted-foreground">
            Checkpoints and commits of the generated code, and the ZIP of the finished application.
          </p>
        </header>
        <ExportSection projectId={projectId} canEdit={canEdit} />
        <div className="grid gap-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <CheckpointsSection projectId={projectId} canEdit={canEdit} canRestore={canRestore} />
          <CommitsSection projectId={projectId} />
        </div>
      </div>
    </div>
  );
}

function SectionTitle({
  icon,
  children,
  aside,
}: {
  icon: ReactNode;
  children: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="flex items-center gap-2 text-lg font-semibold">
        {icon}
        {children}
      </h2>
      {aside}
    </div>
  );
}

// ---------------------------------------------------------------- export

function exportTone(status: string): { tone: Tone; label: string } {
  if (isExportPending(status)) return { tone: "busy", label: humanize(status) };
  switch (status) {
    case "succeeded":
    case "completed":
      return { tone: "ok", label: "Ready" };
    case "failed":
      return { tone: "fail", label: "Failed" };
    case "expired":
      return { tone: "idle", label: "Expired" };
    default:
      return { tone: "idle", label: humanize(status) };
  }
}

function isDownloadable(job: ExportJobDetail): boolean {
  if (job.status !== "succeeded" && job.status !== "completed") return false;
  return !job.download_expires_at || Date.parse(job.download_expires_at) > Date.now();
}

function ExportSection({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const client = useQueryClient();
  const exports = useExports(projectId);
  const create = useCreateExport(projectId);
  const [options, setOptions] = useState<ExportOptions>({
    includeContext: true,
    includeReports: true,
    includeTests: true,
  });

  // export.status_changed on the live stream → reload the job list.
  const lastExportEvent = useExecution((s) => {
    for (let i = s.timeline.length - 1; i >= 0; i -= 1) {
      const entry = s.timeline[i];
      if (entry?.type === "export.status_changed") return entry.id;
    }
    return null;
  });
  useEffect(() => {
    if (lastExportEvent)
      void client.invalidateQueries({ queryKey: versionKeys.exports(projectId) });
  }, [client, lastExportEvent, projectId]);

  const missingList = exports.served === "missing";
  const missingCreate = create.served === "missing";

  return (
    <Card className="space-y-4" aria-labelledby="export-title">
      <SectionTitle icon={<Package aria-hidden="true" className="size-5 text-accent" />}>
        <span id="export-title">Download the application</span>
      </SectionTitle>
      {missingList && missingCreate ? (
        <WaitingOnBackend
          operation={VERSION_OPS.createExport}
          feature="Source ZIP export"
          phase="P4"
        />
      ) : (
        <>
          <form
            className="flex flex-wrap items-end gap-x-6 gap-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              create.mutation.mutate(options, {
                onSuccess: () => {
                  toast.ok(
                    "Export started",
                    "The ZIP is built from a fresh checkpoint and scanned for secrets.",
                  );
                },
                onError: (error) => {
                  toast.error("Could not start the export", error);
                },
              });
            }}
          >
            <fieldset className="space-y-1.5 text-sm">
              <legend className="mb-1.5 font-medium">Include in the ZIP</legend>
              {(
                [
                  ["includeContext", "AI Factory context (.ai-factory specs and plans)"],
                  ["includeReports", "Quality and test reports"],
                  ["includeTests", "Test suites"],
                ] as const
              ).map(([key, label]) => (
                <label key={key} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={options[key]}
                    disabled={!canEdit || missingCreate}
                    onChange={(e) => {
                      setOptions((o) => ({ ...o, [key]: e.target.checked }));
                    }}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
            <div className="space-y-1">
              <Button
                type="submit"
                disabled={!canEdit || missingCreate || create.mutation.isPending}
                className="bg-accent text-accent-foreground hover:bg-accent/90"
                title={
                  !canEdit
                    ? "Only project editors and maintainers can export"
                    : missingCreate
                      ? `Waiting on backend: ${VERSION_OPS.createExport}`
                      : undefined
                }
              >
                <Package aria-hidden="true" className="size-4" /> Create ZIP export
              </Button>
              {missingCreate ? (
                <p className="text-xs text-muted-foreground">Creating exports arrives in P4.</p>
              ) : !canEdit ? (
                <p className="text-xs text-muted-foreground">
                  Only editors and maintainers can create exports.
                </p>
              ) : null}
            </div>
          </form>

          {missingList ? (
            <WaitingOnBackend
              compact
              operation={VERSION_OPS.exports}
              feature="The export list"
              phase="P4"
            />
          ) : exports.query.isPending ? (
            <Skeleton className="h-16" />
          ) : exports.query.isError ? (
            <ProblemAlert
              error={exports.query.error}
              onRetry={() => void exports.query.refetch()}
            />
          ) : exports.query.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No exports yet. Create one when the quality gates pass.
            </p>
          ) : (
            <ul
              aria-label="Exports"
              className="divide-y divide-border rounded-md border border-border"
            >
              {exports.query.data.map((job) => (
                <ExportRow key={job.id} projectId={projectId} job={job} />
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  );
}

function ExportRow({ projectId, job }: { projectId: string; job: ExportJobDetail }) {
  const status = exportTone(job.status);
  const blocked = job.error?.code === "export_blocked_secrets";
  const paths = blocked ? blockedPaths(job) : [];
  return (
    <li className="space-y-2 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge tone={status.tone} label={status.label} />
        <span className="font-medium">
          {job.kind === "source_zip" ? "Source ZIP" : humanize(job.kind)}
        </span>
        <span className="text-muted-foreground">{formatDateTime(job.created_at)}</span>
        {job.size_bytes !== null ? (
          <span className="tabular text-muted-foreground">{formatBytes(job.size_bytes)}</span>
        ) : null}
        {job.sha256 ? (
          <span className="font-mono text-xs text-muted-foreground" title={`SHA-256 ${job.sha256}`}>
            sha256 {job.sha256.slice(0, 12)}
          </span>
        ) : null}
        <span className="ml-auto">
          {isDownloadable(job) ? (
            <a
              href={exportDownloadUrl(projectId, job.id)}
              className="inline-flex items-center gap-2 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
            >
              <Download aria-hidden="true" className="size-4" /> Download ZIP
            </a>
          ) : job.status === "succeeded" || job.status === "completed" ? (
            <span className="text-xs text-muted-foreground">Link expired; create a new export</span>
          ) : null}
        </span>
      </div>
      {job.download_expires_at && isDownloadable(job) ? (
        <p className="text-xs text-muted-foreground">
          Download link valid until {formatDateTime(job.download_expires_at)}.
        </p>
      ) : null}
      {blocked ? (
        <div role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 p-3">
          <p className="font-medium text-destructive">Export blocked: possible secrets found</p>
          <p className="mt-1 text-muted-foreground">
            Remove or move these values to environment variables, then export again.
          </p>
          {paths.length > 0 ? (
            <ul className="mt-2 space-y-0.5 font-mono text-xs">
              {paths.map((path) => (
                <li key={path}>
                  <Link
                    to={`${projectUrl(projectId, "files")}?open=${encodeURIComponent(path)}`}
                    className="text-accent hover:underline"
                  >
                    {path}
                  </Link>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : job.status === "failed" ? (
        <p className="text-destructive">
          {job.error?.message ?? job.error?.detail ?? job.error?.code ?? "The export failed."}
        </p>
      ) : null}
      {job.excluded_paths && job.excluded_paths.length > 0 ? (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">
            {job.excluded_paths.length} paths left out of the ZIP
          </summary>
          <ul className="mt-1 font-mono">
            {job.excluded_paths.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </li>
  );
}

// ---------------------------------------------------------------- checkpoints

function CheckpointsSection({
  projectId,
  canEdit,
  canRestore,
}: {
  projectId: string;
  canEdit: boolean;
  canRestore: boolean;
}) {
  const versions = useVersions(projectId);
  const [pair, setPair] = useState<{ from: string; to: string } | null>(null);

  return (
    <Card className="space-y-4" aria-labelledby="checkpoints-title">
      <SectionTitle icon={<History aria-hidden="true" className="size-5 text-accent" />}>
        <span id="checkpoints-title">Checkpoints</span>
      </SectionTitle>
      {versions.served === "missing" ? (
        <WaitingOnBackend operation={VERSION_OPS.list} feature="Checkpoints" phase="P3" />
      ) : (
        <>
          <CreateCheckpoint projectId={projectId} canEdit={canEdit} />
          {versions.query.isPending ? (
            <Skeleton className="h-24" />
          ) : versions.query.isError ? (
            <ProblemAlert
              error={versions.query.error}
              onRetry={() => void versions.query.refetch()}
            />
          ) : versions.query.data.length === 0 ? (
            <EmptyState title="No checkpoints yet">
              The factory creates a checkpoint after every integration step. You can also create one
              yourself.
            </EmptyState>
          ) : (
            <>
              <CompareForm versions={versions.query.data} onCompare={setPair} />
              {pair ? (
                <CompareResult
                  projectId={projectId}
                  pair={pair}
                  onClose={() => {
                    setPair(null);
                  }}
                />
              ) : null}
              <ul
                aria-label="Checkpoints"
                className="divide-y divide-border rounded-md border border-border"
              >
                {versions.query.data.map((version) => (
                  <VersionRow
                    key={version.id}
                    projectId={projectId}
                    version={version}
                    canRestore={canRestore}
                  />
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </Card>
  );
}

function CreateCheckpoint({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const create = useCreateCheckpoint(projectId);
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  if (!canEdit) return null;
  if (create.served === "missing") {
    return (
      <WaitingOnBackend
        compact
        operation={VERSION_OPS.create}
        feature="Manual checkpoints"
        phase="P3"
      />
    );
  }
  return (
    <details className="rounded-md border border-border px-4 py-3 text-sm">
      <summary className="cursor-pointer font-medium">Create a checkpoint</summary>
      <form
        className="mt-3 space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          setError(null);
          create.mutation.mutate(
            { label: label.trim(), description: description.trim() ? description.trim() : null },
            {
              onSuccess: (version) => {
                toast.ok(`Checkpoint v${String(version.version_no)} created`);
                setLabel("");
                setDescription("");
              },
              onError: (err) => {
                if (err instanceof ApiProblem && err.code === "run_already_active") {
                  setError(
                    "A run is writing to this project. Wait for it to finish or pause it, then create the checkpoint.",
                  );
                } else {
                  setError(
                    err instanceof ApiProblem
                      ? (err.problem?.detail ?? err.message)
                      : "The checkpoint was not created.",
                  );
                }
              },
            },
          );
        }}
      >
        <Field label="Label">
          {(props) => (
            <Input
              {...props}
              required
              maxLength={120}
              value={label}
              onChange={(e) => {
                setLabel(e.target.value);
              }}
              placeholder="Before payment integration"
            />
          )}
        </Field>
        <Field label="Description (optional)">
          {(props) => (
            <Textarea
              {...props}
              className="min-h-16"
              maxLength={2000}
              value={description}
              onChange={(e) => {
                setDescription(e.target.value);
              }}
            />
          )}
        </Field>
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
        <Button type="submit" size="sm" disabled={create.mutation.isPending || !label.trim()}>
          <Save aria-hidden="true" className="size-4" /> Create checkpoint
        </Button>
      </form>
    </details>
  );
}

function versionRef(version: Version): string {
  return `v${String(version.version_no)}`;
}

function CompareForm({
  versions,
  onCompare,
}: {
  versions: Version[];
  onCompare: (pair: { from: string; to: string }) => void;
}) {
  const refs = [
    { value: "baseline", label: "baseline" },
    ...versions.map((v) => ({
      value: versionRef(v),
      label: `${versionRef(v)}${v.label ? ` ${v.label}` : ""}`,
    })),
    { value: "head", label: "head (current)" },
  ];
  const [from, setFrom] = useState(versions[1] ? versionRef(versions[1]) : "baseline");
  const [to, setTo] = useState(versions[0] ? versionRef(versions[0]) : "head");
  return (
    <form
      className="flex flex-wrap items-end gap-3 text-sm"
      onSubmit={(event) => {
        event.preventDefault();
        onCompare({ from, to });
      }}
    >
      <label className="space-y-1">
        <span className="block font-medium">From</span>
        <Select
          value={from}
          onChange={(e) => {
            setFrom(e.target.value);
          }}
          className="w-44"
        >
          {refs.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </Select>
      </label>
      <label className="space-y-1">
        <span className="block font-medium">To</span>
        <Select
          value={to}
          onChange={(e) => {
            setTo(e.target.value);
          }}
          className="w-44"
        >
          {refs.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </Select>
      </label>
      <Button type="submit" variant="outline" size="sm" disabled={from === to}>
        <GitCompare aria-hidden="true" className="size-4" /> Compare
      </Button>
    </form>
  );
}

function CompareResult({
  projectId,
  pair,
  onClose,
}: {
  projectId: string;
  pair: { from: string; to: string };
  onClose: () => void;
}) {
  const compare = useCompareVersions(projectId, pair);
  if (compare.served === "missing") {
    return (
      <WaitingOnBackend
        compact
        operation={VERSION_OPS.compare}
        feature="Comparing checkpoints"
        phase="P9"
      />
    );
  }
  return (
    <section
      aria-label={`Changes from ${pair.from} to ${pair.to}`}
      className="space-y-2 rounded-md border border-border p-3 text-sm"
    >
      <div className="flex items-center gap-3">
        <p className="font-medium">
          {pair.from} → {pair.to}
        </p>
        {compare.query.data ? (
          <p className="tabular text-muted-foreground">
            {compare.query.data.stats.files_changed} files,{" "}
            <span className="text-success">+{compare.query.data.stats.insertions}</span>{" "}
            <span className="text-destructive">−{compare.query.data.stats.deletions}</span>
          </p>
        ) : null}
        <Button variant="ghost" size="sm" className="ml-auto" onClick={onClose}>
          Close
        </Button>
      </div>
      {compare.query.isPending ? (
        <Skeleton className="h-12" />
      ) : compare.query.isError ? (
        <ProblemAlert error={compare.query.error} onRetry={() => void compare.query.refetch()} />
      ) : compare.query.data.files.length === 0 ? (
        <p className="text-muted-foreground">No differences.</p>
      ) : (
        <ul className="max-h-64 space-y-0.5 overflow-y-auto font-mono text-xs">
          {compare.query.data.files.map((file) => (
            <li key={file.path} className="flex gap-2">
              <span className="w-16 shrink-0 text-muted-foreground">{file.status}</span>
              <Link
                to={`${projectUrl(projectId, "files")}?open=${encodeURIComponent(file.path)}&ref=${encodeURIComponent(pair.to)}&compare=${encodeURIComponent(pair.from)}`}
                className="truncate text-accent hover:underline"
              >
                {file.path}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function VersionRow({
  projectId,
  version,
  canRestore,
}: {
  projectId: string;
  version: Version;
  canRestore: boolean;
}) {
  const restore = useRestoreVersion(projectId);
  const ref = versionRef(version);
  return (
    <li className="flex flex-wrap items-start gap-3 px-4 py-3 text-sm">
      <span className="tabular w-12 shrink-0 font-semibold">{ref}</span>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{version.label ?? humanize(version.kind)}</span>
          <span className="rounded-full border border-border px-2 py-0.5 text-xs text-muted-foreground">
            {humanize(version.kind)}
          </span>
        </p>
        {version.description ? (
          <p className="mt-0.5 text-muted-foreground">{version.description}</p>
        ) : null}
        <p className="mt-1 flex flex-wrap gap-x-4 text-xs text-muted-foreground">
          <span className="font-mono" title={version.commit_sha}>
            {version.commit_sha.slice(0, 10)}
          </span>
          <span>{formatDateTime(version.created_at)}</span>
          <Link
            to={`${projectUrl(projectId, "files")}?ref=${encodeURIComponent(ref)}`}
            className="text-accent hover:underline"
          >
            Browse files
          </Link>
        </p>
      </div>
      {canRestore && version.kind !== "baseline" ? (
        restore.served === "missing" ? (
          <span
            className="text-xs text-muted-foreground"
            title={`Waiting on backend: ${VERSION_OPS.restore}`}
          >
            Restore arrives in P9
          </span>
        ) : (
          <Popover
            label={`Restore ${ref}`}
            trigger={(props) => (
              <Button {...props} variant="outline" size="sm" disabled={restore.mutation.isPending}>
                <RotateCcw aria-hidden="true" className="size-4" /> Restore
              </Button>
            )}
          >
            {(close) => (
              <div className="space-y-3 p-4 text-sm">
                <p className="font-medium">Restore {ref}?</p>
                <p className="text-muted-foreground">
                  A pre-restore checkpoint of the current head is created first. Then a new commit
                  on main makes the code match {ref}. History is never rewritten, and no run may be
                  active.
                </p>
                <div className="flex justify-end gap-2">
                  <Button variant="ghost" size="sm" onClick={close}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => {
                      close();
                      restore.mutation.mutate(version.id, {
                        onSuccess: () => {
                          toast.ok(
                            `Restoring ${ref}`,
                            "A pre-restore checkpoint was created first.",
                          );
                        },
                        onError: (error) => {
                          toast.error(`Could not restore ${ref}`, error);
                        },
                      });
                    }}
                  >
                    Restore {ref}
                  </Button>
                </div>
              </div>
            )}
          </Popover>
        )
      ) : null}
    </li>
  );
}

// ---------------------------------------------------------------- commits

function CommitsSection({ projectId }: { projectId: string }) {
  const commits = useCommits(projectId, "head");
  return (
    <Card className="space-y-4" aria-labelledby="commits-title">
      <SectionTitle
        icon={<GitCommitHorizontal aria-hidden="true" className="size-5 text-accent" />}
      >
        <span id="commits-title">Commits on main</span>
      </SectionTitle>
      {commits.served === "missing" ? (
        <WaitingOnBackend operation={VERSION_OPS.commits} feature="Commit history" phase="P4" />
      ) : commits.query.isPending ? (
        <Skeleton className="h-24" />
      ) : commits.query.isError ? (
        <ProblemAlert error={commits.query.error} onRetry={() => void commits.query.refetch()} />
      ) : commits.query.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No commits yet. Agents commit as they finish tasks.
        </p>
      ) : (
        <ol aria-label="Commits" className="space-y-3">
          {commits.query.data.map((commit) => (
            <CommitRow key={commit.sha} projectId={projectId} commit={commit} />
          ))}
        </ol>
      )}
    </Card>
  );
}

function CommitRow({ projectId, commit }: { projectId: string; commit: Commit }) {
  const { role, title } = parseCommitMessage(commit.message);
  const info = role ? roleInfo(role) : null;
  return (
    <li className="flex gap-3 text-sm">
      <span
        aria-hidden="true"
        className="mt-1.5 size-2.5 shrink-0 rounded-full"
        style={{ backgroundColor: info?.accent ?? "var(--muted-foreground)" }}
      />
      <div className="min-w-0 flex-1">
        <p className="break-words">{title}</p>
        <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted-foreground">
          <span>{info ? info.name : (commit.author_name ?? humanize(commit.author_kind))}</span>
          <span className="font-mono" title={commit.sha}>
            {shortId(commit.sha)}
          </span>
          {commit.stats ? (
            <span className="tabular">
              <span className="text-success">+{commit.stats.insertions}</span>{" "}
              <span className="text-destructive">−{commit.stats.deletions}</span>
            </span>
          ) : null}
          <span>{formatRelative(commit.created_at)}</span>
          {commit.task_id ? (
            <Link
              to={`${projectUrl(projectId, "tasks")}?task=${encodeURIComponent(commit.task_id)}`}
              className="text-accent hover:underline"
            >
              Task
            </Link>
          ) : null}
        </p>
      </div>
    </li>
  );
}
