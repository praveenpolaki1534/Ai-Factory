import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useRef } from "react";
import { MOUSE, type OrthographicCamera, TOUCH, Vector3 } from "three";
import { MapControls } from "three/addons/controls/MapControls.js";

import { useOfficeUi } from "@/features/office/office-ui";
import {
  AZIMUTH_RANGE,
  azimuthOf,
  clampAzimuth,
  clampTarget,
  clampZoom,
  fitZoom,
  ISO_AZIMUTH,
  ISO_ELEVATION,
  ISO_POLAR,
  isoOffset,
  zoomLimits,
} from "@/features/office/scene/camera-math";
import type { OfficeRegistry } from "@/features/office/scene/registry";

const ORIGIN = new Vector3(0, 0, 0);

function defaultOffset(): Vector3 {
  const o = isoOffset();
  return new Vector3(o.x, o.y, o.z);
}

/**
 * Pixels the agent should sit right of / above the canvas centre so it lands in the middle of the
 * part of the stage the overview leaves uncovered (tablet drawer on the right, phone sheet below).
 */
function visibleCenterShift(cover: "right" | "bottom" | undefined, width: number, height: number) {
  if (cover === "right") return { x: -Math.min(400, width - 48) / 2, y: 0 };
  if (cover === "bottom") return { x: 0, y: (height * 0.62) / 2 };
  return { x: 0, y: 0 };
}

interface Goal {
  target: Vector3;
  offset: Vector3;
  zoom: number;
}

/**
 * Pan / zoom / bounded rotation for the office (02 §8.3 office interactions).
 *
 * Drag (one finger) pans, wheel or pinch zooms, right-drag rotates within ±45° of the default
 * isometric angle. The tilt is locked, so the view never becomes a flat top-down plan, and the
 * look-at point stays over the floor. Selecting an agent never moves the camera; only the toolbar
 * and an explicit "locate" request do.
 */
export function CameraRig({
  registry,
  reducedMotion,
}: {
  registry: OfficeRegistry;
  reducedMotion: boolean;
}) {
  const camera = useThree((s) => s.camera) as OrthographicCamera;
  const gl = useThree((s) => s.gl);
  const width = useThree((s) => s.size.width);
  const height = useThree((s) => s.size.height);
  const invalidate = useThree((s) => s.invalidate);
  // Created in an effect, not during render: a controls instance made in render (useMemo) and
  // discarded by React (StrictMode, concurrent renders) stays attached to the canvas and fights
  // the real one, which tilted and rotated the view on a plain drag.
  const controlsRef = useRef<MapControls | null>(null);
  const lastTarget = useRef(new Vector3());
  const goal = useRef<Goal | null>(null);
  const fit = fitZoom(width, height);
  const fitRef = useRef(fit);
  const size = useRef({ width, height });
  useEffect(() => {
    size.current = { width, height };
  }, [width, height]);

  useEffect(() => {
    const controls = new MapControls(camera, gl.domElement);
    const kept = lastTarget.current;
    controls.target.copy(kept);
    controls.dampingFactor = 0.12;
    controls.screenSpacePanning = false;
    controls.minPolarAngle = ISO_POLAR;
    controls.maxPolarAngle = ISO_POLAR;
    controls.minAzimuthAngle = ISO_AZIMUTH - AZIMUTH_RANGE;
    controls.maxAzimuthAngle = ISO_AZIMUTH + AZIMUTH_RANGE;
    controls.zoomToCursor = true;
    controls.zoomSpeed = 1.1;
    controls.rotateSpeed = 0.6;
    controls.mouseButtons = { LEFT: MOUSE.PAN, MIDDLE: MOUSE.DOLLY, RIGHT: MOUSE.ROTATE };
    // One finger pans; two fingers pinch-zoom and pan (no accidental twist on phones).
    controls.touches = { ONE: TOUCH.PAN, TWO: TOUCH.DOLLY_PAN };
    gl.domElement.tabIndex = 0;
    gl.domElement.setAttribute(
      "aria-label",
      "Virtual office. Drag to pan, scroll or pinch to zoom, right-drag to rotate. Arrow keys pan.",
    );
    controls.listenToKeyEvents(gl.domElement);
    const onChange = () => {
      invalidate();
    };
    controls.addEventListener("change", onChange);
    controlsRef.current = controls;
    return () => {
      kept.copy(controls.target);
      controls.removeEventListener("change", onChange);
      controls.stopListenToKeyEvents();
      controls.dispose();
      if (controlsRef.current === controls) controlsRef.current = null;
    };
  }, [camera, gl, invalidate]);

  useEffect(() => {
    const controls = controlsRef.current;
    if (controls) controls.enableDamping = !reducedMotion;
  }, [reducedMotion, camera, gl]);

  // Initial framing, and keep zoom limits relative to the viewport. A resize of the window keeps
  // the same framing; nothing in the page resizes the canvas on select.
  useEffect(() => {
    const controls = controlsRef.current;
    if (!controls) return;
    const previous = fitRef.current;
    fitRef.current = fit;
    const limits = zoomLimits(fit);
    controls.minZoom = limits.min;
    controls.maxZoom = limits.max;
    if (camera.userData.framed !== true) {
      camera.position.copy(defaultOffset());
      controls.target.copy(ORIGIN);
      camera.zoom = fit;
      camera.userData.framed = true;
    } else if (previous > 0) {
      camera.zoom = clampZoom((camera.zoom / previous) * fit, fit);
    }
    camera.updateProjectionMatrix();
    controls.update();
    invalidate();
  }, [fit, camera, gl, invalidate]);

  const command = useOfficeUi((s) => s.command);
  useEffect(() => {
    const controls = controlsRef.current;
    if (!command || !controls) return;
    const offset = camera.position.clone().sub(controls.target);
    const value = command.value;
    switch (value.kind) {
      case "reset":
        goal.current = { target: ORIGIN.clone(), offset: defaultOffset(), zoom: fitRef.current };
        break;
      case "zoom":
        goal.current = {
          target: controls.target.clone(),
          offset,
          zoom: clampZoom(camera.zoom * value.factor, fitRef.current),
        };
        break;
      case "rotate": {
        const current = azimuthOf(offset);
        const next = clampAzimuth(current + value.radians);
        const rotated = offset.clone().applyAxisAngle(new Vector3(0, 1, 0), next - current);
        goal.current = { target: controls.target.clone(), offset: rotated, zoom: camera.zoom };
        break;
      }
      case "locate": {
        const robot = registry.robots.get(value.role);
        if (!robot) return;
        const zoom = clampZoom(Math.max(camera.zoom, fitRef.current * 1.6), fitRef.current);
        const shift = visibleCenterShift(value.cover, size.current.width, size.current.height);
        // Ground directions that point screen-right and screen-up from this camera.
        const right = new Vector3(offset.z, 0, -offset.x).normalize();
        const ahead = new Vector3(-offset.x, 0, -offset.z).normalize();
        const up = zoom * Math.sin(ISO_ELEVATION);
        const p = clampTarget({
          x: robot.position.x - (right.x * shift.x) / zoom - (ahead.x * shift.y) / up,
          z: robot.position.z - (right.z * shift.x) / zoom - (ahead.z * shift.y) / up,
        });
        goal.current = { target: new Vector3(p.x, 0, p.z), offset, zoom };
        break;
      }
      default:
        break;
    }
    invalidate();
  }, [command, camera, registry, invalidate]);

  useFrame((_, delta) => {
    const controls = controlsRef.current;
    if (!controls) return;
    const g = goal.current;
    if (g) {
      const k = reducedMotion ? 1 : 1 - Math.exp(-delta * 6);
      controls.target.lerp(g.target, k);
      const offset = camera.position.clone().sub(controls.target).lerp(g.offset, k);
      camera.position.copy(controls.target).add(offset);
      camera.zoom += (g.zoom - camera.zoom) * k;
      camera.updateProjectionMatrix();
      const done =
        controls.target.distanceTo(g.target) < 0.01 &&
        offset.distanceTo(g.offset) < 0.05 &&
        Math.abs(camera.zoom - g.zoom) < 0.01;
      if (done) goal.current = null;
      else invalidate();
    }
    // Keep the look-at point over the floor: shift camera and target together when a pan
    // (mouse, touch or arrow keys) would carry the office off screen.
    const bounded = clampTarget(controls.target);
    const dx = bounded.x - controls.target.x;
    const dz = bounded.z - controls.target.z;
    if (dx !== 0 || dz !== 0) {
      controls.target.x += dx;
      controls.target.z += dz;
      camera.position.x += dx;
      camera.position.z += dz;
      invalidate();
    }
    controls.update();
  });

  return null;
}
