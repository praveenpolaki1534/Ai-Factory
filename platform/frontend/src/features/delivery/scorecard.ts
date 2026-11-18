/**
 * The production readiness scorecard (`aifp/api/v1/scorecard.py`): ten areas of deterministic
 * checks on the code of the project's current version, each with the files and lines that
 * decided it. The first request queues the scoring in the worker; the page polls until it is
 * ready. What did not pass becomes one change request (`POST /features`) that the person reads
 * before sending, and whose plan they approve before anything is built.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { canTry, type Operation, useEndpoint } from "@/api/capabilities";
import { api, call, type Schemas } from "@/api/http";
import type { Tone } from "@/components/status";

export type Scorecard = Schemas["ScorecardOut"];
export type ScoreArea = Schemas["AreaOut"];
export type ScoreCheck = Schemas["CheckOut"];
export type CheckStatus = ScoreCheck["status"];
/** The automatic loop that raises a delivered version to the target (04 §10.8). */
export type Readiness = Schemas["ReadinessOut"];

export const SCORECARD_OP = "GET /api/v1/projects/{project_id}/scorecard" satisfies Operation;
export const READINESS_OP = "POST /api/v1/projects/{project_id}/readiness" satisfies Operation;

export const scorecardKeys = {
  card: (projectId: string) => ["project", projectId, "scorecard"] as const,
};

/** The worker scores a version in seconds: poll while it does. */
export const SCORECARD_POLL_MS = 4000;
/** A fix round is a run of several minutes: look again now and then while one goes on. */
export const READINESS_POLL_MS = 15_000;

const LOOP_ACTIVE: ReadonlySet<string> = new Set(["queued", "scoring", "fixing"]);

/** Whether the loop is scoring or fixing right now. */
export function loopActive(readiness: Pick<Readiness, "status"> | null | undefined): boolean {
  return readiness != null && LOOP_ACTIVE.has(readiness.status);
}

export function useScorecard(projectId: string) {
  const available = useEndpoint(SCORECARD_OP);
  const query = useQuery({
    queryKey: scorecardKeys.card(projectId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/projects/{project_id}/scorecard", {
          params: { path: { project_id: projectId } },
          signal,
        }),
      ),
    enabled: canTry(available) && projectId !== "",
    refetchInterval: (q) =>
      q.state.data?.status === "pending"
        ? SCORECARD_POLL_MS
        : loopActive(q.state.data?.readiness)
          ? READINESS_POLL_MS
          : false,
  });
  return { available, query };
}

/** Score the current version and fix it up to the target, round by round, without asking. */
export function useStartReadiness(projectId: string) {
  const client = useQueryClient();
  const available = useEndpoint(READINESS_OP);
  return {
    available,
    mutation: useMutation({
      mutationFn: () =>
        call(
          api.POST("/api/v1/projects/{project_id}/readiness", {
            params: { path: { project_id: projectId } },
          }),
        ),
      onSettled: () => client.invalidateQueries({ queryKey: scorecardKeys.card(projectId) }),
    }),
  };
}

export interface LoopSummary {
  tone: Tone;
  label: string;
  detail: string;
}

/** What the loop is doing or why it stopped, in a badge and a sentence. */
export function loopSummary(readiness: Readiness): LoopSummary {
  const target = readiness.target.toFixed(1);
  const reason = readiness.reason ?? "";
  switch (readiness.status) {
    case "queued":
    case "scoring":
      return {
        tone: "busy",
        label: "Scoring the version",
        detail: `The platform scores the current version, then fixes what keeps it under ${target}.`,
      };
    case "fixing":
      return {
        tone: "busy",
        label: `Raising to ${target}: round ${String(readiness.round)} of ${String(readiness.max_rounds)}`,
        detail: `${readiness.fix_run_no != null ? `Run #${String(readiness.fix_run_no)}` : "A fix run"} fixes the heaviest findings; the new version is scored again when it ends. Nothing waits for an approval.`,
      };
    case "met":
      return { tone: "ok", label: `Meets the ${target} target`, detail: reason };
    case "failed":
      return { tone: "fail", label: "A fix round failed", detail: reason };
    case "exhausted":
      return { tone: "warn", label: "Stopped after the last round", detail: reason };
    case "stalled":
      return { tone: "warn", label: "Stopped: no more progress", detail: reason };
    case "budget":
      return { tone: "warn", label: "Stopped: a budget is used up", detail: reason };
    case "busy":
      return { tone: "warn", label: "Not started: another run", detail: reason };
    case "off":
      return { tone: "idle", label: "Automatic fixes are off", detail: reason };
  }
}

/** 8 and above is production shape, 6 up to 8 needs work, under 6 is a risk. */
export function scoreTone(score: number): Tone {
  if (score >= 8) return "ok";
  if (score >= 6) return "warn";
  return "fail";
}

export const STATUS_LABEL: Record<CheckStatus, string> = {
  pass: "Passed",
  warn: "To improve",
  fail: "Failing",
};

export const STATUS_TONE: Record<CheckStatus, Tone> = { pass: "ok", warn: "warn", fail: "fail" };

export interface Finding {
  area: ScoreArea;
  check: ScoreCheck;
}

const RANK: Record<CheckStatus, number> = { fail: 0, warn: 1, pass: 2 };

/** Failures first, the heaviest first within each status, then in the scorecard's order. */
function byWeight(a: Finding, b: Finding): number {
  return RANK[a.check.status] - RANK[b.check.status] || b.check.weight - a.check.weight;
}

/** The checks of the areas that did not pass. */
export function toImprove(areas: readonly ScoreArea[]): Finding[] {
  return areas
    .flatMap((area) =>
      area.checks.filter((c) => c.status !== "pass").map((check) => ({ area, check })),
    )
    .sort(byWeight);
}

/** Every check of one area, the ones to fix first. */
export function areaChecks(area: ScoreArea): Finding[] {
  return area.checks.map((check) => ({ area, check })).sort(byWeight);
}

/** A finding's identity across areas, for the person's selection. */
export function findingKey({ area, check }: Finding): string {
  return `${area.key}:${check.id}`;
}

/** "file:line", or the file alone. */
export function place(evidence: Schemas["EvidenceOut"]): string {
  return evidence.line ? `${evidence.file}:${String(evidence.line)}` : evidence.file;
}

/** Places named per finding in a request: the agents find the rest from them. */
export const PLACES_PER_FINDING = 5;
/** Kept well under the feature request's 20,000 characters. */
export const MAX_REQUEST_CHARS = 12_000;

/**
 * The change request for the chosen findings, in the scorecard's words: what failed, how to
 * fix it, and where. Findings past the size limit are counted, not dropped silently.
 */
export function fixRequest(
  findings: readonly Finding[],
  card: Pick<Scorecard, "version_no">,
): string {
  const version =
    card.version_no != null ? `version ${String(card.version_no)}` : "the current version";
  const head = [
    `Raise the production readiness of the application: fix these findings of the readiness scorecard of ${version}.`,
    "Keep what already works as it is, and add or update the tests of every change.",
    "",
  ].join("\n");
  const parts: string[] = [];
  let length = head.length;
  let left = findings.length;
  for (const [index, { area, check }] of findings.entries()) {
    const where = check.evidence.slice(0, PLACES_PER_FINDING).map(place);
    const more = check.evidence.length - where.length;
    const lines = [
      `${String(index + 1)}. ${area.label}, ${check.label} (${STATUS_LABEL[check.status].toLowerCase()}): ${check.detail}`,
    ];
    if (check.fix) lines.push(`   Fix: ${check.fix}`);
    if (where.length > 0) {
      lines.push(
        `   Where: ${where.join(", ")}${more > 0 ? `, and ${String(more)} more places` : ""}`,
      );
    }
    const part = lines.join("\n");
    if (length + part.length + 1 > MAX_REQUEST_CHARS) break;
    parts.push(part);
    length += part.length + 1;
    left -= 1;
  }
  const tail =
    left > 0
      ? `\n\n${String(left)} more ${left === 1 ? "finding is" : "findings are"} on the scorecard; they come in a later change.`
      : "";
  return `${head}\n${parts.join("\n")}${tail}`;
}
