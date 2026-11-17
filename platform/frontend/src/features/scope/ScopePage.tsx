import {
  Check,
  ChevronDown,
  FileText,
  Layers,
  ListTree,
  Loader2,
  type LucideIcon,
  Quote,
  RefreshCw,
  Rocket,
  Search,
  Sparkles,
  Users,
  XCircle,
} from "lucide-react";
import {
  memo,
  type ReactNode,
  useCallback,
  useDeferredValue,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useNavigate, useParams } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import { canControlRuns, useStartRun } from "@/features/execution/queries";
import { activeRun, useExecution } from "@/features/execution/store";
import { useProject } from "@/features/projects/queries";
import { PRIORITY_LABEL } from "@/features/requirements/labels";
import {
  readableProblem,
  type Scope,
  type ScopeChoice,
  type ScopeItem,
  SCOPE_OPS,
  useApproveScope,
  useProposeScope,
  useScope,
} from "@/features/scope/queries";
import {
  approvalChoices,
  type Choice,
  type Choices,
  choiceOf,
  count,
  effort,
  failureText,
  filterItems,
  groupByModule,
  groupByRelease,
  initialChoices,
  type ModuleGroup,
  NO_FILTER,
  parseModules,
  parseReleases,
  parseRoles,
  priorityOptions,
  type ReleaseGroup,
  releaseLabel,
  releaseOptions,
  type RoleInfo,
  type ScopeFilter,
  scopeState,
  scopeTotals,
  selectionOf,
  SIZE_HINT,
  summaryLine,
  TIER_FILTERS,
  TIER_LABEL,
  type TierFilter,
  tierCounts,
  type Totals,
  withChoice,
  withSelection,
} from "@/features/scope/scope-totals";
import { formatDateTime, formatTime, formatUsdNumber } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

const WRITERS_ONLY = "Only project editors and maintainers can change the scope or start builds.";
const ACCENT = "bg-accent text-accent-foreground hover:bg-accent/90";

/** Starting a (new) proposal, as every state that offers it needs it. */
interface ProposeControl {
  canWrite: boolean;
  missing: boolean;
  pending: boolean;
  onPropose: () => void;
}

/**
 * `/projects/:projectId/scope`: before a build, the product proposed from the PRD (domain, roles,
 * modules, features in three tiers). The person selects features, sets their priority and
 * release, approves, then builds release by release; release 1 is the MVP.
 */
export function ScopePage() {
  const { projectId = "" } = useParams();
  return <ScopeView key={projectId} projectId={projectId} />;
}

function ScopeView({ projectId }: { projectId: string }) {
  const project = useProject(projectId);
  const canWrite = canControlRuns(project.data?.my_role);
  const { available, query } = useScope(projectId);
  const propose = useProposeScope(projectId);
  // Approval lives here, not in the proposal view: that view unmounts when the scope it shows
  // turns `approved`, and the approval's own callbacks still have to run.
  const approve = useApproveScope(projectId);
  // Said once the role is known, so it never flashes while the project loads.
  const note = project.data && !canWrite ? WRITERS_ONLY : null;
  const control: ProposeControl = {
    canWrite,
    missing: propose.available === "missing",
    pending: propose.mutation.isPending,
    onPropose: () => {
      propose.mutation.mutate(undefined, {
        onError: (error) => {
          toast.error("Could not start the proposal", readableProblem(error));
        },
      });
    },
  };

  if (available === "missing") {
    return (
      <Frame>
        <Header />
        <WaitingOnBackend operation={SCOPE_OPS.get} feature="The product scope" phase="P4" />
      </Frame>
    );
  }
  if (query.isPending) {
    return (
      <Frame>
        <Header />
        <div className="space-y-3">
          <Skeleton className="h-36 w-full" />
          <Skeleton className="h-72 w-full" />
        </div>
      </Frame>
    );
  }
  if (query.isError) {
    return (
      <Frame>
        <Header />
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      </Frame>
    );
  }

  const scope = query.data;
  switch (scopeState(scope)) {
    case "none":
      return (
        <Frame>
          <Header />
          <EmptyState
            title="No product scope yet"
            action={<ProposeAction control={control} label="Analyse product" note={note} />}
          >
            Before a build, the platform reads the project&apos;s PRD and proposes the whole
            product: its domain, user roles, modules and features. You choose the features to build
            and their release, then approve. Only what the PRD states is selected for you.
          </EmptyState>
        </Frame>
      );
    case "proposing":
      return (
        <Frame>
          <Header />
          <Proposing scope={scope} />
        </Frame>
      );
    case "failed":
      return (
        <Frame>
          <Header />
          <Failed scope={scope} control={control} note={note} />
        </Frame>
      );
    case "proposed":
      return (
        <ProposedScope
          key={scope.id ?? ""}
          scope={scope}
          control={control}
          note={note}
          approveMissing={approve.available === "missing"}
          approving={approve.mutation.isPending}
          onApprove={(items) => {
            approve.mutation.mutate(
              { scopeId: scope.id ?? "", items },
              {
                onSuccess: () => {
                  toast.ok(
                    "Scope approved",
                    "The selected features are now confirmed requirements. Build the MVP when you are ready.",
                  );
                },
                onError: (error) => {
                  toast.error("Could not approve the scope", readableProblem(error));
                },
              },
            );
          }}
        />
      );
    case "approved":
      return <ApprovedScope projectId={projectId} scope={scope} control={control} note={note} />;
    case "other":
      return (
        <Frame>
          <Header />
          <EmptyState
            title={`The latest proposal is ${(scope.status ?? "unknown").replaceAll("_", " ")}`}
            action={<ProposeAction control={control} label="Propose again" note={note} />}
          >
            Start a new proposal to review the product scope.
          </EmptyState>
        </Frame>
      );
  }
}

// ---------------------------------------------------------------- layout

/** A scrolling page with an optional bar pinned under it. */
function Frame({ children, footer }: { children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-6xl space-y-5 p-4 md:p-6">{children}</div>
      </div>
      {footer}
    </div>
  );
}

function Header({ actions }: { actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div className="max-w-3xl space-y-1">
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <ListTree aria-hidden="true" className="size-6 text-accent" /> Product scope
        </h1>
        <p className="text-sm text-muted-foreground">
          The whole product, proposed from the PRD: what the documents ask for, what a production
          application of this kind normally has, and optional extras. Choose what to build and in
          which release; release 1 is the MVP.
        </p>
      </div>
      {/* Right-aligned even when wrapped under the title, so its popover opens on screen. */}
      {actions ? <div className="ml-auto flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

function facts(...parts: (string | null)[]): string[] {
  return parts.filter((part): part is string => part !== null);
}

interface OverviewProps {
  scope: Scope;
  roles: readonly RoleInfo[];
  status: { tone: Tone; label: string };
  details: string[];
  note: string | null;
}

/** Domain, summary and roles: what the analyst understood the product to be. */
function Overview({ scope, roles, status, details, note }: OverviewProps) {
  const headingId = useId();
  const domain = scope.domain?.trim() ?? "";
  return (
    <section
      aria-labelledby={headingId}
      className="space-y-3 rounded-xl border border-border bg-card p-4 shadow-sm md:p-5"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <StatusBadge tone={status.tone} label={status.label} />
        <p className="tabular text-xs text-muted-foreground">{details.join(" · ")}</p>
      </div>
      <h2 id={headingId} className="text-lg font-semibold">
        {domain !== "" ? domain : "The proposed product"}
      </h2>
      {scope.summary ? (
        <p className="max-w-4xl text-sm whitespace-pre-wrap">{scope.summary}</p>
      ) : null}
      {roles.length > 0 ? (
        <div className="space-y-1.5">
          <h3 className="text-xs font-medium text-muted-foreground">User roles</h3>
          <ul className="flex flex-wrap gap-1.5">
            {roles.map((role, index) => (
              <li
                key={`${String(index)}-${role.name}`}
                title={role.description || undefined}
                className="inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium"
              >
                <Users aria-hidden="true" className="size-3 text-muted-foreground" />
                {role.name}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {note ? <p className="text-xs text-muted-foreground">{note}</p> : null}
    </section>
  );
}

// ---------------------------------------------------------------- no proposal, proposing, failed

function ProposeAction({
  control,
  label,
  note,
  align = "center",
}: {
  control: ProposeControl;
  label: string;
  note: string | null;
  align?: "center" | "start";
}) {
  if (control.missing) {
    return (
      <WaitingOnBackend
        compact
        operation={SCOPE_OPS.propose}
        feature="Proposing the product"
        phase="P4"
      />
    );
  }
  if (!control.canWrite) {
    return note ? <p className="text-xs text-muted-foreground">{note}</p> : null;
  }
  return (
    <div
      className={cn("flex flex-col gap-1.5", align === "center" ? "items-center" : "items-start")}
    >
      <Button onClick={control.onPropose} disabled={control.pending} className={ACCENT}>
        {control.pending ? (
          <Loader2 aria-hidden="true" className="size-4 animate-spin" />
        ) : (
          <Sparkles aria-hidden="true" className="size-4" />
        )}
        {label}
      </Button>
      <p className="text-xs text-muted-foreground">
        Takes one to three minutes and spends this project&apos;s AI budget.
      </p>
    </div>
  );
}

function Proposing({ scope }: { scope: Scope }) {
  const started = facts(
    scope.version === null ? null : `Version ${String(scope.version)}`,
    scope.created_at ? `started at ${formatTime(scope.created_at)}` : null,
  ).join(", ");
  return (
    <section
      aria-label="Proposal in progress"
      className="flex flex-col items-center gap-3 rounded-xl border border-border bg-card px-6 py-12 text-center"
    >
      <Loader2 aria-hidden="true" className="size-8 animate-spin text-accent" />
      <p role="status" className="text-lg font-semibold">
        Reading the PRD and proposing the product…
      </p>
      <p className="max-w-md text-sm text-muted-foreground">
        {started ? `${started}. ` : ""}This usually takes one to three minutes; the page updates by
        itself.
      </p>
    </section>
  );
}

function Failed({
  scope,
  control,
  note,
}: {
  scope: Scope;
  control: ProposeControl;
  note: string | null;
}) {
  const reason = failureText(scope.error);
  return (
    <section
      role="alert"
      className="space-y-3 rounded-lg border border-destructive/40 bg-destructive/5 p-4 text-sm"
    >
      <p className="flex items-center gap-2 font-medium text-destructive">
        <XCircle aria-hidden="true" className="size-4 shrink-0" /> The proposal failed
      </p>
      <p>{reason}</p>
      {scope.error && reason !== scope.error ? (
        <p className="font-mono text-xs break-all text-muted-foreground">{scope.error}</p>
      ) : null}
      <ProposeAction control={control} label="Try again" note={note} align="start" />
    </section>
  );
}

/** "Propose again" with a confirmation: a new version replaces what is on the screen. */
function ProposeAgain({
  control,
  label,
  detail,
}: {
  control: ProposeControl;
  label: string;
  detail: string;
}) {
  if (!control.canWrite || control.missing) return null;
  return (
    <Popover
      label={label}
      className="w-80"
      trigger={(props) => (
        <Button {...props} size="sm" variant="outline" disabled={control.pending}>
          {control.pending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <RefreshCw aria-hidden="true" className="size-4" />
          )}
          {label}
        </Button>
      )}
    >
      {(close) => (
        <div className="space-y-3 p-4 text-sm">
          <p className="font-medium">{label}?</p>
          <p className="text-muted-foreground">{detail}</p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={close}>
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={() => {
                close();
                control.onPropose();
              }}
            >
              Start a new proposal
            </Button>
          </div>
        </div>
      )}
    </Popover>
  );
}

// ---------------------------------------------------------------- proposed: review and approve

interface ProposedProps {
  scope: Scope;
  control: ProposeControl;
  note: string | null;
  approveMissing: boolean;
  approving: boolean;
  onApprove: (items: ScopeChoice[]) => void;
}

function ProposedScope({
  scope,
  control,
  note,
  approveMissing,
  approving,
  onApprove,
}: ProposedProps) {
  const items = scope.items;
  const modules = useMemo(() => parseModules(scope.modules), [scope.modules]);
  const roles = useMemo(() => parseRoles(scope.roles), [scope.roles]);
  // The person's choices stay on this page until approval; the stored defaults start them.
  const [choices, setChoices] = useState<Record<string, Choice>>(() => initialChoices(items));
  const [filter, setFilter] = useState<ScopeFilter>(NO_FILTER);
  const shown = useDeferredValue(filter);
  const groups = useMemo(
    () => groupByModule(filterItems(items, shown, modules), modules),
    [items, shown, modules],
  );
  const totals = useMemo(() => scopeTotals(items, choices), [items, choices]);
  const counts = useMemo(() => tierCounts(items), [items]);
  const moduleCount = useMemo(() => new Set(items.map((item) => item.module_key)).size, [items]);
  const readOnly = !control.canWrite;
  const filtered = shown.tier !== "all" || shown.q.trim() !== "";

  const onChoice = useCallback((item: ScopeItem, patch: Partial<Choice>) => {
    setChoices((current) => withChoice(current, item, patch));
  }, []);
  const onModule = useCallback((moduleItems: readonly ScopeItem[], selected: boolean) => {
    setChoices((current) => withSelection(current, moduleItems, selected));
  }, []);

  const approveReason = readOnly
    ? WRITERS_ONLY
    : approveMissing
      ? "Approving the scope is not served by the API yet"
      : totals.features === 0
        ? "Select at least one feature to build"
        : null;
  const next = (scope.version ?? 0) + 1;

  return (
    <Frame
      footer={
        <SummaryBar
          totals={totals}
          unselected={items.length - totals.features}
          disabledReason={approveReason}
          pending={approving}
          onApprove={() => {
            onApprove(approvalChoices(items, choices));
          }}
        />
      }
    >
      <Header
        actions={
          <ProposeAgain
            control={control}
            label="Propose again"
            detail={`The analyst reads the PRD again and writes version ${String(next)}. This version and the choices made on this page are replaced.`}
          />
        }
      />
      <Overview
        scope={scope}
        roles={roles}
        status={{ tone: "warn", label: "Waiting for review" }}
        details={facts(
          scope.version === null ? null : `Version ${String(scope.version)}`,
          `${count(items.length, "feature")} in ${count(moduleCount, "module")}`,
          scope.created_at ? `proposed ${formatDateTime(scope.created_at)}` : null,
          scope.cost_usd ? `analysis cost ${formatUsd(scope.cost_usd)}` : null,
        )}
        note={note}
      />
      <Toolbar filter={filter} counts={counts} onChange={setFilter} />
      {groups.length === 0 ? (
        <EmptyState
          title="No features match"
          action={
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setFilter(NO_FILTER);
              }}
            >
              Clear filters
            </Button>
          }
        >
          Choose another tier or change the search.
        </EmptyState>
      ) : (
        <div className="space-y-4">
          {groups.map((group) => (
            <ModuleSection
              key={group.module.key}
              group={group}
              choices={choices}
              readOnly={readOnly}
              filtered={filtered}
              onChoice={onChoice}
              onModule={onModule}
            />
          ))}
        </div>
      )}
    </Frame>
  );
}

function Toolbar({
  filter,
  counts,
  onChange,
}: {
  filter: ScopeFilter;
  counts: Record<TierFilter, number>;
  onChange: (filter: ScopeFilter) => void;
}) {
  const name = useId();
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <fieldset className="flex w-fit max-w-full rounded-lg border border-border bg-card p-0.5">
        <legend className="sr-only">Tier</legend>
        {TIER_FILTERS.map((tier) => (
          <label
            key={tier.id}
            className={cn(
              // `relative` keeps the visually hidden radio inside its pill.
              "relative flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-sm whitespace-nowrap text-muted-foreground hover:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
              filter.tier === tier.id && "bg-muted font-medium text-foreground",
            )}
          >
            <input
              type="radio"
              name={name}
              value={tier.id}
              checked={filter.tier === tier.id}
              onChange={() => {
                onChange({ ...filter, tier: tier.id });
              }}
              className="sr-only"
            />
            {tier.label}{" "}
            <span className="tabular hidden text-xs text-muted-foreground sm:inline">
              {counts[tier.id]}
            </span>
          </label>
        ))}
      </fieldset>
      <label className="relative block w-full sm:w-64">
        <span className="sr-only">Search features</span>
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground"
        />
        <Input
          type="search"
          className="pl-8"
          placeholder="Search features"
          value={filter.q}
          onChange={(e) => {
            onChange({ ...filter, q: e.target.value });
          }}
        />
      </label>
    </div>
  );
}

interface ModuleSectionProps {
  group: ModuleGroup;
  choices: Choices;
  readOnly: boolean;
  /** A filter hides some of the module's features: its checkbox acts on the shown ones. */
  filtered: boolean;
  onChoice: (item: ScopeItem, patch: Partial<Choice>) => void;
  onModule: (items: readonly ScopeItem[], selected: boolean) => void;
}

function ModuleSection({
  group,
  choices,
  readOnly,
  filtered,
  onChoice,
  onModule,
}: ModuleSectionProps) {
  const headingId = useId();
  const selection = selectionOf(group.items, choices);
  return (
    <section
      aria-labelledby={headingId}
      className="overflow-hidden rounded-xl border border-border bg-card"
    >
      <div className="flex items-start gap-3 border-b border-border bg-muted/40 px-3 py-2.5 md:px-4">
        <input
          type="checkbox"
          className="mt-1 size-4 shrink-0 accent-[#2563EB]"
          aria-label={`${filtered ? "All shown features" : "All features"} in ${group.module.name}`}
          checked={selection.state === "all"}
          ref={(element) => {
            if (element) element.indeterminate = selection.state === "some";
          }}
          disabled={readOnly}
          onChange={(e) => {
            onModule(group.items, e.target.checked);
          }}
        />
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="font-semibold">
            {group.module.name}
          </h2>
          {group.module.purpose ? (
            <p className="text-sm text-muted-foreground">{group.module.purpose}</p>
          ) : null}
        </div>
        <span className="tabular shrink-0 pt-0.5 text-xs whitespace-nowrap text-muted-foreground">
          {selection.selected}/{selection.total} selected
        </span>
      </div>
      <ul className="divide-y divide-border">
        {group.items.map((item) => (
          <FeatureRow
            key={item.id}
            item={item}
            choice={choiceOf(choices, item)}
            readOnly={readOnly}
            onChoice={onChoice}
          />
        ))}
      </ul>
    </section>
  );
}

interface FeatureRowProps {
  item: ScopeItem;
  choice: Choice;
  readOnly: boolean;
  onChoice: (item: ScopeItem, patch: Partial<Choice>) => void;
}

/** One feature: select it, set its priority and release, read its details. */
const FeatureRow = memo(function FeatureRow({ item, choice, readOnly, onChoice }: FeatureRowProps) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <li className={cn("px-3 py-3 md:px-4", choice.selected && "bg-accent-soft/40")}>
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2 lg:flex-nowrap lg:items-center">
        <input
          id={`${id}-select`}
          type="checkbox"
          className="mt-1 size-4 shrink-0 accent-[#2563EB] lg:mt-0"
          checked={choice.selected}
          disabled={readOnly}
          onChange={(e) => {
            onChoice(item, { selected: e.target.checked });
          }}
        />
        <div className="min-w-0 flex-1">
          <label
            htmlFor={`${id}-select`}
            className={cn("font-medium", !readOnly && "cursor-pointer")}
          >
            {item.title}
          </label>
          {item.story ? (
            <p className="line-clamp-2 text-sm text-muted-foreground lg:line-clamp-1">
              {item.story}
            </p>
          ) : null}
        </div>
        <div className="flex w-full flex-wrap items-center gap-2 pl-7 lg:w-auto lg:shrink-0 lg:pl-0">
          <TierBadge tier={item.tier} />
          <SizeBadge size={item.size} />
          <Select
            aria-label={`Priority of ${item.title}`}
            className="h-8 w-auto py-0 text-xs"
            value={choice.priority}
            disabled={readOnly}
            onChange={(e) => {
              onChoice(item, { priority: e.target.value });
            }}
          >
            {priorityOptions(choice.priority).map((priority) => (
              <option key={priority} value={priority}>
                {PRIORITY_LABEL[priority] ?? priority}
              </option>
            ))}
          </Select>
          <Select
            aria-label={`Release of ${item.title}`}
            className="h-8 w-auto py-0 text-xs"
            value={String(choice.release)}
            disabled={readOnly}
            onChange={(e) => {
              onChoice(item, { release: Number(e.target.value) });
            }}
          >
            {releaseOptions(choice.release).map((release) => (
              <option key={release} value={release}>
                {releaseLabel(release)}
              </option>
            ))}
          </Select>
          <DetailsToggle
            open={open}
            controls={`${id}-details`}
            title={item.title}
            onToggle={() => {
              setOpen((value) => !value);
            }}
          />
        </div>
      </div>
      {open ? <FeatureDetails id={`${id}-details`} item={item} indent /> : null}
    </li>
  );
});

interface SummaryProps {
  totals: Totals;
  unselected: number;
  disabledReason: string | null;
  pending: boolean;
  onApprove: () => void;
}

/** Pinned under the list: what the selection means per release, and approval. */
function SummaryBar({ totals, unselected, disabledReason, pending, onApprove }: SummaryProps) {
  return (
    <section
      aria-label="Selection summary"
      className="shrink-0 border-t border-border bg-card px-4 py-3 shadow-[0_-2px_8px_rgb(0_0_0/0.05)] md:px-6"
    >
      <div className="mx-auto flex max-w-6xl flex-col gap-3 lg:flex-row lg:items-center">
        <ul
          aria-label="Selected features per release"
          className="flex min-w-0 flex-1 gap-2 overflow-x-auto [scrollbar-width:thin] sm:flex-wrap sm:overflow-visible"
        >
          {totals.releases.length === 0 ? (
            <li className="py-1.5 text-sm text-muted-foreground">No features selected yet.</li>
          ) : (
            totals.releases.map((r) => (
              <li
                key={r.release}
                className="shrink-0 rounded-lg border border-border px-2.5 py-1.5 text-xs"
              >
                <span className="block font-medium">{releaseLabel(r.release)}</span>
                <span className="tabular block text-muted-foreground">{summaryLine(r)}</span>
              </li>
            ))
          )}
        </ul>
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 lg:justify-end">
          <p className="text-sm" aria-live="polite">
            <span className="text-muted-foreground">Total </span>
            <span className="tabular font-semibold">{summaryLine(totals)}</span>
          </p>
          <ApproveButton
            totals={totals}
            unselected={unselected}
            disabledReason={disabledReason}
            pending={pending}
            onApprove={onApprove}
          />
        </div>
      </div>
    </section>
  );
}

function ApproveButton({ totals, unselected, disabledReason, pending, onApprove }: SummaryProps) {
  return (
    <Popover
      label="Approve scope"
      // The bar sits at the bottom of the screen: open upwards, from the right edge.
      className="top-auto bottom-full mt-0 mb-2 w-96"
      rootClassName="ml-auto"
      trigger={(props) => (
        <Button
          {...props}
          disabled={disabledReason !== null || pending}
          title={disabledReason ?? "Approve the selected features"}
          className={ACCENT}
        >
          {pending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <Check aria-hidden="true" className="size-4" />
          )}
          Approve scope
        </Button>
      )}
    >
      {(close) => (
        <form
          className="space-y-3 p-4 text-sm"
          onSubmit={(event) => {
            event.preventDefault();
            close();
            onApprove();
          }}
        >
          <p className="font-medium">Approve {count(totals.features, "feature")}?</p>
          <p className="text-muted-foreground">
            They become confirmed requirements with their acceptance criteria, each in the release
            you chose.
            {unselected > 0
              ? ` The ${count(unselected, "feature")} left out ${unselected === 1 ? "stays" : "stay"} in this proposal, unbuilt.`
              : ""}
          </p>
          <ul className="space-y-1 rounded-md border border-border p-2">
            {totals.releases.map((r) => (
              <li key={r.release} className="flex flex-wrap justify-between gap-x-3">
                <span>{releaseLabel(r.release)}</span>
                <span className="tabular text-muted-foreground">{summaryLine(r)}</span>
              </li>
            ))}
          </ul>
          <p className="text-xs text-muted-foreground">
            Tasks and costs are rough estimates from each feature&apos;s size, not a quote.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={close}>
              Cancel
            </Button>
            <Button type="submit" size="sm" className={ACCENT}>
              Approve {count(totals.features, "feature")}
            </Button>
          </div>
        </form>
      )}
    </Popover>
  );
}

// ---------------------------------------------------------------- approved: build release by release

function ApprovedScope({
  projectId,
  scope,
  control,
  note,
}: {
  projectId: string;
  scope: Scope;
  control: ProposeControl;
  note: string | null;
}) {
  const navigate = useNavigate();
  const modules = useMemo(() => parseModules(scope.modules), [scope.modules]);
  const roles = useMemo(() => parseRoles(scope.roles), [scope.roles]);
  const releases = useMemo(
    () => groupByRelease(scope.items, modules, parseReleases(scope.releases)),
    [scope.items, modules, scope.releases],
  );
  const start = useStartRun(projectId);
  // One run at a time per project: the API refuses a second while one is going on.
  const run = useExecution(activeRun);
  const selected = scope.items.filter((item) => item.selected).length;
  const buildReason = !control.canWrite
    ? WRITERS_ONLY
    : start.available === "missing"
      ? "Starting a build is not served by the API yet"
      : run
        ? `Run #${String(run.run_no)} is still going on; start the next build when it ends.`
        : null;

  const build = (release: number) => {
    start.mutation.mutate(
      { mode: "build", release },
      {
        onSuccess: (created) => {
          toast.ok(
            release === 1 ? "Building the MVP" : `Building release ${String(release)}`,
            `Run #${String(created.run_no)} is queued.`,
          );
          void navigate(projectUrl(projectId, "office"));
        },
        onError: (error) => {
          toast.error("Could not start the build", readableProblem(error));
        },
      },
    );
  };

  return (
    <Frame>
      <Header
        actions={
          <ProposeAgain
            control={control}
            label="Propose a new version"
            detail={`The analyst reads the PRD again and proposes version ${String((scope.version ?? 0) + 1)} for you to review. The features approved in this version stay confirmed requirements.`}
          />
        }
      />
      <Overview
        scope={scope}
        roles={roles}
        status={{ tone: "ok", label: "Approved" }}
        details={facts(
          scope.version === null ? null : `Version ${String(scope.version)}`,
          `${count(selected, "feature")} in ${count(releases.length, "release")}`,
          scope.approved_at ? `approved ${formatDateTime(scope.approved_at)}` : null,
          scope.items.length > selected
            ? `${String(scope.items.length - selected)} left out`
            : null,
        )}
        note={note}
      />
      {releases.length === 0 ? (
        <EmptyState title="No features were approved">
          Propose a new version to choose features to build.
        </EmptyState>
      ) : (
        releases.map((group) => (
          <ReleaseSection
            key={group.release}
            group={group}
            disabledReason={buildReason}
            busy={start.mutation.isPending}
            pending={start.mutation.isPending && start.mutation.variables.release === group.release}
            onBuild={build}
          />
        ))
      )}
    </Frame>
  );
}

interface ReleaseSectionProps {
  group: ReleaseGroup;
  disabledReason: string | null;
  /** Some build is being started: every build button waits. */
  busy: boolean;
  /** This release's build is being started. */
  pending: boolean;
  onBuild: (release: number) => void;
}

function ReleaseSection({ group, disabledReason, busy, pending, onBuild }: ReleaseSectionProps) {
  const headingId = useId();
  return (
    // Not `overflow-hidden`: the build popover opens below its button and must not be clipped by,
    // or scrolled inside, a short release card. The header rounds its own corners instead.
    <section aria-labelledby={headingId} className="rounded-xl border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-t-xl border-b border-border bg-muted/40 px-4 py-3">
        <div>
          <h2 id={headingId} className="font-semibold">
            {releaseLabel(group.release)}
          </h2>
          <p className="tabular text-xs text-muted-foreground">{summaryLine(group)}</p>
        </div>
        <BuildButton
          group={group}
          disabledReason={disabledReason}
          busy={busy}
          pending={pending}
          onBuild={onBuild}
        />
      </div>
      <div className="divide-y divide-border">
        {group.modules.map((moduleGroup) => (
          <div key={moduleGroup.module.key} className="px-4 py-3">
            <h3 className="text-sm font-semibold">{moduleGroup.module.name}</h3>
            <ul className="divide-y divide-border">
              {moduleGroup.items.map((item) => (
                <ApprovedRow key={item.id} item={item} />
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}

function BuildButton({ group, disabledReason, busy, pending, onBuild }: ReleaseSectionProps) {
  const label =
    group.release === 1 ? "Build MVP (release 1)" : `Build release ${String(group.release)}`;
  return (
    <Popover
      label={label}
      // Narrower than the screen by the section's own padding, so it stays inside on a phone.
      className="w-96 max-w-[calc(100vw-3rem)]"
      // Kept at the right edge when the header wraps, so the right-aligned popover stays on screen.
      rootClassName="ml-auto"
      trigger={(props) => (
        <Button
          {...props}
          size="sm"
          disabled={disabledReason !== null || busy}
          title={disabledReason ?? label}
          className={ACCENT}
        >
          {pending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <Rocket aria-hidden="true" className="size-4" />
          )}
          {label}
        </Button>
      )}
    >
      {(close) => (
        <Reveal>
          <form
            className="space-y-3 p-4 text-sm"
            onSubmit={(event) => {
              event.preventDefault();
              close();
              onBuild(group.release);
            }}
          >
            <p className="font-medium">
              {group.release === 1 ? "Build the MVP?" : `Build release ${String(group.release)}?`}
            </p>
            <p className="text-muted-foreground">
              A run plans and builds the {count(group.features, "feature")} of{" "}
              {releaseLabel(group.release)}, roughly {count(group.tasks, "task")} and{" "}
              {formatUsdNumber(group.costUsd)}. It spends this project&apos;s AI budget; plans pause
              for your approval when the project is supervised.
            </p>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={close}>
                Cancel
              </Button>
              <Button type="submit" size="sm" className={ACCENT}>
                <Rocket aria-hidden="true" className="size-4" /> Start build
              </Button>
            </div>
          </form>
        </Reveal>
      )}
    </Popover>
  );
}

/** Scrolls a just-opened panel fully on screen (a build button low on a phone opens below it). */
function Reveal({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = ref.current;
    // jsdom has no scrollIntoView; every browser does.
    if (element && "scrollIntoView" in element) element.scrollIntoView({ block: "nearest" });
  }, []);
  return <div ref={ref}>{children}</div>;
}

function ApprovedRow({ item }: { item: ScopeItem }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <li className="py-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <span className="min-w-0 flex-1 basis-48 text-sm font-medium">{item.title}</span>
        <div className="flex flex-wrap items-center gap-2">
          <TierBadge tier={item.tier} />
          <SizeBadge size={item.size} />
          <span className="text-xs text-muted-foreground">
            {PRIORITY_LABEL[item.priority] ?? item.priority}
          </span>
          <DetailsToggle
            open={open}
            controls={`${id}-details`}
            title={item.title}
            onToggle={() => {
              setOpen((value) => !value);
            }}
          />
        </div>
      </div>
      {open ? <FeatureDetails id={`${id}-details`} item={item} /> : null}
    </li>
  );
}

// ---------------------------------------------------------------- shared feature parts

/**
 * Tier colours that read in the light, dark and system themes alike: `light-dark()` follows the
 * page's `color-scheme`, which index.css sets for all three. Colour is never alone: every badge
 * has its label and icon.
 */
const TIER_STYLE: Partial<Record<string, { icon: LucideIcon; className: string; hint: string }>> = {
  prd: {
    icon: FileText,
    className: "[color:light-dark(#075985,#7dd3fc)] [background-color:light-dark(#e0f2fe,#0f3354)]",
    hint: "Stated by the project's documents",
  },
  standard: {
    icon: Layers,
    className: "[color:light-dark(#115e59,#5eead4)] [background-color:light-dark(#ccfbf1,#0f3a3d)]",
    hint: "What a production application of this kind normally has",
  },
  extra: {
    icon: Sparkles,
    className: "[color:light-dark(#5b21b6,#c4b5fd)] [background-color:light-dark(#ede9fe,#2a2457)]",
    hint: "Optional: AI assistance, integrations and the like",
  },
};

function TierBadge({ tier }: { tier: string }) {
  const style = TIER_STYLE[tier];
  const Icon = style?.icon ?? Layers;
  return (
    <span
      title={style?.hint}
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        style?.className ?? "bg-muted text-muted-foreground",
      )}
    >
      <Icon aria-hidden="true" className="size-3" />
      {TIER_LABEL[tier] ?? tier}
    </span>
  );
}

function SizeBadge({ size }: { size: string }) {
  const hint = SIZE_HINT[size];
  return (
    <span
      title={hint ? `Size ${size}: ${hint}` : `Size ${size}`}
      className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-border px-1 font-mono text-xs text-muted-foreground"
    >
      <span className="sr-only">Size </span>
      {size}
    </span>
  );
}

function DetailsToggle({
  open,
  controls,
  title,
  onToggle,
}: {
  open: boolean;
  controls: string;
  title: string;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      aria-label={`Details of ${title}`}
      onClick={onToggle}
      className="inline-flex h-8 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
    >
      Details
      <ChevronDown
        aria-hidden="true"
        className={cn("size-3.5 transition-transform", open && "rotate-180")}
      />
    </button>
  );
}

function FeatureDetails({
  id,
  item,
  indent = false,
}: {
  id: string;
  item: ScopeItem;
  /** Line up with the title, past the row's checkbox. */
  indent?: boolean;
}) {
  const size = effort(item.size);
  const hint = SIZE_HINT[item.size];
  return (
    <dl
      id={id}
      className={cn(
        "mt-3 grid gap-3 rounded-lg border border-border bg-background p-3 text-sm sm:grid-cols-2",
        indent && "lg:ml-7",
      )}
    >
      {item.story ? (
        <Detail label="User story" wide>
          {item.story}
        </Detail>
      ) : null}
      {item.description ? (
        <Detail label="What it does" wide>
          <span className="whitespace-pre-wrap">{item.description}</span>
        </Detail>
      ) : null}
      {item.acceptance.length > 0 ? (
        <Detail label="Acceptance criteria" wide>
          <ul className="list-disc space-y-0.5 pl-5">
            {item.acceptance.map((criterion, index) => (
              <li key={`${String(index)}-${criterion}`}>{criterion}</li>
            ))}
          </ul>
        </Detail>
      ) : null}
      {item.roles.length > 0 ? (
        <Detail label="Roles">
          <span className="flex flex-wrap gap-1.5">
            {item.roles.map((role, index) => (
              <span
                key={`${String(index)}-${role}`}
                className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium"
              >
                {role}
              </span>
            ))}
          </span>
        </Detail>
      ) : null}
      <Detail label="Size">
        {`${item.size}${hint ? `, ${hint}` : ""}: about ${count(size.tasks, "task")} and ${formatUsdNumber(size.costUsd)}`}
      </Detail>
      {item.rationale ? (
        <Detail label={item.tier === "prd" ? "What the PRD says" : "Why it is proposed"} wide>
          {item.rationale}
        </Detail>
      ) : null}
      <Detail label="Sources" wide>
        <span className="inline-flex items-center gap-1.5">
          <Quote aria-hidden="true" className="size-3.5 text-muted-foreground" />
          {item.sources > 0
            ? `Cites ${count(item.sources, "PRD passage")}`
            : "Cites no PRD passage"}
        </span>
      </Detail>
    </dl>
  );
}

function Detail({
  label,
  wide = false,
  children,
}: {
  label: string;
  wide?: boolean;
  children: ReactNode;
}) {
  return (
    <div className={cn("space-y-0.5", wide && "sm:col-span-2")}>
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}
