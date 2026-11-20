/**
 * The 3D office (React Three Fiber). Loaded lazily so three.js is only fetched when the office
 * is opened. Orthographic camera for a clean isometric look; one draw call per furniture kind.
 */
import { Canvas } from "@react-three/fiber";
import { useEffect, useMemo } from "react";
import { useShallow } from "zustand/react/shallow";

import { roleInfo } from "@/features/execution/roles";
import { useExecution } from "@/features/execution/store";
import { useOfficeUi } from "@/features/office/office-ui";
import { isActiveState } from "@/features/office/robot-state";
import { isoOffset } from "@/features/office/scene/camera-math";
import { CameraRig } from "@/features/office/scene/CameraRig";
import { CollaborationPaths, type RolePair } from "@/features/office/scene/CollaborationPaths";
import { Environment } from "@/features/office/scene/Environment";
import { LabelProjector } from "@/features/office/scene/LabelProjector";
import { DAY, NIGHT } from "@/features/office/scene/palette";
import type { OfficeRegistry } from "@/features/office/scene/registry";
import { Robot } from "@/features/office/scene/Robot";
import { createRobotGeometry, disposeRobotGeometry } from "@/features/office/scene/robot-geometry";
import { Workstations } from "@/features/office/scene/Workstations";
import { ZONES } from "@/features/office/layout";

const RUN_COLOR: Record<string, string> = {
  queued: "#64748B",
  running: "#2563EB",
  paused: "#F59E0B",
  waiting_approval: "#F59E0B",
  budget_exhausted: "#DC2626",
  completed: "#16A34A",
  failed: "#DC2626",
  cancelled: "#64748B",
};

const ISO = isoOffset();

export interface OfficeCanvasProps {
  registry: OfficeRegistry;
  pairs: RolePair[];
  night: boolean;
  reducedMotion: boolean;
  onSelect: (role: string) => void;
  onMissed: () => void;
}

export default function OfficeCanvas({
  registry,
  pairs,
  night,
  reducedMotion,
  onSelect,
  onMissed,
}: OfficeCanvasProps) {
  const palette = night ? NIGHT : DAY;
  const geometry = useMemo(() => createRobotGeometry(), []);
  useEffect(
    () => () => {
      disposeRobotGeometry(geometry);
    },
    [geometry],
  );
  const roles = useExecution(useShallow((s) => Object.keys(s.agents)));
  const runStatus = useExecution((s) => s.run?.status ?? null);
  const activeDepartmentKey = useExecution((s) => {
    const departments = new Set<string>();
    for (const view of Object.values(s.agents)) {
      if (isActiveState(view.robot)) departments.add(roleInfo(view.role).department);
    }
    return [...departments].sort().join(",");
  });
  const activeDepartments = useMemo(
    () => new Set(activeDepartmentKey.split(",").filter(Boolean)),
    [activeDepartmentKey],
  );
  const department = useOfficeUi((s) => s.department);
  const showPaths = useOfficeUi((s) => s.showPaths);
  const selectedRole = useOfficeUi((s) => s.selectedRole);
  const dimmedZones = useMemo(
    () =>
      new Set(
        department === "all" ? [] : ZONES.filter((z) => z.id !== department).map((z) => z.id),
      ),
    [department],
  );

  return (
    <Canvas
      orthographic
      shadows="percentage"
      dpr={[1, 1.75]}
      frameloop={reducedMotion ? "demand" : "always"}
      camera={{ position: [ISO.x, ISO.y, ISO.z], zoom: 14, near: 0.1, far: 500 }}
      gl={{ antialias: true, powerPreference: "high-performance" }}
      onPointerMissed={onMissed}
      style={{ touchAction: "none" }}
    >
      <color attach="background" args={[palette.background]} />
      <hemisphereLight args={[palette.hemiSky, palette.hemiGround, palette.hemiIntensity]} />
      <directionalLight
        position={[18, 34, 14]}
        intensity={palette.sunIntensity}
        castShadow
        shadow-mapSize={[2048, 2048]}
        shadow-camera-left={-34}
        shadow-camera-right={34}
        shadow-camera-top={30}
        shadow-camera-bottom={-30}
        shadow-camera-near={1}
        shadow-camera-far={110}
        shadow-bias={-0.0005}
      />
      {night ? (
        <>
          <pointLight
            position={[0, 3.4, -1]}
            color="#60A5FA"
            intensity={palette.ambientGlow * 18}
            distance={16}
            decay={1.6}
          />
          <pointLight
            position={[-18, 3, -1]}
            color="#A78BFA"
            intensity={palette.ambientGlow * 10}
            distance={12}
            decay={1.6}
          />
          <pointLight
            position={[18, 3, -1]}
            color="#5EEAD4"
            intensity={palette.ambientGlow * 10}
            distance={12}
            decay={1.6}
          />
        </>
      ) : null}
      <Environment
        palette={palette}
        runColor={RUN_COLOR[runStatus ?? ""] ?? palette.screenOff}
        activeDepartments={activeDepartments}
        dimmedZones={dimmedZones}
      />
      <Workstations palette={palette} selectedRole={selectedRole} />
      {roles.map((role) => (
        <Robot
          key={role}
          role={role}
          palette={palette}
          geometry={geometry}
          registry={registry}
          reducedMotion={reducedMotion}
          onSelect={onSelect}
        />
      ))}
      {showPaths ? (
        <CollaborationPaths pairs={pairs} registry={registry} reducedMotion={reducedMotion} />
      ) : null}
      <CameraRig registry={registry} reducedMotion={reducedMotion} />
      <LabelProjector registry={registry} />
    </Canvas>
  );
}
