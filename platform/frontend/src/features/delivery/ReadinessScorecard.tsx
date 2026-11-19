import { useQueryClient } from "@tanstack/react-query";
import { Gauge, Wrench } from "lucide-react";
import { type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { Link } from "react-router";

import { projectUrl } from "@/app/shell/current-project";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/field";
import { canTry } from "@/api/capabilities";
import {
  areaChecks,
  type Finding,
  findingKey,
  fixRequest,
  loopActive,
  type LoopSummary,
  loopSummary,
  place,
  type Readiness,
  SCORECARD_OP,
  type ScoreArea,
  type Scorecard,
  scorecardKeys,
  scoreTone,
  STATUS_LABEL,
  STATUS_TONE,
  toImprove,
  useScorecard,
  useStartReadiness,
} from "@/features/delivery/scorecard";
import { useStartRun } from "@/features/execution/queries";
import { activeRun, useExecution } from "@/features/execution/store";
import { readableProblem } from "@/features/scope/queries";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const TEXT: Record<Tone, string> = {
  ok: "text-success",
  warn: "text-warning",
  fail: "text-destructive",
  busy: "text-foreground",
  idle: "text-muted-foreground",
};

const BAR: Record<Tone, string> = {
  ok: "bg-success-fill",
  warn: "bg-warning-fill",
  fail: "bg-danger-fill",
  busy: "bg-muted-foreground",
  idle: "bg-muted-foreground",
};

/** Findings listed across areas before "Show more". */
const FIRST_FINDINGS = 8;

const VERDICT: Record<Tone, string> = {
  ok: "Production shape",
  warn: "Needs work",
  fail: "At risk",
  busy: "",
  idle: "",
};

/**
 * The production readiness scorecard of the current version: an overall score, ten areas, and
 * the checks that did not pass with the files and lines behind them. Editors turn the ones they
 * choose into a change request; the team plans it and nothing is built before they approve.
 */
export function ScorecardSection({ projectId, canEdit }: { projectId: string; canEdit: boolean }) {
  const { available, query } = useScorecard(projectId);
  const headingId = useId();
  // A run that ends leaves a new version: ask again, which scores it.
  const client = useQueryClient();
  const runState = useExecution((s) => (s.run ? `${s.run.id}:${s.run.status}` : "none"));
  const seen = useRef(runState);
  useEffect(() => {
    if (seen.current === runState) return;
    seen.current = runState;
    void client.invalidateQueries({ queryKey: scorecardKeys.card(projectId) });
  }, [client, projectId, runState]);
  let body: ReactNode;
  if (available === "missing") {
    body = (
      <WaitingOnBackend
        compact
        operation={SCORECARD_OP}
        feature="The readiness scorecard"
        phase="P9"
      />
    );
  } else if (query.isPending) {
    body = <Skeleton className="h-40" />;
  } else if (query.isError) {
    body = <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />;
  } else if (query.data.status === "unavailable") {
    const reason = query.data.reason ?? "There is no version to score until the first build";
    body = <p className="text-muted-foreground">{reason.endsWith(".") ? reason : `${reason}.`}</p>;
  } else if (query.data.status === "pending") {
    body = (
      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge
          tone="busy"
          label={
            query.data.version_no != null
              ? `Scoring version ${String(query.data.version_no)}`
              : "Scoring"
          }
        />
        <span className="text-muted-foreground">
          Every file of the version is checked; this takes a few seconds.
        </span>
      </div>
    );
  } else {
    // A new version starts a new choice of what to fix.
    body = (
      <ReadyCard
        key={query.data.commit_sha ?? ""}
        projectId={projectId}
        card={query.data}
        canEdit={canEdit}
      />
    );
  }
  return (
    <section
      aria-labelledby={headingId}
      className="space-y-4 rounded-xl border border-border bg-card p-5 text-sm"
    >
      <div className="space-y-1">
        <h2 id={headingId} className="flex items-center gap-2 text-base font-semibold">
          <Gauge aria-hidden="true" className="size-5 text-accent" /> Production readiness
        </h2>
        <p className="text-muted-foreground">
          The code of the current version against a production review: security, scalability,
          performance, observability, delivery, tests, types, code quality, accessibility and
          documentation. Each check names the files and lines that decided it.
        </p>
      </div>
      {body}
    </section>
  );
}

function ReadyCard({
  projectId,
  card,
  canEdit,
}: {
  projectId: string;
  card: Scorecard;
  canEdit: boolean;
}) {
  const areas = useMemo(() => card.areas ?? [], [card.areas]);
  const findings = useMemo(() => toImprove(areas), [areas]);
  const [areaKey, setAreaKey] = useState<string | null>(null);
  // Failing checks are chosen for a fix by default; warnings when the person adds them.
  const [chosen, setChosen] = useState<ReadonlySet<string>>(
    () => new Set(findings.filter((f) => f.check.status === "fail").map(findingKey)),
  );
  const [everything, setEverything] = useState(false);
  const area = areas.find((a) => a.key === areaKey) ?? null;
  const all = area ? areaChecks(area) : findings;
  // An area is short; the list across areas shows the heaviest first, the rest on request.
  const shown = area || everything ? all : all.slice(0, FIRST_FINDINGS);
  const counts = card.counts ?? {};
  const overall = card.overall ?? 0;
  const tone = scoreTone(overall);
  const toggle = (key: string) => {
    setChosen((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
        <p className="flex items-baseline gap-2">
          <span className="sr-only">Overall score:</span>
          <span className={cn("tabular text-4xl font-bold tracking-tight", TEXT[tone])}>
            {overall.toFixed(1)}
          </span>
          <span className="text-muted-foreground">/ 10</span>
          <span className={cn("ml-1 font-medium", TEXT[tone])}>{VERDICT[tone]}</span>
        </p>
        <dl className="flex flex-wrap gap-x-6 gap-y-1">
          <Count
            label="Version"
            value={card.version_no != null ? `#${String(card.version_no)}` : "–"}
          />
          <Count label="Scored" value={card.computed_at ? formatDateTime(card.computed_at) : "–"} />
          <Count label="Target" value={card.target.toFixed(1)} />
          <Count label="Passed" value={String(counts.pass ?? 0)} />
          <Count label="To improve" value={String(counts.warn ?? 0)} />
          <Count label="Failing" value={String(counts.fail ?? 0)} />
        </dl>
      </div>

      <LoopPanel projectId={projectId} card={card} canEdit={canEdit} />

      <div
        role="group"
        aria-label="Areas"
        className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5"
      >
        {areas.map((a) => (
          <AreaTile
            key={a.key}
            area={a}
            selected={a.key === areaKey}
            onSelect={() => {
              setAreaKey((current) => (current === a.key ? null : a.key));
            }}
          />
        ))}
      </div>

      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">
            {area ? `${area.label}: every check` : `What to fix (${String(findings.length)})`}
          </h3>
          {area ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setAreaKey(null);
              }}
            >
              All areas
            </Button>
          ) : null}
        </div>
        {shown.length === 0 ? (
          <p className="text-muted-foreground">Every check passed.</p>
        ) : (
          <ul className="divide-y divide-border rounded-md border border-border">
            {shown.map((f) => (
              <FindingRow
                key={findingKey(f)}
                projectId={projectId}
                finding={f}
                showArea={area === null}
                choosable={canEdit}
                chosen={chosen.has(findingKey(f))}
                onToggle={() => {
                  toggle(findingKey(f));
                }}
              />
            ))}
          </ul>
        )}
        {shown.length < all.length ? (
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setEverything(true);
            }}
          >
            Show {all.length - shown.length} more
          </Button>
        ) : null}
      </div>

      {canEdit ? (
        <FixRequest
          projectId={projectId}
          card={card}
          findings={findings.filter((f) => chosen.has(findingKey(f)))}
        />
      ) : findings.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          Editors and maintainers can ask the team to fix these.
        </p>
      ) : null}
    </div>
  );
}

/** A fix round's run that stopped to wait: what it waits for, and what moves it again. */
const FIX_RUN_WAITING: Record<string, (runNo: number) => LoopSummary> = {
  waiting_approval: (runNo) => ({
    tone: "warn",
    label: `Paused: run #${String(runNo)} waits for an approval`,
    detail:
      "The fix round waits in the Inbox, usually for a budget increase (the project's budget is used up). Approve it and the round goes on by itself.",
  }),
  budget_exhausted: (runNo) => ({
    tone: "warn",
    label: `Stopped: run #${String(runNo)} ran out of budget`,
    detail: "Raise the project's budget and resume the run; the round then goes on by itself.",
  }),
  paused: (runNo) => ({
    tone: "warn",
    label: `Paused: run #${String(runNo)} is paused`,
    detail: "Resume the run and the round goes on by itself.",
  }),
};

/**
 * The automatic loop (04 §10.8): after a build the platform scores the version and starts fix
 * rounds by itself until the target is met. Shown while it works and after it stopped; editors
 * start it for a version under the target that it has not raised yet.
 */
function LoopPanel({
  projectId,
  card,
  canEdit,
}: {
  projectId: string;
  card: Scorecard;
  canEdit: boolean;
}) {
  const start = useStartReadiness(projectId);
  const run = useExecution(activeRun);
  const loop = card.readiness ?? null;
  const target = card.target;
  const below = (card.overall ?? 0) < target;
  if (loop === null && !below) return null;
  // The fix run itself may be waiting (a budget used up, an approval): say so, not "fixing".
  const fixRun = loop?.status === "fixing" && run && run.run_no === loop.fix_run_no ? run : null;
  const waiting = fixRun ? FIX_RUN_WAITING[fixRun.status] : undefined;
  const summary = fixRun && waiting ? waiting(fixRun.run_no) : loop ? loopSummary(loop) : null;
  const rounds = loop?.rounds ?? [];
  const offer = canEdit && below && !loopActive(loop) && canTry(start.available);
  const busy = run ? `Run #${String(run.run_no)} is going on; start when it ends.` : null;
  return (
    <section
      aria-label="Automatic fixes"
      className={cn(
        "flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3",
        summary?.tone === "ok" ? "border-success/40" : "border-border",
      )}
    >
      <div className="min-w-0 flex-1 space-y-1.5">
        {summary ? (
          <StatusBadge tone={summary.tone} label={summary.label} />
        ) : (
          <p className="font-medium">Under the {target.toFixed(1)} target</p>
        )}
        <p className="text-muted-foreground">
          {summary
            ? summary.detail
            : `The platform can fix this version by itself: it starts change runs for the heaviest findings, without asking, and scores each new version until it reaches ${target.toFixed(1)}.`}
        </p>
        {rounds.length > 0 ? <Rounds rounds={rounds} /> : null}
      </div>
      {offer ? (
        <Button
          size="sm"
          disabled={start.mutation.isPending || busy !== null}
          title={busy ?? undefined}
          onClick={() => {
            start.mutation.mutate(undefined, {
              onSuccess: () => {
                toast.ok(
                  "Raising production readiness",
                  "The version is scored, then fix rounds start by themselves. Nothing waits for an approval.",
                );
              },
              onError: (error) => {
                toast.error("Could not start the automatic fixes", readableProblem(error));
              },
            });
          }}
        >
          <Wrench aria-hidden="true" className="size-4" />
          {loop ? "Try again" : `Raise to ${target.toFixed(1)} automatically`}
        </Button>
      ) : null}
    </section>
  );
}

/** Each scored version of the loop: the delivered one, then one per fix round. */
function Rounds({ rounds }: { rounds: NonNullable<Readiness["rounds"]> }) {
  return (
    <ol
      aria-label="Scores by round"
      className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs"
    >
      {rounds.map((r, index) => (
        <li key={`${String(r.round)}-${String(index)}`} className="flex items-center gap-1.5">
          {index > 0 ? (
            <span aria-hidden="true" className="text-muted-foreground">
              →
            </span>
          ) : null}
          <span className={cn("tabular font-semibold", TEXT[scoreTone(r.score)])}>
            {r.score.toFixed(1)}
          </span>
          <span className="text-muted-foreground">
            {r.round === 0 ? "delivered" : `round ${String(r.round)}`}
            {r.version_no != null ? `, version ${String(r.version_no)}` : ""}
            {r.run_no != null ? `, run #${String(r.run_no)}` : ""}
          </span>
        </li>
      ))}
    </ol>
  );
}

function Count({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="tabular font-medium">{value}</dd>
    </div>
  );
}

function AreaTile({
  area,
  selected,
  onSelect,
}: {
  area: ScoreArea;
  selected: boolean;
  onSelect: () => void;
}) {
  const tone = scoreTone(area.score);
  const open = area.checks.filter((c) => c.status !== "pass").length;
  return (
    <button
      type="button"
      aria-pressed={selected}
      aria-label={`${area.label}: ${area.score.toFixed(1)} of 10, ${open === 0 ? "every check passed" : `${String(open)} to fix`}`}
      onClick={onSelect}
      className={cn(
        "rounded-lg border p-3 text-left transition-colors hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
        selected ? "border-accent bg-accent-soft" : "border-border",
      )}
    >
      <span className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 leading-snug font-medium">{area.label}</span>
        <span className={cn("tabular font-semibold", TEXT[tone])}>{area.score.toFixed(1)}</span>
      </span>
      <span aria-hidden="true" className="mt-2 block h-1.5 overflow-hidden rounded-full bg-muted">
        <span
          className={cn("block h-full rounded-full", BAR[tone])}
          style={{ width: `${String(Math.max(0, Math.min(10, area.score)) * 10)}%` }}
        />
      </span>
      <span className="mt-1.5 block text-xs text-muted-foreground">
        {open === 0 ? "Every check passed" : `${String(open)} to fix`}
      </span>
    </button>
  );
}

const SHOWN_PLACES = 4;

function FindingRow({
  projectId,
  finding,
  showArea,
  choosable,
  chosen,
  onToggle,
}: {
  projectId: string;
  finding: Finding;
  showArea: boolean;
  choosable: boolean;
  chosen: boolean;
  onToggle: () => void;
}) {
  const { area, check } = finding;
  const id = useId();
  const passed = check.status === "pass";
  const places = check.evidence.slice(0, SHOWN_PLACES);
  const more = check.evidence.length - places.length;
  return (
    <li className="flex items-start gap-3 px-3 py-2.5">
      {choosable && !passed ? (
        <input
          type="checkbox"
          checked={chosen}
          onChange={onToggle}
          aria-describedby={id}
          aria-label={`Fix: ${check.label}`}
          className="mt-1 size-4 shrink-0 accent-[#2563EB]"
        />
      ) : null}
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={STATUS_TONE[check.status]} label={STATUS_LABEL[check.status]} />
          <span id={id} className="font-medium">
            {showArea ? <span className="text-muted-foreground">{area.label} · </span> : null}
            {check.label}
          </span>
        </div>
        <p className={cn(passed && "text-muted-foreground")}>{check.detail}</p>
        {check.fix ? (
          <p className="text-muted-foreground">
            <span className="font-medium text-foreground">Fix: </span>
            {check.fix}
          </p>
        ) : null}
        {places.length > 0 ? (
          <p className="flex flex-wrap gap-x-3 gap-y-1 text-xs">
            {places.map((e) => (
              <Link
                key={place(e)}
                to={fileAt(projectId, e.file, e.line)}
                className="font-mono text-accent hover:underline"
              >
                {place(e)}
              </Link>
            ))}
            {more > 0 ? (
              <span className="text-muted-foreground">and {String(more)} more</span>
            ) : null}
          </p>
        ) : null}
      </div>
    </li>
  );
}

function fileAt(projectId: string, path: string, line: number | null | undefined): string {
  const at = line ? `&line=${String(line)}` : "";
  return `${projectUrl(projectId, "files")}?open=${encodeURIComponent(path)}${at}`;
}

/**
 * The chosen findings as one change request: the person reads (and may edit) it before it is
 * sent, and approves the team's plan before anything is built.
 */
function FixRequest({
  projectId,
  card,
  findings,
}: {
  projectId: string;
  card: Scorecard;
  findings: Finding[];
}) {
  const start = useStartRun(projectId);
  const run = useExecution(activeRun);
  const [draft, setDraft] = useState<string | null>(null);
  const textId = useId();
  if (!start.stages.feature) return null;
  const busy = run ? `Run #${String(run.run_no)} is going on; ask for fixes when it ends.` : null;

  if (draft === null) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed border-border px-4 py-3">
        <p className="text-muted-foreground">
          {busy ??
            (findings.length === 0
              ? "Choose the checks to fix: the team plans them on the existing code."
              : `${String(findings.length)} ${findings.length === 1 ? "check" : "checks"} chosen. The team plans the fixes on the existing code; you approve the plan before anything is built.`)}
        </p>
        <Button
          size="sm"
          disabled={findings.length === 0 || busy !== null}
          onClick={() => {
            setDraft(fixRequest(findings, card));
          }}
        >
          <Wrench aria-hidden="true" className="size-4" /> Fix with the agents
        </Button>
      </div>
    );
  }

  const send = () => {
    const text = draft.trim();
    if (!text) return;
    start.mutation.mutate(
      { mode: "feature", prompt: text },
      {
        onSuccess: (created) => {
          setDraft(null);
          toast.ok(
            "Fixes requested",
            `Run #${String(created.run_no)} plans them on the existing code; you approve the plan before anything is built.`,
          );
        },
        onError: (error) => {
          toast.error("Could not ask for the fixes", readableProblem(error));
        },
      },
    );
  };

  return (
    <div className="space-y-2 rounded-lg border border-border bg-muted/30 p-4">
      <label htmlFor={textId} className="font-medium">
        The change request
      </label>
      <p className="text-xs text-muted-foreground">
        Sent as a change: the team plans it on the existing code and you approve the plan before
        anything is built. Edit it as you like.
      </p>
      <Textarea
        id={textId}
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
        }}
        rows={10}
        maxLength={20_000}
        className="font-mono text-xs leading-relaxed"
      />
      <div className="flex flex-wrap justify-end gap-2">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            setDraft(null);
          }}
        >
          Cancel
        </Button>
        <Button
          size="sm"
          disabled={!draft.trim() || start.mutation.isPending || busy !== null}
          onClick={send}
        >
          {start.mutation.isPending ? "Sending…" : "Send to the team"}
        </Button>
      </div>
      {busy ? <p className="text-xs text-muted-foreground">{busy}</p> : null}
    </div>
  );
}
