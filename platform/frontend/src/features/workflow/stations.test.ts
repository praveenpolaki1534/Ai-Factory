import { describe, expect, it } from "vitest";

import { PROJECT_VIEWS } from "@/app/shell/current-project";
import { STAGES, type StageStatus, type StageView } from "@/features/workflow/stages";
import { linePosition, STATIONS, stationOfView, stationStates } from "@/features/workflow/stations";

function stage(id: string, status: StageStatus, total = 2, completed = 0): StageView {
  const def = STAGES.find((s) => s.id === id);
  if (!def) throw new Error(id);
  return {
    def,
    status,
    tasks: [],
    total,
    completed,
    failed: 0,
    running: status === "active" ? 1 : 0,
    progress: null,
    startedAt: null,
    completedAt: null,
    roles: [],
    dependsOn: [],
    outputs: [],
    note: null,
    detail: null,
  };
}

describe("stations", () => {
  it("puts every project page in exactly one station", () => {
    for (const view of PROJECT_VIEWS) {
      const owners = STATIONS.filter((s) => s.views.includes(view));
      expect(owners, view).toHaveLength(1);
      expect(stationOfView(view)?.id).toBe(owners[0]?.id);
    }
    expect(STATIONS.flatMap((s) => s.views)).toHaveLength(PROJECT_VIEWS.length);
  });

  it("rolls every delivery stage into exactly one station", () => {
    const stages = STATIONS.flatMap((s) => s.stages);
    expect([...stages].sort()).toEqual(STAGES.map((s) => s.id).sort());
  });

  it("lights a station by its busiest stage and counts its tasks", () => {
    const states = stationStates([
      stage("frontend", "completed", 3, 3),
      stage("backend", "active", 4, 1),
      stage("testing", "failed", 2, 1),
      stage("review", "completed", 1, 1),
      stage("architecture", "completed", 1, 1),
      stage("database", "waiting", 1, 0),
    ]);
    expect(states.build).toEqual({ status: "active", total: 7, completed: 4, running: 1 });
    expect(states.verify.status).toBe("failed");
    expect(states.design.status).toBe("waiting");
    expect(states.plan.status).toBe("not_planned");
    expect(states.ship).toEqual({ status: "not_planned", total: 0, completed: 0, running: 0 });
  });

  it("calls a station done only when every planned stage is", () => {
    const states = stationStates([
      stage("deployment", "completed", 1, 1),
      stage("delivery", "not_planned", 0, 0),
    ]);
    expect(states.ship.status).toBe("completed");
  });

  it("places a project on the line from its status", () => {
    expect(linePosition("created")).toEqual({ at: -1, done: false });
    expect(linePosition("planning")).toEqual({ at: 0, done: false });
    expect(linePosition("architecture_ready")).toEqual({ at: 1, done: false });
    expect(linePosition("developing")).toEqual({ at: 2, done: false });
    expect(linePosition("debugging")).toEqual({ at: 3, done: false });
    expect(linePosition("completed")).toEqual({ at: 4, done: true });
    expect(linePosition("paused")).toEqual({ at: -1, done: false });
  });
});
