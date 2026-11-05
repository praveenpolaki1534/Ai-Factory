import { FlaskConical, Pause, Play, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { FactoryMark } from "@/app/shell/FactoryMark";
import { Button } from "@/components/ui/button";
import {
  DEMO_DURATION,
  DEMO_EDGES,
  DEMO_PROJECT_ID,
  demoSnapshot,
  demoSteps,
  type Step,
  toEnvelope,
} from "@/features/demo/demo-script";
import { StaticExecutionProvider } from "@/features/execution/ExecutionProvider";
import type { Usage } from "@/features/execution/model";
import {
  createExecutionStore,
  executionActions,
  type ExecutionStore,
} from "@/features/execution/store";
import { OfficeLayout } from "@/features/office/OfficePage";
import { cn } from "@/lib/utils";

const TICK_MS = 100;

interface Cursor {
  elapsed: number;
  index: number;
  nextId: number;
  steps: Step[];
  usage: Record<string, Usage>;
}

function newCursor(): Cursor {
  return { elapsed: 0, index: 0, nextId: 1, steps: demoSteps(), usage: {} };
}

function newStore(): ExecutionStore {
  const store = createExecutionStore(DEMO_PROJECT_ID, "demo");
  executionActions.hydrate(store, demoSnapshot(new Date().toISOString()));
  executionActions.setConnection(store, "open");
  return store;
}

/**
 * `/demo/office`: a SIMULATED replay of a scripted build run, isolated from every project and
 * labelled as such on screen. It drives the production reducer with spec-shaped events.
 */
export function DemoOfficePage() {
  const [{ store, generation }, setReplay] = useState(() => ({ store: newStore(), generation: 0 }));
  return (
    <div className="flex h-dvh flex-col bg-background">
      <header className="flex shrink-0 flex-wrap items-center gap-3 border-b border-border bg-card px-4 py-2">
        <Link to="/" className="flex items-center gap-2 font-semibold">
          <FactoryMark className="size-7" />
          AI Factory
        </Link>
        <p
          role="note"
          className="flex items-center gap-2 rounded-md border border-warning-fill/50 bg-warning-fill/10 px-3 py-1 text-sm"
        >
          <FlaskConical aria-hidden="true" className="size-4 shrink-0 text-warning" />
          <span>
            <span className="font-semibold">Simulated replay.</span> Agents, tasks and numbers are
            scripted to show how the office reacts to run events. Nothing here comes from a project.
          </span>
        </p>
        <ReplayControls
          store={store}
          onRestart={() => {
            setReplay((r) => ({ store: newStore(), generation: r.generation + 1 }));
          }}
        />
      </header>
      <StaticExecutionProvider key={generation} store={store}>
        <div className="flex min-h-0 flex-1 flex-col">
          <OfficeLayout edges={DEMO_EDGES} />
        </div>
      </StaticExecutionProvider>
    </div>
  );
}

function ReplayControls({ store, onRestart }: { store: ExecutionStore; onRestart: () => void }) {
  const [playing, setPlaying] = useState(true);
  const [speed, setSpeed] = useState(1);
  const [elapsed, setElapsed] = useState(0);
  const cursor = useRef<Cursor>(newCursor());

  // A new store means a restart: rewind the script.
  useEffect(() => {
    cursor.current = newCursor();
  }, [store]);

  const emit = useCallback(
    (steps: Step[]) => {
      const c = cursor.current;
      const ts = new Date().toISOString();
      const envelopes = steps.map((step) => toEnvelope(step, c.nextId++, ts));
      executionActions.apply(store, envelopes);
      let usageChanged = false;
      for (const step of steps) {
        if (step.type !== "llm.usage") continue;
        const execution = store.getState().executions[String(step.data.agent_execution_id)];
        const role = execution?.role ?? "orchestrator";
        const prev = c.usage[role] ?? {
          input: 0,
          output: 0,
          cacheRead: 0,
          cacheWrite: 0,
          costUsd: 0,
          calls: 0,
        };
        const n = (key: string) => Number(step.data[key] ?? 0);
        c.usage[role] = {
          input: prev.input + n("input_tokens"),
          output: prev.output + n("output_tokens"),
          cacheRead: prev.cacheRead + n("cache_read_input_tokens"),
          cacheWrite: prev.cacheWrite + n("cache_write_input_tokens"),
          costUsd: prev.costUsd + n("cost_usd"),
          calls: prev.calls + 1,
        };
        usageChanged = true;
      }
      if (usageChanged) executionActions.setRoleUsage(store, { ...c.usage });
    },
    [store],
  );

  useEffect(() => {
    if (!playing) return undefined;
    const timer = setInterval(() => {
      const c = cursor.current;
      c.elapsed += (TICK_MS / 1000) * speed;
      const due: Step[] = [];
      while (c.index < c.steps.length && (c.steps[c.index]?.at ?? Infinity) <= c.elapsed) {
        const step = c.steps[c.index];
        if (step) due.push(step);
        c.index += 1;
      }
      if (due.length > 0) emit(due);
      // The replay is over when its events run out, whatever the nominal duration.
      const finished = c.index >= c.steps.length;
      setElapsed(finished ? DEMO_DURATION : Math.min(c.elapsed, DEMO_DURATION));
      if (finished) setPlaying(false);
    }, TICK_MS);
    return () => {
      clearInterval(timer);
    };
  }, [playing, speed, emit]);

  const done = elapsed >= DEMO_DURATION;
  const pct = Math.round((elapsed / DEMO_DURATION) * 100);
  return (
    <div className="ml-auto flex items-center gap-2">
      <div
        role="progressbar"
        aria-label="Replay progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        className="hidden h-1.5 w-32 overflow-hidden rounded-full bg-muted sm:block"
      >
        <div className="h-full bg-accent" style={{ width: `${String(pct)}%` }} />
      </div>
      {done ? (
        <Button size="sm" variant="outline" onClick={onRestart}>
          <RotateCcw aria-hidden="true" className="size-4" /> Replay again
        </Button>
      ) : (
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            setPlaying((p) => !p);
          }}
        >
          {playing ? (
            <Pause aria-hidden="true" className="size-4" />
          ) : (
            <Play aria-hidden="true" className="size-4" />
          )}
          {playing ? "Pause replay" : "Play replay"}
        </Button>
      )}
      <div
        role="radiogroup"
        aria-label="Replay speed"
        className="flex rounded-md border border-border"
      >
        {[1, 2, 4].map((s) => (
          <button
            key={s}
            type="button"
            role="radio"
            aria-checked={speed === s}
            onClick={() => {
              setSpeed(s);
            }}
            className={cn(
              "tabular rounded-md px-2 py-1 text-xs",
              speed === s && "bg-muted font-medium",
            )}
          >
            {s}×
          </button>
        ))}
      </div>
    </div>
  );
}
