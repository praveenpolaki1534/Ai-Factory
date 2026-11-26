import { memo } from "react";
import { useShallow } from "zustand/react/shallow";

import { RobotAvatar } from "@/features/agents/RobotAvatar";
import { roleInfo, roleName } from "@/features/execution/roles";
import { useAgent, useExecution } from "@/features/execution/store";
import { DESKS, FLOOR, spotFor, ZONES } from "@/features/office/layout";
import { useOfficeUi } from "@/features/office/office-ui";
import { STATE_LOOK, stationOf } from "@/features/office/robot-state";
import { cn } from "@/lib/utils";

const S = 14;
const COS = Math.cos(Math.PI / 6);
const SIN = Math.sin(Math.PI / 6);

function iso(x: number, z: number): [number, number] {
  return [(x - z) * COS * S, (x + z) * SIN * S];
}

function poly(points: [number, number][]): string {
  return points
    .map(([x, z]) =>
      iso(x, z)
        .map((v) => v.toFixed(1))
        .join(","),
    )
    .join(" ");
}

const corners = [
  iso(FLOOR.x0, FLOOR.z0),
  iso(FLOOR.x1, FLOOR.z0),
  iso(FLOOR.x1, FLOOR.z1),
  iso(FLOOR.x0, FLOOR.z1),
];
const minX = Math.min(...corners.map((c) => c[0])) - 30;
const maxX = Math.max(...corners.map((c) => c[0])) + 30;
const minY = Math.min(...corners.map((c) => c[1])) - 60;
const maxY = Math.max(...corners.map((c) => c[1])) + 30;

/**
 * 2.5D office map for browsers without WebGL (and for reduced data). Same floor plan, same agent
 * placement rules as the 3D scene, fully keyboard operable.
 */
export function OfficeMap2D({ onSelect }: { onSelect: (role: string) => void }) {
  const roles = useExecution(useShallow((s) => Object.keys(s.agents)));
  const department = useOfficeUi((s) => s.department);
  return (
    <svg
      viewBox={`${String(minX)} ${String(minY)} ${String(maxX - minX)} ${String(maxY - minY)}`}
      className="h-full w-full"
      role="group"
      aria-label="Office map"
    >
      <polygon
        points={poly([
          [FLOOR.x0, FLOOR.z0],
          [FLOOR.x1, FLOOR.z0],
          [FLOOR.x1, FLOOR.z1],
          [FLOOR.x0, FLOOR.z1],
        ])}
        className="fill-[#EFE6D8] dark:fill-[#3B342C]"
      />
      {ZONES.map((zone) => {
        const [lx, ly] = iso((zone.x0 + zone.x1) / 2, (zone.z0 + zone.z1) / 2);
        return (
          <g key={zone.id} opacity={department === "all" || department === zone.id ? 1 : 0.3}>
            <polygon
              points={poly([
                [zone.x0 + 0.15, zone.z0 + 0.15],
                [zone.x1 - 0.15, zone.z0 + 0.15],
                [zone.x1 - 0.15, zone.z1 - 0.15],
                [zone.x0 + 0.15, zone.z1 - 0.15],
              ])}
              fill={zone.tint}
              className="stroke-[#D9CCB8] dark:opacity-40"
              strokeWidth={1}
            />
            <text
              x={lx}
              y={ly}
              textAnchor="middle"
              className="fill-slate-500 text-[10px] dark:fill-slate-300"
            >
              {zone.name}
            </text>
          </g>
        );
      })}
      {DESKS.map((desk) => (
        <polygon
          key={desk.id}
          points={poly([
            [desk.x - 0.8, desk.z - 0.4],
            [desk.x + 0.8, desk.z - 0.4],
            [desk.x + 0.8, desk.z + 0.4],
            [desk.x - 0.8, desk.z + 0.4],
          ])}
          className="fill-white stroke-[#15171C] dark:fill-slate-400"
          strokeWidth={1.2}
        />
      ))}
      {roles.map((role) => (
        <MapRobot key={role} role={role} onSelect={onSelect} />
      ))}
    </svg>
  );
}

const MapRobot = memo(function MapRobot({
  role,
  onSelect,
}: {
  role: string;
  onSelect: (role: string) => void;
}) {
  const view = useAgent(role);
  const selected = useOfficeUi((s) => s.selectedRole === role);
  const department = useOfficeUi((s) => s.department);
  const name = roleName(
    role,
    useExecution((s) => s.run?.kind ?? null),
  );
  if (!view) return null;
  const info = roleInfo(role);
  const spot = spotFor(role, stationOf(view.placement));
  const [x, y] = iso(spot.x, spot.z);
  const look = STATE_LOOK[view.robot];
  const dimmed = department !== "all" && info.department !== department;
  return (
    <g
      role="button"
      tabIndex={0}
      aria-label={`${name}: ${view.label}`}
      data-agent-button={role}
      aria-pressed={selected}
      onClick={() => {
        onSelect(role);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(role);
        }
      }}
      className="cursor-pointer outline-none motion-safe:transition-transform motion-safe:duration-700 [&:focus-visible>circle]:stroke-ring"
      style={{ transform: `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)` }}
      opacity={dimmed ? 0.3 : 1}
    >
      <ellipse cx={0} cy={2} rx={15} ry={7} fill={look.color} opacity={look.active ? 0.35 : 0.12} />
      <circle
        cx={0}
        cy={-14}
        r={17}
        fill="none"
        stroke={selected ? "var(--ring)" : "transparent"}
        strokeWidth={2.5}
      />
      <g transform="translate(-14,-30)">
        <RobotAvatar role={role} state={view.robot} size={28} />
      </g>
      <text
        y={-34}
        textAnchor="middle"
        className={cn("text-[9px] font-medium", "fill-slate-700 dark:fill-slate-200")}
      >
        {view.label}
      </text>
    </g>
  );
});
