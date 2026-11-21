/**
 * The UI style's chart palette and axes for recharts, as CSS variables (signature.css and
 * style.css set them from the theme), so charts follow the theme, the style and dark mode:
 *
 *   <Bar dataKey="total" fill={CHART_COLORS[0]} radius={[6, 6, 0, 0]} />
 *   <CartesianGrid {...CHART_GRID} />  <XAxis {...CHART_AXIS} dataKey="month" />
 *   <Area dataKey="spend" stroke={CHART_COLORS[1]} fill={CHART_COLORS[1]} fillOpacity={0.2} />
 */
export const CHART_COLORS = [
  'var(--chart-1)',
  'var(--chart-2)',
  'var(--chart-3)',
  'var(--chart-4)',
  'var(--chart-5)',
  'var(--chart-6)',
] as const;

/** The colour of series `index`, cycling through the palette. */
export function chartColor(index: number): string {
  return CHART_COLORS[((index % CHART_COLORS.length) + CHART_COLORS.length) % CHART_COLORS.length];
}

export const CHART_GRID = { stroke: 'var(--chart-grid)', strokeDasharray: '3 4', vertical: false } as const;

export const CHART_AXIS = {
  stroke: 'var(--chart-grid)',
  tickLine: false,
  axisLine: false,
  tick: { fill: 'var(--chart-axis)', fontSize: 12, fontFamily: 'var(--font-label)' },
} as const;

export const CHART_TOOLTIP = {
  contentStyle: {
    background: 'var(--overlay-bg)',
    border: 'var(--overlay-border-width) solid var(--overlay-border)',
    borderRadius: 'var(--overlay-radius)',
    boxShadow: 'var(--menu-shadow)',
    color: 'var(--color-text)',
  },
  cursor: { fill: 'var(--table-row-hover)' },
} as const;
