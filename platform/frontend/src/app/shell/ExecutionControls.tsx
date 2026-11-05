import { Loader2, Pause, Play, Rocket, Square } from "lucide-react";
import { useState } from "react";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/field";
import { Popover } from "@/components/ui/popover";
import {
  canControlRuns,
  isTerminalRun,
  useCancelRun,
  usePauseRun,
  useResumeRun,
  useStartRun,
} from "@/features/execution/queries";
import { useExecution } from "@/features/execution/store";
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
  const run = useExecution((s) => s.run);
  const hydrated = useExecution((s) => s.hydrated);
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
    return (
      <StartButton
        projectName={projectName}
        compact={compact}
        disabledReason={roleReason}
        missing={start.available === "missing"}
        pending={start.mutation.isPending}
        onStart={(prompt) => {
          start.mutation.mutate(
            { prompt: prompt.trim() ? prompt.trim() : null },
            {
              onSuccess: (created) => {
                toast.ok("Factory started", `Run #${String(created.run_no)} is queued.`);
              },
              onError: (error) => {
                toast.error("Could not start the factory", error);
              },
            },
          );
        }}
      />
    );
  }

  const pauseRequested = Boolean(run.pause_requested_at) && run.status === "running";
  const cancelRequested = Boolean(run.cancel_requested_at);

  return (
    <div className="flex items-center gap-1.5" role="group" aria-label="Run controls">
      {RESUMABLE.has(run.status) ? (
        <Button
          size="sm"
          disabled={busy || !allowed || resume.available === "missing" || cancelRequested}
          title={
            roleReason ??
            (resume.available === "missing"
              ? "Resume is not served by the API yet"
              : "Resume the run")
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

interface StartProps {
  projectName: string;
  compact: boolean;
  disabledReason: string | null;
  missing: boolean;
  pending: boolean;
  onStart: (prompt: string) => void;
}

function StartButton({
  projectName,
  compact,
  disabledReason,
  missing,
  pending,
  onStart,
}: StartProps) {
  const [prompt, setPrompt] = useState("");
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
              close();
              onStart(prompt);
              setPrompt("");
            }}
          >
            <p className="font-medium">Start Factory for {projectName}</p>
            <p className="text-muted-foreground">
              The agents analyze your documents, plan the work and build it end to end. The run
              spends this project&apos;s AI budget. Plans pause for your approval when the project
              is supervised.
            </p>
            <label className="block space-y-1.5">
              <span className="font-medium">Instructions for this run (optional)</span>
              <Textarea
                value={prompt}
                onChange={(e) => {
                  setPrompt(e.target.value);
                }}
                className="min-h-20"
                maxLength={20000}
                placeholder="Saved as a project document, so every requirement traces back to it."
              />
            </label>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" size="sm" onClick={close}>
                Cancel
              </Button>
              <Button
                type="submit"
                size="sm"
                className="bg-accent text-accent-foreground hover:bg-accent/90"
              >
                <Rocket aria-hidden="true" className="size-4" /> Start Factory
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
