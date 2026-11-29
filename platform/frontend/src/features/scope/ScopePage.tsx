import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronDown,
  Columns3,
  List,
  ListTree,
  Rows3,
  Loader2,
  Palette,
  RefreshCw,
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
import { DesignReferencesNote } from "@/features/brand/DesignReferences";
import { designReferences } from "@/features/brand/references";
import { LookCard } from "@/features/brand/LookCard";
import { type BrandChange, useBrand, useUpdateBrand } from "@/features/brand/queries";
import { canEditProject } from "@/features/preview/queries";
import { AddFeatureButton, AddFeaturePanel } from "@/features/scope/AddFeature";
import {
  type LookDraft,
  lookChange,
  lookOf,
  lookSummary,
  type ScopeStep,
} from "@/features/scope/look";
import { LookStep, ScopeSteps } from "@/features/scope/LookStep";
import { SizeBadge, TierBadge } from "@/features/scope/badges";
import { BuildButton, FeatureDetails } from "@/features/scope/parts";
import { PhasePanel } from "@/features/scope/PhasePanel";
import { SprintPlanView } from "@/features/scope/SprintPlan";
import { type ColumnKey, movePatch } from "@/features/scope/scope-board";
import { ScopeBoard } from "@/features/scope/ScopeBoard";
import { ScopeQuestions } from "@/features/scope/ScopeQuestions";
import { ACCENT } from "@/features/scope/styles";
import {
  readableProblem,
  type Scope,
  type ScopeChoice,
  type ScopeItem,
  SCOPE_OPS,
  useApproveScope,
  usePlanReleases,
  useProposeScope,
  useScope,
} from "@/features/scope/queries";
import { useFeatureAsking } from "@/features/scope/requests";
import {
  approvalChoices,
  type Choice,
  type Choices,
  choiceOf,
  count,
  failureText,
  filterItems,
  groupByModule,
  groupByRelease,
  initialChoices,
  MAX_RELEASE,
  type ModuleGroup,
  type ModuleInfo,
  NO_FILTER,
  parseModules,
  parseReleases,
  parseRoles,
  phaseName,
  phasePatch,
  phaseSizeNote,
  priorityOptions,
  type ReleaseGroup,
  type ReleaseTotal,
  releaseLabel,
  releaseMoves,
  releaseOptions,
  type RoleInfo,
  type ScopeFilter,
  scopeState,
  scopeTotals,
  selectionOf,
  summaryLine,
  TIER_FILTERS,
  type TierFilter,
  tierCounts,
  type Totals,
  withChoice,
  withSelection,
} from "@/features/scope/scope-totals";
import { formatDateTime, formatTime } from "@/lib/format";
import { formatUsd } from "@/lib/money";
import { cn } from "@/lib/utils";

const WRITERS_ONLY = "Only project editors and maintainers can change the scope or start builds.";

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
  // The look chosen on the proposal's second step is saved before the scope is approved, so the
  // build that approval starts already wears it.
  const saveLook = useUpdateBrand(projectId);
  // Approving the first scope starts its phase 1 build: development begins from what was approved.
  const navigate = useNavigate();
  const start = useStartRun(projectId);
  const run = useExecution(activeRun);
  const buildFirst =
    canWrite && start.available !== "missing" && !run && (query.data?.built_through ?? 0) === 0;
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
  const approveScope = (items: ScopeChoice[], build: boolean) => {
    approve.mutation.mutate(
      { scopeId: scope.id ?? "", items },
      {
        onSuccess: () => {
          if (!build) {
            toast.ok(
              "Scope approved",
              "The selected features are now confirmed requirements. Build phase 1 when you are ready.",
            );
            return;
          }
          start.mutation.mutate(
            { mode: "build", release: 1 },
            {
              onSuccess: (created) => {
                toast.ok(
                  "Scope approved: building phase 1",
                  `Run #${String(created.run_no)} plans and builds the phase 1 (MVP) features.`,
                );
                void navigate(projectUrl(projectId, "office"));
              },
              onError: (error) => {
                toast.error(
                  "The scope is approved, but phase 1 did not start",
                  readableProblem(error),
                );
              },
            },
          );
        },
        onError: (error) => {
          toast.error("Could not approve the scope", readableProblem(error));
        },
      },
    );
  };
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
          projectId={projectId}
          scope={scope}
          control={control}
          note={note}
          approveMissing={approve.available === "missing"}
          approving={
            saveLook.mutation.isPending || approve.mutation.isPending || start.mutation.isPending
          }
          buildFirst={buildFirst}
          canEditLook={canEditProject(project.data?.my_role)}
          onApprove={(items, build, look) => {
            if (look === null) {
              approveScope(items, build);
              return;
            }
            saveLook.mutation.mutate(look, {
              onSuccess: () => {
                approveScope(items, build);
              },
              onError: (error) => {
                toast.error(
                  "Could not save the look, so the scope was not approved",
                  readableProblem(error),
                );
              },
            });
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

/** A list reads best in a column; a board uses the screen's width. */
function pageWidth(wide: boolean): string {
  return wide ? "max-w-[1680px]" : "max-w-6xl";
}

/** A scrolling page with an optional bar pinned under it. */
function Frame({
  children,
  footer,
  wide = false,
}: {
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div data-scope-scroll className="min-h-0 flex-1 overflow-y-auto">
        <div className={cn("mx-auto space-y-5 p-4 md:p-6", pageWidth(wide))}>{children}</div>
      </div>
      {footer}
    </div>
  );
}

function Header({ actions }: { actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div className="max-w-3xl space-y-1">
        <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
          <ListTree aria-hidden="true" className="size-6 text-accent" /> Product scope
        </h1>
        <p className="text-sm text-muted-foreground">
          The whole product, proposed from the PRD: what the documents ask for, what a production
          application of this kind normally has, and optional extras. Choose what to build and in
          which phase; phase 1 is the MVP.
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
      // On a wide screen the roles sit beside the summary, so the board starts higher.
      className="grid grid-cols-1 gap-x-6 gap-y-3 rounded-xl border border-border bg-card p-4 shadow-sm md:p-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,18rem)]"
    >
      <div className="min-w-0 space-y-3">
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
      </div>
      {roles.length > 0 ? (
        <div className="space-y-1.5 lg:border-l lg:border-border lg:pl-6">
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
      {note ? <p className="text-xs text-muted-foreground lg:col-span-2">{note}</p> : null}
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
        {started ? `${started}. ` : ""}This usually takes one to three minutes, after any documents
        just uploaded are read; the page updates by itself.
      </p>
      <p className="max-w-md text-sm text-muted-foreground">
        Next: review the features and the phases they are split into, then approve. Development
        starts from what you approve, one phase at a time.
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
  projectId: string;
  scope: Scope;
  control: ProposeControl;
  note: string | null;
  approveMissing: boolean;
  approving: boolean;
  /** Approval can start the phase 1 build: no build has started and none is running. */
  buildFirst: boolean;
  /** The person may change the application's look (the Look and feel page's rule). */
  canEditLook: boolean;
  /** `look`: the UI style and theme to save before approving, or null to approve as it is. */
  onApprove: (items: ScopeChoice[], build: boolean, look: BrandChange | null) => void;
}

function ProposedScope({
  projectId,
  scope,
  control,
  note,
  approveMissing,
  approving,
  buildFirst,
  canEditLook,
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
  const [stored, setLayout] = useLayout();
  const layout = stored === "sprints" ? "board" : stored;
  const asking = useFeatureAsking(control.canWrite, setLayout);
  const moduleNames = useMemo(() => new Map(modules.map((m) => [m.key, m.name])), [modules]);
  // A request changed this feature on the server: its stored values replace this page's choice.
  const onChanged = useCallback((itemId: string) => {
    setChoices((current) =>
      itemId in current
        ? Object.fromEntries(Object.entries(current).filter(([key]) => key !== itemId))
        : current,
    );
  }, []);

  const onChoice = useCallback((item: ScopeItem, patch: Partial<Choice>) => {
    setChoices((current) => withChoice(current, item, patch));
  }, []);
  const onMove = useCallback((item: ScopeItem, target: ColumnKey) => {
    setChoices((current) => withChoice(current, item, movePatch(target)));
  }, []);
  const onModule = useCallback((moduleItems: readonly ScopeItem[], selected: boolean) => {
    setChoices((current) => withSelection(current, moduleItems, selected));
  }, []);
  // Before approval the phase being decided is the MVP, release 1.
  const onPhase = useCallback((item: ScopeItem, include: boolean) => {
    setChoices((current) => withChoice(current, item, phasePatch(item, 1, include)));
  }, []);
  const onPhaseGroup = useCallback((groupItems: readonly ScopeItem[], include: boolean) => {
    setChoices((current) =>
      groupItems.reduce<Record<string, Choice>>(
        (next, item) => withChoice(next, item, phasePatch(item, 1, include)),
        { ...current },
      ),
    );
  }, []);

  // The look step: the UI style and theme, chosen before approval and saved with it. An API that
  // does not serve the brand keeps approval in one step, and so does a project with design
  // references (a Figma design, screenshots): they decide the look, so none is asked for.
  const brand = useBrand(projectId);
  const brandData = brand.query.data;
  const references = designReferences(brandData);
  const lookOffered = brand.available !== "missing" && references.length === 0;
  const [step, setStep] = useState<ScopeStep>("features");
  const [look, setLook] = useState<LookDraft | null>(null);
  const draft = look ?? (brandData ? lookOf(brandData) : null);
  const top = useRef<HTMLDivElement>(null);
  const goTo = (target: ScopeStep) => {
    setStep(target);
    // The new step starts at its top: the page's own scroll area goes back up (scrolling the
    // element into view would also scroll the shell above it, hiding the project's tabs).
    const scroller = top.current?.closest<HTMLElement>("[data-scope-scroll]");
    if (scroller) scroller.scrollTop = 0;
  };

  const noFeatures = totals.features === 0 ? "Select at least one feature to build" : null;
  const approveReason = readOnly
    ? WRITERS_ONLY
    : approveMissing
      ? "Approving the scope is not served by the API yet"
      : (noFeatures ??
        (lookOffered && step === "look" && !brandData ? "The look is still loading" : null));
  const next = (scope.version ?? 0) + 1;
  const approveWithLook = (build: boolean) => {
    const change = lookOffered && brandData && draft ? lookChange(brandData, draft) : null;
    onApprove(approvalChoices(items, choices), build, change);
  };

  if (lookOffered && step === "look") {
    return (
      <Frame
        wide
        footer={
          <LookBar
            summary={brandData && draft ? lookSummary(brandData, draft) : null}
            totals={totals}
            unselected={items.length - totals.features}
            disabledReason={approveReason}
            pending={approving}
            buildFirst={buildFirst}
            onBack={() => {
              goTo("features");
            }}
            onApprove={approveWithLook}
          />
        }
      >
        <div ref={top} className="scroll-mt-4 space-y-5">
          <Header />
          <ScopeSteps step={step} onStep={goTo} lookReason={noFeatures} />
        </div>
        {note ? <p className="text-xs text-muted-foreground">{note}</p> : null}
        {brand.query.isError ? (
          <ProblemAlert error={brand.query.error} onRetry={() => void brand.query.refetch()} />
        ) : brandData && draft ? (
          <LookStep
            projectId={projectId}
            brand={brandData}
            draft={draft}
            canEdit={canEditLook}
            onChange={setLook}
          />
        ) : (
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
            <Skeleton className="h-80 w-full" />
            <Skeleton className="h-80 w-full" />
          </div>
        )}
      </Frame>
    );
  }

  return (
    <Frame
      wide={layout === "board"}
      footer={
        <SummaryBar
          board={layout === "board"}
          totals={totals}
          unselected={items.length - totals.features}
          disabledReason={approveReason}
          pending={approving}
          buildFirst={buildFirst}
          onApprove={approveWithLook}
          next={
            lookOffered
              ? {
                  reason: noFeatures,
                  onClick: () => {
                    goTo("look");
                  },
                }
              : undefined
          }
        />
      }
    >
      <div ref={top} className="scroll-mt-4 space-y-5">
        <Header
          actions={
            <>
              {asking.offered ? <AddFeatureButton onClick={asking.open} /> : null}
              <LayoutSwitch layout={layout} onChange={setLayout} />
              <ProposeAgain
                control={control}
                label="Propose again"
                detail={`The analyst reads the PRD again and writes version ${String(next)}. This version and the choices made on this page are replaced.`}
              />
            </>
          }
        />
        {lookOffered ? <ScopeSteps step={step} onStep={goTo} lookReason={noFeatures} /> : null}
        <DesignReferencesNote references={references} />
      </div>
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
      <ScopeQuestions projectId={projectId} canWrite={control.canWrite} />
      {asking.panel ? (
        <AddFeaturePanel
          projectId={projectId}
          scope={scope}
          moduleNames={moduleNames}
          onShow={asking.show}
          onChanged={onChanged}
          onClose={asking.close}
        />
      ) : null}
      {layout === "board" ? (
        <>
          <ScopeBoard
            items={items}
            modules={modules}
            choices={choices}
            readOnly={readOnly}
            approved={false}
            lockedThrough={0}
            onMove={onMove}
            onChoice={onChoice}
            focus={asking.focus}
          />
        </>
      ) : (
        <ProposedList
          items={items}
          modules={modules}
          choices={choices}
          readOnly={readOnly}
          groups={groups}
          counts={counts}
          filter={filter}
          filtered={filtered}
          phaseTotal={totals.releases.find((r) => r.release === 1) ?? null}
          onFilter={setFilter}
          onPhase={onPhase}
          onPhaseGroup={onPhaseGroup}
          onChoice={onChoice}
          onModule={onModule}
        />
      )}
    </Frame>
  );
}

/** The scope as a list by module, with the complex-features panel (the page's List view). */
function ProposedList({
  items,
  modules,
  choices,
  readOnly,
  groups,
  counts,
  filter,
  filtered,
  phaseTotal,
  onFilter,
  onPhase,
  onPhaseGroup,
  onChoice,
  onModule,
}: {
  items: readonly ScopeItem[];
  modules: readonly ModuleInfo[];
  choices: Choices;
  readOnly: boolean;
  groups: readonly ModuleGroup[];
  counts: Record<TierFilter, number>;
  filter: ScopeFilter;
  filtered: boolean;
  phaseTotal: ReleaseTotal | null;
  onFilter: (filter: ScopeFilter) => void;
  onPhase: (item: ScopeItem, include: boolean) => void;
  onPhaseGroup: (items: readonly ScopeItem[], include: boolean) => void;
  onChoice: (item: ScopeItem, patch: Partial<Choice>) => void;
  onModule: (items: readonly ScopeItem[], selected: boolean) => void;
}) {
  return (
    <>
      <PhasePanel
        items={items}
        modules={modules}
        choices={choices}
        phase={1}
        readOnly={readOnly}
        onToggle={onPhase}
        onToggleGroup={onPhaseGroup}
        phaseTotal={phaseTotal}
      />
      <Toolbar filter={filter} counts={counts} onChange={onFilter} />
      {groups.length === 0 ? (
        <EmptyState
          title="No features match"
          action={
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                onFilter(NO_FILTER);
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
    </>
  );
}

// ---------------------------------------------------------------- board or list

type Layout = "board" | "list" | "sprints";
const LAYOUT_KEY = "aifp.scope.layout";

function storedLayout(): Layout {
  try {
    const stored = window.localStorage.getItem(LAYOUT_KEY);
    return stored === "list" || stored === "sprints" ? stored : "board";
  } catch {
    return "board"; // storage blocked: the board, as for everyone
  }
}

/** The board or the list, remembered in this browser (a per-viewer convenience). */
function useLayout(): [Layout, (layout: Layout) => void] {
  const [layout, setLayout] = useState<Layout>(storedLayout);
  const change = useCallback((next: Layout) => {
    setLayout(next);
    try {
      window.localStorage.setItem(LAYOUT_KEY, next);
    } catch {
      // storage blocked: the choice lasts for this page
    }
  }, []);
  return [layout, change];
}

function LayoutSwitch({
  layout,
  onChange,
  sprints = false,
}: {
  layout: Layout;
  onChange: (layout: Layout) => void;
  /** An approved scope also shows its phases in sprints. */
  sprints?: boolean;
}) {
  const name = useId();
  return (
    <fieldset className="flex w-fit rounded-lg border border-border bg-card p-0.5">
      <legend className="sr-only">View</legend>
      {(
        [
          ["board", "Board", Columns3],
          ["list", "List", List],
          ...(sprints ? ([["sprints", "Sprints", Rows3]] as const) : []),
        ] as const
      ).map(([value, label, Icon]) => (
        <label
          key={value}
          className={cn(
            "relative flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-sm text-muted-foreground hover:text-foreground has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
            layout === value && "bg-muted font-medium text-foreground",
          )}
        >
          <input
            type="radio"
            name={name}
            value={value}
            checked={layout === value}
            onChange={() => {
              onChange(value);
            }}
            className="sr-only"
          />
          <Icon aria-hidden="true" className="size-4" />
          {label}
        </label>
      ))}
    </fieldset>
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
            aria-label={`Phase of ${item.title}`}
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
  buildFirst: boolean;
  onApprove: (build: boolean) => void;
  /** The look the application is built in, said in the approval's confirmation. */
  look?: string | null;
}

/**
 * Pinned under the page, one slim row: the total and approval. The list also shows each release's
 * share, in one line that scrolls sideways; on the board each column's header already shows it.
 * With the look step, the row leads to it instead of approving (`next`).
 */
function SummaryBar({
  totals,
  unselected,
  disabledReason,
  pending,
  buildFirst,
  onApprove,
  board = false,
  next,
}: SummaryProps & {
  board?: boolean;
  next?: { reason: string | null; onClick: () => void } | undefined;
}) {
  return (
    <section
      aria-label="Selection summary"
      className="shrink-0 border-t border-border bg-card px-4 py-2.5 shadow-[0_-2px_8px_rgb(0_0_0/0.05)] md:px-6"
    >
      <div
        className={cn(
          "mx-auto flex flex-col gap-2 lg:flex-row lg:items-center lg:gap-4",
          pageWidth(board),
        )}
      >
        {board ? null : (
          <ul
            aria-label="Selected features per phase"
            // More releases than fit scroll sideways and fade at the edge; the end padding lets
            // the last one scroll clear of the fade.
            className="flex min-w-0 flex-1 gap-2 overflow-x-auto pr-8 [mask-image:linear-gradient(to_right,black_calc(100%_-_2rem),transparent)] [scrollbar-width:thin]"
          >
            {totals.releases.length === 0 ? (
              <li className="py-1 text-sm text-muted-foreground">No features selected yet.</li>
            ) : (
              totals.releases.map((r) => (
                <li
                  key={r.release}
                  className="flex shrink-0 items-baseline gap-1.5 rounded-full border border-border px-2.5 py-1 text-xs whitespace-nowrap"
                >
                  <span className="font-medium">{releaseLabel(r.release)}</span>
                  <span
                    className={cn(
                      "tabular",
                      phaseSizeNote(r.features)
                        ? "text-amber-700 dark:text-amber-400"
                        : "text-muted-foreground",
                    )}
                    title={phaseSizeNote(r.features) ?? undefined}
                  >
                    {summaryLine(r)}
                  </span>
                </li>
              ))
            )}
          </ul>
        )}
        <div
          className={cn(
            "flex min-w-0 items-center justify-between gap-3",
            board ? "flex-1" : "lg:shrink-0",
          )}
        >
          <p className="min-w-0 text-sm" aria-live="polite">
            <span className="text-muted-foreground">Total </span>
            <span className="tabular font-semibold">{summaryLine(totals)}</span>
          </p>
          {next ? (
            <Button
              onClick={next.onClick}
              disabled={next.reason !== null}
              title={next.reason ?? "Choose the UI style and theme the application is built in"}
              className={cn("ml-auto shrink-0", ACCENT)}
            >
              Next: choose the look
              <ArrowRight aria-hidden="true" className="size-4" />
            </Button>
          ) : (
            <ApproveButton
              totals={totals}
              unselected={unselected}
              disabledReason={disabledReason}
              pending={pending}
              buildFirst={buildFirst}
              onApprove={onApprove}
            />
          )}
        </div>
      </div>
    </section>
  );
}

/**
 * The look step's row: the look in a few words, the way back to the features, and approval,
 * which saves the look and then approves (and builds) with it.
 */
function LookBar({
  summary,
  onBack,
  ...approval
}: SummaryProps & { summary: string | null; onBack: () => void }) {
  return (
    <section
      aria-label="Look summary"
      className="shrink-0 border-t border-border bg-card px-4 py-2.5 shadow-[0_-2px_8px_rgb(0_0_0/0.05)] md:px-6"
    >
      <div
        className={cn(
          "mx-auto flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4",
          pageWidth(true),
        )}
      >
        <p className="min-w-0 text-sm" aria-live="polite">
          <span className="text-muted-foreground">Built in </span>
          <span className="font-semibold">{summary ?? "the suggested look"}</span>
          <span className="text-muted-foreground">{`, ${summaryLine(approval.totals)}`}</span>
        </p>
        <div className="flex items-center justify-end gap-2">
          <Button variant="outline" onClick={onBack}>
            <ArrowLeft aria-hidden="true" className="size-4" />
            Back to features
          </Button>
          <ApproveButton {...approval} look={summary} />
        </div>
      </div>
    </section>
  );
}

function ApproveButton({
  totals,
  unselected,
  disabledReason,
  pending,
  buildFirst,
  onApprove,
  look,
}: SummaryProps) {
  const [build, setBuild] = useState(true);
  const building = buildFirst && build;
  return (
    <Popover
      label="Approve scope"
      // The bar sits at the bottom of the screen: open upwards, from the right edge.
      className="top-auto bottom-full mt-0 mb-2 w-96"
      rootClassName="ml-auto shrink-0"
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
          {buildFirst ? "Approve and build" : "Approve scope"}
        </Button>
      )}
    >
      {(close) => (
        <form
          className="space-y-3 p-4 text-sm"
          onSubmit={(event) => {
            event.preventDefault();
            close();
            onApprove(building);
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
          {look ? (
            <p className="flex items-start gap-2 rounded-md bg-muted/60 p-2">
              <Palette aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-accent" />
              <span>
                {`Built in ${look}.`}
                <span className="block text-xs text-muted-foreground">
                  The look is saved first, then the scope is approved.
                </span>
              </span>
            </p>
          ) : null}
          {buildFirst ? (
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-[#2563EB]"
                checked={build}
                onChange={(event) => {
                  setBuild(event.target.checked);
                }}
              />
              <span>
                Start building {releaseLabel(1)} once approved
                <span className="block text-xs text-muted-foreground">
                  The orchestrator plans only this phase&apos;s features; later phases are built
                  from this page when you are ready.
                </span>
              </span>
            </label>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={close}>
              Cancel
            </Button>
            <Button type="submit" size="sm" className={ACCENT}>
              {building
                ? `Approve and build ${releaseLabel(1)}`
                : `Approve ${count(totals.features, "feature")}`}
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
  const storedPlan = useMemo(
    () =>
      scope.items
        .map((item) => `${item.id}:${item.selected ? "1" : "0"}:${String(item.release_no)}`)
        .join(","),
    [scope.items],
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
            release === 1 ? "Building the MVP" : `Building ${releaseLabel(release)}`,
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

  const [layout, setLayout] = useLayout();
  const busy = start.mutation.isPending;
  const pendingRelease = busy ? start.mutation.variables.release : undefined;
  const asking = useFeatureAsking(control.canWrite, setLayout);
  const moduleNames = useMemo(() => new Map(modules.map((m) => [m.key, m.name])), [modules]);

  return (
    <Frame wide={layout !== "list"}>
      <Header
        actions={
          <>
            {asking.offered ? <AddFeatureButton onClick={asking.open} /> : null}
            <LayoutSwitch layout={layout} onChange={setLayout} sprints />
            <ProposeAgain
              control={control}
              label="Propose a new version"
              detail={`The analyst reads the PRD again and proposes version ${String((scope.version ?? 0) + 1)} for you to review. The features approved in this version stay confirmed requirements.`}
            />
          </>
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
      <ScopeQuestions projectId={projectId} canWrite={control.canWrite} />
      {asking.panel ? (
        <AddFeaturePanel
          projectId={projectId}
          scope={scope}
          moduleNames={moduleNames}
          onShow={asking.show}
          onChanged={noChoiceToForget}
          onClose={asking.close}
        />
      ) : null}
      {layout === "sprints" ? (
        <SprintPlanView
          projectId={projectId}
          phases={releases.map((r) => r.release)}
          initialPhase={Math.max(1, scope.built_through)}
          canWrite={control.canWrite}
        />
      ) : layout === "board" ? (
        <>
          <ApprovedBoard
            key={storedPlan}
            projectId={projectId}
            scope={scope}
            modules={modules}
            canWrite={control.canWrite}
            releases={releases}
            buildReason={buildReason}
            busy={busy}
            pendingRelease={pendingRelease}
            onBuild={build}
            focus={asking.focus}
          />
          <LookCard projectId={projectId} />
        </>
      ) : (
        <ApprovedList
          projectId={projectId}
          scope={scope}
          modules={modules}
          canWrite={control.canWrite}
          storedPlan={storedPlan}
          releases={releases}
          buildReason={buildReason}
          busy={busy}
          pendingRelease={pendingRelease}
          onBuild={build}
        />
      )}
    </Frame>
  );
}

interface ApprovedViewProps {
  projectId: string;
  scope: Scope;
  modules: readonly ModuleInfo[];
  canWrite: boolean;
  releases: readonly ReleaseGroup[];
  buildReason: string | null;
  busy: boolean;
  pendingRelease: number | undefined;
  onBuild: (release: number) => void;
  /** Open a feature's details (a feature request's outcome). */
  focus?: { id: string; at: number } | null;
}

/** After approval the board's choices follow the stored plan (it remounts when that changes). */
function noChoiceToForget(): void {
  // Nothing to forget: see ApprovedBoard's key.
}

/**
 * The approved scope as a board: build a release from its column; move features between the
 * releases no build has started, or bring in one that was left out, then save the plan.
 */
function ApprovedBoard({
  projectId,
  scope,
  modules,
  canWrite,
  releases,
  buildReason,
  busy,
  pendingRelease,
  onBuild,
  focus = null,
}: ApprovedViewProps) {
  const [choices, setChoices] = useState<Record<string, Choice>>(() => initialChoices(scope.items));
  const plan = usePlanReleases(projectId);
  const moves = useMemo(() => releaseMoves(scope.items, choices), [scope.items, choices]);
  const pending = plan.mutation.isPending;
  const readOnly = !canWrite || plan.available === "missing" || pending;
  const onMove = useCallback((item: ScopeItem, target: ColumnKey) => {
    setChoices((current) => withChoice(current, item, movePatch(target)));
  }, []);
  const save = () => {
    plan.mutation.mutate(
      { scopeId: scope.id ?? "", items: moves },
      {
        onSuccess: () => {
          toast.ok(
            "Phase plan saved",
            "The features are confirmed requirements in their new phases.",
          );
        },
        onError: (error) => {
          toast.error("Could not save the phase plan", readableProblem(error));
        },
      },
    );
  };
  return (
    <div className="space-y-3">
      {moves.length > 0 ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-accent/40 bg-accent-soft/40 px-4 py-2.5"
        >
          <p className="text-sm">
            {`${count(moves.length, "change")} to the phase plan, not saved yet. Saved changes become confirmed requirements in their new phases.`}
          </p>
          <div className="flex gap-2">
            <Button
              variant="ghost"
              size="sm"
              disabled={pending}
              onClick={() => {
                setChoices(initialChoices(scope.items));
              }}
            >
              Undo
            </Button>
            <Button size="sm" className={ACCENT} disabled={pending} onClick={save}>
              {pending ? (
                <Loader2 aria-hidden="true" className="size-4 animate-spin" />
              ) : (
                <Check aria-hidden="true" className="size-4" />
              )}
              Save the phase plan
            </Button>
          </div>
        </div>
      ) : null}
      <ScopeBoard
        items={scope.items}
        modules={modules}
        choices={choices}
        readOnly={readOnly}
        approved
        lockedThrough={scope.built_through}
        onMove={onMove}
        focus={focus}
        columnAction={(release) => {
          const group = releases.find((r) => r.release === release);
          return group ? (
            <BuildButton
              group={group}
              disabledReason={moves.length > 0 ? "Save or undo the phase plan first" : buildReason}
              busy={busy}
              pending={pendingRelease === release}
              onBuild={onBuild}
            />
          ) : null;
        }}
      />
    </div>
  );
}

/** The approved scope as lists by release, with the next phase's complex features (List view). */
function ApprovedList({
  projectId,
  scope,
  modules,
  canWrite,
  storedPlan,
  releases,
  buildReason,
  busy,
  pendingRelease,
  onBuild,
}: ApprovedViewProps & { storedPlan: string }) {
  return (
    <>
      <ApprovedPhasePlanner
        // The stored releases changed (saved here or elsewhere): start from them again.
        key={storedPlan}
        projectId={projectId}
        scope={scope}
        modules={modules}
        canWrite={canWrite}
      />
      <LookCard projectId={projectId} />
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
            busy={busy}
            pending={pendingRelease === group.release}
            onBuild={onBuild}
          />
        ))
      )}
    </>
  );
}

/**
 * After approval, the phase panel decides the next release to build: the releases a build has
 * delivered or is delivering (`built_through`) are fixed. Changes are saved together, since they
 * change confirmed requirements.
 */
function ApprovedPhasePlanner({
  projectId,
  scope,
  modules,
  canWrite,
}: {
  projectId: string;
  scope: Scope;
  modules: readonly ModuleInfo[];
  canWrite: boolean;
}) {
  const phase = Math.min(scope.built_through + 1, MAX_RELEASE);
  const [choices, setChoices] = useState<Record<string, Choice>>(() => initialChoices(scope.items));
  const plan = usePlanReleases(projectId);
  const moves = useMemo(() => releaseMoves(scope.items, choices), [scope.items, choices]);
  const totals = useMemo(() => scopeTotals(scope.items, choices), [scope.items, choices]);
  const pending = plan.mutation.isPending;
  const readOnly = !canWrite || plan.available === "missing" || pending;

  const onToggle = useCallback(
    (item: ScopeItem, include: boolean) => {
      setChoices((current) => withChoice(current, item, phasePatch(item, phase, include)));
    },
    [phase],
  );
  const onToggleGroup = useCallback(
    (groupItems: readonly ScopeItem[], include: boolean) => {
      setChoices((current) =>
        groupItems.reduce<Record<string, Choice>>(
          (next, item) => withChoice(next, item, phasePatch(item, phase, include)),
          { ...current },
        ),
      );
    },
    [phase],
  );

  const save = () => {
    plan.mutation.mutate(
      { scopeId: scope.id ?? "", items: moves },
      {
        onSuccess: () => {
          toast.ok(
            "Phase plan saved",
            `The features are confirmed requirements in their new phases. Build ${phaseName(phase)} when you are ready.`,
          );
        },
        onError: (error) => {
          toast.error("Could not save the phase plan", readableProblem(error));
        },
      },
    );
  };

  return (
    <PhasePanel
      items={scope.items}
      modules={modules}
      choices={choices}
      phase={phase}
      readOnly={readOnly}
      onToggle={onToggle}
      onToggleGroup={onToggleGroup}
      phaseTotal={totals.releases.find((r) => r.release === phase) ?? null}
    >
      {moves.length > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border bg-muted/30 px-4 py-3">
          <p className="text-sm" aria-live="polite">
            {`${count(moves.length, "change")} not saved yet.`}
          </p>
          <div className="flex gap-2">
            <Button
              variant="ghost"
              size="sm"
              disabled={pending}
              onClick={() => {
                setChoices(initialChoices(scope.items));
              }}
            >
              Undo
            </Button>
            <Button size="sm" className={ACCENT} disabled={pending} onClick={save}>
              {pending ? (
                <Loader2 aria-hidden="true" className="size-4 animate-spin" />
              ) : (
                <Check aria-hidden="true" className="size-4" />
              )}
              Save the phase plan
            </Button>
          </div>
        </div>
      ) : null}
    </PhasePanel>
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
          {phaseSizeNote(group.features) ? (
            <p className="mt-1 text-xs text-amber-700 dark:text-amber-400">
              {phaseSizeNote(group.features)}
            </p>
          ) : null}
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
