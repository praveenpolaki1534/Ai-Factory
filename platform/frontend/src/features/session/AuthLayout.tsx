import type { ReactNode } from "react";

import { FactoryMark } from "@/app/shell/FactoryMark";

/**
 * The signed-out frame (sign in, register, password reset, invitations): the form on the page's
 * own surface, and beside it, from `lg` up, the production line on the navigation rail's carbon.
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
        <p className="flex items-center gap-2.5 font-display font-semibold tracking-tight">
          <FactoryMark className="size-7" />
          AI Factory Platform
        </p>
        <div className="flex flex-1 items-center py-10">
          <div className="mx-auto w-full max-w-sm lg:mx-0">
            <header className="mb-7">
              <h1 className="text-3xl font-semibold">{title}</h1>
              {subtitle ? <p className="mt-2 text-muted-foreground">{subtitle}</p> : null}
            </header>
            {children}
          </div>
        </div>
      </main>
      <aside className="relative hidden overflow-hidden bg-sidebar text-sidebar-foreground lg:flex lg:flex-col lg:justify-between lg:p-14">
        <p className="max-w-md font-display text-[2.25rem] leading-[1.1] font-medium tracking-[-0.03em] text-white">
          A written brief goes in. A tested, running application comes out.
        </p>
        <FactoryLine />
        <p className="max-w-md text-sm text-sidebar-muted">
          Five stations, each a crew of agents you can watch at their desks, pause and steer.
        </p>
      </aside>
    </div>
  );
}

const LINE: { name: string; who: string; state: "done" | "working" | "waiting" }[] = [
  { name: "Plan", who: "Analyst and researcher", state: "done" },
  { name: "Design", who: "Architect and designer", state: "done" },
  { name: "Build", who: "Developers", state: "working" },
  { name: "Verify", who: "Testers and reviewers", state: "waiting" },
  { name: "Ship", who: "Release", state: "waiting" },
];

const TOP = { done: "#8387F7", working: "#4B4FE0", waiting: "#2A2E37" };
const LEFT = { done: "#3236B8", working: "#3236B8", waiting: "#1A1C22" };
const RIGHT = { done: "#4B4FE0", working: "#4B4FE0", waiting: "#22252D" };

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
                stroke={stage.state === "done" ? "#8387F7" : "#3A3E48"}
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
                fill={stage.state === "working" ? "#FFC531" : "#fff"}
              />
            ) : null}
            <text
              x={cx + 54}
              y={cy - 21}
              fill={stage.state === "waiting" ? "#858a94" : "#fff"}
              fontSize="16"
              fontWeight="600"
              fontFamily="var(--font-display)"
            >
              {stage.name}
            </text>
            <text x={cx + 54} y={cy - 4} fill="#858a94" fontSize="12.5">
              {stage.state === "working" ? `${stage.who} at work` : stage.who}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
