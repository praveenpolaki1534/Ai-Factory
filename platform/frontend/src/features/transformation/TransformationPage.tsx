import {
  AlertTriangle,
  Check,
  Clock,
  Download,
  FileSearch,
  Loader2,
  Pencil,
  RefreshCw,
  Sparkles,
  X,
} from "lucide-react";
import { useId, useState } from "react";
import { useParams, useSearchParams } from "react-router";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select, Textarea } from "@/components/ui/field";
import { Markdown } from "@/features/architecture/Markdown";
import { ApprovalPanel } from "@/features/transformation/ApprovalPanel";
import { PrototypeView } from "@/features/transformation/PrototypeView";
import {
  assumedFigures,
  BASIS_LABEL,
  type BusinessContext,
  CLASS_LABEL,
  type Decision,
  type Depth,
  DEPTHS,
  type Dossier,
  type DossierDetail,
  type DossierItem,
  type DossierSection,
  documentUrl,
  type Evidence,
  isWriting,
  type ItemPatch,
  prdUrl,
  reviewProgress,
  STATUS_LABEL,
  TRANSFORMATION_OPS,
  useDossier,
  useDossierDiff,
  useDossiers,
  usePatchItem,
  usePrd,
  useRegenerate,
  useSections,
  useStartTransform,
} from "@/features/transformation/queries";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const REGIMES = ["GDPR", "HIPAA", "PCI DSS", "SOC 2", "ISO 27001"] as const;

const DOSSIER_STATUS: Record<string, { tone: Tone; label: string }> = {
  draft: { tone: "busy", label: "Being written" },
  in_review: { tone: "warn", label: "In review" },
  approved: { tone: "ok", label: "Approved" },
  superseded: { tone: "idle", label: "Superseded" },
  failed: { tone: "fail", label: "Could not be written" },
};

const ITEM_TONE: Record<string, Tone> = {
  proposed: "idle",
  approved: "ok",
  rejected: "fail",
  deferred: "warn",
};

const BASIS_CLASS: Record<string, string> = {
  code: "border-success/40 text-success",
  runtime: "border-success/40 text-success",
  web: "border-sky-500/40 text-sky-700 dark:text-sky-300",
  client: "border-violet-500/40 text-violet-700 dark:text-violet-300",
  assumption: "border-amber-500/40 text-amber-700 dark:text-amber-400",
};

/** The strategies a dossier compares (docs 18 §4.4), by the id an item carries. */
const STRATEGY_NAME: Record<string, string> = {
  direct: "Direct migration",
  modernization: "Intelligent modernization",
  business_transformation: "Business transformation",
  platform: "Platform transformation",
  incremental: "Incremental migration",
};

type Filter = "all" | Decision | "assumption" | "stale";
const FILTERS: readonly { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "proposed", label: "To decide" },
  { value: "approved", label: "Approved" },
  { value: "rejected", label: "Rejected" },
  { value: "deferred", label: "Deferred" },
  { value: "assumption", label: "Assumptions" },
  { value: "stale", label: "Stale" },
];

type ItemClass = NonNullable<ItemPatch["item_class"]>;

function asClass(value: string): ItemClass {
  return value === "mandatory" || value === "improvement" || value === "future"
    ? value
    : "existing";
}

function matches(item: DossierItem, filter: Filter): boolean {
  if (filter === "all") return true;
  if (filter === "assumption") return item.basis === "assumption";
  if (filter === "stale") return item.stale;
  return item.status === filter;
}

/**
 * `/projects/:id/transformation`: the transformation dossier (docs 18). Before an imported
 * application is migrated, the platform studies it and writes what it found and what it
 * recommends; a person decides on each item here. Nothing is built from this page.
 */
export function TransformationPage() {
  const { projectId = "" } = useParams();
  const { available, query } = useDossiers(projectId);
  const dossiers = query.data?.items ?? [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 py-6 md:px-8">
      <div className="mx-auto max-w-6xl space-y-6">
        <header>
          <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
            <FileSearch aria-hidden="true" className="size-6 text-accent" /> Transformation
          </h1>
          <p className="max-w-[80ch] text-sm text-muted-foreground">
            A study of the application before it is migrated: what it does, what the business needs
            from it, and what is worth changing. You decide on every item. Nothing is built until
            you approve.
          </p>
        </header>

        {available === "missing" ? (
          <WaitingOnBackend
            operation={TRANSFORMATION_OPS.list}
            feature="The transformation dossier"
            phase="T1"
          />
        ) : query.isPending ? (
          <div className="space-y-3">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        ) : query.isError ? (
          <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
        ) : dossiers.length === 0 ? (
          <>
            <EmptyState title="No study yet">
              Start one below. It reads the imported code, then writes its findings section by
              section. It changes nothing in the application.
            </EmptyState>
            <StartForm projectId={projectId} />
          </>
        ) : (
          <Workspace projectId={projectId} dossiers={dossiers} />
        )}
      </div>
    </div>
  );
}

function StartForm({ projectId, onStarted }: { projectId: string; onStarted?: () => void }) {
  const start = useStartTransform(projectId);
  const research = useSections().query.data?.research;
  const [depth, setDepth] = useState<Depth>("standard");
  const [context, setContext] = useState<BusinessContext>({ compliance: [] });
  const group = useId();

  const set = (name: Exclude<keyof BusinessContext, "day_rate_usd">, value: string) => {
    setContext((current) => ({ ...current, [name]: value }));
  };
  const submit = () => {
    start.mutate({ depth, context }, onStarted ? { onSuccess: onStarted } : {});
  };
  const text = (name: Exclude<keyof BusinessContext, "compliance" | "day_rate_usd">): string =>
    context[name] ?? "";

  return (
    <Card>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
        className="space-y-5"
        aria-label="Start a study"
      >
        <fieldset className="space-y-2">
          <legend className="text-sm font-semibold">How deep should the study go?</legend>
          <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
            {DEPTHS.map((option) => (
              <label
                key={option.value}
                className={cn(
                  "flex cursor-pointer flex-col gap-1 rounded-lg border p-3 text-sm",
                  depth === option.value
                    ? "border-accent bg-accent-soft"
                    : "border-border hover:border-foreground/25",
                )}
              >
                <span className="flex items-center gap-2 font-medium">
                  <input
                    type="radio"
                    name={group}
                    value={option.value}
                    checked={depth === option.value}
                    onChange={() => {
                      setDepth(option.value);
                    }}
                  />
                  {option.label}
                </span>
                <span className="text-muted-foreground">{option.detail}</span>
              </label>
            ))}
          </div>
        </fieldset>

        {research && depth !== "quick" ? (
          <p role="note" className="text-sm text-muted-foreground">
            {research.enabled
              ? `Web research is on (${research.provider ?? "a search provider"}). Only general search questions leave the platform, never the application's name or code, and every finding shows its sources.`
              : "Web research is off on this platform. The study still reasons from the code, and marks every statement about competitors, standards or prices as an assumption."}
          </p>
        ) : null}

        <fieldset className="space-y-3">
          <legend className="text-sm font-semibold">About the business (all optional)</legend>
          <p className="text-sm text-muted-foreground">
            The study uses what you state here as fact. Where you leave a field empty, it says which
            assumption stands in for it.
          </p>
          <Field label="Business objectives">
            {(props) => (
              <Textarea
                {...props}
                rows={3}
                value={text("objectives")}
                onChange={(e) => {
                  set("objectives", e.target.value);
                }}
              />
            )}
          </Field>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <Field label="Who uses it, and in which markets">
              {(props) => (
                <Input
                  {...props}
                  value={text("users")}
                  onChange={(e) => {
                    set("users", e.target.value);
                  }}
                />
              )}
            </Field>
            <Field label="Budget">
              {(props) => (
                <Input
                  {...props}
                  value={text("budget")}
                  onChange={(e) => {
                    set("budget", e.target.value);
                  }}
                />
              )}
            </Field>
            <Field label="Timeline">
              {(props) => (
                <Input
                  {...props}
                  value={text("timeline")}
                  onChange={(e) => {
                    set("timeline", e.target.value);
                  }}
                />
              )}
            </Field>
            <Field label="Team that will run it">
              {(props) => (
                <Input
                  {...props}
                  value={text("team")}
                  onChange={(e) => {
                    set("team", e.target.value);
                  }}
                />
              )}
            </Field>
            <Field
              label="What a person-day costs you (USD)"
              hint="Without it, people's time is shown in days, not money."
            >
              {(props) => (
                <Input
                  {...props}
                  type="number"
                  min={1}
                  inputMode="decimal"
                  value={context.day_rate_usd ?? ""}
                  onChange={(e) => {
                    const rate = Number(e.target.value);
                    setContext((current) => ({
                      ...current,
                      day_rate_usd: e.target.value !== "" && rate > 0 ? rate : null,
                    }));
                  }}
                />
              )}
            </Field>
          </div>
          <fieldset>
            <legend className="mb-1 text-sm font-medium">Rules the business must follow</legend>
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              {REGIMES.map((regime) => (
                <label key={regime} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={(context.compliance ?? []).includes(regime)}
                    onChange={(e) => {
                      setContext((current) => {
                        const chosen = new Set(current.compliance ?? []);
                        if (e.target.checked) chosen.add(regime);
                        else chosen.delete(regime);
                        return { ...current, compliance: [...chosen] };
                      });
                    }}
                  />
                  {regime}
                </label>
              ))}
            </div>
          </fieldset>
          <Field label="What must not change">
            {(props) => (
              <Textarea
                {...props}
                rows={2}
                value={text("constraints")}
                onChange={(e) => {
                  set("constraints", e.target.value);
                }}
              />
            )}
          </Field>
        </fieldset>

        {start.isError ? <ProblemAlert error={start.error} /> : null}
        <Button type="submit" variant="signal" disabled={start.isPending}>
          {start.isPending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <Sparkles aria-hidden="true" className="size-4" />
          )}
          Start the study
        </Button>
      </form>
    </Card>
  );
}

function Workspace({ projectId, dossiers }: { projectId: string; dossiers: Dossier[] }) {
  const [params, setParams] = useSearchParams();
  const versions = dossiers.map((d) => d.version);
  const wanted = Number(params.get("v"));
  const version = versions.includes(wanted) ? wanted : (versions[0] ?? null);
  const detail = useDossier(projectId, version);
  const [starting, setStarting] = useState(false);
  const busy = dossiers.some(isWriting);

  const select = (name: string, value: string) => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set(name, value);
        return next;
      },
      { replace: true },
    );
  };

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <Field label="Version">
          {(props) => (
            <Select
              {...props}
              className="w-64"
              value={version === null ? "" : String(version)}
              onChange={(e) => {
                select("v", e.target.value);
              }}
            >
              {dossiers.map((d) => (
                <option key={d.version} value={d.version}>
                  Version {d.version} · {DOSSIER_STATUS[d.status]?.label ?? d.status}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Button
          variant="outline"
          disabled={busy}
          title={busy ? "A study is being written" : undefined}
          onClick={() => {
            setStarting((open) => !open);
          }}
        >
          <Sparkles aria-hidden="true" className="size-4" />
          {starting ? "Cancel" : "Start a new study"}
        </Button>
      </div>
      {starting && !busy ? (
        <StartForm
          projectId={projectId}
          onStarted={() => {
            setStarting(false);
          }}
        />
      ) : null}

      {detail.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : detail.isError ? (
        <ProblemAlert error={detail.error} onRetry={() => void detail.refetch()} />
      ) : (
        <DossierView
          projectId={projectId}
          dossier={detail.data}
          section={params.get("section")}
          onSection={(key) => {
            select("section", key);
          }}
        />
      )}
    </>
  );
}

function DossierView({
  projectId,
  dossier,
  section,
  onSection,
}: {
  projectId: string;
  dossier: DossierDetail;
  section: string | null;
  onSection: (key: string) => void;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [view, setView] = useState<"items" | "prd" | "prototype">("items");
  const has = (key: string) => dossier.sections.some((s) => s.key === key);
  const regenerate = useRegenerate(projectId, dossier.version);
  const writing = isWriting(dossier);
  const keys = dossier.sections.map((s) => s.key);
  const selected = section && keys.includes(section) ? section : (keys[0] ?? null);
  const current = dossier.sections.find((s) => s.key === selected) ?? null;
  const inSection = dossier.items.filter((i) => i.section === selected);
  const shown = inSection.filter((i) => matches(i, filter));
  const progress = reviewProgress(dossier.items);
  const stale = dossier.sections.filter((s) => s.stale);
  const status = DOSSIER_STATUS[dossier.status] ?? { tone: "idle" as Tone, label: dossier.status };

  return (
    <>
      <Card className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={status.tone} label={status.label} />
          <span className="text-sm text-muted-foreground">
            {dossier.depth} study of commit{" "}
            <code className="font-mono">{dossier.commit_sha.slice(0, 7)}</code>, started{" "}
            {formatDateTime(dossier.created_at)}
            {dossier.parent_version != null
              ? `, from version ${String(dossier.parent_version)}`
              : ""}
          </span>
          <a
            className="ml-auto inline-flex items-center gap-1 text-sm font-medium text-accent hover:underline"
            href={documentUrl(projectId, dossier.version)}
          >
            <Download aria-hidden="true" className="size-4" /> Download as Markdown
          </a>
        </div>
        {dossier.selected_strategy ? (
          <p className="text-sm">
            <span className="font-medium">Chosen strategy: </span>
            {STRATEGY_NAME[dossier.selected_strategy] ?? dossier.selected_strategy}
          </p>
        ) : dossier.sections.some((s) => s.key === "strategy" && s.status === "ready") ? (
          <p className="text-sm text-muted-foreground">
            No strategy is chosen yet. Approve one in Implementation strategies to choose it.
          </p>
        ) : null}
        {writing ? (
          <p className="flex items-center gap-2 text-sm" role="status" aria-live="polite">
            <Loader2 aria-hidden="true" className="size-4 animate-spin text-accent" />
            The agents are writing this study:{" "}
            {dossier.sections.filter((s) => s.status === "ready").length} of{" "}
            {dossier.sections.length} sections are ready. You can read and decide on what is there.
          </p>
        ) : (
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {[
              ["Decided", `${String(progress.decided)} of ${String(progress.total)}`],
              ["Approved", String(progress.approved)],
              ["Rejected", String(progress.rejected)],
              ["Deferred", String(progress.deferred)],
              ["Assumptions", String(dossier.items.filter((i) => i.basis === "assumption").length)],
            ].map(([label, value]) => (
              <div key={label} className="rounded-lg border border-border px-3 py-2">
                <dt className="text-xs text-muted-foreground">{label}</dt>
                <dd className="text-lg font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
        )}
        {stale.length > 0 && !writing ? (
          <div
            role="note"
            className="flex flex-wrap items-center gap-3 rounded-md border border-warning-fill bg-warning-fill/10 px-3 py-2 text-sm"
          >
            <AlertTriangle aria-hidden="true" className="size-4 shrink-0" />
            <span className="flex-1">
              {stale.map((s) => s.title).join(", ")} {stale.length === 1 ? "was" : "were"} written
              before your latest changes and may no longer follow from them.
            </span>
            <Button
              size="sm"
              variant="outline"
              disabled={regenerate.isPending}
              onClick={() => {
                regenerate.mutate(null);
              }}
            >
              {regenerate.isPending ? (
                <Loader2 aria-hidden="true" className="size-4 animate-spin" />
              ) : (
                <RefreshCw aria-hidden="true" className="size-4" />
              )}
              Write them again as version {dossier.version + 1}
            </Button>
          </div>
        ) : null}
        {regenerate.isError ? <ProblemAlert error={regenerate.error} /> : null}
        {dossier.parent_version != null ? (
          <Changes projectId={projectId} before={dossier.parent_version} after={dossier.version} />
        ) : null}
      </Card>

      {writing ? null : (
        <ApprovalPanel projectId={projectId} version={dossier.version} status={dossier.status} />
      )}

      {has("requirements") || has("prototype") ? (
        <div className="flex gap-1" role="group" aria-label="View">
          {(
            [
              ["items", "Review the items", true],
              ["prd", "Requirements document", has("requirements")],
              ["prototype", "Prototype", has("prototype")],
            ] as const
          )
            .filter(([, , offered]) => offered)
            .map(([value, label]) => (
              <button
                key={value}
                type="button"
                aria-pressed={view === value}
                onClick={() => {
                  setView(value);
                }}
                className={cn(
                  "rounded-md border px-3 py-1.5 text-sm",
                  view === value
                    ? "border-accent bg-accent-soft font-medium text-accent"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                {label}
              </button>
            ))}
        </div>
      ) : null}

      {view === "prd" ? (
        <PrdView projectId={projectId} version={dossier.version} />
      ) : view === "prototype" ? (
        <PrototypeView
          projectId={projectId}
          version={dossier.version}
          onOpenItem={() => {
            onSection("prototype");
            setView("items");
          }}
        />
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <nav aria-label="Sections of the study">
            <ul className="flex gap-1 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0">
              {dossier.sections.map((s) => (
                <li key={s.key} className="shrink-0">
                  <SectionTab
                    section={s}
                    active={s.key === selected}
                    onSelect={() => {
                      onSection(s.key);
                    }}
                  />
                </li>
              ))}
            </ul>
          </nav>

          <section aria-label={current?.title ?? "Section"} className="min-w-0 space-y-4">
            {current ? (
              <div>
                <h2 className="text-lg font-semibold">{current.title}</h2>
                <p className="text-sm text-muted-foreground">{current.summary}</p>
                {current.notes.length > 0 ? (
                  <details className="mt-2 text-sm text-muted-foreground">
                    <summary className="cursor-pointer">
                      {current.notes.length} thing{current.notes.length === 1 ? "" : "s"} the
                      platform removed or could not do
                    </summary>
                    <ul className="mt-1 list-disc space-y-1 pl-5">
                      {current.notes.map((note) => (
                        <li key={note}>{note}</li>
                      ))}
                    </ul>
                  </details>
                ) : null}
              </div>
            ) : null}
            <div className="flex flex-wrap gap-1" role="group" aria-label="Show">
              {FILTERS.map((option) => {
                const count = inSection.filter((i) => matches(i, option.value)).length;
                return (
                  <button
                    key={option.value}
                    type="button"
                    aria-pressed={filter === option.value}
                    onClick={() => {
                      setFilter(option.value);
                    }}
                    className={cn(
                      "rounded-full border px-3 py-1 text-sm",
                      filter === option.value
                        ? "border-accent bg-accent-soft font-medium text-accent"
                        : "border-border text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {option.label} <span className="tabular-nums">{count}</span>
                  </button>
                );
              })}
            </div>
            {current && current.status !== "ready" && inSection.length === 0 ? (
              <Card>
                <p className="flex items-center gap-2 text-sm" role="status">
                  {current.status === "writing" ? (
                    <Loader2 aria-hidden="true" className="size-4 animate-spin text-accent" />
                  ) : (
                    <Clock aria-hidden="true" className="size-4 text-muted-foreground" />
                  )}
                  {current.status === "writing"
                    ? "This section is being written."
                    : "This section waits for the sections it is written from."}
                </p>
              </Card>
            ) : shown.length === 0 ? (
              <EmptyState title="Nothing to show">
                {inSection.length === 0
                  ? "This section has no items."
                  : "No item of this section matches the filter."}
              </EmptyState>
            ) : (
              <ul className="space-y-3">
                {shown.map((item) => (
                  <li key={item.key}>
                    <ItemCard
                      projectId={projectId}
                      version={dossier.version}
                      item={item}
                      editable={dossier.editable}
                    />
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </>
  );
}

function PrdView({ projectId, version }: { projectId: string; version: number }) {
  const { document, summary } = usePrd(projectId, version, true);
  const figures = summary.data;
  return (
    <section aria-label="Requirements document" className="space-y-4">
      {figures ? (
        <Card className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold">Product requirements</h2>
            <a
              className="ml-auto inline-flex items-center gap-1 text-sm font-medium text-accent hover:underline"
              href={prdUrl(projectId, version)}
            >
              <Download aria-hidden="true" className="size-4" /> Download as Markdown
            </a>
          </div>
          <p className="text-sm text-muted-foreground">
            Assembled from the items as you have decided on them. A rejected item is not in it; a
            deferred one is under the optional future.
          </p>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {(
              [
                ["To preserve", figures.by_class.existing ?? 0],
                ["Needed for the migration", figures.by_class.mandatory ?? 0],
                ["Improvements", figures.by_class.improvement ?? 0],
                ["Optional future", figures.by_class.future ?? 0],
              ] as const
            ).map(([label, value]) => (
              <div key={label} className="rounded-lg border border-border px-3 py-2">
                <dt className="text-xs text-muted-foreground">{label}</dt>
                <dd className="text-lg font-semibold tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          <p className="text-sm">
            {figures.requirements} requirements, {figures.undecided} still to decide,{" "}
            {figures.verified} resting on the code. Strategy:{" "}
            {figures.strategy
              ? `${STRATEGY_NAME[figures.strategy] ?? figures.strategy} (${figures.strategy_basis})`
              : "none chosen yet"}
            .
          </p>
          {figures.phases.length > 0 ? (
            <ol className="space-y-1 text-sm">
              {figures.phases.map((phase) => (
                <li key={phase.phase}>
                  <span className="font-medium">
                    Phase {phase.phase}: {phase.name}
                  </span>{" "}
                  <span className="text-muted-foreground">
                    {phase.requirements.length} requirements, {phase.must} must
                  </span>
                </li>
              ))}
            </ol>
          ) : null}
        </Card>
      ) : summary.isError ? (
        <ProblemAlert error={summary.error} />
      ) : (
        <Skeleton className="h-32 w-full" />
      )}
      <Card className="min-w-0">
        {document.isPending ? (
          <Skeleton className="h-64 w-full" />
        ) : document.isError ? (
          <ProblemAlert error={document.error} onRetry={() => void document.refetch()} />
        ) : (
          <article aria-label="Product requirements document">
            <Markdown source={document.data} idPrefix="prd-" className="max-w-[80ch]" />
          </article>
        )}
      </Card>
    </section>
  );
}

function SectionTab({
  section,
  active,
  onSelect,
}: {
  section: DossierSection;
  active: boolean;
  onSelect: () => void;
}) {
  const waiting = section.status !== "ready";
  return (
    <button
      type="button"
      aria-current={active ? "page" : undefined}
      onClick={onSelect}
      className={cn(
        "flex min-h-10 w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm whitespace-nowrap",
        active
          ? "bg-accent-soft font-medium text-accent"
          : "text-muted-foreground hover:bg-muted hover:text-foreground",
      )}
    >
      <span className="flex-1">{section.title}</span>
      {section.status === "writing" ? (
        <Loader2 aria-label="Being written" className="size-3.5 animate-spin" />
      ) : waiting ? (
        <Clock aria-label="Waiting" className="size-3.5" />
      ) : section.stale ? (
        <AlertTriangle aria-label="Stale" className="size-3.5 text-amber-600" />
      ) : null}
      <span className="text-xs tabular-nums">{section.items}</span>
    </button>
  );
}

function Changes({
  projectId,
  before,
  after,
}: {
  projectId: string;
  before: number;
  after: number;
}) {
  const [open, setOpen] = useState(false);
  const diff = useDossierDiff(projectId, open ? before : null, open ? after : null);
  return (
    <details
      className="text-sm"
      onToggle={(e) => {
        setOpen(e.currentTarget.open);
      }}
    >
      <summary className="cursor-pointer font-medium">What changed since version {before}</summary>
      {diff.isPending ? (
        <Skeleton className="mt-2 h-12 w-full" />
      ) : diff.isError ? (
        <ProblemAlert error={diff.error} />
      ) : (
        <div className="mt-2 grid grid-cols-1 gap-3 md:grid-cols-3">
          {(
            [
              ["Added", diff.data.added],
              ["Changed", diff.data.changed],
              ["Withdrawn", diff.data.removed],
            ] as const
          ).map(([label, entries]) => (
            <div key={label}>
              <h3 className="font-medium">
                {label} <span className="tabular-nums">{entries.length}</span>
              </h3>
              <ul className="mt-1 space-y-1 text-muted-foreground">
                {entries.map((entry) => (
                  <li key={entry.key}>
                    <code className="font-mono text-xs">{entry.key}</code> {entry.title}
                    {entry.fields?.length ? ` (${entry.fields.join(", ")})` : ""}
                  </li>
                ))}
                {entries.length === 0 ? <li>Nothing</li> : null}
              </ul>
            </div>
          ))}
        </div>
      )}
    </details>
  );
}

/** A cited page's title, or its address when the page gave none. */
function sourceLabel(entry: Evidence): string {
  const title = (entry.title ?? "").trim();
  return title === "" ? (entry.url ?? entry.ref) : title;
}

function EvidenceList({ evidence }: { evidence: Evidence[] }) {
  return (
    <ul className="space-y-1 text-sm">
      {evidence.map((entry) => (
        <li key={`${entry.kind}:${entry.ref}:${entry.via ?? ""}`} className="flex gap-2">
          <span
            className={cn(
              "h-fit shrink-0 rounded border px-1.5 py-px text-xs",
              BASIS_CLASS[entry.kind] ?? BASIS_CLASS.assumption,
            )}
          >
            {entry.kind}
          </span>
          <span className="min-w-0 break-words">
            {entry.kind === "web" && entry.url ? (
              <>
                <a
                  className="font-medium text-accent hover:underline"
                  href={entry.url}
                  target="_blank"
                  rel="noreferrer noopener"
                >
                  {sourceLabel(entry)}
                </a>
                {entry.retrieved_at ? `, read ${entry.retrieved_at.slice(0, 10)}` : ""}
                {entry.quote ? (
                  <span className="block text-muted-foreground">“{entry.quote}”</span>
                ) : null}
              </>
            ) : entry.kind === "code" ? (
              <code className="font-mono text-xs">{entry.ref}</code>
            ) : (
              entry.ref
            )}
            {entry.via ? (
              <span className="text-muted-foreground"> (through {entry.via})</span>
            ) : null}
            {entry.note ? <span className="text-muted-foreground"> · {entry.note}</span> : null}
          </span>
        </li>
      ))}
    </ul>
  );
}

function ItemCard({
  projectId,
  version,
  item,
  editable,
}: {
  projectId: string;
  version: number;
  item: DossierItem;
  editable: boolean;
}) {
  const patch = usePatchItem(projectId, version);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(item.title);
  const [body, setBody] = useState(item.body_md);
  const [itemClass, setItemClass] = useState<ItemClass>(asClass(item.item_class));
  const [note, setNote] = useState(item.note ?? "");
  const accepted = Array.isArray(item.data.accepts_difference)
    ? item.data.accepts_difference.filter((e): e is string => typeof e === "string")
    : [];
  const [differs, setDiffers] = useState(accepted.join(", "));
  const [answer, setAnswer] = useState(
    typeof item.data.answer === "string" ? item.data.answer : "",
  );
  const question = item.kind === "question";
  const figures = assumedFigures(item);
  const options = Array.isArray(item.data.options)
    ? item.data.options.filter((o): o is string => typeof o === "string")
    : [];
  const send = (change: Parameters<typeof patch.mutate>[0]["patch"], done?: () => void) => {
    patch.mutate({ key: item.key, patch: change }, done ? { onSuccess: done } : {});
  };
  const decide = (status: Decision) => {
    send({ status: item.status === status ? "proposed" : status });
  };

  return (
    <Card
      className={cn(
        "space-y-3",
        item.status === "rejected" && "opacity-75",
        item.stale && "border-l-4 border-l-warning",
      )}
    >
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-xs text-muted-foreground">
            {item.key}
            {item.revision > 1 ? ` · revision ${String(item.revision)}` : ""}
            {item.origin === "person" ? " · your wording" : ""}
          </p>
          <h3 className="font-semibold break-words">{item.title}</h3>
        </div>
        {question ? null : (
          <StatusBadge
            tone={ITEM_TONE[item.status] ?? "idle"}
            label={STATUS_LABEL[item.status] ?? item.status}
          />
        )}
      </div>
      <div className="flex flex-wrap gap-1.5 text-xs">
        <span className="rounded-full border border-border px-2 py-0.5">
          {CLASS_LABEL[item.item_class] ?? item.item_class}
        </span>
        <span
          className={cn(
            "rounded-full border px-2 py-0.5",
            BASIS_CLASS[item.basis] ?? BASIS_CLASS.assumption,
          )}
        >
          {BASIS_LABEL[item.basis] ?? item.basis}
        </span>
        {item.confidence != null ? (
          <span className="rounded-full border border-border px-2 py-0.5">
            Confidence {Math.round(item.confidence * 100)}%
          </span>
        ) : null}
        {item.stale ? (
          <span className="rounded-full border border-amber-500/40 px-2 py-0.5 text-amber-700 dark:text-amber-400">
            Stale: written before a later change
          </span>
        ) : null}
      </div>

      {editing ? (
        <form
          className="space-y-3"
          aria-label={`Edit ${item.key}`}
          onSubmit={(event) => {
            event.preventDefault();
            send({ title, body_md: body, item_class: itemClass }, () => {
              setEditing(false);
            });
          }}
        >
          <Field label="Title">
            {(props) => (
              <Input
                {...props}
                required
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Text">
            {(props) => (
              <Textarea
                {...props}
                rows={6}
                value={body}
                onChange={(e) => {
                  setBody(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="What it is">
            {(props) => (
              <Select
                {...props}
                value={itemClass}
                onChange={(e) => {
                  setItemClass(asClass(e.target.value));
                }}
              >
                {Object.entries(CLASS_LABEL).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={patch.isPending}>
              Save as a new revision
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setEditing(false);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : item.body_md.trim() ? (
        <Markdown
          source={item.body_md}
          idPrefix={`${item.key}-`}
          className="max-w-[80ch] text-sm"
        />
      ) : null}

      {figures.length > 0 ? (
        <p className="flex items-start gap-2 text-sm text-amber-700 dark:text-amber-400">
          <AlertTriangle aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          The figures here ({figures.join(", ")}) have no cited source and no statement from you
          behind them. Treat them as assumptions.
        </p>
      ) : null}

      <details className="text-sm">
        <summary className="cursor-pointer text-muted-foreground">
          What it rests on ({item.evidence.length})
        </summary>
        <div className="mt-2">
          <EvidenceList evidence={item.evidence} />
        </div>
      </details>

      {question ? (
        <form
          className="space-y-2"
          aria-label={`Answer ${item.key}`}
          onSubmit={(event) => {
            event.preventDefault();
            send({ answer });
          }}
        >
          {options.length > 0 ? (
            <div className="flex flex-wrap gap-1">
              {options.map((option) => (
                <button
                  key={option}
                  type="button"
                  disabled={!editable}
                  aria-pressed={answer === option}
                  onClick={() => {
                    setAnswer(option);
                  }}
                  className={cn(
                    "rounded-full border px-3 py-1 text-sm",
                    answer === option
                      ? "border-accent bg-accent-soft text-accent"
                      : "border-border hover:border-foreground/25",
                  )}
                >
                  {option}
                </button>
              ))}
            </div>
          ) : null}
          <Field label="Your answer">
            {(props) => (
              <Textarea
                {...props}
                rows={2}
                disabled={!editable}
                value={answer}
                onChange={(e) => {
                  setAnswer(e.target.value);
                }}
              />
            )}
          </Field>
          <Button
            type="submit"
            size="sm"
            disabled={!editable || patch.isPending || answer.trim() === ""}
          >
            Save the answer
          </Button>
        </form>
      ) : editable && !editing ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant={item.status === "approved" ? "default" : "outline"}
              aria-pressed={item.status === "approved"}
              disabled={patch.isPending}
              onClick={() => {
                decide("approved");
              }}
            >
              <Check aria-hidden="true" className="size-4" />{" "}
              {item.kind === "strategy" ? "Choose this strategy" : "Approve"}
            </Button>
            <Button
              size="sm"
              variant={item.status === "rejected" ? "default" : "outline"}
              aria-pressed={item.status === "rejected"}
              disabled={patch.isPending}
              onClick={() => {
                decide("rejected");
              }}
            >
              <X aria-hidden="true" className="size-4" /> Reject
            </Button>
            <Button
              size="sm"
              variant={item.status === "deferred" ? "default" : "outline"}
              aria-pressed={item.status === "deferred"}
              disabled={patch.isPending}
              onClick={() => {
                decide("deferred");
              }}
            >
              <Clock aria-hidden="true" className="size-4" /> Defer
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setTitle(item.title);
                setBody(item.body_md);
                setItemClass(asClass(item.item_class));
                setEditing(true);
              }}
            >
              <Pencil aria-hidden="true" className="size-4" /> Edit
            </Button>
          </div>
          <form
            className="flex flex-wrap items-end gap-2"
            aria-label={`Note on ${item.key}`}
            onSubmit={(event) => {
              event.preventDefault();
              send({ note });
            }}
          >
            <div className="min-w-48 flex-1">
              <Field label="Your note (optional)">
                {(props) => (
                  <Input
                    {...props}
                    value={note}
                    onChange={(e) => {
                      setNote(e.target.value);
                    }}
                  />
                )}
              </Field>
            </div>
            <Button
              type="submit"
              size="sm"
              variant="outline"
              disabled={patch.isPending || note === (item.note ?? "")}
            >
              Save note
            </Button>
          </form>
          {item.item_class === "existing" ? null : (
            <details className="text-sm" open={accepted.length > 0}>
              <summary className="cursor-pointer text-muted-foreground">
                Known difference{accepted.length > 0 ? `: ${accepted.join(", ")}` : ""}
              </summary>
              <form
                className="mt-2 flex flex-wrap items-end gap-2"
                aria-label={`Known difference of ${item.key}`}
                onSubmit={(event) => {
                  event.preventDefault();
                  send({
                    accepts_difference: differs
                      .split(",")
                      .map((e) => e.trim())
                      .filter((e) => e !== ""),
                  });
                }}
              >
                <div className="min-w-48 flex-1">
                  <Field
                    label="Endpoints that may answer differently after the migration"
                    hint="Such as POST /posts. Approved with this item; every other answer must stay the same."
                  >
                    {(props) => (
                      <Input
                        {...props}
                        value={differs}
                        onChange={(e) => {
                          setDiffers(e.target.value);
                        }}
                      />
                    )}
                  </Field>
                </div>
                <Button
                  type="submit"
                  size="sm"
                  variant="outline"
                  disabled={patch.isPending || differs === accepted.join(", ")}
                >
                  Save
                </Button>
              </form>
            </details>
          )}
        </div>
      ) : item.note ? (
        <p className="text-sm text-muted-foreground">Note: {item.note}</p>
      ) : null}
      {patch.isError ? <ProblemAlert error={patch.error} /> : null}
    </Card>
  );
}
