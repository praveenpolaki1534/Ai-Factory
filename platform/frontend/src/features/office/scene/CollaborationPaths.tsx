import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import {
  BufferAttribute,
  BufferGeometry,
  Line,
  LineBasicMaterial,
  Mesh,
  MeshBasicMaterial,
  QuadraticBezierCurve3,
  SphereGeometry,
  Vector3,
} from "three";

import { roleInfo } from "@/features/execution/roles";
import type { OfficeRegistry } from "@/features/office/scene/registry";

export interface RolePair {
  from: string;
  to: string;
  /** Why the line exists, for the legend and screen readers. */
  kind: "handoff" | "request";
}

const SEGMENTS = 28;
const start = new Vector3();
const end = new Vector3();
const control = new Vector3();
const curve = new QuadraticBezierCurve3(start, control, end);
const sample = new Vector3();

/**
 * Lines between robots that hand work to each other: an upstream task that completed feeding a
 * task that is running now (plan DAG edges), and change requests to the orchestrator.
 */
export function CollaborationPaths({
  pairs,
  registry,
  reducedMotion,
}: {
  pairs: RolePair[];
  registry: OfficeRegistry;
  reducedMotion: boolean;
}) {
  return (
    <group>
      {pairs.map((pair) => (
        <Path
          key={`${pair.from}->${pair.to}`}
          pair={pair}
          registry={registry}
          reducedMotion={reducedMotion}
        />
      ))}
    </group>
  );
}

function Path({
  pair,
  registry,
  reducedMotion,
}: {
  pair: RolePair;
  registry: OfficeRegistry;
  reducedMotion: boolean;
}) {
  const color = roleInfo(pair.to).accent;
  const objects = useMemo(() => {
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(new Float32Array((SEGMENTS + 1) * 3), 3));
    const material = new LineBasicMaterial({
      color,
      transparent: true,
      opacity: pair.kind === "request" ? 0.9 : 0.65,
    });
    const line = new Line(geometry, material);
    line.frustumCulled = false;
    const packetGeometry = new SphereGeometry(0.11, 12, 10);
    const packetMaterial = new MeshBasicMaterial({ color, toneMapped: false });
    const packet = new Mesh(packetGeometry, packetMaterial);
    return { geometry, material, line, packetGeometry, packetMaterial, packet };
  }, [color, pair.kind]);

  useEffect(
    () => () => {
      objects.geometry.dispose();
      objects.material.dispose();
      objects.packetGeometry.dispose();
      objects.packetMaterial.dispose();
    },
    [objects],
  );

  useFrame(({ clock }) => {
    const a = registry.robots.get(pair.from);
    const b = registry.robots.get(pair.to);
    objects.line.visible = Boolean(a && b);
    objects.packet.visible = Boolean(a && b);
    if (!a || !b) return;
    start.set(a.position.x, 1.25, a.position.z);
    end.set(b.position.x, 1.25, b.position.z);
    const lift = Math.min(6, 1.2 + start.distanceTo(end) * 0.18);
    control.set((start.x + end.x) / 2, 1.25 + lift, (start.z + end.z) / 2);
    const attr = objects.geometry.getAttribute("position") as BufferAttribute;
    for (let i = 0; i <= SEGMENTS; i++) {
      curve.getPoint(i / SEGMENTS, sample);
      attr.setXYZ(i, sample.x, sample.y, sample.z);
    }
    attr.needsUpdate = true;
    objects.geometry.computeBoundingSphere();
    const t = reducedMotion ? 0.5 : (clock.getElapsedTime() * 0.45) % 1;
    curve.getPoint(t, sample);
    objects.packet.position.copy(sample);
  });

  return (
    <>
      <primitive object={objects.line} />
      <primitive object={objects.packet} />
    </>
  );
}
