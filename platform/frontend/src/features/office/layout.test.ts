import { describe, expect, it } from "vitest";

import type { Placement } from "@/features/execution/model";
import { ROLES } from "@/features/execution/roles";
import {
  DESKS,
  HALL_SEATS,
  HALL_TABLE_RADIUS,
  HALL_TABLES,
  HALL_PER_TABLE,
  MEETING_SEATS,
  MEETING_TABLE,
  routeTo,
  seatOf,
  spotFor,
  ZONES,
} from "@/features/office/layout";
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

  it("seats an agent with a task in hand at its own desk in its department", () => {
    expect(stationOf("desk")).toBe("desk");
    for (const { role } of ROLES) {
      const desk = DESKS.find((d) => d.role === role);
      if (!desk) throw new Error(role);
      const spot = spotFor(role, stationOf("desk"));
      expect(spot, role).toEqual(seatOf(desk));
      expect(inZone(desk.department, spot), role).toBe(true);
    }
  });

  it("keeps every agent without a task in hand in the hall, around the lounge tables", () => {
    const waiting: Placement = "lounge";
    expect(stationOf(waiting)).toBe("hall");
    const places = new Set<string>();
    for (const { role } of ROLES) {
      const spot = spotFor(role, stationOf(waiting));
      expect(inZone("command", spot), role).toBe(true);
      if (role === "orchestrator") {
        // Its desk is the hall's command desk: it stays there.
        expect(spot, role).toEqual(spotFor(role, "desk"));
        continue;
      }
      const near = Math.min(...HALL_TABLES.map((t) => Math.hypot(spot.x - t.x, spot.z - t.z)));
      expect(near, role).toBeGreaterThan(HALL_TABLE_RADIUS + 0.8); // room to sit at the table
      expect(near, role).toBeLessThan(2.6);
      places.add(`${spot.x.toFixed(2)},${spot.z.toFixed(2)}`);
    }
    expect(places.size).toBe(ROLES.length - 1); // nobody shares a place
  });

  it("seats the hall in two full circles, one stool per place, every stool facing its table", () => {
    for (const table of HALL_TABLES) {
      const circle = HALL_SEATS.filter((s) => Math.hypot(s.x - table.x, s.z - table.z) < 3);
      expect(circle).toHaveLength(HALL_PER_TABLE);
      for (const seat of circle) {
        const facing = Math.atan2(table.x - seat.x, table.z - seat.z);
        expect(Math.abs(Math.sin(seat.rot - facing))).toBeLessThan(1e-9);
      }
    }
    for (const { role } of ROLES) {
      if (role === "orchestrator") continue;
      const spot = spotFor(role, "hall");
      expect(
        HALL_SEATS.some((s) => s.x === spot.x && s.z === spot.z),
        role,
      ).toBe(true);
    }
  });

  it("never walks a robot through a table, in the hall or in the meeting room", () => {
    const tables = [
      ...HALL_TABLES.map((t) => ({
        ...t,
        rx: HALL_TABLE_RADIUS + 0.2,
        rz: HALL_TABLE_RADIUS + 0.2,
      })),
      { ...MEETING_TABLE, rx: 1.75, rz: 1.2 },
    ];
    const inside = (p: { x: number; z: number }) =>
      tables.some((t) => ((p.x - t.x) / t.rx) ** 2 + ((p.z - t.z) / t.rz) ** 2 < 1);
    const walk = (from: { x: number; z: number; access: string }, to: (typeof HALL_SEATS)[0]) => {
      let prev: { x: number; z: number } = from;
      for (const p of routeTo(from, from.access, to)) {
        for (let i = 0; i <= 20; i++) {
          const q = {
            x: prev.x + ((p.x - prev.x) * i) / 20,
            z: prev.z + ((p.z - prev.z) * i) / 20,
          };
          expect(inside(q), `${JSON.stringify(from)} -> ${JSON.stringify(to)}`).toBe(false);
        }
        prev = p;
      }
    };
    for (const { role } of ROLES) {
      const desk = spotFor(role, "desk");
      const hall = spotFor(role, "hall");
      const meeting = spotFor(role, "meeting");
      walk(desk, hall);
      walk(hall, desk);
      walk(hall, meeting);
      walk(meeting, desk);
    }
    for (const seat of MEETING_SEATS) walk(spotFor("backend_dev", "desk"), seat);
  });

  it("walks an agent from the hall into its room through the door when its task starts", () => {
    const from = spotFor("testing", "hall");
    const to = spotFor("testing", "desk");
    const route = routeTo(from, from.access, to);
    const door = ZONES.find((z) => z.id === "testing")?.door;
    expect(route.at(-1)).toEqual({ x: to.x, z: to.z });
    expect(route.some((p) => p.x === door?.x && p.z === door.z)).toBe(true);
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
