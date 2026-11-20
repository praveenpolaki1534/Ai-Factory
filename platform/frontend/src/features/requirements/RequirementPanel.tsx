import { Check, Pencil, Trophy, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { isRecord } from "@/api/client";
import { ApiProblem } from "@/api/http";
import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { documentUrl } from "@/features/documents/queries";
import { humanize } from "@/features/execution/roles";
import {
  implStatusTone,
  KIND_LABEL,
  PRIORITY_LABEL,
  reqStatusTone,
} from "@/features/requirements/labels";
import {
  canEditRequirements,
  type RequirementDetail,
  type RequirementPatch,
  useRequirement,
  useUpdateRequirement,
} from "@/features/requirements/queries";
import { formatRelative } from "@/lib/format";

interface Props {
  projectId: string;
  requirementId: string;
  myRole: string | null;
  onClose: () => void;
  onOpen: (id: string) => void;
}

export function RequirementPanel({ projectId, requirementId, myRole, onClose, onOpen }: Props) {
  const detail = useRequirement(projectId, requirementId);
  return (
    <aside
      aria-label="Requirement details"
      className="flex min-h-[24rem] flex-col border-t border-border bg-card lg:w-[420px] lg:shrink-0 lg:border-t-0 lg:border-l"
    >
      <div className="flex items-center justify-between border-b border-border px-4 py-2">
        <span className="text-sm font-medium">Requirement</span>
        <button
          type="button"
          aria-label="Close requirement details"
          onClick={onClose}
          className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground max-sm:p-3 pointer-coarse:p-3"
        >
          <X aria-hidden="true" className="size-4" />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-4 text-sm">
        {detail.isPending ? (
          <Skeleton className="h-40" />
        ) : detail.isError ? (
          <ProblemAlert error={detail.error} onRetry={() => void detail.refetch()} />
        ) : (
          <Body
            key={`${detail.data.id}:${String(detail.data.version)}`}
            projectId={projectId}
            requirement={detail.data}
            myRole={myRole}
            onOpen={onOpen}
          />
        )}
      </div>
    </aside>
  );
}

function Body({
  projectId,
  requirement: r,
  myRole,
  onOpen,
}: {
  projectId: string;
  requirement: RequirementDetail;
  myRole: string | null;
  onOpen: (id: string) => void;
}) {
  const update = useUpdateRequirement(projectId);
  const [editing, setEditing] = useState(false);
  const editable = canEditRequirements(myRole);
  const status = reqStatusTone(r.req_status);
  const impl = implStatusTone(r.impl_status);
  const decidable = r.req_status === "draft" || r.req_status === "conflicting";

  const patch = (body: RequirementPatch, done: string) => {
    update.mutate(
      { id: r.id, patch: body },
      {
        onSuccess: () => {
          toast.ok(done);
          setEditing(false);
        },
        onError: (error) => {
          toast.error("Could not update the requirement", error);
        },
      },
    );
  };

  return (
    <div className="space-y-5">
      <header className="space-y-2">
        <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <code className="font-mono text-foreground">{r.req_key}</code>
          <span>{KIND_LABEL[r.kind] ?? humanize(r.kind)}</span>
          <span>{PRIORITY_LABEL[r.priority] ?? r.priority}</span>
          {r.module_key ? <span>Module {r.module_key}</span> : null}
        </p>
        <h2 className="text-base font-semibold">{r.title}</h2>
        <div className="flex flex-wrap gap-2">
          <StatusBadge tone={status.tone} label={status.label} />
          <StatusBadge tone={impl.tone} label={impl.label} />
        </div>
        <p className="text-xs text-muted-foreground">
          Version {r.version},{" "}
          {r.created_by === "user" ? "added by a person" : "extracted by the agents"}, updated{" "}
          {formatRelative(r.updated_at)}
        </p>
      </header>

      {editable && decidable ? (
        <div className="flex flex-wrap gap-2">
          {r.req_status === "conflicting" && r.conflict_group_id ? (
            <Button
              size="sm"
              disabled={update.isPending}
              onClick={() => {
                patch(
                  { conflict_resolution: { keep_id: r.id } },
                  "Kept this requirement; the others in its conflict were rejected",
                );
              }}
            >
              <Trophy aria-hidden="true" className="size-4" /> Keep this one
            </Button>
          ) : (
            <Button
              size="sm"
              disabled={update.isPending}
              onClick={() => {
                patch({ req_status: "confirmed" }, "Requirement confirmed");
              }}
            >
              <Check aria-hidden="true" className="size-4" /> Confirm
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={update.isPending}
            onClick={() => {
              patch({ req_status: "rejected" }, "Requirement rejected");
            }}
          >
            <X aria-hidden="true" className="size-4" /> Reject
          </Button>
        </div>
      ) : null}

      {editing ? (
        <EditForm
          requirement={r}
          pending={update.isPending}
          error={update.error}
          onCancel={() => {
            setEditing(false);
          }}
          onSave={(body) => {
            patch(body, "Requirement saved");
          }}
        />
      ) : (
        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <h3 className="font-medium">Description</h3>
            {editable ? (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setEditing(true);
                }}
              >
                <Pencil aria-hidden="true" className="size-3.5" /> Edit
              </Button>
            ) : null}
          </div>
          <p className="whitespace-pre-wrap">{r.description || "No description."}</p>
        </section>
      )}

      {r.ambiguity_notes ? (
        <section className="rounded-md border border-warning-fill/50 bg-warning-fill/10 p-3">
          <h3 className="mb-1 font-medium">Ambiguity</h3>
          <p>{r.ambiguity_notes}</p>
        </section>
      ) : null}

      <Sources refs={r.source_refs} projectId={projectId} />

      {r.children.length > 0 ? (
        <section className="space-y-2">
          <h3 className="font-medium">Stories and acceptance criteria</h3>
          <ul className="divide-y divide-border rounded-md border border-border">
            {r.children.map((child) => (
              <li key={child.id}>
                <button
                  type="button"
                  className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted"
                  onClick={() => {
                    onOpen(child.id);
                  }}
                >
                  <code className="shrink-0 font-mono text-xs text-muted-foreground">
                    {child.req_key}
                  </code>
                  <span className="min-w-0 flex-1 truncate">{child.title}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {r.links.length > 0 ? (
        <section className="space-y-2">
          <h3 className="font-medium">Traced to</h3>
          <ul className="space-y-1">
            {r.links.map((link) => (
              <li key={link.id} className="flex items-center gap-2 text-xs">
                <span className="shrink-0 rounded bg-muted px-1.5 py-0.5">
                  {humanize(link.relation)}
                </span>
                <span className="text-muted-foreground">{humanize(link.target_kind)}</span>
                <code
                  className="min-w-0 truncate font-mono"
                  title={link.target_ref ?? link.target_id ?? undefined}
                >
                  {link.target_ref ?? link.target_id}
                </code>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {Object.keys(r.impl_evidence).length > 0 ? (
        <details className="rounded-md border border-border">
          <summary className="cursor-pointer px-3 py-2 font-medium">
            Implementation evidence
          </summary>
          <pre className="ide-scroll max-h-56 overflow-auto bg-ide-bg p-3 font-mono text-xs text-ide-foreground">
            {JSON.stringify(r.impl_evidence, null, 2)}
          </pre>
        </details>
      ) : null}
    </div>
  );
}

function Sources({ refs, projectId }: { refs: Record<string, unknown>[]; projectId: string }) {
  const quotes = refs.filter(isRecord);
  if (quotes.length === 0) return null;
  return (
    <section className="space-y-2">
      <h3 className="font-medium">From the documents</h3>
      <ul className="space-y-2">
        {quotes.map((q, i) => {
          const documentId = typeof q.document_id === "string" ? q.document_id : null;
          const quote = typeof q.quote === "string" ? q.quote : null;
          return (
            <li
              key={`${documentId ?? "doc"}:${String(i)}`}
              className="border-l-2 border-accent/50 pl-3"
            >
              {quote ? <blockquote className="italic">“{quote}”</blockquote> : null}
              {documentId ? (
                <Link
                  to={documentUrl(projectId, documentId)}
                  className="text-xs text-accent hover:underline"
                >
                  Open the source document
                </Link>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function EditForm({
  requirement,
  pending,
  error,
  onCancel,
  onSave,
}: {
  requirement: RequirementDetail;
  pending: boolean;
  error: unknown;
  onCancel: () => void;
  onSave: (body: RequirementPatch) => void;
}) {
  const [title, setTitle] = useState(requirement.title);
  const [description, setDescription] = useState(requirement.description);
  const [priority, setPriority] = useState(requirement.priority);
  const fields = error instanceof ApiProblem ? error.fieldErrors() : {};
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const body: RequirementPatch = {};
        if (title.trim() !== requirement.title) body.title = title.trim();
        if (description !== requirement.description) body.description = description;
        if (priority !== requirement.priority) body.priority = priority;
        onSave(body);
      }}
    >
      <Field label="Title" error={fields.title}>
        {(props) => (
          <Input
            {...props}
            value={title}
            maxLength={300}
            onChange={(e) => {
              setTitle(e.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Description" error={fields.description}>
        {(props) => (
          <Textarea
            {...props}
            rows={6}
            value={description}
            onChange={(e) => {
              setDescription(e.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Priority" error={fields.priority}>
        {(props) => (
          <Select
            {...props}
            value={priority}
            onChange={(e) => {
              setPriority(e.target.value as typeof priority);
            }}
          >
            {Object.entries(PRIORITY_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={pending || !title.trim()}>
          Save
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
