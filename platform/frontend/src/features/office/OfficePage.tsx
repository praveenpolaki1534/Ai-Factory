import { PlayCircle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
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
  const desktop = useMediaQuery("(min-width: 768px)");
  const [mobileOffice, setMobileOffice] = useState(false);

  // Leaving the office clears the selection so another project does not open on a stale robot.
  useEffect(
    () => () => {
      select(null);
    },
    [select],
  );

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
          <AgentPanel
            role={selected}
            className="rounded-lg border border-border"
            onClose={() => {
              select(null);
            }}
          />
        ) : null}
        <AgentRoster compact />
        <div className="h-[28rem] rounded-lg border border-border bg-card">
          <ActivityTimeline className="h-full" />
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <ErrorBoundary area="Virtual office">
          <OfficeStage pairs={pairs} className="min-h-[320px] flex-1">
            {overlay ? (
              <div className="pointer-events-none absolute inset-x-0 top-4 bottom-4 z-10 flex items-start justify-center px-4">
                <div className="pointer-events-auto flex max-h-full w-full max-w-md min-h-0 flex-col shadow-lg">
                  {overlay}
                </div>
              </div>
            ) : null}
          </OfficeStage>
        </ErrorBoundary>
        <div className="shrink-0 overflow-x-auto border-t border-border bg-background">
          <WorkflowStrip edges={edges} />
        </div>
        {!desktop ? (
          <button
            type="button"
            onClick={() => {
              setMobileOffice(false);
            }}
            className="m-3 rounded-md border border-border bg-card px-3 py-2 text-sm"
          >
            Back to the compact view
          </button>
        ) : null}
      </div>
      <div
        className={cn(
          "flex min-h-0 flex-col border-t border-border bg-card lg:w-[380px] lg:shrink-0 xl:w-[440px] lg:border-t-0 lg:border-l",
          "h-[26rem] lg:h-auto",
        )}
      >
        {selected ? (
          <AgentPanel
            role={selected}
            className="min-h-0 flex-1"
            onClose={() => {
              select(null);
            }}
          />
        ) : (
          <ActivityTimeline className="min-h-0 flex-1" />
        )}
      </div>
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
      <div className="rounded-lg border border-border bg-card/95 p-1 shadow-lg backdrop-blur">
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
      <p role="status" className="mx-auto w-fit rounded-full bg-card px-3 py-1 text-sm shadow">
        Loading the run…
      </p>
    );
  }
  if (run) {
    // What the run is doing, then a decision it waits on, right where its robots stand still.
    return (
      <div className="flex min-h-0 flex-col gap-2">
        <RunProgress />
        {project.data ? <InboxInline projectId={projectId} myRole={project.data.my_role} /> : null}
      </div>
    );
  }
  return (
    <div>
      <div className="space-y-3 rounded-lg border border-border bg-card/95 p-5 text-sm shadow-lg backdrop-blur">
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
