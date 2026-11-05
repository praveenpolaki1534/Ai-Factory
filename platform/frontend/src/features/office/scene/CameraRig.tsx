import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import { type OrthographicCamera, Vector3 } from "three";
import { MapControls } from "three/addons/controls/MapControls.js";

import { useOfficeUi } from "@/features/office/office-ui";
import type { OfficeRegistry } from "@/features/office/scene/registry";

const ISO_OFFSET = new Vector3(42, 44, 42);
const ORIGIN = new Vector3(0, 0, 0);

interface Goal {
  target: Vector3;
  offset: Vector3;
  zoom: number;
}

function fitZoom(width: number, height: number): number {
  // The floor projects to roughly 60 × 38 units in this isometric view.
  return Math.max(4, Math.min(width / 60, height / 38));
}

/** Pan / zoom / bounded rotation with smooth focus on a robot (02 §8.3 office interactions). */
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
  const controls = useMemo(() => new MapControls(camera, gl.domElement), [camera, gl]);
  const goal = useRef<Goal | null>(null);
  const fit = fitZoom(width, height);
  const fitRef = useRef(fit);

  useEffect(() => {
    controls.enableDamping = !reducedMotion;
    controls.dampingFactor = 0.12;
    controls.screenSpacePanning = false;
    controls.minPolarAngle = 0.5;
    controls.maxPolarAngle = 1.08;
    controls.zoomToCursor = true;
    controls.zoomSpeed = 1.1;
    controls.rotateSpeed = 0.6;
    gl.domElement.tabIndex = 0;
    gl.domElement.setAttribute(
      "aria-label",
      "Virtual office. Drag to pan, scroll to zoom, right-drag to rotate. Arrow keys pan.",
    );
    controls.listenToKeyEvents(gl.domElement);
    const onChange = () => {
      invalidate();
    };
    controls.addEventListener("change", onChange);
    return () => {
      controls.removeEventListener("change", onChange);
      controls.stopListenToKeyEvents();
      controls.dispose();
    };
  }, [controls, gl, invalidate, reducedMotion]);

  // Initial framing, and keep zoom limits relative to the viewport.
  useEffect(() => {
    const previous = fitRef.current;
    fitRef.current = fit;
    controls.minZoom = fit * 0.6;
    controls.maxZoom = fit * 5;
    if (camera.position.distanceTo(ORIGIN) < 1 || camera.userData.framed !== true) {
      camera.position.copy(ISO_OFFSET);
      controls.target.copy(ORIGIN);
      camera.zoom = fit;
      camera.userData.framed = true;
    } else if (previous > 0) {
      camera.zoom = (camera.zoom / previous) * fit;
    }
    camera.updateProjectionMatrix();
    controls.update();
    invalidate();
  }, [fit, camera, controls, invalidate]);

  const command = useOfficeUi((s) => s.command);
  useEffect(() => {
    if (!command) return;
    const offset = camera.position.clone().sub(controls.target);
    const value = command.value;
    switch (value.kind) {
      case "reset":
        goal.current = { target: ORIGIN.clone(), offset: ISO_OFFSET.clone(), zoom: fitRef.current };
        break;
      case "zoom":
        goal.current = {
          target: controls.target.clone(),
          offset,
          zoom: Math.min(controls.maxZoom, Math.max(controls.minZoom, camera.zoom * value.factor)),
        };
        break;
      case "rotate": {
        const rotated = offset.clone().applyAxisAngle(new Vector3(0, 1, 0), value.radians);
        goal.current = { target: controls.target.clone(), offset: rotated, zoom: camera.zoom };
        break;
      }
      case "focus": {
        const robot = registry.robots.get(value.role);
        if (!robot) return;
        const target = new Vector3(robot.position.x, 0.6, robot.position.z);
        goal.current = { target, offset, zoom: Math.max(camera.zoom, fitRef.current * 2.4) };
        break;
      }
      default:
        break;
    }
    invalidate();
  }, [command, camera, controls, registry, invalidate]);

  useFrame((_, delta) => {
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
    controls.update();
  });

  return null;
}
