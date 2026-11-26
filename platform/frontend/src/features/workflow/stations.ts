/**
 * The production line in five stations (pure). Every project page belongs to one station, and
 * every delivery stage (`stages.ts`) rolls up into one, so navigation and live progress share the
 * same structure: Plan → Design → Build → Verify → Ship.
 */
import type { ProjectView } from "@/app/shell/current-project";
import type { StageId, StageStatus, StageView } from "@/features/workflow/stages";

export type StationId = "plan" | "design" | "build" | "verify" | "ship";

export interface StationDef {
  id: StationId;
  label: string;
  /** What happens at this station, in the user's words. */
  blurb: string;
  views: readonly ProjectView[];
  stages: readonly StageId[];
}

export const STATIONS: readonly StationDef[] = [
  {
    id: "plan",
    label: "Plan",
    blurb: "Sources, knowledge and what to build",
    views: ["analysis", "transformation", "knowledge", "work-items", "requirements", "scope"],
    stages: ["requirements"],
  },
  {
    id: "design",
    label: "Design",
    blurb: "Architecture, data and the look",
    views: ["architecture", "brand"],
    stages: ["architecture", "database"],
  },
  {
    id: "build",
    label: "Build",
    blurb: "Agents at their desks writing the code",
    views: ["office", "agents", "tasks", "files", "logs"],
    stages: ["frontend", "backend", "integration"],
  },
  {
    id: "verify",
    label: "Verify",
    blurb: "Tests, reviews and the running app",
    views: ["preview", "tests"],
    stages: ["testing", "debugging", "review", "security"],
  },
  {
    id: "ship",
    label: "Ship",
    blurb: "Versions, delivery and what it cost",
    views: ["versions", "delivery", "usage"],
    stages: ["deployment", "delivery"],
  },
];

const BY_VIEW = new Map<ProjectView, StationDef>();
for (const station of STATIONS) for (const view of station.views) BY_VIEW.set(view, station);

export function stationOfView(view: string | undefined): StationDef | null {
  return view ? (BY_VIEW.get(view as ProjectView) ?? null) : null;
}

export interface StationState {
  status: StageStatus;
  /** Planned tasks in the station's stages, and how many are done. */
  total: number;
  completed: number;
  running: number;
}

/** Rolls stage views up into one state per station. Order of precedence follows `stages.ts`. */
export function stationStates(stages: readonly StageView[]): Record<StationId, StationState> {
  const byId = new Map(stages.map((s) => [s.def.id, s]));
  const out = {} as Record<StationId, StationState>;
  for (const station of STATIONS) {
    const views = station.stages
      .map((id) => byId.get(id))
      .filter((v): v is StageView => v !== undefined && v.status !== "not_planned");
    const statuses = views.map((v) => v.status);
    let status: StageStatus = "not_planned";
    if (statuses.includes("active")) status = "active";
    else if (statuses.includes("failed")) status = "failed";
    else if (statuses.includes("waiting")) status = "waiting";
    else if (statuses.length > 0 && statuses.every((s) => s === "completed")) status = "completed";
    else if (statuses.length > 0) status = "pending";
    out[station.id] = {
      status,
      total: views.reduce((n, v) => n + v.total, 0),
      completed: views.reduce((n, v) => n + v.completed, 0),
      running: views.reduce((n, v) => n + v.running, 0),
    };
  }
  return out;
}

const STATION_BY_PROJECT_STATUS: Record<string, StationId> = {
  analyzing: "plan",
  planning: "plan",
  architecture_ready: "design",
  developing: "build",
  integrating: "build",
  testing: "verify",
  debugging: "verify",
  reviewing: "verify",
  completed: "ship",
};

export interface LinePosition {
  /** Index of the station the project is at; -1 before the line starts (just created). */
  at: number;
  /** Every station is done (the project completed). */
  done: boolean;
}

/** Where a project stands on the line, from its lifecycle status (05 `projects.status`). */
export function linePosition(status: string): LinePosition {
  if (status === "completed") return { at: STATIONS.length - 1, done: true };
  const id = STATION_BY_PROJECT_STATUS[status];
  return { at: id ? STATIONS.findIndex((s) => s.id === id) : -1, done: false };
}

export const STATION_STATUS_LABEL: Record<StageStatus, string> = {
  not_planned: "Not in this run",
  pending: "Queued",
  active: "Agents at work",
  waiting: "Waiting for you",
  completed: "Done",
  failed: "Needs attention",
};
