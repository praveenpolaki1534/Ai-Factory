import { Loader2, Quote, Rocket } from "lucide-react";
import { type ReactNode, useEffect, useRef } from "react";
import { Link } from "react-router";

import type { Run } from "@/api/contract";
import { projectUrl, useUrlProjectId } from "@/app/shell/current-project";
import { StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { isTerminalRun, useRuns } from "@/features/execution/queries";
import { Popover } from "@/components/ui/popover";
import type { ScopeItem } from "@/features/scope/queries";
import {
  count,
  effort,
  type ReleaseTotal,
  releaseLabel,
  SIZE_HINT,
} from "@/features/scope/scope-totals";
import { ACCENT } from "@/features/scope/styles";
import { formatUsdNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

/** What the scope pages share: a feature's details and the button that builds a release. */

export function FeatureDetails({
  id,
  item,
  indent = false,
  className,
}: {
  id: string;
  item: ScopeItem;
  /** Line up with the title, past the row's checkbox. */
  indent?: boolean;
  className?: string;
}) {
  const size = effort(item.size);
  const hint = SIZE_HINT[item.size];
  return (
    <dl
      id={id}
      className={cn(
        "mt-3 grid grid-cols-1 gap-3 rounded-lg border border-border bg-background p-3 text-sm sm:grid-cols-2",
        indent && "lg:ml-7",
        className,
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

export interface BuildProps {
  group: ReleaseTotal;
  disabledReason: string | null;
  /** Some build is being started: every build button waits. */
  busy: boolean;
  /** This release's build is being started. */
  pending: boolean;
  onBuild: (release: number) => void;
}

/** The latest build of a phase, from the project's runs (the list the run pages share). */
function usePhaseRun(projectId: string, release: number): Run | null {
  const runs = useRuns(projectId);
  const builds = (runs.data?.items ?? []).filter(
    (run) => run.kind === "build" && run.release === release,
  );
  builds.sort((a, b) => b.run_no - a.run_no);
  return builds[0] ?? null;
}

const DAY = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });

/**
 * A phase's build: done (with where to see it), going on (with where to watch it), stopped (with
 * a fresh start), or not started (the button that starts it, after a confirmation that says what
 * it costs). A built phase offers no second build here: changes go through a new version.
 */
export function BuildButton(props: BuildProps) {
  const projectId = useUrlProjectId() ?? "";
  const run = usePhaseRun(projectId, props.group.release);
  if (!run || !projectId) return <StartButton {...props} />;
  const phase = props.group.release === 1 ? "The MVP" : `Phase ${String(props.group.release)}`;
  const runLabel = `run #${String(run.run_no)}`;
  if (run.status === "completed") {
    const when = run.completed_at ? DAY.format(new Date(run.completed_at)) : null;
    return (
      <div
        className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1"
        data-testid={`phase-${String(props.group.release)}-built`}
      >
        <StatusBadge tone="ok" label={when ? `Built on ${when}` : "Built"} />
        <Link
          to={projectUrl(projectId, "delivery")}
          className="text-xs font-medium text-accent hover:underline"
          aria-label={`${phase} is built (${runLabel}): see its demo and delivery`}
        >
          See the demo
        </Link>
      </div>
    );
  }
  if (!isTerminalRun(run)) {
    return (
      <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
        <StatusBadge tone="busy" label={run.status === "paused" ? "Paused" : "Building"} />
        <Link
          to={projectUrl(projectId, "office")}
          className="text-xs font-medium text-accent hover:underline"
          aria-label={`${phase} is being built (${runLabel}): watch it in the Virtual Office`}
        >
          Watch it
        </Link>
      </div>
    );
  }
  return (
    <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
      <StatusBadge tone="fail" label="Build stopped" />
      <Link
        to={projectUrl(projectId, "office")}
        className="text-xs font-medium text-accent hover:underline"
        aria-label={`${phase}'s build stopped (${runLabel}): see why in the Virtual Office`}
      >
        See why
      </Link>
      <StartButton {...props} again />
    </div>
  );
}

/** Starts a phase's build, after a confirmation that says what it costs. */
function StartButton({
  group,
  disabledReason,
  busy,
  pending,
  onBuild,
  again = false,
}: BuildProps & { again?: boolean }) {
  const label = again
    ? "Build again"
    : group.release === 1
      ? "Build the MVP (phase 1)"
      : `Build phase ${String(group.release)}`;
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
              {group.release === 1 ? "Build the MVP?" : `Build phase ${String(group.release)}?`}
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
