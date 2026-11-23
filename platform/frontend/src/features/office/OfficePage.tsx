import { List, PlayCircle } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import type { PlanEdge } from "@/api/contract";
import { useEndpoint } from "@/api/capabilities";
import { ExecutionControls } from "@/app/shell/ExecutionControls";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { AgentPanel } from "@/features/agents/AgentPanel";
import { InboxInline } from "@/features/inbox/Inbox";
import { AgentRoster } from "@/features/agents/AgentRoster";
import { usePlan } from "@/features/execution/queries";
import { useExecution } from "@/features/execution/store";
import { OfficeStage } from "@/features/office/OfficeStage";
import { useOfficeUi } from "@/features/office/office-ui";
import { collaborationPairs } from "@/features/office/paths";
import { RunProgress } from "@/features/office/RunProgress";
import { RunSummary } from "@/features/office/RunSummary";
import { useProject } from "@/features/projects/queries";
import { ActivityTimeline } from "@/features/timeline/ActivityTimeline";
import { WorkflowStrip } from "@/features/workflow/WorkflowStages";
import { useMediaQuery } from "@/lib/media";
import { cn } from "@/lib/utils";

const NO_EDGES: PlanEdge[] = [];

/** `/projects/:projectId/office`: the live virtual office of one project. */
export function OfficePage() {
  const { projectId = "" } = useParams();
  const runId = useExecution((s) => s.run?.id ?? null);
  const plan = usePlan(projectId, runId);
  const edges = plan.query.data?.edges ?? NO_EDGES;
  return <OfficeLayout edges={edges} overlay={<OfficeNotice projectId={projectId} />} />;
}

/** Shared by the live page and the simulated replay. */
export function OfficeLayout({
  edges,
  overlay,
}: {
  edges: readonly PlanEdge[];
  overlay?: React.ReactNode;
}) {
  const tasks = useExecution((s) => s.tasks);
  const executions = useExecution((s) => s.executions);
  const pairs = useMemo(
    () => collaborationPairs(tasks, edges, executions),
    [tasks, edges, executions],
  );
  const selected = useOfficeUi((s) => s.selectedRole);
  const select = useOfficeUi((s) => s.select);
  const send = useOfficeUi((s) => s.send);
  const desktop = useMediaQuery("(min-width: 768px)");
  const wide = useMediaQuery("(min-width: 1024px)");
  const [mobileOffice, setMobileOffice] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);

  // Leaving the office clears the selection so another project does not open on a stale robot.
  useEffect(
    () => () => {
      select(null);
    },
    [select],
  );

  // Closing the overview returns focus to the agent it belonged to when focus was in the
  // overview (or nowhere), so keyboard users continue where they were.
  const close = useCallback(() => {
    const role = useOfficeUi.getState().selectedRole;
    const active = document.activeElement;
    const focusInside =
      !active || active === document.body || (panelRef.current?.contains(active) ?? false);
    select(null);
    if (role && focusInside) {
      requestAnimationFrame(() => {
        document
          .querySelector<HTMLElement | SVGElement>(`[data-agent-button="${role}"]`)
          ?.focus({ preventScroll: true });
      });
    }
  }, [select]);

  useEffect(() => {
    if (!selected) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      // A modal dialog on top (start, approve, …) handles its own Escape first.
      if (document.querySelector('[aria-modal="true"], dialog[open]')) return;
      close();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [selected, close]);

  const panel = selected ? (
    <AgentPanel
      role={selected}
      className="min-h-0 flex-1"
      onClose={close}
      onLocate={() => {
        send({
          kind: "locate",
          role: selected,
          cover: wide ? undefined : desktop ? "right" : "bottom",
        });
      }}
    />
  ) : null;

  if (!desktop && !mobileOffice) {
    return (
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {overlay}
        <RunSummary />
        <button
          type="button"
          onClick={() => {
            setMobileOffice(true);
          }}
          className="w-full rounded-md border border-border bg-card px-3 py-2 text-sm font-medium"
        >
          Show the office map
        </button>
        {selected ? (
          <div ref={panelRef}>
            <AgentPanel
              role={selected}
              className="rounded-lg border border-border"
              onClose={close}
            />
          </div>
        ) : null}
        <AgentRoster compact />
        <div className="h-[28rem] rounded-lg border border-border bg-card">
          <ActivityTimeline className="h-full" />
        </div>
      </div>
    );
  }

  // The overview never changes the canvas size: on wide screens it takes the place of the
  // activity timeline in a fixed-width column; on tablets it is a drawer over the stage's right
  // side and on phones a bottom sheet over the office.
  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <ErrorBoundary area="Virtual office">
          <OfficeStage pairs={pairs} className="min-h-[320px] flex-1">
            {overlay ? (
              <div className="pointer-events-none absolute inset-x-0 top-4 bottom-4 z-10 flex items-start justify-center px-4">
                {/* Click-through: only the notices themselves take clicks, so a hidden run card
                    leaves the office under it usable. */}
                <div className="pointer-events-none flex max-h-full w-full max-w-md min-h-0 flex-col">
                  {overlay}
                </div>
              </div>
            ) : null}
            {!desktop ? (
              <button
                type="button"
                onClick={() => {
                  setMobileOffice(false);
                }}
                className="absolute bottom-3 left-3 z-10 flex items-center gap-1.5 rounded-full border border-border bg-card/95 px-3 py-1.5 text-xs font-medium shadow-sm"
              >
                <List aria-hidden="true" className="size-3.5" /> Back to the compact view
              </button>
            ) : null}
            {panel && !wide ? (
              <div
                ref={panelRef}
                className={cn(
                  "absolute z-20 flex min-h-0 flex-col overflow-hidden border-border bg-card",
                  desktop
                    ? "inset-y-0 right-0 w-[min(400px,calc(100%-3rem))] border-l shadow-xl"
                    : "inset-x-0 bottom-0 h-[62%] rounded-t-xl border-t shadow-[0_-6px_20px_rgba(15,23,42,0.14)]",
                )}
              >
                {desktop ? null : (
                  <span
                    aria-hidden="true"
                    className="mx-auto mt-1.5 h-1 w-10 shrink-0 rounded-full bg-border"
                  />
                )}
                {panel}
              </div>
            ) : null}
          </OfficeStage>
        </ErrorBoundary>
        <div className="shrink-0 overflow-x-auto border-t border-border bg-background">
          <WorkflowStrip edges={edges} />
        </div>
      </div>
      {desktop ? (
        <div
          ref={wide ? panelRef : undefined}
          className="flex h-[26rem] min-h-0 flex-col border-t border-border bg-card lg:h-auto lg:w-[380px] lg:shrink-0 lg:border-t-0 lg:border-l xl:w-[440px]"
        >
          {wide && panel ? panel : <ActivityTimeline className="min-h-0 flex-1" />}
        </div>
      ) : null}
    </div>
  );
}

/** Empty, loading and not-yet-served states over the office (never fake activity). */
function OfficeNotice({ projectId }: { projectId: string }) {
  const hydrated = useExecution((s) => s.hydrated);
  const run = useExecution((s) => s.run);
  const runs = useEndpoint("GET /api/v1/projects/{project_id}/runs");
  const project = useProject(projectId);
  if (runs === "missing") {
    return (
      <div className="pointer-events-auto rounded-lg border border-border bg-card/95 p-1 shadow-lg backdrop-blur">
        <WaitingOnBackend
          operation="GET /api/v1/projects/{project_id}/runs"
          feature="Run status"
          phase="P3"
          className="border-0 py-6"
        />
      </div>
    );
  }
  if (!hydrated) {
    return (
      <p
        role="status"
        className="pointer-events-auto mx-auto w-fit rounded-full bg-card px-3 py-1 text-sm shadow"
      >
        Loading the run…
      </p>
    );
  }
  if (run) {
    // What the run is doing, then a decision it waits on, right where its robots stand still.
    // The run card can be hidden to a pill so it never sits over the office for good.
    return (
      <div className="flex min-h-0 flex-col gap-2 *:pointer-events-auto">
        <RunProgress dismissible className="shadow-lg" />
        {project.data ? <InboxInline projectId={projectId} myRole={project.data.my_role} /> : null}
      </div>
    );
  }
  return (
    <div>
      <div className="pointer-events-auto space-y-3 rounded-lg border border-border bg-card/95 p-5 text-sm shadow-lg backdrop-blur">
        <p className="text-base font-semibold">The agents are waiting for their first run</p>
        <p className="text-muted-foreground">
          Start Factory and the Requirements Analyst reads your documents first, then the Architect,
          the developers, the Test Engineer and the Technical Writer pick up their tasks. Every move
          here comes from the run.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          {project.data ? (
            <ExecutionControls
              projectId={projectId}
              projectName={project.data.name}
              myRole={project.data.my_role}
            />
          ) : null}
          <Link
            to="/demo/office"
            className="inline-flex items-center gap-1.5 text-accent hover:underline"
          >
            <PlayCircle aria-hidden="true" className="size-4" /> Watch a simulated replay
          </Link>
        </div>
      </div>
    </div>
  );
}
