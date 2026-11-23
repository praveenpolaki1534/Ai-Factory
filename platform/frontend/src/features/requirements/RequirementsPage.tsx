import { Download, GitMerge, Plus, Search, Sparkles } from "lucide-react";
import { useDeferredValue, useMemo, useState } from "react";
import { useParams } from "react-router";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import { tabPanelId } from "@/components/ui/tab-ids";
import { Tabs } from "@/components/ui/tabs";
import { Markdown } from "@/features/architecture/Markdown";
import { useProject } from "@/features/projects/queries";
import {
  implStatusTone,
  KIND_LABEL,
  PRIORITY_LABEL,
  reqStatusTone,
} from "@/features/requirements/labels";
import {
  canEditRequirements,
  type Requirement,
  type RequirementCreate,
  type RequirementFilters,
  TRACE_COLUMNS,
  traceabilityCsvUrl,
  useCreateRequirement,
  useExtractRequirements,
  useRequirementList,
  useSpec,
  useTraceability,
  useUnifyRequirements,
} from "@/features/requirements/queries";
import { RequirementPanel } from "@/features/requirements/RequirementPanel";
import { humanize } from "@/features/execution/roles";
import { cn } from "@/lib/utils";

type View = "list" | "spec" | "trace";
const PREFIX = "requirements";
const NO_FILTERS: RequirementFilters = {
  kind: "",
  reqStatus: "",
  implStatus: "",
  priority: "",
  q: "",
};

/** `/projects/:projectId/requirements`: requirements, unified spec, traceability (02 §8.3, E4.10). */
export function RequirementsPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);
  const myRole = project.data?.my_role ?? null;
  const [view, setView] = useState<View>("list");
  const [selected, setSelected] = useState<string | null>(null);
  const spec = useSpec(projectId);

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4 md:p-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold md:text-[1.75rem]">Requirements</h1>
            <p className="text-sm text-muted-foreground">
              {spec.query.data
                ? `${String(spec.query.data.count)} requirements, ${String(spec.query.data.conflicts.length)} conflicts and ${String(spec.query.data.ambiguities.length)} ambiguities to review.`
                : "What the agents build, traced to your documents and to the code and tests that cover it."}
            </p>
          </div>
          {canEditRequirements(myRole) ? <Actions projectId={projectId} /> : null}
        </div>
        <Tabs
          idPrefix={PREFIX}
          label="Requirement views"
          value={view}
          onChange={setView}
          items={[
            { id: "list", label: "Requirements" },
            { id: "spec", label: "Specification" },
            { id: "trace", label: "Traceability" },
          ]}
        />
        <div id={tabPanelId(PREFIX, view)} role="tabpanel">
          {view === "list" ? (
            <RequirementList projectId={projectId} selected={selected} onSelect={setSelected} />
          ) : null}
          {view === "spec" ? (
            <SpecView
              projectId={projectId}
              onOpen={(id) => {
                setSelected(id);
                setView("list");
              }}
            />
          ) : null}
          {view === "trace" ? <TraceView projectId={projectId} onOpen={setSelected} /> : null}
        </div>
      </div>
      {selected ? (
        <RequirementPanel
          projectId={projectId}
          requirementId={selected}
          myRole={myRole}
          onClose={() => {
            setSelected(null);
          }}
          onOpen={setSelected}
        />
      ) : null}
    </div>
  );
}

function Actions({ projectId }: { projectId: string }) {
  const extract = useExtractRequirements(projectId);
  const unify = useUnifyRequirements(projectId);
  return (
    <div className="flex flex-wrap gap-2">
      <Popover
        label="Extract requirements"
        className="w-80"
        trigger={(props) => (
          <Button
            {...props}
            size="sm"
            variant="outline"
            disabled={extract.available === "missing" || extract.mutation.isPending}
          >
            <Sparkles aria-hidden="true" className="size-4" /> Extract from documents
          </Button>
        )}
      >
        {(close) => (
          <ExtractForm
            close={close}
            pending={extract.mutation.isPending}
            onExtract={(force) => {
              extract.mutation.mutate(force, {
                onSuccess: (out) => {
                  toast.ok(
                    "Extraction queued",
                    `${String(out.queued.length)} document${out.queued.length === 1 ? "" : "s"} queued, ${String(out.skipped.length)} already done.`,
                  );
                },
                onError: (error) => {
                  toast.error("Could not queue the extraction", error);
                },
              });
            }}
          />
        )}
      </Popover>
      <Button
        size="sm"
        variant="outline"
        disabled={unify.available === "missing" || unify.mutation.isPending}
        title="Merge duplicates and group contradicting requirements (no model call)"
        onClick={() => {
          unify.mutation.mutate(undefined, {
            onSuccess: (out) => {
              toast.ok(
                "Duplicates and conflicts checked",
                `${String(out.duplicates)} duplicates merged, ${String(out.conflict_groups)} conflict groups, ${String(out.borderline)} borderline pairs.`,
              );
            },
            onError: (error) => {
              toast.error("Could not check for duplicates", error);
            },
          });
        }}
      >
        <GitMerge aria-hidden="true" className="size-4" /> Find duplicates and conflicts
      </Button>
      <AddRequirement projectId={projectId} />
    </div>
  );
}

function ExtractForm({
  close,
  pending,
  onExtract,
}: {
  close: () => void;
  pending: boolean;
  onExtract: (force: boolean) => void;
}) {
  const [force, setForce] = useState(false);
  return (
    <form
      className="space-y-3 p-4 text-sm"
      onSubmit={(event) => {
        event.preventDefault();
        close();
        onExtract(force);
      }}
    >
      <p className="font-medium">Extract requirements</p>
      <p className="text-muted-foreground">
        The Requirements Analyst reads every ingested document. Each part is a model call that
        spends this project&apos;s AI budget.
      </p>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          className="size-4 accent-[#2563EB]"
          checked={force}
          onChange={(e) => {
            setForce(e.target.checked);
          }}
        />
        Extract again from documents already done
      </label>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={close}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={pending}>
          Extract
        </Button>
      </div>
    </form>
  );
}

function AddRequirement({ projectId }: { projectId: string }) {
  const create = useCreateRequirement(projectId);
  const [form, setForm] = useState<RequirementCreate>({
    kind: "functional",
    title: "",
    description: "",
    priority: "should",
    parent_id: null,
  });
  return (
    <Popover
      label="Add a requirement"
      className="w-96"
      trigger={(props) => (
        <Button {...props} size="sm" disabled={create.available === "missing"}>
          <Plus aria-hidden="true" className="size-4" /> Add requirement
        </Button>
      )}
    >
      {(close) => (
        <form
          className="space-y-3 p-4 text-sm"
          onSubmit={(event) => {
            event.preventDefault();
            create.mutation.mutate(
              { ...form, title: form.title.trim() },
              {
                onSuccess: (created) => {
                  toast.ok("Requirement added", created.req_key);
                  close();
                  setForm((f) => ({ ...f, title: "", description: "" }));
                },
                onError: (error) => {
                  toast.error("Could not add the requirement", error);
                },
              },
            );
          }}
        >
          <Field label="Title">
            {(props) => (
              <Input
                {...props}
                required
                maxLength={300}
                value={form.title}
                onChange={(e) => {
                  setForm({ ...form, title: e.target.value });
                }}
              />
            )}
          </Field>
          <Field label="Description">
            {(props) => (
              <Textarea
                {...props}
                rows={4}
                value={form.description}
                onChange={(e) => {
                  setForm({ ...form, description: e.target.value });
                }}
              />
            )}
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Kind">
              {(props) => (
                <Select
                  {...props}
                  value={form.kind}
                  onChange={(e) => {
                    setForm({ ...form, kind: e.target.value as RequirementCreate["kind"] });
                  }}
                >
                  {Object.entries(KIND_LABEL).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Priority">
              {(props) => (
                <Select
                  {...props}
                  value={form.priority}
                  onChange={(e) => {
                    setForm({ ...form, priority: e.target.value as RequirementCreate["priority"] });
                  }}
                >
                  {Object.entries(PRIORITY_LABEL).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={close}>
              Cancel
            </Button>
            <Button
              type="submit"
              size="sm"
              disabled={create.mutation.isPending || !form.title.trim()}
            >
              Add requirement
            </Button>
          </div>
        </form>
      )}
    </Popover>
  );
}

function RequirementList({
  projectId,
  selected,
  onSelect,
}: {
  projectId: string;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const [filters, setFilters] = useState<RequirementFilters>(NO_FILTERS);
  const deferred = useDeferredValue(filters);
  const list = useRequirementList(projectId, deferred);
  const items = useMemo(
    () => list.query.data?.pages.flatMap((p) => p.items) ?? [],
    [list.query.data],
  );
  const set = <K extends keyof RequirementFilters>(key: K, value: RequirementFilters[K]) => {
    setFilters((f) => ({ ...f, [key]: value }));
  };

  if (list.available === "missing") {
    return (
      <WaitingOnBackend
        operation="GET /api/v1/projects/{project_id}/requirements"
        feature="Requirements"
        phase="P4"
      />
    );
  }
  return (
    <div className="space-y-3">
      {/* Phones: search on its own row, filters two by two; wider screens: one wrapping row. */}
      <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
        <label className="relative col-span-2">
          <span className="sr-only">Search requirements</span>
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            className="w-full pl-8 sm:w-56"
            placeholder="Search"
            value={filters.q}
            onChange={(e) => {
              set("q", e.target.value);
            }}
          />
        </label>
        <Select
          aria-label="Kind"
          className="w-full sm:w-auto"
          value={filters.kind}
          onChange={(e) => {
            set("kind", e.target.value as RequirementFilters["kind"]);
          }}
        >
          <option value="">All kinds</option>
          {Object.entries(KIND_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Status"
          className="w-full sm:w-auto"
          value={filters.reqStatus}
          onChange={(e) => {
            set("reqStatus", e.target.value as RequirementFilters["reqStatus"]);
          }}
        >
          <option value="">All statuses</option>
          {["draft", "confirmed", "conflicting", "duplicate", "rejected", "superseded"].map((s) => (
            <option key={s} value={s}>
              {reqStatusTone(s).label}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Implementation"
          className="w-full sm:w-auto"
          value={filters.implStatus}
          onChange={(e) => {
            set("implStatus", e.target.value as RequirementFilters["implStatus"]);
          }}
        >
          <option value="">Any implementation</option>
          {["implemented", "partial", "not_implemented", "blocked", "needs_human_input"].map(
            (s) => (
              <option key={s} value={s}>
                {implStatusTone(s).label}
              </option>
            ),
          )}
        </Select>
        <Select
          aria-label="Priority"
          className="w-full sm:w-auto"
          value={filters.priority}
          onChange={(e) => {
            set("priority", e.target.value as RequirementFilters["priority"]);
          }}
        >
          <option value="">Any priority</option>
          {Object.entries(PRIORITY_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
      </div>
      {list.query.isPending ? (
        <Skeleton className="h-64" />
      ) : list.query.isError ? (
        <ProblemAlert error={list.query.error} onRetry={() => void list.query.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          title={
            filters === NO_FILTERS ? "No requirements yet" : "No requirements match these filters"
          }
        >
          {filters === NO_FILTERS
            ? "Upload a PRD or describe the app, then extract requirements or start the factory."
            : "Clear a filter to see more."}
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border bg-card">
          <table className="w-full text-sm">
            <thead className="border-b border-border text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">
                  Requirement
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Kind
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Priority
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Status
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Implementation
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {items.map((r) => (
                <Row key={r.id} requirement={r} selected={selected === r.id} onSelect={onSelect} />
              ))}
            </tbody>
          </table>
          {list.query.hasNextPage ? (
            <div className="border-t border-border p-2 text-center">
              <Button
                size="sm"
                variant="ghost"
                disabled={list.query.isFetchingNextPage}
                onClick={() => void list.query.fetchNextPage()}
              >
                Show more
              </Button>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}

function Row({
  requirement: r,
  selected,
  onSelect,
}: {
  requirement: Requirement;
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const status = reqStatusTone(r.req_status);
  const impl = implStatusTone(r.impl_status);
  return (
    <tr className={cn("hover:bg-muted/50", selected && "bg-accent-soft/60")}>
      <td className="max-w-md px-3 py-2">
        <button
          type="button"
          className="block max-w-full truncate text-left font-medium hover:underline"
          title={r.title}
          onClick={() => {
            onSelect(r.id);
          }}
        >
          {r.title}
        </button>
        <code className="font-mono text-xs text-muted-foreground">{r.req_key}</code>
      </td>
      <td className="px-3 py-2 whitespace-nowrap">{KIND_LABEL[r.kind] ?? humanize(r.kind)}</td>
      <td className="px-3 py-2 whitespace-nowrap">{PRIORITY_LABEL[r.priority] ?? r.priority}</td>
      <td className="px-3 py-2">
        <StatusBadge tone={status.tone} label={status.label} />
      </td>
      <td className="px-3 py-2">
        <StatusBadge tone={impl.tone} label={impl.label} />
      </td>
    </tr>
  );
}

function SpecView({ projectId, onOpen }: { projectId: string; onOpen: (id: string) => void }) {
  const spec = useSpec(projectId);
  if (spec.available === "missing") {
    return (
      <WaitingOnBackend
        operation="GET /api/v1/projects/{project_id}/spec"
        feature="The unified specification"
        phase="P4"
      />
    );
  }
  if (spec.query.isPending) return <Skeleton className="h-64" />;
  if (spec.query.isError)
    return <ProblemAlert error={spec.query.error} onRetry={() => void spec.query.refetch()} />;
  const s = spec.query.data;
  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1fr)_20rem]">
      <article className="rounded-lg border border-border bg-card p-5">
        {s.count === 0 ? (
          <p className="text-muted-foreground">
            The specification fills in as requirements are extracted.
          </p>
        ) : (
          <Markdown source={s.markdown} />
        )}
      </article>
      <aside className="space-y-4">
        <section className="rounded-lg border border-border bg-card p-4 text-sm">
          <h2 className="mb-2 font-semibold">Conflicts</h2>
          {s.conflicts.length === 0 ? (
            <p className="text-muted-foreground">No open conflicts.</p>
          ) : (
            <ul className="space-y-3">
              {s.conflicts.map((c) => (
                <li key={c.groupId} className="space-y-1">
                  {c.requirements.map((r) => (
                    <button
                      key={r.id}
                      type="button"
                      className="block w-full truncate text-left hover:underline"
                      onClick={() => {
                        onOpen(r.id);
                      }}
                    >
                      <code className="font-mono text-xs text-muted-foreground">{r.reqKey}</code>{" "}
                      {r.title}
                    </button>
                  ))}
                </li>
              ))}
            </ul>
          )}
        </section>
        <section className="rounded-lg border border-border bg-card p-4 text-sm">
          <h2 className="mb-2 font-semibold">Ambiguities</h2>
          {s.ambiguities.length === 0 ? (
            <p className="text-muted-foreground">None flagged.</p>
          ) : (
            <ul className="space-y-2">
              {s.ambiguities.map((a) => (
                <li key={a.id}>
                  <button
                    type="button"
                    className="text-left hover:underline"
                    onClick={() => {
                      onOpen(a.id);
                    }}
                  >
                    <code className="font-mono text-xs text-muted-foreground">{a.reqKey}</code>{" "}
                    {a.note}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section className="rounded-lg border border-border bg-card p-4 text-sm">
          <h2 className="mb-2 font-semibold">Sources</h2>
          {s.sources.length === 0 ? (
            <p className="text-muted-foreground">No documents cited yet.</p>
          ) : (
            <ul className="space-y-1">
              {s.sources.map((d) => (
                <li key={d.documentId} className="truncate" title={d.filename}>
                  {d.filename}{" "}
                  {d.docKind ? (
                    <span className="text-xs text-muted-foreground">{humanize(d.docKind)}</span>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      </aside>
    </div>
  );
}

function TraceView({ projectId, onOpen }: { projectId: string; onOpen: (id: string) => void }) {
  const trace = useTraceability(projectId);
  if (trace.available === "missing") {
    return (
      <WaitingOnBackend
        operation="GET /api/v1/projects/{project_id}/traceability"
        feature="The traceability matrix"
        phase="P4"
      />
    );
  }
  if (trace.query.isPending) return <Skeleton className="h-64" />;
  if (trace.query.isError)
    return <ProblemAlert error={trace.query.error} onRetry={() => void trace.query.refetch()} />;
  const { rows, totals } = trace.query.data;
  const share = (n: number) => (totals.requirements > 0 ? n / totals.requirements : 0);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <dl className="grid grid-cols-1 flex-1 gap-3 sm:grid-cols-3">
          <Coverage
            label="Implemented (gate evidence)"
            value={totals.implemented}
            share={share(totals.implemented)}
            total={totals.requirements}
          />
          <Coverage
            label="Linked to tasks or files"
            value={totals.withImplementation}
            share={share(totals.withImplementation)}
            total={totals.requirements}
          />
          <Coverage
            label="Linked to tests or gates"
            value={totals.withVerification}
            share={share(totals.withVerification)}
            total={totals.requirements}
          />
        </dl>
        <a
          href={traceabilityCsvUrl(projectId)}
          className={buttonVariants({ variant: "outline", size: "sm" })}
        >
          <Download aria-hidden="true" className="size-4" /> Download CSV
        </a>
      </div>
      {rows.length === 0 ? (
        <EmptyState title="Nothing to trace yet">
          Rows appear as requirements are extracted and implemented.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border bg-card">
          <table className="w-full text-sm">
            <thead className="border-b border-border text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">
                  Requirement
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Implementation
                </th>
                {TRACE_COLUMNS.map((c) => (
                  <th key={c} scope="col" className="px-3 py-2 text-right font-medium">
                    {humanize(c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((r) => {
                const impl = implStatusTone(r.implStatus);
                return (
                  <tr key={r.id} className="hover:bg-muted/50">
                    <td className="max-w-sm px-3 py-2">
                      <button
                        type="button"
                        className="block max-w-full truncate text-left hover:underline"
                        title={r.title}
                        onClick={() => {
                          onOpen(r.id);
                        }}
                      >
                        <code className="mr-1.5 font-mono text-xs text-muted-foreground">
                          {r.reqKey}
                        </code>
                        {r.title}
                      </button>
                    </td>
                    <td className="px-3 py-2">
                      <StatusBadge tone={impl.tone} label={impl.label} />
                    </td>
                    {TRACE_COLUMNS.map((c) => {
                      const values = r.cells[c];
                      return (
                        <td
                          key={c}
                          className={cn(
                            "tabular px-3 py-2 text-right",
                            values.length === 0 && "text-muted-foreground",
                          )}
                          title={values.length > 0 ? values.join("\n") : `No ${c}`}
                        >
                          {values.length === 0 ? "–" : values.length}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Coverage({
  label,
  value,
  share,
  total,
}: {
  label: string;
  value: number;
  share: number;
  total: number;
}) {
  const pct = Math.round(share * 100);
  return (
    <div className="rounded-lg border border-border bg-card p-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 space-y-1.5">
        <span className="tabular text-xl font-semibold">{value}</span>
        <span className="tabular text-sm text-muted-foreground"> of {total}</span>
        <div
          role="progressbar"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full rounded-full bg-success-fill"
            style={{ width: `${String(pct)}%` }}
          />
        </div>
      </dd>
    </div>
  );
}
