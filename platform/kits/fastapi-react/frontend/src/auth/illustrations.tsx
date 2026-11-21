import type { ReactNode } from 'react';

import type { Motif } from './types';

/*
 * The sign-in page's illustration: a small scene for the product's domain, drawn from simple
 * shapes. Shapes carry paint roles, never colours: .ill-a (the brand colour), .ill-b (the
 * accent), .ill-soft (a tint), .ill-paper (surfaces), .ill-ink (text) and .ill-line (strokes),
 * so the theme colours it and the UI style decides how it is drawn (outlined, flat, puffy,
 * translucent...) through the --ill-* tokens of signature.css and style.css.
 */

const BLOB = 'M118 12c46-2 88 24 100 64 12 42-10 88-54 106-44 17-102 8-128-30C10 116 22 62 58 36c18-14 38-22 60-24z';
const SPARK = 'M0-9l2.6 6.4L9 0 2.6 2.6 0 9-2.6 2.6-9 0-2.6-2.6z';

function Spark({ x, y, scale = 1, className = 'ill-b' }: { x: number; y: number; scale?: number; className?: string }) {
  return <path className={className} d={SPARK} transform={`translate(${x} ${y}) scale(${scale})`} />;
}

const SCENES: Record<Motif, ReactNode> = {
  finance: (
    <>
      <rect className="ill-paper" x="34" y="52" width="128" height="104" rx="12" />
      <rect className="ill-soft" x="50" y="70" width="44" height="8" rx="4" />
      <rect className="ill-b" x="54" y="122" width="14" height="22" rx="3" />
      <rect className="ill-a" x="76" y="108" width="14" height="36" rx="3" />
      <rect className="ill-b" x="98" y="114" width="14" height="30" rx="3" />
      <rect className="ill-a" x="120" y="92" width="14" height="52" rx="3" />
      <path className="ill-line" d="M54 104l26-12 20 8 34-28" />
      <circle className="ill-b" cx="138" cy="70" r="6" />
      {[150, 136, 122].map((y) => (
        <g key={y}>
          <rect className="ill-a" x="156" y={y} width="56" height="14" />
          <ellipse className="ill-a" cx="184" cy={y + 14} rx="28" ry="8" />
          <ellipse className="ill-b" cx="184" cy={y} rx="28" ry="8" />
        </g>
      ))}
      <ellipse className="ill-hi" cx="178" cy="120" rx="10" ry="2.5" />
      <Spark x={206} y={92} />
    </>
  ),
  calendar: (
    <>
      <rect className="ill-paper" x="36" y="46" width="132" height="122" rx="14" />
      <path className="ill-a" d="M36 60a14 14 0 0 1 14-14h104a14 14 0 0 1 14 14v18H36z" />
      <rect className="ill-ink" x="64" y="34" width="9" height="24" rx="4.5" />
      <rect className="ill-ink" x="131" y="34" width="9" height="24" rx="4.5" />
      {[0, 1, 2, 3].map((col) =>
        [0, 1, 2].map((row) => (
          <rect
            key={`${col}-${row}`}
            className={col === 2 && row === 1 ? 'ill-b' : 'ill-soft'}
            x={50 + col * 27}
            y={90 + row * 24}
            width="19"
            height="16"
            rx="4"
          />
        )),
      )}
      <circle className="ill-b" cx="178" cy="150" r="36" />
      <circle className="ill-paper" cx="178" cy="150" r="27" />
      <path className="ill-line" d="M178 150v-16M178 150l12 8" />
      <circle className="ill-ink" cx="178" cy="150" r="3.5" />
      <Spark x={204} y={60} />
    </>
  ),
  health: (
    <>
      <rect className="ill-paper" x="52" y="42" width="108" height="136" rx="14" />
      <rect className="ill-a" x="82" y="32" width="48" height="20" rx="7" />
      <rect className="ill-b" x="98" y="68" width="16" height="48" rx="4" />
      <rect className="ill-b" x="82" y="84" width="48" height="16" rx="4" />
      <rect className="ill-soft" x="72" y="132" width="68" height="7" rx="3.5" />
      <rect className="ill-soft" x="72" y="148" width="46" height="7" rx="3.5" />
      <path className="ill-line" d="M128 160h16l9-24 11 42 9-26h25" />
      <path className="ill-a" d="M192 64c-6-11-24-9-24 4 0 11 24 25 24 25s24-14 24-25c0-13-18-15-24-4z" />
      <Spark x={34} y={64} />
    </>
  ),
  cafe: (
    <>
      <ellipse className="ill-b" cx="112" cy="166" rx="72" ry="13" />
      <path className="ill-paper" d="M60 94h104v30c0 27-23 46-52 46s-52-19-52-46z" />
      <path className="ill-line" d="M164 106c26 0 26 34 0 34" />
      <ellipse className="ill-a" cx="112" cy="94" rx="52" ry="9" />
      <rect className="ill-soft" x="74" y="118" width="76" height="9" rx="4.5" />
      <path className="ill-line" d="M92 78c-9-11 9-17 0-30M112 74c-9-11 9-17 0-30M132 78c-9-11 9-17 0-30" />
      <ellipse className="ill-a" cx="194" cy="70" rx="13" ry="18" transform="rotate(30 194 70)" />
      <path className="ill-line" d="M186 58c9 8 6 18 15 25" />
      <Spark x={44} y={56} />
    </>
  ),
  events: (
    <>
      <g transform="rotate(-8 120 110)">
        <path className="ill-a" d="M36 70h168v22a13 13 0 0 0 0 26v22H36v-22a13 13 0 0 0 0-26z" />
        <path className="ill-cut" d="M154 76v58" />
        <rect className="ill-paper" x="56" y="90" width="76" height="9" rx="4.5" />
        <rect className="ill-paper" x="56" y="106" width="50" height="9" rx="4.5" />
        <path className="ill-b" d="M180 92l4.5 9.5 10.5 1.5-7.5 7.3 1.8 10.5-9.3-5-9.3 5 1.8-10.5-7.5-7.3 10.5-1.5z" />
      </g>
      <rect className="ill-b" x="54" y="36" width="10" height="10" rx="2" transform="rotate(20 59 41)" />
      <circle className="ill-a" cx="190" cy="44" r="6" />
      <rect className="ill-b" x="176" y="162" width="12" height="6" rx="3" transform="rotate(-24 182 165)" />
      <circle className="ill-b" cx="48" cy="164" r="5" />
      <Spark x={110} y={40} />
    </>
  ),
  books: (
    <>
      <rect className="ill-a" x="44" y="146" width="116" height="22" rx="4" />
      <rect className="ill-b" x="52" y="124" width="100" height="22" rx="4" />
      <rect className="ill-paper" x="48" y="102" width="108" height="22" rx="4" />
      <rect className="ill-soft" x="60" y="110" width="40" height="6" rx="3" />
      <path className="ill-paper" d="M120 86c-20-13-44-15-64-8V32c20-7 44-5 64 8z" />
      <path className="ill-paper" d="M120 86c20-13 44-15 64-8V32c-20-7-44-5-64 8z" />
      <path className="ill-line" d="M120 40v46" />
      <rect className="ill-soft" x="70" y="46" width="36" height="5" rx="2.5" />
      <rect className="ill-soft" x="70" y="58" width="28" height="5" rx="2.5" />
      <rect className="ill-soft" x="134" y="46" width="36" height="5" rx="2.5" />
      <path className="ill-b" d="M158 30v30l7-6 7 6V30z" />
      <Spark x={200} y={128} />
    </>
  ),
  learning: (
    <>
      <rect className="ill-paper" x="58" y="138" width="124" height="34" rx="7" />
      <rect className="ill-soft" x="70" y="150" width="64" height="6" rx="3" />
      <path className="ill-b" d="M80 96v26c0 13 80 13 80 0V96l-40 18z" />
      <path className="ill-a" d="M120 42l80 34-80 34-80-34z" />
      <path className="ill-line" d="M190 80v34" />
      <circle className="ill-b" cx="190" cy="120" r="7" />
      <Spark x={44} y={124} />
    </>
  ),
  commerce: (
    <>
      <path className="ill-line" d="M82 86V68a26 26 0 0 1 52 0v18" />
      <path className="ill-a" d="M52 80h112l-9 94H61z" />
      <rect className="ill-hi" x="70" y="96" width="40" height="7" rx="3.5" />
      <g transform="rotate(18 178 112)">
        <path className="ill-b" d="M150 90h42l15 24-15 24h-42z" />
        <circle className="ill-paper" cx="194" cy="114" r="5" />
      </g>
      <rect className="ill-paper" x="150" y="150" width="46" height="30" rx="5" />
      <rect className="ill-soft" x="150" y="150" width="46" height="9" rx="4" />
      <Spark x={44} y={58} />
    </>
  ),
  logistics: (
    <>
      <path className="ill-line ill-dash" d="M30 168c44-8 40-62 92-62s60-54 94-62" />
      <rect className="ill-b" x="54" y="110" width="76" height="60" rx="5" />
      <rect className="ill-a" x="84" y="110" width="16" height="60" />
      <rect className="ill-paper" x="64" y="150" width="14" height="10" rx="2" />
      <path className="ill-a" d="M188 34c-15 0-26 11-26 26 0 19 26 42 26 42s26-23 26-42c0-15-11-26-26-26z" />
      <circle className="ill-paper" cx="188" cy="60" r="9" />
      <Spark x={46} y={60} />
    </>
  ),
  fitness: (
    <>
      <circle className="ill-paper" cx="120" cy="92" r="62" />
      <path className="ill-line" d="M66 94h24l9-22 13 44 11-30 7 8h46" />
      <g transform="rotate(-18 120 166)">
        <rect className="ill-ink" x="76" y="162" width="88" height="7" rx="3.5" />
        <rect className="ill-a" x="60" y="148" width="16" height="36" rx="5" />
        <rect className="ill-b" x="48" y="154" width="12" height="24" rx="4" />
        <rect className="ill-a" x="164" y="148" width="16" height="36" rx="5" />
        <rect className="ill-b" x="180" y="154" width="12" height="24" rx="4" />
      </g>
      <Spark x={202} y={42} />
    </>
  ),
  travel: (
    <>
      <path className="ill-line ill-dash" d="M36 74c22-26 66-36 106-20" />
      <path className="ill-paper" d="M150 48l52-16 8 7-36 27 4 22-7 4-13-17-17 5-5-6z" />
      <path className="ill-line" d="M106 86V70h36v16" />
      <rect className="ill-a" x="70" y="86" width="104" height="80" rx="12" />
      <rect className="ill-b" x="92" y="86" width="12" height="80" />
      <rect className="ill-b" x="140" y="86" width="12" height="80" />
      <circle className="ill-ink" cx="88" cy="172" r="6" />
      <circle className="ill-ink" cx="156" cy="172" r="6" />
      <Spark x={44} y={140} />
    </>
  ),
  property: (
    <>
      <path className="ill-paper" d="M58 106l62-50 62 50v66H58z" />
      <path className="ill-a" d="M44 110l76-62 76 62-11 11-65-53-65 53z" />
      <rect className="ill-b" x="106" y="128" width="28" height="44" rx="4" />
      <rect className="ill-soft" x="72" y="122" width="22" height="20" rx="3" />
      <rect className="ill-soft" x="146" y="122" width="22" height="20" rx="3" />
      <g transform="rotate(-28 196 156)">
        <circle className="ill-b" cx="196" cy="156" r="15" />
        <circle className="ill-paper" cx="196" cy="156" r="5.5" />
        <rect className="ill-b" x="209" y="152" width="30" height="8" rx="2" />
      </g>
      <Spark x={196} y={48} />
    </>
  ),
  people: (
    <>
      <circle className="ill-b" cx="68" cy="102" r="16" />
      <path className="ill-b" d="M38 164c0-22 13-36 30-36s30 14 30 36z" />
      <circle className="ill-b" cx="172" cy="102" r="16" />
      <path className="ill-b" d="M142 164c0-22 13-36 30-36s30 14 30 36z" />
      <circle className="ill-a" cx="120" cy="88" r="24" />
      <path className="ill-a" d="M78 170c0-28 19-46 42-46s42 18 42 46z" />
      <path className="ill-paper" d="M156 26h52a10 10 0 0 1 10 10v26a10 10 0 0 1-10 10h-30l-14 12V72h-8a10 10 0 0 1-10-10V36a10 10 0 0 1 10-10z" />
      <circle className="ill-a" cx="168" cy="49" r="4" />
      <circle className="ill-a" cx="182" cy="49" r="4" />
      <circle className="ill-a" cx="196" cy="49" r="4" />
      <Spark x={40} y={50} />
    </>
  ),
  tasks: (
    <>
      <rect className="ill-paper" x="34" y="44" width="164" height="124" rx="14" />
      {[48, 100, 152].map((x) => (
        <rect key={x} className="ill-soft" x={x} y="60" width="40" height="94" rx="7" />
      ))}
      <rect className="ill-a" x="54" y="68" width="28" height="18" rx="4" />
      <rect className="ill-b" x="54" y="92" width="28" height="14" rx="4" />
      <rect className="ill-a" x="106" y="68" width="28" height="24" rx="4" />
      <rect className="ill-b" x="158" y="68" width="28" height="14" rx="4" />
      <rect className="ill-a" x="158" y="88" width="28" height="18" rx="4" />
      <circle className="ill-b" cx="196" cy="48" r="20" />
      <path className="ill-cut ill-thick" d="M187 48l7 7 11-13" />
      <Spark x={30} y={166} />
    </>
  ),
  generic: (
    <>
      <circle className="ill-a" cx="96" cy="96" r="46" />
      <rect className="ill-b" x="110" y="84" width="84" height="84" rx="20" />
      <path className="ill-paper" d="M58 168l40-68 40 68z" />
      <circle className="ill-paper" cx="176" cy="58" r="14" />
      <Spark x={60} y={46} scale={1.3} />
      <Spark x={204} y={140} />
    </>
  ),
};

export const MOTIFS = Object.keys(SCENES) as Motif[];

/** The product's illustration; a generic composition for an unknown motif. */
export function Illustration({ motif }: { motif: Motif }) {
  return (
    <svg className="ill" viewBox="0 0 240 200" role="presentation" focusable="false" data-motif={motif}>
      <path className="ill-soft ill-ground" d={BLOB} />
      {SCENES[motif] ?? SCENES.generic}
    </svg>
  );
}
