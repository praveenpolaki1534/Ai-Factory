import type { ReactNode } from "react";

import { FactoryMark } from "@/app/shell/FactoryMark";

/**
 * The signed-out frame (sign in, register, password reset, invitations): the form on the page's
 * own surface, and beside it, from `lg` up, the factory floor in the navigation rail's navy.
 */
export function AuthLayout({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <main className="flex flex-col px-6 py-8 sm:px-10 lg:px-16">
        <p className="flex items-center gap-2.5 font-semibold tracking-tight">
          <FactoryMark className="size-7" />
          AI Factory Platform
        </p>
        <div className="flex flex-1 items-center py-10">
          <div className="mx-auto w-full max-w-sm lg:mx-0">
            <header className="mb-7">
              <h1 className="text-3xl font-bold tracking-tight">{title}</h1>
              {subtitle ? <p className="mt-2 text-muted-foreground">{subtitle}</p> : null}
            </header>
            {children}
          </div>
        </div>
      </main>
      <aside className="relative hidden overflow-hidden bg-sidebar text-sidebar-foreground lg:flex lg:flex-col lg:justify-between lg:p-14">
        <p className="max-w-md text-[2rem] leading-[1.15] font-semibold tracking-tight text-white">
          A written brief goes in. A tested, running application comes out.
        </p>
        <FactoryLine />
        <p className="max-w-md text-sm text-sidebar-muted">
          Every stage is a team of agents you can watch at their desks, pause, and steer.
        </p>
      </aside>
    </div>
  );
}

const LINE: { name: string; who: string; state: "done" | "working" | "waiting" }[] = [
  { name: "Requirements", who: "Analyst", state: "done" },
  { name: "Architecture", who: "Architect", state: "done" },
  { name: "Build", who: "Developers", state: "working" },
  { name: "Testing", who: "QA", state: "waiting" },
  { name: "Delivery", who: "Release", state: "waiting" },
];

const TOP = { done: "#5B8DEF", working: "#2563EB", waiting: "#173560" };
const LEFT = { done: "#1D4FC4", working: "#1D4FC4", waiting: "#0d2142" };
const RIGHT = { done: "#2563EB", working: "#2563EB", waiting: "#12294a" };

/** The delivery line as floor tiles in the mark's own isometric drawing; decoration only. */
function FactoryLine() {
  const w = 46;
  const h = 26;
  const t = 12;
  return (
    <svg
      viewBox="0 0 560 330"
      className="my-10 w-full max-w-xl"
      aria-hidden="true"
      focusable="false"
    >
      {LINE.map((stage, i) => {
        const cx = 60 + i * 88;
        const cy = 50 + i * 50;
        const next = LINE[i + 1];
        return (
          <g key={stage.name}>
            {next ? (
              <line
                x1={cx + 31}
                y1={cy + 12.5 + t}
                x2={cx + 55}
                y2={cy + 26 + t}
                stroke={stage.state === "done" ? "#5B8DEF" : "#2a4a7a"}
                strokeWidth="2"
                strokeLinecap="round"
                className={stage.state === "done" && next.state === "working" ? "flow-dash" : ""}
              />
            ) : null}
            <polygon
              points={[cx - w, cy, cx, cy + h, cx, cy + h + t, cx - w, cy + t].join(" ")}
              fill={LEFT[stage.state]}
            />
            <polygon
              points={[cx + w, cy, cx, cy + h, cx, cy + h + t, cx + w, cy + t].join(" ")}
              fill={RIGHT[stage.state]}
            />
            <polygon
              points={[cx, cy - h, cx + w, cy, cx, cy + h, cx - w, cy].join(" ")}
              fill={TOP[stage.state]}
            />
            {stage.state !== "waiting" ? (
              <polygon
                points={[cx, cy - 9, cx + 16, cy, cx, cy + 9, cx - 16, cy].join(" ")}
                fill={stage.state === "working" ? "#F59E0B" : "#fff"}
              />
            ) : null}
            <text
              x={cx + 54}
              y={cy - 21}
              fill={stage.state === "waiting" ? "#6f819e" : "#fff"}
              fontSize="15"
              fontWeight="600"
            >
              {stage.name}
            </text>
            <text x={cx + 54} y={cy - 4} fill="#6f819e" fontSize="12.5">
              {stage.state === "working" ? `${stage.who} at work` : stage.who}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
