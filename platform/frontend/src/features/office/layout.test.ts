import { describe, expect, it } from "vitest";

import { ROLES } from "@/features/execution/roles";
import { DESKS, routeTo, spotFor, ZONES } from "@/features/office/layout";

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

  it("walks through doors: a route from the lounge into the test lab passes its door", () => {
    const from = spotFor("testing", "lounge");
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
