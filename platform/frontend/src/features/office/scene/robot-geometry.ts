import {
  BoxGeometry,
  CapsuleGeometry,
  ConeGeometry,
  CylinderGeometry,
  RingGeometry,
  SphereGeometry,
  TorusGeometry,
} from "three";

/** Geometry shared by every robot of one canvas; disposed when the canvas unmounts. */
export function createRobotGeometry() {
  const leg = new BoxGeometry(0.13, 0.3, 0.15);
  leg.translate(0, -0.15, 0); // pivot at the hip
  const arm = new CapsuleGeometry(0.065, 0.22, 4, 8);
  arm.translate(0, -0.16, 0); // pivot at the shoulder
  const headCapsule = new CapsuleGeometry(0.2, 0.22, 6, 12);
  headCapsule.rotateZ(Math.PI / 2);
  const ring = new RingGeometry(0.42, 0.52, 40);
  ring.rotateX(-Math.PI / 2);
  const selection = new RingGeometry(0.56, 0.62, 40);
  selection.rotateX(-Math.PI / 2);
  const halo = new TorusGeometry(0.18, 0.022, 8, 28);
  halo.rotateX(Math.PI / 2);
  // A speech bubble over a robot that is talking in the hall: a flattened ball with a tail.
  const bubble = new SphereGeometry(0.28, 18, 12);
  bubble.scale(1.25, 0.8, 0.3);
  const bubbleTail = new ConeGeometry(0.08, 0.17, 8);
  bubbleTail.rotateZ(Math.PI * 0.85);
  // A cup held by an agent whose work is done.
  const mug = new CylinderGeometry(0.06, 0.05, 0.12, 14);
  const geometry = {
    leg,
    arm,
    body: new CapsuleGeometry(0.25, 0.2, 6, 14),
    chest: new BoxGeometry(0.26, 0.15, 0.04),
    headBox: new BoxGeometry(0.5, 0.38, 0.42),
    headDome: new SphereGeometry(0.27, 22, 16),
    headCapsule,
    visor: new BoxGeometry(0.36, 0.15, 0.03),
    eye: new SphereGeometry(0.034, 10, 8),
    light: new SphereGeometry(0.048, 12, 10),
    antenna: new CylinderGeometry(0.012, 0.012, 0.18, 6),
    tip: new SphereGeometry(0.045, 10, 8),
    headset: new TorusGeometry(0.27, 0.022, 8, 24, Math.PI),
    cup: new BoxGeometry(0.06, 0.13, 0.11),
    monocle: new TorusGeometry(0.07, 0.012, 6, 18),
    halo,
    crest: new ConeGeometry(0.1, 0.18, 4),
    hat: new SphereGeometry(0.3, 18, 8, 0, Math.PI * 2, 0, Math.PI / 2),
    ear: new SphereGeometry(0.07, 10, 8),
    band: new BoxGeometry(0.53, 0.06, 0.45),
    frame: new BoxGeometry(0.42, 0.2, 0.02),
    tablet: new BoxGeometry(0.3, 0.21, 0.02),
    ring,
    selection,
    dot: new SphereGeometry(0.04, 8, 6),
    bubble,
    bubbleTail,
    mug,
  };
  return geometry;
}

export type RobotGeometry = ReturnType<typeof createRobotGeometry>;

export function disposeRobotGeometry(geometry: RobotGeometry) {
  for (const g of Object.values(geometry)) g.dispose();
}
