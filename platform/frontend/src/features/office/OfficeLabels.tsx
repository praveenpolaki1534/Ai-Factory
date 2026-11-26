import { memo, useEffect, useMemo, useRef } from "react";
import { useShallow } from "zustand/react/shallow";

import { roleInfo, roleName } from "@/features/execution/roles";
import { useAgent, useExecution } from "@/features/execution/store";
import { DESKS, type Zone, ZONES, zoneCenter } from "@/features/office/layout";
import { useOfficeUi } from "@/features/office/office-ui";
import {
  doingText,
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
  // Desks whose agent is away (in the hall or the meeting room) keep a name plate so the desk
  // stays findable.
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
        // Signs sit where no name plate rises over them; the projector picks the first clear spot.
        candidates: signSpots(zone, c.x),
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

  // A study names its agents for the part they play in it (docs 18 §5).
  const runKind = useExecution((s) => s.run?.kind ?? null);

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
        <Positioned key={desk.id} id={deskKey(desk.id)} registry={registry} below>
          <span
            aria-hidden="true"
            className={cn(
              "block -translate-x-1/2 translate-y-1 rounded-sm border px-1 py-px text-[10px] whitespace-nowrap shadow-sm",
              desk.role === selected
                ? "border-accent bg-white text-slate-800 dark:bg-slate-900 dark:text-slate-100"
                : "border-slate-300 bg-white/90 text-slate-600 dark:border-slate-600 dark:bg-slate-800/90 dark:text-slate-300",
            )}
          >
            {roleName(desk.role ?? "", runKind)}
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

/**
 * Where a room's sign may go, best first. Viewed front-on, the front edge is below every name
 * plate in the room (plates rise up the screen from their robots), but a plate from the row in
 * front can rise over it; then a front corner, then the back edge.
 */
function signSpots(zone: Zone, centerX: number): [number, number, number][] {
  const front = zone.z1 - (zone.door && zone.z0 >= 0 ? 1.2 : 0.6);
  const back = zone.z0 + 0.5;
  const inset = Math.min(3, (zone.x1 - zone.x0) / 4);
  return [
    [centerX, 0, front],
    [zone.x0 + inset, 0, front],
    [zone.x1 - inset, 0, front],
    [centerX, 0, back],
    [zone.x0 + inset, 0, back],
    [zone.x1 - inset, 0, back],
  ];
}

function Positioned({
  id,
  registry,
  layer = "agent",
  top = false,
  below = false,
  children,
}: {
  id: string;
  registry: OfficeRegistry;
  layer?: "room" | "agent";
  top?: boolean;
  /** Hangs below its anchor (desk name plates) instead of rising above it. */
  below?: boolean;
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
      data-hang={below ? "below" : "above"}
      className="absolute top-0 left-0 will-change-transform"
      style={{ visibility: "hidden" }}
    >
      {children}
    </div>
  );
}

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
  const name = roleName(
    role,
    useExecution((s) => s.run?.kind ?? null),
  );
  if (!view) return null;
  const look = STATE_LOOK[view.robot];
  const badge = STATUS_BADGE_LOOK[STATUS_BADGE[view.robot]];
  const Icon = look.icon;
  const dimmed = department !== "all" && info.department !== department;
  // How much of the plate shows follows the zoom (see labelDensity); the selected agent shows all.
  // What a working agent is on ("Editing cart.py") shows at every zoom but the phone-sized one, so
  // the office always says which file each agent has open; the selected agent's shows always.
  const doing = doingText(view.label, look.active ? view.file : null);
  const detail = (selected || (showActivity && look.active)) && doing !== badge.label;
  const belowDetail = selected ? "" : HIDE_COMPACT;
  const belowFull = selected ? "" : HIDE_BELOW_FULL;
  const compact = selected ? "" : HIDE_COMPACT;
  // Only the states that need a look (working, blocked) spell out their badge; waiting, idle and
  // done agents keep the coloured icon alone, so the busy ones stand out.
  const quiet = !selected && !look.active && STATUS_BADGE[view.robot] !== "blocked";
  // Agents sitting round a hall table are close together: their chip is the status icon alone,
  // and the name opens on hover or keyboard focus (and stays for the selected agent).
  const seatedInHall = !selected && stationOf(view.placement) === "hall";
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
            title={view.file ?? undefined}
            className={cn(
              "max-w-[14rem] truncate rounded-full border border-blue-100 bg-white/95 px-2 font-mono text-[10px] leading-4 text-slate-700 shadow-sm group-data-[density=medium]/labels:max-w-[10rem] dark:border-blue-900 dark:bg-slate-900/90 dark:text-slate-200",
              belowDetail,
            )}
          >
            {doing}
          </span>
        ) : null}
        <button
          type="button"
          data-agent-button={role}
          onClick={() => {
            onSelect(role);
          }}
          aria-label={`${name}: ${view.label}${view.activity ? `. ${view.activity}` : ""}`}
          aria-pressed={selected}
          title={`${name}: ${view.label}`}
          className={cn(
            "pointer-events-auto flex items-center gap-1 rounded-md border bg-white py-0.5 pr-0.5 pl-1 text-[11px] leading-4 whitespace-nowrap text-slate-800 shadow-sm outline-none focus-visible:ring-2 focus-visible:ring-accent dark:bg-slate-900 dark:text-slate-100",
            selected
              ? "border-accent ring-2 ring-accent/30"
              : "border-slate-200 group-data-[density=compact]/labels:rounded-full group-data-[density=compact]/labels:p-0.5 dark:border-slate-700",
            quiet &&
              "bg-white/80 pr-1 text-slate-600 shadow-none dark:bg-slate-900/75 dark:text-slate-300",
            seatedInHall &&
              "group/chip rounded-full p-0.5 hover:pr-1.5 focus-visible:pr-1.5 hover:shadow-sm",
          )}
        >
          <span
            aria-hidden="true"
            className="flex size-3.5 shrink-0 items-center justify-center rounded-full"
            style={{ backgroundColor: badge.dot }}
          >
            <Icon className="size-2 text-white" />
          </span>
          <span
            className={cn(
              "font-medium",
              compact,
              seatedInHall && "hidden group-hover/chip:inline group-focus-visible/chip:inline",
            )}
          >
            {name}
          </span>
          {quiet || seatedInHall ? null : (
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
          )}
          {!seatedInHall && view.progress !== null && view.totals.total > 1 ? (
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
