/**
 * AI Factory mark: an isometric floor tile with three workstations, the office seen from above;
 * the centre desk carries the work light (an agent at work).
 */
export function FactoryMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true" focusable="false">
      <path d="M16 3 29 10.5v11L16 29 3 21.5v-11Z" fill="#4B4FE0" />
      <path d="M16 3 29 10.5 16 18 3 10.5Z" fill="#8387F7" />
      <path d="M16 18v11L3 21.5v-11Z" fill="#3236B8" />
      <path d="m9.5 9.2 3 1.7-3 1.8-3-1.8Z" fill="#fff" />
      <path d="m16 5.5 3 1.7-3 1.8-3-1.8Z" fill="#fff" opacity=".85" />
      <path d="m22.5 9.2 3 1.7-3 1.8-3-1.8Z" fill="#fff" opacity=".7" />
      <path d="m16 12.9 3 1.8-3 1.7-3-1.7Z" fill="#FFC531" />
    </svg>
  );
}
