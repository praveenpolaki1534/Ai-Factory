import { ListChecks, Pin, RotateCcw } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Input, Select } from "@/components/ui/field";
import { PRIORITY_LABEL } from "@/features/requirements/labels";
import { SizeBadge } from "@/features/scope/badges";
import { readableProblem } from "@/features/scope/queries";
import { releaseLabel } from "@/features/scope/scope-totals";
import {
  MAX_CAPACITY,
  MIN_CAPACITY,
  type Sprint,
  type SprintPlan,
  type SprintStory,
  type SprintTask,
  sprintChoices,
  sprintState,
  sprintTotals,
  taskLabel,
  taskTone,
  useSaveSprints,
  useSprintPlan,
} from "@/features/scope/sprints";
import { cn } from "@/lib/utils";

const AUTO = "auto";

function count(n: number, word: string): string {
  return `${String(n)} ${word}${n === 1 ? "" : "s"}`;
}

/**
 * A phase in sprints: its user stories in the order they are built, each with its acceptance
 * criteria and, once the build is planned, the development tasks that build it. Before the
 * phase's build starts, a project editor moves stories between sprints and sets the points a
 * sprint holds.
 */
export function SprintPlanView({
  projectId,
  phases,
  initialPhase,
  canWrite,
}: {
  projectId: string;
  phases: number[];
  initialPhase: number;
  canWrite: boolean;
}) {
  const [release, setRelease] = useState(initialPhase);
  const { available, query } = useSprintPlan(projectId, release);
  const save = useSaveSprints(projectId, release);

  if (available === "missing") {
    return (
      <EmptyState title="Sprints are not served by the API yet">
        The sprint plan arrives with GET …/scope/sprints.
      </EmptyState>
    );
  }
  return (
    <section aria-label="Sprint plan" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Sprint plan</h2>
          <p className="text-sm text-muted-foreground">
            The phase&apos;s user stories in the order they are built. Story points come from each
            feature&apos;s size (S 1, M 2, L 4).
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Phase</span>
          <Select
            className="w-44"
            value={String(release)}
            onChange={(e) => {
              setRelease(Number(e.target.value));
            }}
          >
            {phases.map((p) => (
              <option key={p} value={p}>
                {releaseLabel(p)}
              </option>
            ))}
          </Select>
        </label>
      </div>
      {query.isPending ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Skeleton className="h-64 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      ) : query.isError ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : query.data.sprints.length === 0 ? (
        <EmptyState title={`${releaseLabel(release)} has no approved stories`}>
          Move features into this phase on the board to plan its sprints.
        </EmptyState>
      ) : (
        <Plan
          key={`${String(release)}:${String(query.data.capacity)}`}
          projectId={projectId}
          plan={query.data}
          editable={canWrite && query.data.editable && save.available !== "missing"}
          saving={save.mutation.isPending}
          onSave={(change) => {
            if (!query.data.scope_id) return;
            save.mutation.mutate(
              { scopeId: query.data.scope_id, ...change },
              {
                onError: (error) => {
                  toast.error("Could not save the sprint plan", readableProblem(error));
                },
              },
            );
          }}
        />
      )}
    </section>
  );
}

interface Change {
  capacity?: number;
  moves?: { id: string; sprint_no: number | null }[];
  reset?: boolean;
}

function Plan({
  projectId,
  plan,
  editable,
  saving,
  onSave,
}: {
  projectId: string;
  plan: SprintPlan;
  editable: boolean;
  saving: boolean;
  onSave: (change: Change) => void;
}) {
  const [capacity, setCapacity] = useState(String(plan.capacity));
  const totals = sprintTotals(plan);
  const building = plan.run_id !== null && plan.run_id !== undefined;
  const wanted = Number(capacity);
  const capacityProblem =
    Number.isInteger(wanted) && wanted >= MIN_CAPACITY && wanted <= MAX_CAPACITY
      ? null
      : `A sprint holds ${String(MIN_CAPACITY)} to ${String(MAX_CAPACITY)} points`;
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-border bg-card px-4 py-3 text-sm">
        <span>
          <span className="font-semibold tabular">{count(plan.sprints.length, "sprint")}</span>
          <span className="text-muted-foreground">
            {" "}
            · {count(totals.stories, "story")} · {String(totals.points)} points
          </span>
        </span>
        {building ? (
          <span className="flex items-center gap-2">
            <span className="text-muted-foreground">
              Run #{String(plan.run_no ?? "")}: {(plan.run_status ?? "").replaceAll("_", " ")}
            </span>
            <Link
              to={projectUrl(projectId, "office")}
              className={buttonVariants({ variant: "outline", size: "sm" })}
            >
              Open the office
            </Link>
          </span>
        ) : null}
        {editable ? (
          <form
            className="ml-auto flex flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (capacityProblem === null) onSave({ capacity: wanted });
            }}
          >
            <label className="flex items-center gap-2">
              <span className="text-muted-foreground">Points per sprint</span>
              <Input
                className="w-20"
                inputMode="numeric"
                value={capacity}
                aria-invalid={capacityProblem !== null}
                title={capacityProblem ?? undefined}
                onChange={(e) => {
                  setCapacity(e.target.value);
                }}
              />
            </label>
            {plan.capacity_chosen ? null : (
              <span className="text-xs text-muted-foreground">sized to the phase</span>
            )}
            <Button
              type="submit"
              size="sm"
              variant="outline"
              disabled={saving || capacityProblem !== null || wanted === plan.capacity}
            >
              Apply
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={saving}
              title="Put every story back where the platform plans it, in sprints sized to the phase"
              onClick={() => {
                onSave({ reset: true });
              }}
            >
              <RotateCcw aria-hidden="true" className="size-4" /> Plan again
            </Button>
          </form>
        ) : (
          <span className="ml-auto text-xs text-muted-foreground">
            {plan.editable
              ? `${String(plan.capacity)} points per sprint`
              : "The build of this phase has started: its sprints are fixed."}
          </span>
        )}
      </div>
      {(plan.foundation ?? []).length > 0 ? (
        <section
          aria-label="Foundation"
          className="space-y-2 rounded-xl border border-dashed border-border p-4"
        >
          <h3 className="text-sm font-semibold">Foundation, before sprint 1</h3>
          <TaskList tasks={plan.foundation ?? []} />
        </section>
      ) : null}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3">
        {plan.sprints.map((sprint) => (
          <SprintCard
            key={sprint.number}
            sprint={sprint}
            plan={plan}
            building={building}
            editable={editable}
            saving={saving}
            onMove={(story, target) => {
              onSave({ moves: [{ id: story.item_id, sprint_no: target }] });
            }}
          />
        ))}
      </div>
    </>
  );
}

function SprintCard({
  sprint,
  plan,
  building,
  editable,
  saving,
  onMove,
}: {
  sprint: Sprint;
  plan: SprintPlan;
  building: boolean;
  editable: boolean;
  saving: boolean;
  onMove: (story: SprintStory, sprint: number | null) => void;
}) {
  const state = sprintState(sprint, building);
  const over = sprint.points > plan.capacity && sprint.stories.length > 1;
  return (
    <section
      aria-label={`Sprint ${String(sprint.number)}`}
      className="flex flex-col rounded-xl border border-border bg-card"
    >
      <header className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
        <h3 className="font-semibold">Sprint {sprint.number}</h3>
        <span
          className={cn("text-sm tabular text-muted-foreground", over && "text-amber-600")}
          title={over ? "More points than a sprint holds" : undefined}
        >
          {String(sprint.points)} / {String(plan.capacity)} points
        </span>
        <span className="ml-auto flex items-center gap-2">
          {sprint.total > 0 ? (
            <span className="text-xs tabular text-muted-foreground">
              {String(sprint.done)}/{String(sprint.total)} tasks
            </span>
          ) : null}
          <StatusBadge tone={state.tone} label={state.label} />
        </span>
      </header>
      <ol className="flex-1 space-y-3 p-3">
        {sprint.stories.map((story) => (
          <li key={story.item_id}>
            <StoryCard
              story={story}
              sprint={sprint.number}
              choices={sprintChoices(plan)}
              editable={editable}
              saving={saving}
              onMove={(target) => {
                onMove(story, target);
              }}
            />
          </li>
        ))}
      </ol>
      {(sprint.tasks ?? []).length > 0 ? (
        <div className="border-t border-border px-4 py-3">
          <h4 className="mb-2 text-xs font-medium text-muted-foreground uppercase">
            Other tasks of the sprint
          </h4>
          <TaskList tasks={sprint.tasks ?? []} />
        </div>
      ) : null}
    </section>
  );
}

function StoryCard({
  story,
  sprint,
  choices,
  editable,
  saving,
  onMove,
}: {
  story: SprintStory;
  sprint: number;
  choices: number[];
  editable: boolean;
  saving: boolean;
  onMove: (sprint: number | null) => void;
}) {
  return (
    <article
      aria-label={story.title}
      className="space-y-2 rounded-lg border border-border bg-background p-3 text-sm"
    >
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <h4 className="font-medium">
            {story.requirement_key ? (
              <span className="mr-1.5 font-mono text-xs text-muted-foreground">
                {story.requirement_key}
              </span>
            ) : null}
            {story.title}
          </h4>
          <p className="text-xs text-muted-foreground">
            {story.module_name} · {PRIORITY_LABEL[story.priority] ?? story.priority} ·{" "}
            {count(story.points, "point")}
          </p>
        </div>
        {story.pinned ? (
          <Pin aria-label="Placed in this sprint by a person" className="size-4 text-accent" />
        ) : null}
        <SizeBadge size={story.size} />
      </div>
      {story.story ? <p className="text-muted-foreground">{story.story}</p> : null}
      {story.acceptance.length > 0 ? (
        <details className="group">
          <summary className="flex cursor-pointer items-center gap-1 text-xs font-medium text-muted-foreground">
            <ListChecks aria-hidden="true" className="size-3.5" />
            {`${String(story.acceptance.length)} acceptance ${story.acceptance.length === 1 ? "criterion" : "criteria"}`}
          </summary>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-xs">
            {story.acceptance.map((criterion) => (
              <li key={criterion}>{criterion}</li>
            ))}
          </ul>
        </details>
      ) : null}
      {(story.tasks ?? []).length > 0 ? (
        <div>
          <h5 className="mb-1 text-xs font-medium text-muted-foreground">Development tasks</h5>
          <TaskList tasks={story.tasks ?? []} />
        </div>
      ) : null}
      {editable ? (
        <label className="flex items-center gap-2 text-xs">
          <span className="text-muted-foreground">Sprint</span>
          <Select
            className="h-8 w-40 text-xs"
            aria-label={`Sprint of ${story.title}`}
            disabled={saving}
            value={story.pinned ? String(sprint) : AUTO}
            onChange={(e) => {
              onMove(e.target.value === AUTO ? null : Number(e.target.value));
            }}
          >
            <option value={AUTO}>Platform&apos;s plan (sprint {sprint})</option>
            {choices.map((n) => (
              <option key={n} value={n}>
                Sprint {n}
              </option>
            ))}
          </Select>
        </label>
      ) : null}
    </article>
  );
}

function TaskList({ tasks }: { tasks: SprintTask[] }) {
  return (
    <ul className="space-y-1">
      {tasks.map((task) => (
        <li key={task.id} className="flex items-center gap-2 text-xs">
          <span className="min-w-0 flex-1 truncate" title={task.title}>
            {task.title}
          </span>
          <span className="shrink-0 text-muted-foreground">{task.role.replaceAll("_", " ")}</span>
          <StatusBadge tone={taskTone(task.status)} label={taskLabel(task.status)} />
        </li>
      ))}
    </ul>
  );
}
