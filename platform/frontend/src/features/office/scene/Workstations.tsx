import { useEffect, useMemo } from "react";
import {
  BoxGeometry,
  EdgesGeometry,
  LineBasicMaterial,
  MeshBasicMaterial,
  MeshStandardMaterial,
  PlaneGeometry,
} from "three";

import type { RobotState } from "@/features/execution/model";
import { useExecution } from "@/features/execution/store";
import { DESKS } from "@/features/office/layout";
import { Instances, type InstanceItem } from "@/features/office/scene/Instances";
import type { ScenePalette } from "@/features/office/scene/palette";

/** Screen colour per robot state; an empty or idle desk keeps its screen dark. */
const SCREEN: Record<RobotState, string> = {
  idle: "",
  working: "#3B82F6",
  thinking: "#8B5CF6",
  collaborating: "#1E3A5F",
  reviewing: "#EAB308",
  testing: "#22C55E",
  debugging: "#F97316",
  completed: "#15803D",
  failed: "#DC2626",
  waiting: "#B7791F",
};

export function Workstations({
  palette,
  selectedRole,
}: {
  palette: ScenePalette;
  selectedRole: string | null;
}) {
  const agents = useExecution((s) => s.agents);
  const resources = useMemo(
    () => ({
      box: new BoxGeometry(1, 1, 1),
      plane: new PlaneGeometry(1, 1),
      body: new MeshStandardMaterial({ color: palette.monitor, roughness: 0.4, metalness: 0.35 }),
      screen: new MeshBasicMaterial({ color: "#ffffff", toneMapped: false }),
      highlight: new MeshBasicMaterial({
        color: palette.selection,
        transparent: true,
        opacity: 0.22,
        depthWrite: false,
      }),
      outline: new LineBasicMaterial({ color: palette.selection }),
      outlineGeometry: new EdgesGeometry(new PlaneGeometry(1, 1)),
    }),
    [palette],
  );
  useEffect(
    () => () => {
      resources.box.dispose();
      resources.plane.dispose();
      resources.body.dispose();
      resources.screen.dispose();
      resources.highlight.dispose();
      resources.outline.dispose();
      resources.outlineGeometry.dispose();
    },
    [resources],
  );

  const bodies = useMemo<InstanceItem[]>(() => {
    const items: InstanceItem[] = [];
    for (const desk of DESKS) {
      for (const offset of desk.role === "orchestrator" ? [-0.8, 0, 0.8] : [0]) {
        const { x, z } = monitorAt(desk.x, desk.z, desk.rot, 0.22, offset);
        items.push({
          position: [x, 1.13, z],
          rotation: [0, desk.rot + Math.PI, 0],
          scale: [0.74, 0.44, 0.05],
        });
        const stand = monitorAt(desk.x, desk.z, desk.rot, 0.26, offset);
        items.push({
          position: [stand.x, 0.88, stand.z],
          rotation: [0, desk.rot, 0],
          scale: [0.06, 0.22, 0.06],
        });
      }
    }
    return items;
  }, []);

  const screens = useMemo<InstanceItem[]>(() => {
    const items: InstanceItem[] = [];
    for (const desk of DESKS) {
      const state = desk.role ? agents[desk.role]?.robot : undefined;
      const screen = state ? SCREEN[state] : "";
      const color = screen === "" ? palette.screenOff : screen;
      for (const offset of desk.role === "orchestrator" ? [-0.8, 0, 0.8] : [0]) {
        const { x, z } = monitorAt(desk.x, desk.z, desk.rot, 0.19, offset);
        items.push({
          position: [x, 1.14, z],
          rotation: [0, desk.rot + Math.PI, 0],
          scale: [0.66, 0.36, 1],
          color,
        });
      }
    }
    return items;
  }, [agents, palette]);

  // The selected agent's workstation: a flat outlined patch of floor under desk and chair.
  const desk = selectedRole ? DESKS.find((d) => d.role === selectedRole) : undefined;
  const patch = desk ? monitorAt(desk.x, desk.z, desk.rot, -0.45, 0) : null;

  return (
    <group>
      {desk && patch ? (
        <group position={[patch.x, 0.03, patch.z]} rotation={[-Math.PI / 2, 0, -desk.rot]}>
          <mesh geometry={resources.plane} material={resources.highlight} scale={[2.6, 2.4, 1]} />
          <lineSegments
            geometry={resources.outlineGeometry}
            material={resources.outline}
            scale={[2.6, 2.4, 1]}
          />
        </group>
      ) : null}
      <Instances geometry={resources.box} material={resources.body} items={bodies} castShadow />
      <Instances
        geometry={resources.plane}
        material={resources.screen}
        items={screens}
        receiveShadow={false}
      />
    </group>
  );
}

/** A point `ahead` along the desk's facing direction, shifted `side` across it. */
function monitorAt(x: number, z: number, rot: number, ahead: number, side: number) {
  const fx = Math.sin(rot);
  const fz = Math.cos(rot);
  return { x: x + fx * ahead + fz * side, z: z + fz * ahead - fx * side };
}
