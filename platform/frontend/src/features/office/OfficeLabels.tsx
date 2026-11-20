import { memo, useEffect, useMemo, useRef } from "react";
import { useShallow } from "zustand/react/shallow";

import { roleInfo } from "@/features/execution/roles";
import { useAgent, useExecution } from "@/features/execution/store";
import { DESKS, type Zone, ZONES, zoneCenter } from "@/features/office/layout";
import { useOfficeUi } from "@/features/office/office-ui";
import {
  STATE_LOOK,
  STATUS_BADGE,
  STATUS_BADGE_LOOK,
  stationOf,
} from "@/features/office/robot-state";
import { deskKey, type OfficeRegistry, robotKey, zoneKey } from "@/features/office/scene/registry";
import { cn } from "@/lib/utils";

/**
 * Accessible DOM labels over the canvas: robot status chips (buttons), room names and workstation
 * name plates. The scene's projector positions them; React only re-renders a label when its own
 * agent changes.
 */
export function OfficeLabels({
  registry,
  onSelect,
}: {
  registry: OfficeRegistry;
  onSelect: (role: string) => void;
}) {
  const roles = useExecution(useShallow((s) => Object.keys(s.agents)));
  const showWorkstations = useOfficeUi((s) => s.showWorkstationLabels);
  // Desks whose agent is away (in the meeting room) keep a name plate so the desk stays findable.
  const awayKey = useExecution((s) =>
    Object.values(s.agents)
      .filter((v) => stationOf(v.placement) !== "desk")
      .map((v) => v.role)
      .sort()
      .join(","),
  );
  const away = useMemo(() => new Set(awayKey.split(",").filter(Boolean)), [awayKey]);
  const selected = useOfficeUi((s) => s.selectedRole);
  const layer = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const element = layer.current;
    if (!element) return undefined;
    registry.layers.set("labels", element);
    // A wheel over a name plate zooms the office like a wheel over the floor would.
    const onWheel = (event: WheelEvent) => {
      const canvas = element.parentElement?.querySelector("canvas");
      if (!canvas) return;
      event.preventDefault();
      canvas.dispatchEvent(new WheelEvent("wheel", event));
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      element.removeEventListener("wheel", onWheel);
      registry.layers.delete("labels");
    };
  }, [registry]);

  useEffect(() => {
    for (const zone of ZONES) {
      const c = zoneCenter(zone);
      registry.anchors.set(zoneKey(zone.id), {
        // Signs sit where no name plate rises over them: rooms at the edge nearest the viewer,
        // a few at a corner clear of their neighbours' plates.
        position: signAt(zone, c.x),
        lift: 0,
      });
    }
    for (const desk of DESKS) {
      if (desk.role)
        registry.anchors.set(deskKey(desk.id), { position: [desk.x, 0.8, desk.z], lift: 0 });
    }
    return () => {
      for (const zone of ZONES) registry.anchors.delete(zoneKey(zone.id));
      for (const desk of DESKS) registry.anchors.delete(deskKey(desk.id));
    };
  }, [registry]);

  return (
    <div
      ref={layer}
      data-density="full"
      // Own stacking context: label depth order never rises above drawers and notices.
      className="group/labels pointer-events-none absolute inset-0 isolate overflow-hidden"
      aria-label="Agents in the office"
    >
      {ZONES.map((zone) => (
        <Positioned key={zone.id} id={zoneKey(zone.id)} registry={registry} layer="room">
          <span
            aria-hidden="true"
            className="block -translate-x-1/2 rounded-sm bg-white/85 px-1.5 py-px text-[10px] font-semibold tracking-wider whitespace-nowrap text-slate-600 uppercase shadow-sm group-data-[density=compact]/labels:px-1 group-data-[density=compact]/labels:text-[8px] dark:bg-slate-900/80 dark:text-slate-300"
          >
            {zone.name}
          </span>
        </Positioned>
      ))}
      {DESKS.filter((d) => d.role && (showWorkstations || away.has(d.role))).map((desk) => (
        <Positioned key={desk.id} id={deskKey(desk.id)} registry={registry}>
          <span
            aria-hidden="true"
            className={cn(
              "block -translate-x-1/2 translate-y-1 rounded-sm border px-1 py-px text-[10px] whitespace-nowrap shadow-sm",
              desk.role === selected
                ? "border-accent bg-white text-slate-800 dark:bg-slate-900 dark:text-slate-100"
                : "border-slate-300 bg-white/90 text-slate-600 dark:border-slate-600 dark:bg-slate-800/90 dark:text-slate-300",
            )}
          >
            {roleInfo(desk.role ?? "").name}
            {desk.role && away.has(desk.role) ? " · away" : ""}
          </span>
        </Positioned>
      ))}
      {roles.map((role) => (
        <RobotLabel key={role} role={role} registry={registry} onSelect={onSelect} />
      ))}
    </div>
  );
}

/** Hand-placed signs (x, z) where the default spot sits under a neighbour's name plate. */
const SIGN_CORNERS: Partial<Record<Zone["id"], [number, number]>> = {
  architecture: [-9, -7.2],
  docs: [7, -8.2],
  devops: [22, -7.4],
  frontend: [-15, 2.8],
  command: [2, 3.8],
  backend: [14.6, 4.2],
};

function signAt(zone: Zone, centerX: number): [number, number, number] {
  const corner = SIGN_CORNERS[zone.id];
  if (corner) return [corner[0], 0, corner[1]];
  return [centerX, 0, zone.z1 - (zone.door && zone.z0 >= 0 ? 1.2 : 0.8)];
}

function Positioned({
  id,
  registry,
  layer = "agent",
  top = false,
  children,
}: {
  id: string;
  registry: OfficeRegistry;
  layer?: "room" | "agent";
  top?: boolean;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    registry.labels.set(id, el);
    return () => {
      registry.labels.delete(id);
    };
  }, [id, registry]);
  return (
    <div
      ref={ref}
      data-layer={layer}
      data-top={top}
      className="absolute top-0 left-0 will-change-transform"
      style={{ visibility: "hidden" }}
    >
      {children}
    </div>
  );
}

const HIDE_BELOW_DETAIL =
  "group-data-[density=full]/labels:hidden group-data-[density=medium]/labels:hidden group-data-[density=compact]/labels:hidden";
const HIDE_BELOW_FULL =
  "group-data-[density=medium]/labels:hidden group-data-[density=compact]/labels:hidden";
const HIDE_COMPACT = "group-data-[density=compact]/labels:hidden";

const RobotLabel = memo(function RobotLabel({
  role,
  registry,
  onSelect,
}: {
  role: string;
  registry: OfficeRegistry;
  onSelect: (role: string) => void;
}) {
  const view = useAgent(role);
  const showActivity = useOfficeUi((s) => s.showActivityLabels);
  const selected = useOfficeUi((s) => s.selectedRole === role);
  const department = useOfficeUi((s) => s.department);
  const info = roleInfo(role);
  if (!view) return null;
  const look = STATE_LOOK[view.robot];
  const badge = STATUS_BADGE_LOOK[STATUS_BADGE[view.robot]];
  const Icon = look.icon;
  const dimmed = department !== "all" && info.department !== department;
  // How much of the plate shows follows the zoom (see labelDensity); the selected agent shows all.
  // The current activity ("Editing cart.py") shows for the selected agent, and for working agents
  // once zoomed in far enough that it does not cover a neighbour.
  const detail = (selected || (showActivity && look.active)) && view.label !== badge.label;
  const belowDetail = selected ? "" : HIDE_BELOW_DETAIL;
  const belowFull = selected ? "" : HIDE_BELOW_FULL;
  const compact = selected ? "" : HIDE_COMPACT;
  return (
    <Positioned id={robotKey(role)} registry={registry} top={selected}>
      <div
        className={cn(
          "flex -translate-x-1/2 -translate-y-full flex-col items-center gap-0.5 transition-opacity",
          dimmed && "opacity-25",
        )}
      >
        {detail ? (
          <span
            aria-hidden="true"
            className={cn(
              "max-w-[13rem] truncate rounded-sm bg-white/95 px-1.5 text-[10px] leading-4 text-slate-600 shadow-sm dark:bg-slate-900/90 dark:text-slate-300",
              belowDetail,
            )}
          >
            {view.label}
          </span>
        ) : null}
        <button
          type="button"
          data-agent-button={role}
          onClick={() => {
            onSelect(role);
          }}
          aria-label={`${info.name}: ${view.label}${view.activity ? `. ${view.activity}` : ""}`}
          aria-pressed={selected}
          title={`${info.name}: ${view.label}`}
          className={cn(
            "pointer-events-auto flex items-center gap-1 rounded-md border bg-white py-0.5 pr-0.5 pl-1 text-[11px] leading-4 whitespace-nowrap text-slate-800 shadow-sm outline-none focus-visible:ring-2 focus-visible:ring-accent dark:bg-slate-900 dark:text-slate-100",
            selected
              ? "border-accent ring-2 ring-accent/30"
              : "border-slate-200 group-data-[density=compact]/labels:rounded-full group-data-[density=compact]/labels:p-0.5 dark:border-slate-700",
          )}
        >
          <span
            aria-hidden="true"
            className="flex size-3.5 shrink-0 items-center justify-center rounded-full"
            style={{ backgroundColor: badge.dot }}
          >
            <Icon className="size-2 text-white" />
          </span>
          <span className={cn("font-medium", compact)}>{info.name}</span>
          <span
            aria-hidden="true"
            className={cn(
              "rounded-sm border px-1 text-[9px] leading-3.5 font-semibold tracking-wide uppercase",
              badge.className,
              belowFull,
            )}
          >
            {badge.label}
          </span>
          {view.progress !== null && view.totals.total > 1 ? (
            <span
              aria-hidden="true"
              className={cn(
                "tabular pr-0.5 text-[10px] text-slate-500 dark:text-slate-400",
                belowFull,
              )}
            >
              {view.totals.completed}/{view.totals.total}
            </span>
          ) : null}
        </button>
      </div>
    </Positioned>
  );
});
