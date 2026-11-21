import { AlertTriangle, History, Loader2, Pause, Play, Rocket, Square } from "lucide-react";
import { useState } from "react";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import {
  canControlRuns,
  isTerminalRun,
  type ReadyPlan,
  readyPlan,
  type StartMode,
  type StartOptions,
  unfinishedRun,
  useCancelRun,
  useHasImportedCode,
  usePauseRun,
  useResumeRun,
  useStartRun,
} from "@/features/execution/queries";
import { estimateText } from "@/features/execution/estimate";
import { pauseNote, waitingNote } from "@/features/execution/pause-note";
import { activeRun, useExecution } from "@/features/execution/store";
import { MODERNIZE_OPERATIONS, type ModernizeOperation } from "@/features/projects/creation/stacks";
import { useDocuments, useProject } from "@/features/projects/queries";
import { cn } from "@/lib/utils";

const RESUMABLE = new Set(["paused", "budget_exhausted"]);
const PAUSABLE = new Set(["queued", "running"]);

interface Props {
  projectId: string;
  projectName: string;
  myRole: string | null;
  compact?: boolean;
}

/** Start Factory / Pause / Resume / Stop, each calling the run API (13 §2.9, §2.10). */
export function ExecutionControls({ projectId, projectName, myRole, compact = false }: Props) {
  // Controls act on the run that is going on now, even while an older run is being viewed.
  const run = useExecution(activeRun);
  const hydrated = useExecution((s) => s.hydrated);
  const runs = useExecution((s) => s.runs);
  const project = useProject(projectId).data;
  // A completed project has a validated checkpoint a feature can be added to.
  const built = project?.status === "completed";
  // An extend project adds features to its imported application, measured first (17 §5).
  const extend = project?.mode === "extend";
  // Imported code can be modernized before any run has built it.
  const imported = useHasImportedCode(projectId);
  const documentIds = (useDocuments(projectId).data?.items ?? []).map((d) => d.id);
  const start = useStartRun(projectId);
  const pause = usePauseRun(projectId);
  const resume = useResumeRun(projectId);
  const cancel = useCancelRun(projectId);
  const allowed = canControlRuns(myRole);
  const roleReason = allowed ? null : "Only project editors and maintainers can control runs";

  if (!hydrated) {
    return (
      <Button size="sm" disabled aria-label="Loading run state">
        <Loader2 aria-hidden="true" className="size-4 animate-spin" />
      </Button>
    );
  }

  const active = run && !isTerminalRun(run);
  const busy =
    start.mutation.isPending ||
    pause.mutation.isPending ||
    resume.mutation.isPending ||
    cancel.mutation.isPending;

  if (!active) {
    const unfinished = unfinishedRun(runs);
    const start_ = (
      <StartButton
        projectName={projectName}
        compact={compact}
        disabledReason={roleReason}
        missing={start.available === "missing"}
        pending={start.mutation.isPending}
        stages={start.stages}
        built={built}
        hasCode={built || imported}
        extend={extend}
        plan={readyPlan(runs)}
        onStart={(chosen) => {
          let options = chosen;
          // A build with no plan and no instructions starts from the project's documents; the
          // API refuses a start that names none of the three.
          if (options.mode === "build" && !options.planRunId && !options.prompt) {
            if (documentIds.length === 0) {
              toast.error(
                "Could not start the run",
                new Error("Add instructions or upload a document first: there is no plan yet."),
              );
              return;
            }
            options = { ...options, documentIds };
          }
          start.mutation.mutate(options, {
            onSuccess: (created) => {
              toast.ok(
                options.mode === "feature"
                  ? "Feature run started"
                  : options.mode === "modernize"
                    ? "Modernize run started"
                    : options.mode === "plan"
                      ? "Planning started"
                      : options.mode === "analyze"
                        ? "Analysis started"
                        : "Factory started",
                `Run #${String(created.run_no)} is queued.`,
              );
            },
            onError: (error) => {
              toast.error("Could not start the run", error);
            },
          });
        }}
      />
    );
    if (!unfinished || resume.available === "missing") return start_;
    // A run that stopped half-way keeps its plan, code and completed tasks: carrying on is
    // offered first, because a new run plans and builds everything again.
    const progress =
      unfinished.done !== null && unfinished.total !== null
        ? `${String(unfinished.done)} of ${String(unfinished.total)} tasks are done. `
        : "";
    return (
      <div className="flex items-center gap-1.5" role="group" aria-label="Run controls">
        <Button
          size="sm"
          disabled={busy || !allowed}
          title={
            roleReason ??
            `${progress}Continue run #${String(unfinished.runNo)} with its plan, code and completed tasks. Start Factory would plan and build everything again.`
          }
          onClick={() => {
            resume.mutation.mutate(unfinished.runId, {
              onSuccess: () => {
                toast.ok(
                  `Run #${String(unfinished.runNo)} continues`,
                  "Completed tasks are kept; the unfinished ones start again.",
                );
              },
              onError: (error) => {
                toast.error("Could not continue the run", error);
              },
            });
          }}
          className="bg-accent text-accent-foreground hover:bg-accent/90"
        >
          <History aria-hidden="true" className="size-4" />
          {compact ? (
            <span className="sr-only">Continue run #{unfinished.runNo}</span>
          ) : (
            `Continue run #${String(unfinished.runNo)}`
          )}
        </Button>
        {start_}
      </div>
    );
  }

  const pauseRequested = Boolean(run.pause_requested_at) && run.status === "running";
  const cancelRequested = Boolean(run.cancel_requested_at);
  const note = pauseNote(run) ?? waitingNote(run);

  return (
    <div className="flex items-center gap-1.5" role="group" aria-label="Run controls">
      {note ? (
        <span
          role="status"
          title={note.detail}
          className="inline-flex max-w-64 items-center gap-1 truncate rounded-md bg-warning-fill/10 px-2 py-1 text-xs font-medium text-warning"
        >
          <AlertTriangle aria-hidden="true" className="size-3.5 shrink-0" />
          {compact ? <span className="sr-only">{note.detail}</span> : note.short}
        </span>
      ) : null}
      {RESUMABLE.has(run.status) ? (
        <Button
          size="sm"
          disabled={busy || !allowed || resume.available === "missing" || cancelRequested}
          title={
            roleReason ??
            (resume.available === "missing"
              ? "Resume is not served by the API yet"
              : (note?.detail ?? "Resume the run"))
          }
          onClick={() => {
            resume.mutation.mutate(run.id, {
              onSuccess: () => {
                toast.ok("Resume requested", "The orchestrator picks it up on its next tick.");
              },
              onError: (error) => {
                toast.error("Could not resume the run", error);
              },
            });
          }}
          className="bg-accent text-accent-foreground hover:bg-accent/90"
        >
          <Play aria-hidden="true" className="size-4" />
          {compact ? <span className="sr-only">Resume</span> : "Resume"}
        </Button>
      ) : null}

      {PAUSABLE.has(run.status) ? (
        <Popover
          label="Pause the run"
          trigger={(props) => (
            <Button
              {...props}
              size="sm"
              variant="outline"
              disabled={
                busy ||
                !allowed ||
                pause.available === "missing" ||
                pauseRequested ||
                cancelRequested
              }
              title={
                roleReason ??
                (pause.available === "missing"
                  ? "Pause is not served by the API yet"
                  : pauseRequested
                    ? "Pause requested; running tasks finish their current step"
                    : "Pause the run")
              }
            >
              <Pause aria-hidden="true" className="size-4" />
              {compact ? (
                <span className="sr-only">Pause</span>
              ) : pauseRequested ? (
                "Pausing…"
              ) : (
                "Pause"
              )}
            </Button>
          )}
        >
          {(close) => (
            <div className="space-y-3 p-4 text-sm">
              <p className="font-medium">Pause run #{run.run_no}</p>
              <div className="grid gap-2">
                <ChoiceButton
                  title="Pause after the current step"
                  detail="Running tasks finish their step and checkpoint. No new tasks start."
                  onClick={() => {
                    close();
                    pause.mutation.mutate(
                      { runId: run.id, mode: "soft" },
                      {
                        onSuccess: () => {
                          toast.ok("Pause requested");
                        },
                        onError: (error) => {
                          toast.error("Could not pause the run", error);
                        },
                      },
                    );
                  }}
                />
                <ChoiceButton
                  title="Pause now"
                  detail="Running attempts are cancelled and not counted. Their tasks restart on resume."
                  onClick={() => {
                    close();
                    pause.mutation.mutate(
                      { runId: run.id, mode: "now" },
                      {
                        onSuccess: () => {
                          toast.ok("Pausing now");
                        },
                        onError: (error) => {
                          toast.error("Could not pause the run", error);
                        },
                      },
                    );
                  }}
                />
              </div>
            </div>
          )}
        </Popover>
      ) : null}

      <StopButton
        compact={compact}
        disabled={busy || !allowed || cancel.available === "missing" || cancelRequested}
        title={
          roleReason ??
          (cancel.available === "missing"
            ? "Stop is not served by the API yet"
            : cancelRequested
              ? "Stop requested; sandboxes are stopped within 30 seconds"
              : "Stop the run")
        }
        label={cancelRequested ? "Stopping…" : "Stop"}
        runNo={run.run_no}
        onStop={(reason) => {
          cancel.mutation.mutate(
            { runId: run.id, reason: reason.trim() ? reason.trim() : null },
            {
              onSuccess: () => {
                toast.ok(
                  "Stop requested",
                  "Running agents stop cooperatively, then sandboxes are shut down.",
                );
              },
              onError: (error) => {
                toast.error("Could not stop the run", error);
              },
            },
          );
        }}
      />
    </div>
  );
}

function ChoiceButton({
  title,
  detail,
  onClick,
}: {
  title: string;
  detail: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-md border border-border px-3 py-2 text-left hover:border-accent hover:bg-accent-soft"
    >
      <span className="block font-medium">{title}</span>
      <span className="block text-muted-foreground">{detail}</span>
    </button>
  );
}

type Choice = StartMode | "from_plan";

interface StartProps {
  projectName: string;
  compact: boolean;
  disabledReason: string | null;
  missing: boolean;
  pending: boolean;
  stages: { plan: boolean; analyze: boolean; feature: boolean; modernize: boolean };
  /** The project is completed: a feature can be added to it. */
  built: boolean;
  /** The project has code, built or imported: it can be modernized. */
  hasCode: boolean;
  /** An extend project: its runs add features to the imported application. */
  extend?: boolean;
  plan: ReadyPlan | null;
  onStart: (options: StartOptions) => void;
}

const DEFAULT_GOALS: readonly ModernizeOperation[] = ["code_refactoring", "improve_testing"];

function StartButton({
  projectName,
  compact,
  disabledReason,
  missing,
  pending,
  stages,
  built,
  hasCode,
  extend = false,
  plan,
  onStart,
}: StartProps) {
  const [prompt, setPrompt] = useState("");
  const [picked, setPicked] = useState<Choice | null>(null);
  const [cap, setCap] = useState("");
  const [constraints, setConstraints] = useState("");
  const [goals, setGoals] = useState<Set<ModernizeOperation>>(() => new Set(DEFAULT_GOALS));
  // An extend project's imported code is where features go; building or modernizing it from
  // here would be a different project's job.
  const canAddFeature = stages.feature && (built || (extend && hasCode));
  const canModernize = !extend && stages.modernize && hasCode;
  // A finished plan is the obvious next step, then adding to what is built, then improving
  // imported code; the person can still choose otherwise.
  const choice: Choice =
    picked ??
    (plan
      ? "from_plan"
      : canAddFeature
        ? "feature"
        : extend
          ? "analyze"
          : canModernize && !built
            ? "modernize"
            : "build");
  const choices: { id: Choice; title: string; detail: string }[] = [
    ...(plan
      ? [
          {
            id: "from_plan" as const,
            title: `Build from plan #${String(plan.runNo)}`,
            detail: `Builds the plan from run #${String(plan.runNo)}${plan.tasks === null ? "" : ` (${String(plan.tasks)} tasks)`} without planning again.${plan.estimate ? ` Expected cost ${estimateText(plan.estimate).range}, ${estimateText(plan.estimate).detail}.` : ""}`,
          },
        ]
      : []),
    ...(canAddFeature
      ? [
          {
            id: "feature" as const,
            title: "Add a feature",
            detail: extend
              ? "Builds it into your application: measures what the code passes today, studies what the feature touches, then plans it with your components and look. Every test that passed must still pass. The plan waits for your approval."
              : "Change the existing code: impact analysis first, then the change, then the existing tests again. The plan waits for your approval.",
          },
        ]
      : []),
    ...(canModernize
      ? [
          {
            id: "modernize" as const,
            title: "Modernize",
            detail:
              "Measures what the code passes today, improves what you pick, then proves every test that passed still passes. The plan waits for your approval.",
          },
        ]
      : []),
    ...(extend
      ? []
      : [
          {
            id: "build" as const,
            title: "Build end to end",
            detail: "Analyze the documents, plan the work and build it.",
          },
        ]),
    ...(stages.plan && !extend
      ? [
          {
            id: "plan" as const,
            title: "Plan only",
            detail: "Analyze and write the task plan, then stop. Review it under Tasks first.",
          },
        ]
      : []),
    ...(stages.analyze
      ? [
          {
            id: "analyze" as const,
            title: "Analyze only",
            detail: "Extract and unify the requirements from the documents, then stop.",
          },
        ]
      : []),
  ];
  const builds = choice === "build" || choice === "from_plan";
  const capProblem = cap.trim() !== "" && !(Number(cap) > 0);
  const needsDescription = choice === "feature" && prompt.trim() === "";
  const needsGoals = choice === "modernize" && goals.size === 0;
  return (
    <Popover
      label="Start Factory"
      className="w-96"
      trigger={(props) => (
        <Button
          {...props}
          size="sm"
          disabled={pending || disabledReason !== null}
          title={disabledReason ?? "Start Factory"}
          className="bg-accent text-accent-foreground hover:bg-accent/90"
        >
          {pending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <Rocket aria-hidden="true" className="size-4" />
          )}
          {compact ? <span className="sr-only">Start Factory</span> : "Start Factory"}
        </Button>
      )}
    >
      {(close) =>
        missing ? (
          <div className="p-4">
            <WaitingOnBackend
              compact
              operation="POST /api/v1/projects/{project_id}/execute"
              feature="Starting a factory run"
              phase="P3–P4"
            />
          </div>
        ) : (
          <form
            className="space-y-3 p-4 text-sm"
            onSubmit={(event) => {
              event.preventDefault();
              if ((builds && capProblem) || needsDescription || needsGoals) return;
              close();
              const text = prompt.trim() ? prompt.trim() : null;
              onStart(
                choice === "from_plan"
                  ? { mode: "build", planRunId: plan?.runId ?? null, budgetUsd: cap.trim() || null }
                  : choice === "modernize"
                    ? {
                        mode: "modernize",
                        prompt: text,
                        // In the order the list shows them.
                        operations: MODERNIZE_OPERATIONS.map((op) => op.value).filter((op) =>
                          goals.has(op),
                        ),
                      }
                    : choice === "feature"
                      ? {
                          mode: "feature",
                          prompt: text,
                          constraints: constraints
                            .split("\n")
                            .map((line) => line.trim())
                            .filter(Boolean),
                        }
                      : choice === "build"
                        ? { mode: "build", prompt: text, budgetUsd: cap.trim() || null }
                        : { mode: choice, prompt: text },
              );
              setPrompt("");
              setCap("");
              setConstraints("");
              setGoals(new Set(DEFAULT_GOALS));
              setPicked(null);
            }}
          >
            <p className="font-medium">Start Factory for {projectName}</p>
            <fieldset className="space-y-1.5">
              <legend className="sr-only">What to run</legend>
              {choices.map((c) => (
                <label
                  key={c.id}
                  className={cn(
                    "flex cursor-pointer gap-2 rounded-md border px-3 py-2",
                    choice === c.id ? "border-accent bg-accent-soft" : "border-border",
                  )}
                >
                  <input
                    type="radio"
                    name="start-mode"
                    className="mt-1 accent-[#2563EB]"
                    checked={choice === c.id}
                    onChange={() => {
                      setPicked(c.id);
                    }}
                  />
                  <span>
                    <span className="block font-medium">{c.title}</span>
                    <span className="block text-muted-foreground">{c.detail}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            {choice === "modernize" ? (
              <fieldset className="space-y-1.5">
                <legend className="font-medium">What should improve?</legend>
                <ul className="grid max-h-48 grid-cols-2 gap-1 overflow-y-auto">
                  {MODERNIZE_OPERATIONS.map((op) => (
                    <li key={op.value}>
                      <label className="flex items-start gap-1.5 text-xs">
                        <input
                          type="checkbox"
                          className="mt-0.5 accent-[#2563EB]"
                          checked={goals.has(op.value)}
                          onChange={(e) => {
                            const checked = e.target.checked;
                            setGoals((current) => {
                              const next = new Set(current);
                              if (checked) next.add(op.value);
                              else next.delete(op.value);
                              return next;
                            });
                          }}
                        />
                        {op.label}
                      </label>
                    </li>
                  ))}
                </ul>
                {needsGoals ? (
                  <span className="block text-destructive">Pick at least one goal</span>
                ) : null}
              </fieldset>
            ) : null}
            {choice === "from_plan" ? null : (
              <label className="block space-y-1.5">
                <span className="font-medium">
                  {choice === "feature"
                    ? "What should be added?"
                    : choice === "modernize"
                      ? "Notes for the agents (optional)"
                      : "Instructions for this run (optional)"}
                </span>
                <Textarea
                  value={prompt}
                  onChange={(e) => {
                    setPrompt(e.target.value);
                  }}
                  className="min-h-20"
                  maxLength={20000}
                  placeholder={
                    choice === "modernize"
                      ? "What must not change, conventions to follow, anything the agents should know."
                      : "Saved as a project document, so every requirement traces back to it."
                  }
                />
              </label>
            )}
            {choice === "feature" ? (
              <label className="block space-y-1.5">
                <span className="font-medium">What must not change (optional, one per line)</span>
                <Textarea
                  value={constraints}
                  onChange={(e) => {
                    setConstraints(e.target.value);
                  }}
                  className="min-h-16"
                  maxLength={4000}
                  placeholder="Do not change the public /orders response"
                />
              </label>
            ) : null}
            {builds ? (
              <label className="block space-y-1.5">
                <span className="font-medium">Spending cap for this run in USD (optional)</span>
                <Input
                  inputMode="decimal"
                  placeholder="Project budget applies"
                  aria-invalid={capProblem}
                  value={cap}
                  onChange={(e) => {
                    setCap(e.target.value);
                  }}
                />
                {capProblem ? (
                  <span className="block text-destructive">Enter an amount above zero</span>
                ) : null}
              </label>
            ) : null}
            <p className="text-muted-foreground">
              The run spends this project&apos;s AI budget.
              {builds ? " Plans pause for your approval when the project is supervised." : ""}
              {choice === "modernize"
                ? " It first runs the build, start and tests on the untouched code; the changed code must pass what that code passed."
                : ""}
            </p>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={close}>
                Cancel
              </Button>
              <Button
                type="submit"
                size="sm"
                disabled={needsDescription || needsGoals}
                className="bg-accent text-accent-foreground hover:bg-accent/90"
              >
                <Rocket aria-hidden="true" className="size-4" />{" "}
                {choice === "feature"
                  ? "Add the feature"
                  : choice === "modernize"
                    ? "Start modernizing"
                    : choice === "plan"
                      ? "Start planning"
                      : choice === "analyze"
                        ? "Start analysis"
                        : "Start Factory"}
              </Button>
            </div>
          </form>
        )
      }
    </Popover>
  );
}

interface StopProps {
  compact: boolean;
  disabled: boolean;
  title: string;
  label: string;
  runNo: number;
  onStop: (reason: string) => void;
}

function StopButton({ compact, disabled, title, label, runNo, onStop }: StopProps) {
  const [reason, setReason] = useState("");
  return (
    <Popover
      label="Stop the run"
      trigger={(props) => (
        <Button
          {...props}
          size="sm"
          variant="outline"
          disabled={disabled}
          title={title}
          className={cn("text-destructive hover:bg-destructive/10")}
        >
          <Square aria-hidden="true" className="size-3.5 fill-current" />
          {compact ? <span className="sr-only">{label}</span> : label}
        </Button>
      )}
    >
      {(close) => (
        <form
          className="space-y-3 p-4 text-sm"
          onSubmit={(event) => {
            event.preventDefault();
            close();
            onStop(reason);
            setReason("");
          }}
        >
          <p className="font-medium">Stop run #{runNo}?</p>
          <p className="text-muted-foreground">
            Agents stop after their current step; sandboxes are shut down within 30 seconds.
            Completed work stays committed.
          </p>
          <label className="block space-y-1.5">
            <span className="font-medium">Reason (optional)</span>
            <Textarea
              value={reason}
              onChange={(e) => {
                setReason(e.target.value);
              }}
              className="min-h-16"
              maxLength={500}
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={close}>
              Keep running
            </Button>
            <Button
              type="submit"
              size="sm"
              className="bg-destructive text-white hover:bg-destructive/90"
            >
              Stop run
            </Button>
          </div>
        </form>
      )}
    </Popover>
  );
}
