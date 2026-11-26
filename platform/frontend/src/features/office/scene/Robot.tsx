import { type ThreeEvent, useFrame, useThree } from "@react-three/fiber";
import { memo, useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { type Group, type Mesh, MeshBasicMaterial, MeshStandardMaterial } from "three";

import type { RobotState } from "@/features/execution/model";
import { roleInfo } from "@/features/execution/roles";
import { useAgent } from "@/features/execution/store";
import {
  HALL_PER_TABLE,
  hallSeat,
  routeTo,
  type Spot,
  spotFor,
  type Station,
  type Vec2,
} from "@/features/office/layout";
import { useOfficeUi } from "@/features/office/office-ui";
import { isActiveState, STATE_LOOK, stationOf } from "@/features/office/robot-state";
import type { ScenePalette } from "@/features/office/scene/palette";
import { type OfficeRegistry, robotKey } from "@/features/office/scene/registry";
import type { RobotGeometry } from "@/features/office/scene/robot-geometry";

const WALK_SPEED = 3.4; // units per second
const TURN_SPEED = 9;
const SEAT_LIFT = 0.12;
/** Chunky, readable robots at the default zoom; seat lift is tuned to this scale. */
const ROBOT_SCALE = 1.25;
const CELEBRATE_MS = 2600;

interface Props {
  role: string;
  palette: ScenePalette;
  geometry: RobotGeometry;
  registry: OfficeRegistry;
  reducedMotion: boolean;
  onSelect: (role: string) => void;
}

interface Motion {
  ready: boolean;
  pos: Vec2;
  yaw: number;
  path: Vec2[];
  access: string | null;
  target: Spot | null;
  walking: boolean;
  stateStartedAt: number;
  celebrate: boolean;
  phase: number;
}

/** A stable animation offset per role, so robots in the hall do not talk or sip in lockstep. */
function rolePhase(role: string): number {
  let hash = 7;
  for (const ch of role) hash = (hash * 31 + ch.charCodeAt(0)) % 100_003;
  return ((hash % 997) / 997) * Math.PI * 2;
}

/** How long each speaker holds the floor at a hall table before the next seat round speaks. */
const TURN_S = 3.2;

function angleDelta(from: number, to: number): number {
  let d = (to - from) % (Math.PI * 2);
  if (d > Math.PI) d -= Math.PI * 2;
  if (d < -Math.PI) d += Math.PI * 2;
  return d;
}

/**
 * One agent robot. Where it sits comes from the agent's station (its desk, the hall circle or the
 * meeting table); what it does comes from the derived robot state. Both change only when execution
 * data changes.
 */
export const Robot = memo(function Robot({
  role,
  palette,
  geometry: g,
  registry,
  reducedMotion,
  onSelect,
}: Props) {
  const view = useAgent(role);
  const selected = useOfficeUi((s) => s.selectedRole === role);
  const department = useOfficeUi((s) => s.department);
  const highlight = useOfficeUi((s) => s.highlightActive);
  const invalidate = useThree((s) => s.invalidate);
  const gl = useThree((s) => s.gl);
  const info = roleInfo(role);
  const state: RobotState = view?.robot ?? "idle";
  const station: Station = stationOf(view?.placement ?? "lounge");
  const dimmed = department !== "all" && info.department !== department;

  const root = useRef<Group>(null);
  const body = useRef<Group>(null);
  const head = useRef<Group>(null);
  const armL = useRef<Group>(null);
  const armR = useRef<Group>(null);
  const legL = useRef<Mesh>(null);
  const legR = useRef<Mesh>(null);
  const dots = useRef<Group>(null);
  const tablet = useRef<Mesh>(null);
  const ring = useRef<Mesh>(null);
  const selection = useRef<Mesh>(null);
  const motion = useRef<Motion>({
    ready: false,
    pos: { x: 0, z: 0 },
    yaw: 0,
    path: [],
    access: null,
    target: null,
    walking: false,
    stateStartedAt: 0,
    celebrate: false,
    phase: rolePhase(role),
  });
  const bubble = useRef<Group>(null);
  const seat = useMemo(() => hallSeat(role), [role]);
  const mug = useRef<Mesh>(null);
  const latest = useRef({ state, station });
  useLayoutEffect(() => {
    latest.current = { state, station };
  }, [state, station]);
  const rings = useRef<Group>(null);

  const materials = useMemo(
    () => ({
      body: new MeshStandardMaterial({
        color: palette.robotBody,
        roughness: 0.35,
        metalness: 0.05,
      }),
      joint: new MeshStandardMaterial({ color: palette.robotJoint, roughness: 0.5 }),
      accent: new MeshStandardMaterial({ color: info.accent, roughness: 0.45, metalness: 0.1 }),
      visor: new MeshStandardMaterial({ color: palette.visor, roughness: 0.2, metalness: 0.4 }),
      eye: new MeshBasicMaterial({ color: info.accent, toneMapped: false }),
      light: new MeshBasicMaterial({ color: STATE_LOOK.idle.color, toneMapped: false }),
      ring: new MeshBasicMaterial({
        color: STATE_LOOK.idle.color,
        transparent: true,
        opacity: 0.7,
        depthWrite: false,
      }),
      selection: new MeshBasicMaterial({
        color: palette.selection,
        transparent: true,
        opacity: 0.95,
        depthWrite: false,
      }),
      tablet: new MeshBasicMaterial({ color: info.accent, toneMapped: false }),
      bubble: new MeshBasicMaterial({ color: "#FFFFFF", toneMapped: false }),
      bubbleDot: new MeshBasicMaterial({ color: "#334155", toneMapped: false }),
    }),
    [palette, info.accent],
  );
  useEffect(
    () => () => {
      for (const m of Object.values(materials)) m.dispose();
    },
    [materials],
  );

  // Status colour and department dimming.
  useEffect(() => {
    const look = STATE_LOOK[state];
    materials.light.color.set(look.color);
    materials.ring.color.set(look.color);
    const opacity = dimmed ? 0.22 : 1;
    for (const m of [materials.body, materials.joint, materials.accent, materials.visor]) {
      m.transparent = dimmed;
      m.opacity = opacity;
      m.needsUpdate = true;
    }
    materials.eye.opacity = opacity;
    materials.eye.transparent = dimmed;
    invalidate();
  }, [state, dimmed, materials, invalidate]);

  // Register for labels, camera focus and collaboration paths.
  useEffect(() => {
    const object = root.current;
    if (!object) return undefined;
    registry.robots.set(role, object);
    registry.anchors.set(robotKey(role), { object, lift: 1.75 * ROBOT_SCALE });
    return () => {
      registry.robots.delete(role);
      registry.anchors.delete(robotKey(role));
    };
  }, [registry, role]);

  // Station change → walk there (or snap on first render / reduced motion).
  useEffect(() => {
    const m = motion.current;
    const spot = spotFor(role, station);
    if (!m.ready || reducedMotion) {
      m.ready = true;
      m.pos = { x: spot.x, z: spot.z };
      m.yaw = spot.rot;
      m.path = [];
      m.walking = false;
      m.access = spot.access;
      m.target = spot;
      invalidate();
      return;
    }
    if (m.target?.x === spot.x && m.target.z === spot.z) return;
    m.path = routeTo(m.pos, m.walking ? null : m.access, spot);
    m.target = spot;
    m.walking = true;
    invalidate();
  }, [role, station, reducedMotion, invalidate]);

  // State change → remember when, and celebrate only live completions (not history replays).
  const since = view?.since ?? null;
  useEffect(() => {
    const m = motion.current;
    m.stateStartedAt = performance.now();
    const sinceMs = since ? Date.parse(since) : NaN;
    m.celebrate =
      state === "completed" && Number.isFinite(sinceMs) && Date.now() - sinceMs < 10_000;
  }, [state, since]);

  useFrame(({ clock, camera }, delta) => {
    const m = motion.current;
    const r = root.current;
    if (!r || !m.ready) return;
    const dt = Math.min(delta, 0.05);
    const t = clock.getElapsedTime() + m.phase;
    const { state: s } = latest.current;
    const animate = !reducedMotion;

    // --- locomotion
    let moving = false;
    if (m.walking) {
      const next = m.path[0];
      if (!next) {
        m.walking = false;
        m.access = m.target?.access ?? null;
      } else {
        const dx = next.x - m.pos.x;
        const dz = next.z - m.pos.z;
        const d = Math.hypot(dx, dz);
        const step = WALK_SPEED * dt;
        if (d <= step) {
          m.pos = { x: next.x, z: next.z };
          m.path.shift();
        } else {
          m.pos = { x: m.pos.x + (dx / d) * step, z: m.pos.z + (dz / d) * step };
        }
        if (d > 0.001)
          m.yaw += angleDelta(m.yaw, Math.atan2(dx, dz)) * Math.min(1, TURN_SPEED * dt);
        moving = true;
      }
    }
    if (!moving && m.target)
      m.yaw += angleDelta(m.yaw, m.target.rot) * Math.min(1, TURN_SPEED * dt);

    // Every station has a seat: the desk chair, a stool in the hall's circle or at the meeting table.
    const seated = !moving;
    const inHall = latest.current.station === "hall";
    let lift = seated ? SEAT_LIFT : 0;
    const since = performance.now() - m.stateStartedAt;
    if (animate && m.celebrate && since < CELEBRATE_MS && s === "completed") {
      lift += Math.abs(Math.sin(since / 130)) * 0.28;
    }
    r.position.set(m.pos.x, lift, m.pos.z);
    r.rotation.y = m.yaw;
    rings.current?.position.set(m.pos.x, 0, m.pos.z);

    // --- pose
    const b = body.current;
    const h = head.current;
    const al = armL.current;
    const ar = armR.current;
    const ll = legL.current;
    const lr = legR.current;
    if (!b || !h || !al || !ar || !ll || !lr) return;

    const wave = (speed: number, amp: number) => (animate ? Math.sin(t * speed) * amp : 0);
    let bodyLean = 0;
    let headPitch = 0;
    let headYaw = 0;
    let headRoll = 0;
    let armLx = 0.1;
    let armRx = 0.1;
    let armLz = 0.08;
    let armRz = -0.08;
    let legLx = seated ? -Math.PI / 2 : 0;
    let legRx = seated ? -Math.PI / 2 : 0;
    let showDots = false;
    let showTablet = false;
    let showBubble = false;
    let showMug = false;

    if (moving) {
      legLx = wave(10, 0.6);
      legRx = -legLx;
      armLx = -legLx * 0.7;
      armRx = legLx * 0.7;
      lift += Math.abs(wave(10, 0.04));
      r.position.y = lift;
    } else if (inHall && s !== "failed" && !(m.celebrate && since < CELEBRATE_MS)) {
      // The hall circle: hands on the lap, looking round the table. The conversation goes round
      // each table one seat at a time (a speech bubble and a gesture), the two tables out of step.
      // Agents whose work is done sit back with a cup and take a sip now and then.
      const turn = Math.floor(clock.getElapsedTime() / TURN_S + (seat?.table ?? 0) * 0.5);
      const talking = animate && seat !== null && turn % HALL_PER_TABLE === seat.place;
      armLx = -0.55;
      armRx = -0.55;
      headYaw = wave(0.32, 0.5);
      headPitch = -0.04 + wave(0.5, 0.03);
      if (s === "completed") {
        bodyLean = -0.1;
        showMug = true;
        const sip = animate && Math.sin(t * 0.7) > 0.88;
        armRx = sip ? -2.25 : -1.0;
        armRz = sip ? 0.35 : -0.05;
        if (sip) headPitch = -0.2;
      }
      if (talking) {
        showBubble = true;
        headYaw = wave(1.1, 0.35);
        headPitch = wave(6, 0.05);
        if (!showMug) {
          armRx = -1.25 + wave(4.2, 0.35);
          armRz = 0.25;
        }
        armLx = -0.85 + wave(3.1, 0.2);
      }
    } else {
      switch (s) {
        case "working":
          armLx = -1.25 + wave(15, 0.12);
          armRx = -1.25 - wave(15, 0.12);
          headPitch = 0.12;
          break;
        case "thinking":
          armRx = -2.1;
          armRz = 0.45;
          headRoll = wave(0.9, 0.14);
          headPitch = -0.1;
          showDots = true;
          break;
        case "testing":
          armLx = -1.15 + wave(7, 0.08);
          armRx = -1.15 - wave(7, 0.08);
          headPitch = 0.08 + wave(2.2, 0.06);
          break;
        case "debugging":
          bodyLean = 0.22;
          headPitch = 0.28 + wave(3, 0.04);
          armLx = -1.35 + wave(18, 0.14);
          armRx = -1.35 - wave(18, 0.14);
          break;
        case "reviewing":
          armLx = -1.0;
          armRx = -1.0;
          armLz = -0.25;
          armRz = 0.25;
          headPitch = 0.3 + wave(1.4, 0.08);
          showTablet = true;
          break;
        case "collaborating":
          armRx = -1.5 + wave(3.2, 0.5);
          armLx = -0.3 + wave(2.1, 0.15);
          headYaw = wave(0.7, 0.35);
          break;
        case "completed":
          if (animate && m.celebrate && since < CELEBRATE_MS) {
            armLx = -2.9;
            armRx = -2.9;
          } else {
            armLx = -0.15;
            armRx = -0.15;
            headPitch = -0.08;
          }
          break;
        case "failed":
          headPitch = 0.45;
          bodyLean = 0.12;
          armLx = -0.35;
          armRx = -0.35;
          break;
        case "waiting":
          headYaw = wave(0.6, 0.4);
          if (!seated) legRx = Math.max(0, wave(6, 0.18));
          break;
        case "idle":
        default:
          headYaw = wave(0.35, 0.5);
          headPitch = wave(0.5, 0.05);
          break;
      }
    }

    b.rotation.x = bodyLean;
    b.scale.y = 1 + wave(1.6, 0.012);
    h.rotation.set(headPitch, headYaw, headRoll);
    al.rotation.set(armLx, 0, armLz);
    ar.rotation.set(armRx, 0, armRz);
    ll.rotation.x = legLx;
    lr.rotation.x = legRx;

    const dotGroup = dots.current;
    if (dotGroup) {
      dotGroup.visible = showDots;
      if (showDots) dotGroup.rotation.y = animate ? t * 2.2 : 0;
    }
    if (tablet.current) tablet.current.visible = showTablet;
    if (mug.current) {
      mug.current.visible = showMug;
      // Upright in the hand, tipped towards the mouth while sipping.
      if (showMug) mug.current.rotation.x = -armRx - (armRx < -2 ? 0.55 : 0);
    }
    const speech = bubble.current;
    if (speech) {
      speech.visible = showBubble;
      // The bubble bobs gently, and its three dots pulse in turn like someone mid-sentence.
      if (showBubble) {
        speech.position.y = 0.7 + wave(2.4, 0.025);
        // Always face the viewer, whichever way the robot turns its head.
        speech.lookAt(camera.position);
        speech.children.forEach((child, i) => {
          if (i < 2) return; // the bubble and its tail
          const pulse = animate ? 0.75 + 0.35 * Math.max(0, Math.sin(t * 6 - (i - 2) * 0.9)) : 1;
          child.scale.setScalar(pulse);
        });
      }
    }

    // Chest light: steady when active, blinking on failure.
    const look = STATE_LOOK[s];
    const blink = s === "failed" && animate ? 0.35 + 0.65 * Math.abs(Math.sin(t * 4)) : 1;
    materials.light.color.set(look.color).multiplyScalar(blink);

    const ringMesh = ring.current;
    if (ringMesh) {
      ringMesh.visible = highlight && isActiveState(s) && !dimmed;
      materials.ring.opacity = 0.55;
    }
    const sel = selection.current;
    if (sel) {
      // Steady highlight: the selection is shown, never animated or zoomed to.
      sel.visible = selected;
    }
  });

  const onClick = (event: ThreeEvent<MouseEvent>) => {
    event.stopPropagation();
    onSelect(role);
  };

  const headMesh =
    info.head === "dome" ? (
      <mesh geometry={g.headDome} material={materials.body} scale={[1, 0.9, 0.95]} castShadow />
    ) : info.head === "capsule" ? (
      <mesh geometry={g.headCapsule} material={materials.body} castShadow />
    ) : (
      <mesh geometry={g.headBox} material={materials.body} castShadow />
    );
  const visorZ = info.head === "box" ? 0.215 : info.head === "dome" ? 0.245 : 0.205;

  return (
    <group>
      {/* Floor rings stay on the floor while the robot sits or hops. */}
      <group ref={rings} scale={ROBOT_SCALE}>
        <mesh ref={ring} geometry={g.ring} material={materials.ring} position={[0, 0.02, 0]} />
        <mesh
          ref={selection}
          geometry={g.selection}
          material={materials.selection}
          position={[0, 0.025, 0]}
          visible={false}
        />
      </group>
      <group
        ref={root}
        scale={ROBOT_SCALE}
        onClick={onClick}
        onPointerOver={(e) => {
          e.stopPropagation();
          gl.domElement.style.cursor = "pointer";
        }}
        onPointerOut={() => {
          gl.domElement.style.cursor = "";
        }}
      >
        <mesh
          ref={legL}
          geometry={g.leg}
          material={materials.joint}
          position={[-0.11, 0.32, 0]}
          castShadow
        />
        <mesh
          ref={legR}
          geometry={g.leg}
          material={materials.joint}
          position={[0.11, 0.32, 0]}
          castShadow
        />

        <group ref={body} position={[0, 0.3, 0]}>
          <mesh geometry={g.body} material={materials.body} position={[0, 0.32, 0]} castShadow />
          <mesh geometry={g.chest} material={materials.accent} position={[0, 0.42, 0.235]} />
          <mesh geometry={g.light} material={materials.light} position={[0, 0.36, 0.26]} />
          <group ref={armL} position={[-0.32, 0.52, 0]}>
            <mesh geometry={g.arm} material={materials.joint} castShadow />
          </group>
          <group ref={armR} position={[0.32, 0.52, 0]}>
            <mesh geometry={g.arm} material={materials.joint} castShadow />
            <mesh
              ref={mug}
              geometry={g.mug}
              material={materials.accent}
              position={[0, -0.37, 0.05]}
              visible={false}
            />
          </group>
          <mesh
            ref={tablet}
            geometry={g.tablet}
            material={materials.tablet}
            position={[0, 0.5, 0.36]}
            rotation={[-0.7, 0, 0]}
            visible={false}
          />

          <group ref={head} position={[0, 0.85, 0]}>
            {headMesh}
            <mesh geometry={g.visor} material={materials.visor} position={[0, 0.02, visorZ]} />
            <mesh
              geometry={g.eye}
              material={materials.eye}
              position={[-0.08, 0.02, visorZ + 0.018]}
            />
            <mesh
              geometry={g.eye}
              material={materials.eye}
              position={[0.08, 0.02, visorZ + 0.018]}
            />
            <Accessory
              kind={info.accessory}
              g={g}
              accent={materials.accent}
              joint={materials.joint}
              visorZ={visorZ}
            />
            <group ref={bubble} position={[0.38, 0.7, 0]} visible={false}>
              <mesh geometry={g.bubble} material={materials.bubble} />
              <mesh
                geometry={g.bubbleTail}
                material={materials.bubble}
                position={[-0.18, -0.22, 0]}
              />
              <mesh geometry={g.dot} material={materials.bubbleDot} position={[-0.13, 0, 0.09]} />
              <mesh geometry={g.dot} material={materials.bubbleDot} position={[0, 0, 0.09]} />
              <mesh geometry={g.dot} material={materials.bubbleDot} position={[0.13, 0, 0.09]} />
            </group>
            <group ref={dots} position={[0, 0.5, 0]} visible={false}>
              <mesh geometry={g.dot} material={materials.eye} position={[0.22, 0, 0]} />
              <mesh geometry={g.dot} material={materials.eye} position={[-0.11, 0, 0.19]} />
              <mesh geometry={g.dot} material={materials.eye} position={[-0.11, 0, -0.19]} />
            </group>
          </group>
        </group>
      </group>
    </group>
  );
});

interface AccessoryProps {
  kind: ReturnType<typeof roleInfo>["accessory"];
  g: RobotGeometry;
  accent: MeshStandardMaterial;
  joint: MeshStandardMaterial;
  visorZ: number;
}

function Accessory({ kind, g, accent, joint, visorZ }: AccessoryProps) {
  switch (kind) {
    case "antenna":
      return (
        <>
          <mesh geometry={g.antenna} material={joint} position={[0, 0.28, 0]} />
          <mesh geometry={g.tip} material={accent} position={[0, 0.39, 0]} />
        </>
      );
    case "headset":
      return (
        <>
          <mesh geometry={g.headset} material={accent} position={[0, 0.02, 0]} />
          <mesh geometry={g.cup} material={accent} position={[-0.27, 0.0, 0]} />
          <mesh geometry={g.cup} material={accent} position={[0.27, 0.0, 0]} />
        </>
      );
    case "goggles":
      return <mesh geometry={g.band} material={accent} position={[0, 0.1, 0]} />;
    case "visor":
      return <mesh geometry={g.frame} material={accent} position={[0, 0.02, visorZ - 0.008]} />;
    case "monocle":
      return <mesh geometry={g.monocle} material={accent} position={[0.08, 0.02, visorZ + 0.03]} />;
    case "halo":
      return <mesh geometry={g.halo} material={accent} position={[0, 0.36, 0]} />;
    case "crest":
      return <mesh geometry={g.crest} material={accent} position={[0, 0.27, 0]} />;
    case "hardhat":
      return (
        <mesh geometry={g.hat} material={accent} position={[0, 0.14, 0]} scale={[0.95, 0.7, 0.9]} />
      );
    case "ears":
      return (
        <>
          <mesh geometry={g.ear} material={accent} position={[-0.26, 0.14, 0]} />
          <mesh geometry={g.ear} material={accent} position={[0.26, 0.14, 0]} />
        </>
      );
    default:
      return null;
  }
}
