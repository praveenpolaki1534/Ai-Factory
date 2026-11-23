import { describe, expect, it } from "vitest";

import { declutter } from "@/features/office/scene/declutter";

const plate = (x: number, y: number, extra: { below?: boolean; top?: boolean } = {}) => ({
  x,
  y,
  w: 100,
  h: 20,
  below: extra.below ?? false,
  top: extra.top ?? false,
});

function rect(p: ReturnType<typeof plate>, y: number) {
  return p.below
    ? { x0: p.x - 50, y0: y, x1: p.x + 50, y1: y + p.h }
    : { x0: p.x - 50, y0: y - p.h, x1: p.x + 50, y1: y };
}

function overlaps(a: ReturnType<typeof rect>, b: ReturnType<typeof rect>) {
  return (
    Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0) > 1 &&
    Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0) > 1
  );
}

describe("declutter", () => {
  it("leaves plates that do not touch where they are", () => {
    const plates = [plate(0, 100), plate(300, 100)];
    expect(declutter(plates)).toEqual([100, 100]);
  });

  it("keeps the nearer plate and lifts the farther one clear of it", () => {
    const near = plate(10, 200);
    const far = plate(40, 190);
    const [yNear, yFar] = declutter([far, near]).reverse();
    expect(yNear).toBe(200);
    expect(yFar).toBeLessThanOrEqual(200 - 20);
  });

  it("keeps the selected plate in place even when it is farther away", () => {
    const selected = plate(0, 100, { top: true });
    const near = plate(20, 110);
    const [ySelected, yNear] = declutter([selected, near]);
    expect(ySelected).toBe(100);
    expect(yNear).not.toBe(110);
  });

  it("moves desk plates down rather than up", () => {
    const a = plate(0, 100, { below: true });
    const b = plate(10, 95, { below: true });
    const [ya, yb] = declutter([a, b]);
    expect(Math.max(ya ?? 0, yb ?? 0)).toBeGreaterThan(100);
  });

  it("separates a crowded cluster so no two plates overlap", () => {
    const plates = Array.from({ length: 8 }, (_, i) => plate(i * 7, 300 - i * 3));
    const ys = declutter(plates);
    const rects = plates.map((p, i) => rect(p, ys[i] ?? p.y));
    rects.forEach((a, i) => {
      rects.slice(i + 1).forEach((b, k) => {
        expect(overlaps(a, b), `${String(i)} × ${String(i + 1 + k)}`).toBe(false);
      });
    });
  });
});
