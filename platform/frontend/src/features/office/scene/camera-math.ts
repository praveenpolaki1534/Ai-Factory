/**
 * Pure camera geometry for the office (no three.js objects), so framing and bounds are testable.
 *
 * The default view looks square at the front of the office from 55° above the floor, so the floor
 * reads as a rectangle with its rooms in tidy rows (not a diamond). Users may pan, zoom and turn a
 * little either way, but never tilt to a flat top-down plan.
 */
import { FLOOR } from "@/features/office/layout";

export interface V3 {
  x: number;
  y: number;
  z: number;
}

/** Elevation above the floor plane: high enough that front rooms never hide the back ones. */
export const ISO_ELEVATION = (55 * Math.PI) / 180;
/** Polar angle from straight up, as OrbitControls measures it; locked to the default angle. */
export const ISO_POLAR = Math.PI / 2 - ISO_ELEVATION;
/** Default azimuth: the camera sits square in front of the office (+z), facing the back wall. */
export const ISO_AZIMUTH = 0;
/** How far rotation may turn from the default azimuth either way. */
export const AZIMUTH_RANGE = Math.PI / 6;
const DISTANCE = 80;

export function isoOffset(azimuth = ISO_AZIMUTH): V3 {
  const horizontal = Math.cos(ISO_ELEVATION) * DISTANCE;
  return {
    x: Math.sin(azimuth) * horizontal,
    y: Math.sin(ISO_ELEVATION) * DISTANCE,
    z: Math.cos(azimuth) * horizontal,
  };
}

export function azimuthOf(offset: V3): number {
  return Math.atan2(offset.x, offset.z);
}

export function clampAzimuth(azimuth: number): number {
  return Math.min(ISO_AZIMUTH + AZIMUTH_RANGE, Math.max(ISO_AZIMUTH - AZIMUTH_RANGE, azimuth));
}

/** Height of the outer walls, so the framing leaves room for them. */
const WALL_TOP = 2.8;
/** Breathing room around the floor at the default framing (labels sit above robots). */
const MARGIN = 0.9;

/**
 * Orthographic zoom (pixels per world unit) at which the whole floor, walls included, fits a
 * `width` × `height` viewport from the given camera offset.
 */
export function fitZoom(width: number, height: number, offset: V3 = isoOffset()): number {
  if (width <= 0 || height <= 0) return 1;
  const len = Math.hypot(offset.x, offset.y, offset.z);
  // View direction (from the camera to the target), its right and up vectors.
  const d = { x: -offset.x / len, y: -offset.y / len, z: -offset.z / len };
  const rl = Math.hypot(d.z, d.x);
  const right = { x: -d.z / rl, y: 0, z: d.x / rl };
  const up = {
    x: right.y * d.z - right.z * d.y,
    y: right.z * d.x - right.x * d.z,
    z: right.x * d.y - right.y * d.x,
  };
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const x of [FLOOR.x0, FLOOR.x1]) {
    for (const z of [FLOOR.z0, FLOOR.z1]) {
      for (const y of [0, WALL_TOP]) {
        const sx = x * right.x + y * right.y + z * right.z;
        const sy = x * up.x + y * up.y + z * up.z;
        minX = Math.min(minX, sx);
        maxX = Math.max(maxX, sx);
        minY = Math.min(minY, sy);
        maxY = Math.max(maxY, sy);
      }
    }
  }
  return Math.max(2, Math.min(width / (maxX - minX), height / (maxY - minY)) * MARGIN);
}

/** Zoom limits relative to the fit: never so small the office gets lost, never pixel soup. */
export function zoomLimits(fit: number): { min: number; max: number } {
  return { min: fit * 0.75, max: fit * 4 };
}

export function clampZoom(zoom: number, fit: number): number {
  const { min, max } = zoomLimits(fit);
  return Math.min(max, Math.max(min, zoom));
}

/** The point the camera looks at stays over the floor, so panning never loses the office. */
export function clampTarget(target: { x: number; z: number }): { x: number; z: number } {
  return {
    x: Math.min(FLOOR.x1, Math.max(FLOOR.x0, target.x)),
    z: Math.min(FLOOR.z1, Math.max(FLOOR.z0, target.z)),
  };
}
