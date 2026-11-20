import { CheckCircle2, Clock, Users } from "lucide-react";
import { type ReactNode, useLayoutEffect, useRef, useState } from "react";

import { initials, type Mode } from "@/features/brand/palette";
import type { StylePreviews, ThemeInfo } from "@/features/brand/queries";
import { themeVars } from "@/features/brand/style-vars";

/**
 * Miniatures of the generated application in a UI style: a dashboard with stat cards, a board
 * and a form, built from the starter kit's own class names (`.card`, `.stat-card`, `.btn`,
 * `.input`, `.badge`) and drawn with the CSS the platform serves (`GET .../brand/styles`): the
 * kit's components and the style's layer, scoped, exactly as the application gets them. The
 * colours are the theme's, set as the kit's tokens on the preview. They are pictures: hidden
 * from assistive technology, nothing in them is focusable.
 */

/** The width the samples are laid out at, as in the application; they are scaled to fit. */
const CANVAS = 640;

/** The previews' stylesheet: the kit's components, then every style's layer. Render it once. */
export function StyleSheets({ previews }: { previews: StylePreviews }) {
  const css = [previews.base_css, ...previews.styles.map((s) => s.css)].join("\n");
  return <style data-testid="ui-style-css">{css}</style>;
}

/** Lays its content out at `width` px and scales it down (or up) to its own width. */
function Scaled({ width, children }: { width: number; children: ReactNode }) {
  const outer = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ scale: 0.45, height: 0 });
  useLayoutEffect(() => {
    const frame = outer.current;
    const content = inner.current;
    if (!frame || !content) return;
    const measure = () => {
      const scale = frame.clientWidth > 0 ? frame.clientWidth / width : 0.45;
      setBox({ scale, height: content.offsetHeight * scale });
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(frame);
    observer.observe(content);
    return () => {
      observer.disconnect();
    };
  }, [width]);
  return (
    <div
      ref={outer}
      style={{ position: "relative", overflow: "hidden", height: box.height || undefined }}
    >
      <div
        ref={inner}
        style={{ width, transform: `scale(${String(box.scale)})`, transformOrigin: "top left" }}
      >
        {children}
      </div>
    </div>
  );
}

const STATS = [
  ["Active members", "1,284", "+12% this month", "primary", Users],
  ["Tasks done", "87%", "+4% this week", "success", CheckCircle2],
  ["Due soon", "6", "2 overdue", "warning", Clock],
] as const;

const COLUMNS = [
  ["To do", "var(--color-info)", [["Plan the launch", "warning", "High"], ["Draft the FAQ", "neutral", "Low"]]],
  ["In progress", "var(--color-warning)", [["Design review", "info", "Medium"]]],
  ["Done", "var(--color-success)", [["Sign-up flow", "success", "Shipped"]]],
] as const; // prettier-ignore

function Dashboard({ bento }: { bento: boolean }) {
  return (
    <>
      <div className="page-header" style={{ marginBottom: 14 }}>
        <div>
          <h1 style={{ fontSize: 22 }}>Good morning, Ana</h1>
          <p className="page-description">Here is what needs you today.</p>
        </div>
        <div className="page-actions">
          <span className="btn btn-primary">New project</span>
        </div>
      </div>
      <div
        className={bento ? "bento-grid" : "grid grid-stats"}
        style={{
          gridTemplateColumns: bento ? undefined : "repeat(3, minmax(0, 1fr))",
          gridAutoRows: bento ? "minmax(96px, auto)" : undefined,
          marginBottom: 14,
        }}
      >
        {STATS.map(([label, value, hint, tone, Icon], index) => (
          <div
            key={label}
            className={`stat-card${bento && index === 0 ? " bento-wide" : ""}`}
            style={bento ? { minHeight: 96 } : undefined}
          >
            <span className={`stat-icon stat-icon-${tone}`}>
              <Icon size={20} aria-hidden="true" />
            </span>
            <span style={{ display: "grid" }}>
              <span className="stat-label">{label}</span>
              <span className="stat-value">{value}</span>
              <span className="stat-hint">{hint}</span>
            </span>
          </div>
        ))}
      </div>
    </>
  );
}

function Board() {
  return (
    <div className="card" style={{ margin: 0 }}>
      <div className="card-header" style={{ padding: "10px 14px" }}>
        <h3 className="card-title">Board</h3>
      </div>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(3, minmax(0, 1fr))",
          gap: 8,
          padding: 10,
        }}
      >
        {COLUMNS.map(([name, dot, cards]) => (
          <div key={name} style={{ display: "grid", gap: 6, alignContent: "start" }}>
            <span style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              <span style={{ width: 8, height: 8, borderRadius: "50%", background: dot }} />
              <strong style={{ fontWeight: 650 }}>{name}</strong>
              <span className="badge badge-neutral" style={{ padding: "0 7px" }}>
                {cards.length}
              </span>
            </span>
            <div
              style={{
                display: "grid",
                gap: 6,
                padding: 6,
                borderRadius: "var(--radius)",
                background: "color-mix(in srgb, var(--color-surface-2) 70%, transparent)",
                minHeight: 92,
                alignContent: "start",
              }}
            >
              {cards.map(([title, tone, label]) => (
                <div key={title} className="card" style={{ margin: 0, padding: "8px 9px" }}>
                  <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>{title}</div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <span
                      className="avatar"
                      style={{
                        width: 20,
                        height: 20,
                        fontSize: 9,
                        background: "var(--color-primary)",
                        color: "var(--color-on-primary)",
                      }}
                    >
                      AK
                    </span>
                    <span className={`badge badge-${tone}`} style={{ fontSize: 10.5 }}>
                      {label}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function TaskForm() {
  const field = (label: string, value: string, select = false) => (
    <div className="field" style={{ gap: 4 }}>
      <span className="field-label" style={{ fontSize: 12.5 }}>
        {label}
      </span>
      <span
        className={`input${select ? " select" : ""}`}
        style={{ display: "flex", alignItems: "center", height: 32, fontSize: 13 }}
      >
        {value}
      </span>
    </div>
  );
  return (
    <div className="card" style={{ margin: 0 }}>
      <div className="card-header" style={{ padding: "10px 14px" }}>
        <div>
          <h3 className="card-title">New task</h3>
          <p className="card-description" style={{ fontSize: 12 }}>
            Add it to the board.
          </p>
        </div>
      </div>
      <div className="card-body form" style={{ padding: 14, gap: 10 }}>
        {field("Title", "Design review")}
        {field("Priority", "Medium", true)}
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
          <span className="btn btn-secondary btn-sm">Cancel</span>
          <span className="btn btn-primary btn-sm">Create task</span>
        </div>
      </div>
    </div>
  );
}

/** The screens the Look and feel stage can show inside the application's shell. */
export type StageScreen = "dashboard" | "board" | "form";

/** The width the stage lays the application out at: a laptop's content area, scaled to fit. */
const STAGE = 900;

const STAGE_NAV: readonly (readonly [StageScreen | null, string])[] = [
  ["dashboard", "Dashboard"],
  ["board", "Board"],
  ["form", "New task"],
  [null, "People"],
  [null, "Settings"],
];

function PageTitle({ title, description }: { title: string; description: string }) {
  return (
    <div className="page-header" style={{ marginBottom: 14 }}>
      <div>
        <h1 style={{ fontSize: 22 }}>{title}</h1>
        <p className="page-description">{description}</p>
      </div>
    </div>
  );
}

interface StageProps {
  styleKey: string;
  theme: ThemeInfo;
  mode: Mode;
  screen: StageScreen;
  appName: string;
  /** The logo to show in the sidebar; the monogram is drawn from the theme when null. */
  logoUrl: string | null;
}

/**
 * One screen of the application inside its shell (the sidebar with the name and logo), in a
 * theme and a UI style, drawn with the same scoped CSS as the samples. The Look and feel page's
 * stage: every choice on the page shows here at once. A picture, hidden from assistive
 * technology.
 */
export function StyleStage({ styleKey, theme, mode, screen, appName, logoUrl }: StageProps) {
  return (
    <div aria-hidden="true" data-testid="look-stage-canvas" data-style={styleKey}>
      <Scaled width={STAGE}>
        <div className="ui-style-tokens" data-theme={mode}>
          <div style={themeVars(theme, mode)}>
            <div
              className="ui-style-preview"
              data-style={styleKey}
              data-theme={mode}
              style={{
                display: "grid",
                gridTemplateColumns: "188px minmax(0, 1fr)",
                minHeight: 470,
                lineHeight: 1.45,
              }}
            >
              <div
                style={{
                  background: "var(--sidebar-bg)",
                  borderRight: "1px solid var(--sidebar-border)",
                  padding: "16px 12px",
                  display: "grid",
                  alignContent: "start",
                  gap: 3,
                }}
              >
                <div
                  style={{ display: "flex", alignItems: "center", gap: 9, padding: "2px 6px 16px" }}
                >
                  {logoUrl ? (
                    <img
                      src={logoUrl}
                      alt=""
                      style={{ width: 28, height: 28, borderRadius: 7, objectFit: "contain" }}
                    />
                  ) : (
                    <span
                      style={{
                        width: 28,
                        height: 28,
                        borderRadius: 7,
                        display: "grid",
                        placeItems: "center",
                        background: "var(--gradient-brand)",
                        color: "var(--color-on-primary)",
                        fontSize: 11.5,
                        fontWeight: 700,
                      }}
                    >
                      {initials(appName)}
                    </span>
                  )}
                  <span
                    style={{
                      color: "var(--sidebar-text-strong)",
                      fontFamily: "var(--font-heading)",
                      fontSize: 14,
                      fontWeight: 650,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {appName}
                  </span>
                </div>
                {STAGE_NAV.map(([key, label]) => {
                  const active = key === screen;
                  return (
                    <span
                      key={label}
                      style={{
                        padding: "7px 10px",
                        borderRadius: "var(--radius-sm)",
                        fontSize: 13,
                        fontWeight: active ? 600 : 500,
                        color: active ? "var(--sidebar-active-text)" : "var(--sidebar-text)",
                        background: active ? "var(--sidebar-active-bg)" : "transparent",
                      }}
                    >
                      {label}
                    </span>
                  );
                })}
              </div>
              <div style={{ padding: 22, minWidth: 0 }}>
                {screen === "dashboard" ? (
                  <>
                    <Dashboard bento={styleKey === "bento"} />
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "minmax(0, 1.4fr) minmax(0, 1fr)",
                        gap: 12,
                        alignItems: "start",
                      }}
                    >
                      <Board />
                      <TaskForm />
                    </div>
                  </>
                ) : screen === "board" ? (
                  <>
                    <PageTitle title="Board" description="Every task, by where it stands." />
                    <Board />
                  </>
                ) : (
                  <>
                    <PageTitle title="Tasks" description="Write it down and give it an owner." />
                    <div style={{ maxWidth: 440 }}>
                      <TaskForm />
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      </Scaled>
    </div>
  );
}

/**
 * A style's material in a thumbnail: a small card with a field and a button, which is where the
 * styles differ most (surface, depth, border, corners). For compact lists.
 */
export function MaterialSwatch({ styleKey, theme, mode, className }: SampleProps) {
  return (
    <div
      aria-hidden="true"
      data-testid={`style-swatch-${styleKey}`}
      className={className ?? "w-24 shrink-0 overflow-hidden rounded-md border border-border"}
    >
      <Scaled width={232}>
        <div className="ui-style-tokens" data-theme={mode}>
          <div style={themeVars(theme, mode)}>
            <div
              className="ui-style-preview"
              data-style={styleKey}
              data-theme={mode}
              style={{ padding: 14, lineHeight: 1.4 }}
            >
              <div className="card" style={{ margin: 0, padding: 12, display: "grid", gap: 8 }}>
                <span style={{ fontSize: 13, fontWeight: 650 }}>Design review</span>
                <span
                  className="input"
                  style={{ display: "flex", alignItems: "center", height: 28, fontSize: 12 }}
                >
                  Medium
                </span>
                <span style={{ display: "flex", justifyContent: "flex-end" }}>
                  <span className="btn btn-primary btn-sm">Save</span>
                </span>
              </div>
            </div>
          </div>
        </div>
      </Scaled>
    </div>
  );
}

interface SampleProps {
  styleKey: string;
  theme: ThemeInfo;
  mode: Mode;
  className?: string | undefined;
}

/** The three sample screens in a style, the theme's colours, light or dark. */
export function StyleSample({ styleKey, theme, mode, className }: SampleProps) {
  return (
    <div aria-hidden="true" className={className} data-testid={`style-sample-${styleKey}`}>
      <Scaled width={CANVAS}>
        <div className="ui-style-tokens" data-theme={mode}>
          <div style={themeVars(theme, mode)}>
            <div
              className="ui-style-preview"
              data-style={styleKey}
              data-theme={mode}
              style={{ padding: 18, lineHeight: 1.45 }}
            >
              <Dashboard bento={styleKey === "bento"} />
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "minmax(0, 1.4fr) minmax(0, 1fr)",
                  gap: 12,
                  alignItems: "start",
                }}
              >
                <Board />
                <TaskForm />
              </div>
            </div>
          </div>
        </div>
      </Scaled>
    </div>
  );
}
