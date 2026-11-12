import { ChevronDown, ChevronRight, FileText, SkipForward } from "lucide-react";
import { useState } from "react";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/field";
import { DiffFileView } from "@/features/files/DiffView";
import { humanize } from "@/features/execution/roles";
import {
  canSkip,
  useArtifact,
  useSkipTask,
  useTaskArtifacts,
  useTaskDiff,
} from "@/features/tasks/task-queries";
import { formatBytes } from "@/features/projects/queries";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";

interface Props {
  projectId: string;
  taskId: string;
  status: string;
}

const TERMINAL = new Set(["completed", "failed", "blocked", "cancelled", "skipped"]);

/** What the task changed: the landed attempt's diff, files expandable one by one. */
export function TaskDiffSection({ projectId, taskId, status }: Props) {
  const started = status !== "pending" && status !== "ready";
  const diff = useTaskDiff(projectId, taskId, started);
  const [open, setOpen] = useState<string | null>(null);
  if (!started) return null;
  return (
    <section className="space-y-2">
      <h3 className="font-medium">Changes</h3>
      {diff.available === "missing" ? (
        <WaitingOnBackend
          compact
          operation="GET /api/v1/projects/{project_id}/tasks/{task_id}/diff"
          feature="Task diffs"
          phase="P3"
        />
      ) : diff.query.isPending ? (
        <Skeleton className="h-16" />
      ) : diff.query.isError ? (
        <ProblemAlert error={diff.query.error} onRetry={() => void diff.query.refetch()} />
      ) : diff.query.data.source === "none" ? (
        <p className="text-muted-foreground">
          {TERMINAL.has(status)
            ? "This task landed no code changes."
            : "No attempt has landed yet."}
        </p>
      ) : (
        <>
          <p className="tabular text-xs text-muted-foreground">
            {diff.query.data.stats.files_changed} files, +{diff.query.data.stats.insertions} −
            {diff.query.data.stats.deletions}
            {diff.query.data.truncated
              ? ". Truncated: open single files in Project Files for the rest."
              : ""}
          </p>
          <ul className="divide-y divide-border rounded-md border border-border">
            {diff.query.data.files.map((file) => {
              const expanded = open === file.path;
              return (
                <li key={file.path}>
                  <button
                    type="button"
                    aria-expanded={expanded}
                    onClick={() => {
                      setOpen(expanded ? null : file.path);
                    }}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted"
                  >
                    {expanded ? (
                      <ChevronDown aria-hidden="true" className="size-4 shrink-0" />
                    ) : (
                      <ChevronRight aria-hidden="true" className="size-4 shrink-0" />
                    )}
                    <code className="min-w-0 flex-1 truncate font-mono text-xs" title={file.path}>
                      {file.path}
                    </code>
                    <span className="tabular shrink-0 text-xs">
                      <span className="text-success">+{file.additions}</span>{" "}
                      <span className="text-destructive">−{file.deletions}</span>
                    </span>
                  </button>
                  {expanded ? (
                    <div className="ide-scroll max-h-80 overflow-auto bg-ide-bg">
                      {file.binary ? (
                        <p className="p-3 text-xs text-ide-muted">Binary file</p>
                      ) : (
                        <DiffFileView file={file} />
                      )}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}

/** Outputs the agents attached to the task (reports, specs, logs). */
export function TaskArtifactsSection({ projectId, taskId, status }: Props) {
  const started = status !== "pending" && status !== "ready";
  const artifacts = useTaskArtifacts(projectId, taskId, started);
  const [openId, setOpenId] = useState<string | null>(null);
  const content = useArtifact(projectId, taskId, openId);
  if (!started || artifacts.available === "missing") return null;
  const items = artifacts.query.data?.items ?? [];
  if (artifacts.query.isPending) return <Skeleton className="h-12" />;
  if (items.length === 0) return null;
  return (
    <section className="space-y-2">
      <h3 className="font-medium">Artifacts</h3>
      <ul className="divide-y divide-border rounded-md border border-border">
        {items.map((a) => (
          <li key={a.id}>
            <button
              type="button"
              aria-expanded={openId === a.id}
              onClick={() => {
                setOpenId(openId === a.id ? null : a.id);
              }}
              className={cn(
                "flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted",
                openId === a.id && "bg-muted",
              )}
            >
              <FileText aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">{a.name}</span>
              <span className="shrink-0 text-xs text-muted-foreground">
                {humanize(a.type)}, {formatBytes(a.size_bytes)}, {formatRelative(a.created_at)}
              </span>
            </button>
            {openId === a.id ? (
              <div className="border-t border-border">
                {content.isPending ? (
                  <Skeleton className="m-3 h-16" />
                ) : content.isError ? (
                  <div className="p-3">
                    <ProblemAlert error={content.error} />
                  </div>
                ) : content.data.content === null ? (
                  <p className="p-3 text-xs text-muted-foreground">
                    Stored outside the database ({content.data.media_type}); not shown inline.
                  </p>
                ) : (
                  <pre className="ide-scroll max-h-72 overflow-auto bg-ide-bg p-3 font-mono text-xs whitespace-pre-wrap text-ide-foreground">
                    {content.data.content}
                  </pre>
                )}
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Skip with a reason (maintainers). Mandatory tasks are skipped only with an explicit force. */
export function SkipTaskSection({
  projectId,
  taskId,
  status,
  mandatory,
  myRole,
}: Props & { mandatory: boolean; myRole: string | null }) {
  const skip = useSkipTask(projectId);
  const [reason, setReason] = useState("");
  const [force, setForce] = useState(false);
  if (!canSkip(myRole) || TERMINAL.has(status) || skip.available === "missing") return null;
  const needsForce = mandatory && !force;
  return (
    <details className="rounded-md border border-border">
      <summary className="cursor-pointer px-3 py-2 font-medium">Skip this task</summary>
      <form
        className="space-y-2 border-t border-border p-3"
        onSubmit={(event) => {
          event.preventDefault();
          skip.mutation.mutate(
            { taskId, reason: reason.trim() ? reason.trim() : null, force },
            {
              onSuccess: () => {
                toast.ok(
                  "Task skipped",
                  "Requirement coverage records what it would have covered.",
                );
              },
              onError: (error) => {
                toast.error("Could not skip the task", error);
              },
            },
          );
        }}
      >
        <p className="text-muted-foreground">
          Dependent tasks continue without it.{" "}
          {mandatory ? "This task is mandatory, so skipping needs a reason." : ""}
        </p>
        <label className="block space-y-1">
          <span className="font-medium">Reason{mandatory ? "" : " (optional)"}</span>
          <Textarea
            className="min-h-14"
            maxLength={2000}
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
            }}
          />
        </label>
        {mandatory ? (
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              className="size-4 accent-[#2563EB]"
              checked={force}
              onChange={(e) => {
                setForce(e.target.checked);
              }}
            />
            Skip even though it is mandatory
          </label>
        ) : null}
        <Button
          type="submit"
          size="sm"
          variant="outline"
          disabled={skip.mutation.isPending || needsForce || (mandatory && !reason.trim())}
        >
          <SkipForward aria-hidden="true" className="size-4" /> Skip task
        </Button>
      </form>
    </details>
  );
}
