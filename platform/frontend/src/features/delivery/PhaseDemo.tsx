import { CheckCircle2, Circle, Clapperboard, PlayCircle, Video, XCircle } from "lucide-react";
import { useRef, useState } from "react";

import { ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import {
  type Demo,
  type DemoClip,
  demoTitle,
  stepSeconds,
  useDemos,
  useRecordDemo,
} from "@/features/delivery/demos";
import { activeRun, useExecution } from "@/features/execution/store";
import { formatDateTime, formatDuration } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * The phase demo on the Delivery page: each user story of the phase walked through in a browser
 * by its end-to-end test, one clip per story with each acceptance criterion as a caption, and the
 * steps beside it (a click plays the clip from that step). Recorded when a phase's build reaches
 * its final checkpoint; a project editor can record it again on the current code.
 */
export function PhaseDemoSection({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const run = useExecution(activeRun);
  const { available, query } = useDemos(projectId, run !== null);
  const record = useRecordDemo(projectId);
  const [shown, setShown] = useState(0);

  if (available === "missing") return null;
  const demos = query.data?.items ?? [];
  const demo = demos[Math.min(shown, Math.max(0, demos.length - 1))];
  const recordReason = !canEdit
    ? "Only project editors can record the demo"
    : record.available === "missing"
      ? "Recording is not served by the API yet"
      : run
        ? `Run #${String(run.run_no)} is going on; record when it ends`
        : null;

  return (
    <section
      aria-label="Phase demo"
      className="space-y-4 rounded-xl border border-border bg-card p-5"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 className="flex items-center gap-2 font-semibold">
            <Clapperboard aria-hidden="true" className="size-5 text-accent" /> Phase demo
          </h2>
          <p className="text-sm text-muted-foreground">
            Every user story of the phase, walked through in a browser by its end-to-end test. Each
            caption is an acceptance criterion.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {demos.length > 1 ? (
            <label className="flex items-center gap-2 text-sm">
              <span className="sr-only">Recording</span>
              <select
                className="h-9 rounded-md border border-border bg-background px-2 text-sm"
                value={String(Math.min(shown, demos.length - 1))}
                onChange={(e) => {
                  setShown(Number(e.target.value));
                }}
              >
                {demos.map((d, i) => (
                  <option key={d.run_id} value={i}>
                    {demoTitle(d)}, run #{d.run_no}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <Button
            variant="outline"
            size="sm"
            disabled={recordReason !== null || record.mutation.isPending}
            title={recordReason ?? "Run the end-to-end tests on the current code and record them"}
            onClick={() => {
              record.mutation.mutate(undefined, {
                onSuccess: (created) => {
                  toast.ok(
                    "Recording the demo",
                    `Run #${String(created.run_no)} walks through every story; the demo appears here when it ends.`,
                  );
                },
                onError: (error) => {
                  toast.error("Could not start the recording", error);
                },
              });
            }}
          >
            <Video aria-hidden="true" className="size-4" /> Record again
          </Button>
        </div>
      </header>
      {query.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : query.isError ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : demo === undefined ? (
        <p className="text-sm text-muted-foreground">
          No demo yet. A phase&apos;s build records it when it ends, from the end-to-end tests of
          its stories.
        </p>
      ) : (
        <DemoView key={demo.run_id} demo={demo} />
      )}
    </section>
  );
}

function DemoView({ demo }: { demo: Demo }) {
  const [current, setCurrent] = useState(0);
  const clip = demo.clips[current] ?? demo.clips[0];
  return (
    <div className="space-y-3">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
        <span className="font-medium text-foreground">{demoTitle(demo)}</span>
        <span>Run #{demo.run_no}</span>
        {demo.recorded_at ? <span>recorded {formatDateTime(demo.recorded_at)}</span> : null}
        {demo.commit ? <span className="font-mono text-xs">{demo.commit.slice(0, 10)}</span> : null}
        <StatusBadge
          tone={demo.failed === 0 ? "ok" : "fail"}
          label={`${String(demo.passed)} of ${String(demo.passed + demo.failed)} stories pass`}
        />
      </p>
      {clip === undefined ? (
        <p className="text-sm text-muted-foreground">The recording has no stories.</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <Player clip={clip} />
          <ol aria-label="Stories" className="max-h-[32rem] space-y-1 overflow-y-auto">
            {demo.clips.map((c, i) => (
              <li key={`${c.story}-${c.test ?? String(i)}`}>
                <button
                  type="button"
                  aria-current={i === current ? "true" : undefined}
                  className={cn(
                    "flex w-full items-start gap-2 rounded-md px-2.5 py-2 text-left text-sm hover:bg-muted",
                    i === current && "bg-muted font-medium",
                  )}
                  onClick={() => {
                    setCurrent(i);
                  }}
                >
                  {c.status === "pass" ? (
                    <CheckCircle2
                      aria-label="Passed"
                      className="mt-0.5 size-4 shrink-0 text-success"
                    />
                  ) : (
                    <XCircle
                      aria-label="Failed"
                      className="mt-0.5 size-4 shrink-0 text-destructive"
                    />
                  )}
                  <span className="min-w-0">
                    <span className="block truncate">{c.title || c.story}</span>
                    <span className="text-xs text-muted-foreground">
                      {c.story} · {formatDuration(Math.round(c.duration_ms / 1000))}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}

function Player({ clip }: { clip: DemoClip }) {
  const video = useRef<HTMLVideoElement>(null);
  const failedAt = clip.steps.findIndex((s) => s.ok === false);
  return (
    <div className="space-y-3">
      {clip.video_url ? (
        <video
          ref={video}
          key={clip.video_url}
          src={clip.video_url}
          controls
          preload="metadata"
          aria-label={`Demo of ${clip.title || clip.story}`}
          className="aspect-[8/5] w-full rounded-lg border border-border bg-black"
        />
      ) : clip.steps.some((s) => s.screenshot_url) || clip.screenshot_url ? (
        <img
          src={
            clip.steps[failedAt >= 0 ? failedAt : clip.steps.length - 1]?.screenshot_url ??
            clip.screenshot_url ??
            ""
          }
          alt={`Where ${clip.title || clip.story} stopped`}
          className="w-full rounded-lg border border-border"
        />
      ) : (
        <p className="text-sm text-muted-foreground">This story has no recording.</p>
      )}
      {clip.error ? (
        <p
          role="alert"
          className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm"
        >
          <span className="font-medium text-destructive">Failed: </span>
          {clip.error}
        </p>
      ) : null}
      {clip.steps.length > 0 ? (
        <ol aria-label="Acceptance criteria" className="space-y-1 text-sm">
          {clip.steps.map((step, i) => (
            <li key={`${String(i)}-${step.text}`}>
              <button
                type="button"
                disabled={!clip.video_url}
                className="flex w-full items-start gap-2 rounded px-1.5 py-1 text-left hover:bg-muted disabled:hover:bg-transparent"
                title={clip.video_url ? "Play from this step" : undefined}
                onClick={() => {
                  const player = video.current;
                  if (!player) return;
                  player.currentTime = stepSeconds(step);
                  try {
                    void player.play().catch(() => undefined);
                  } catch {
                    // No media playback here (a test's DOM): the position is set all the same.
                  }
                }}
              >
                {step.ok === true ? (
                  <CheckCircle2
                    aria-label="Passed"
                    className="mt-0.5 size-4 shrink-0 text-success"
                  />
                ) : step.ok === false ? (
                  <XCircle
                    aria-label="Failed"
                    className="mt-0.5 size-4 shrink-0 text-destructive"
                  />
                ) : (
                  <Circle
                    aria-label="Not reached"
                    className="mt-0.5 size-4 shrink-0 text-muted-foreground"
                  />
                )}
                <span className="flex-1">{step.text}</span>
                {clip.video_url ? (
                  <PlayCircle
                    aria-hidden="true"
                    className="mt-0.5 size-4 shrink-0 text-muted-foreground"
                  />
                ) : null}
              </button>
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}
