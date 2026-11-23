import { describe, expect, it } from "vitest";

import { FLOOR } from "@/features/office/layout";
import {
  AZIMUTH_RANGE,
  azimuthOf,
  clampAzimuth,
  clampTarget,
  clampZoom,
  fitZoom,
  ISO_AZIMUTH,
  ISO_POLAR,
  isoOffset,
  zoomLimits,
} from "@/features/office/scene/camera-math";

describe("office camera", () => {
  it("looks square at the front of the office, so the floor is a rectangle, never top-down", () => {
    const o = isoOffset();
    const elevation = Math.atan2(o.y, Math.hypot(o.x, o.z));
    expect(elevation).toBeCloseTo((55 * Math.PI) / 180);
    // Straight on: the camera sits in front (+z) with no sideways offset.
    expect(ISO_AZIMUTH).toBe(0);
    expect(o.x).toBeCloseTo(0);
    expect(o.z).toBeGreaterThan(0);
    expect(azimuthOf(o)).toBeCloseTo(ISO_AZIMUTH);
    // Polar angle measured from straight up: well away from 0 (a flat plan).
    expect(ISO_POLAR).toBeGreaterThan(0.5);
  });

  it("fits the whole floor at the default framing for any viewport", () => {
    for (const [w, h] of [
      [1000, 680],
      [644, 478],
      [390, 514],
    ] as const) {
      const zoom = fitZoom(w, h);
      // Front-on, the floor's width is its horizontal span on screen, and its depth (seen at the
      // camera's elevation) plus the back wall its vertical span: both stay inside the viewport.
      const span = (FLOOR.x1 - FLOOR.x0) * zoom;
      const depth = (FLOOR.z1 - FLOOR.z0) * Math.sin((55 * Math.PI) / 180) * zoom;
      expect(span).toBeLessThanOrEqual(w);
      expect(depth).toBeLessThanOrEqual(h);
      expect(zoom).toBeGreaterThan(0);
    }
    expect(fitZoom(1000, 680)).toBeGreaterThan(fitZoom(644, 478));
  });

  it("keeps zoom within bounds of the fit so the office never gets lost", () => {
    const fit = 16;
    const { min, max } = zoomLimits(fit);
    expect(clampZoom(1, fit)).toBe(min);
    expect(clampZoom(1000, fit)).toBe(max);
    expect(clampZoom(fit, fit)).toBe(fit);
    expect(min).toBeLessThan(fit);
  });

  it("keeps the look-at point over the floor when panning", () => {
    expect(clampTarget({ x: 500, z: -500 })).toEqual({ x: FLOOR.x1, z: FLOOR.z0 });
    expect(clampTarget({ x: 3, z: 4 })).toEqual({ x: 3, z: 4 });
  });

  it("bounds rotation around the default angle", () => {
    expect(clampAzimuth(ISO_AZIMUTH + 10)).toBeCloseTo(ISO_AZIMUTH + AZIMUTH_RANGE);
    expect(clampAzimuth(ISO_AZIMUTH - 10)).toBeCloseTo(ISO_AZIMUTH - AZIMUTH_RANGE);
    expect(clampAzimuth(ISO_AZIMUTH)).toBe(ISO_AZIMUTH);
  });
});
