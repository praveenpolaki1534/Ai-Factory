import { describe, expect, it } from "vitest";

import type { Placement } from "@/features/execution/model";
import { ROLES } from "@/features/execution/roles";
import { DESKS, MEETING_TABLE, routeTo, seatOf, spotFor, ZONES } from "@/features/office/layout";
import { STATUS_BADGE, stationOf } from "@/features/office/robot-state";

function inZone(id: string, p: { x: number; z: number }): boolean {
  const zone = ZONES.find((z) => z.id === id);
  return zone !== undefined && p.x > zone.x0 && p.x < zone.x1 && p.z > zone.z0 && p.z < zone.z1;
}

describe("office layout", () => {
  it("gives every roster role its own workstation inside its department", () => {
    for (const { role, department } of ROLES) {
      const desk = DESKS.find((d) => d.role === role);
      expect(desk, role).toBeDefined();
      const zone = ZONES.find((z) => z.id === desk?.department);
      expect(
        zone?.id === department || (department === "command" && zone?.id === "command"),
        role,
      ).toBe(true);
      if (desk && zone) {
        expect(
          desk.x > zone.x0 && desk.x < zone.x1 && desk.z > zone.z0 && desk.z < zone.z1,
          role,
        ).toBe(true);
      }
    }
  });

  it("seats idle, queued, working and finished agents at their own desk, never in the lounge", () => {
    const placements: Placement[] = ["lounge", "desk"];
    for (const placement of placements) {
      for (const { role } of ROLES) {
        const desk = DESKS.find((d) => d.role === role);
        if (!desk) throw new Error(role);
        const spot = spotFor(role, stationOf(placement));
        expect(spot, role).toEqual(seatOf(desk));
        expect(inZone(desk.department, spot), role).toBe(true);
      }
    }
  });

  it("sends an agent to the meeting room only for a real exchange with another agent", () => {
    expect(stationOf("meeting")).toBe("meeting");
    const spot = spotFor("backend_dev", "meeting");
    expect(inZone("meeting", spot)).toBe(true);
    expect(Math.hypot(spot.x - MEETING_TABLE.x, spot.z - MEETING_TABLE.z)).toBeLessThan(3);
  });

  it("gives no two roster agents the same seat", () => {
    const seats = new Set(
      ROLES.map(({ role }) => {
        const s = spotFor(role, "desk");
        return `${s.x.toFixed(2)},${s.z.toFixed(2)}`;
      }),
    );
    expect(seats.size).toBe(ROLES.length);
  });

  it("maps every robot state to one of five status badges", () => {
    expect(new Set(Object.values(STATUS_BADGE))).toEqual(
      new Set(["working", "waiting", "blocked", "done", "idle"]),
    );
    expect(STATUS_BADGE.failed).toBe("blocked");
    expect(STATUS_BADGE.completed).toBe("done");
    expect(STATUS_BADGE.thinking).toBe("working");
  });

  it("walks through doors: a route from the meeting room into the test lab passes its door", () => {
    const from = spotFor("testing", "meeting");
    const to = spotFor("testing", "desk");
    const route = routeTo(from, from.access, to);
    const door = ZONES.find((z) => z.id === "testing")?.door;
    expect(route.at(-1)).toEqual({ x: to.x, z: to.z });
    expect(door).toBeDefined();
    expect(route.some((p) => p.x === door?.x && p.z === door.z)).toBe(true);
  });

  it("puts unknown roles somewhere sensible instead of failing", () => {
    const spot = spotFor("future_role", "desk");
    expect(Number.isFinite(spot.x) && Number.isFinite(spot.z)).toBe(true);
  });
});
