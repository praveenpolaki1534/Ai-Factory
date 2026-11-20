import { cloneElement, useEffect, useId, useRef, useState, type CSSProperties, type ReactElement, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

const GAP = 6;
const EDGE = 8;

type Anchor = ReactElement<{ 'aria-describedby'?: string }>;

/**
 * Short help for a focusable element (an icon button, a truncated value): shown on hover and on
 * keyboard focus, hidden with Escape, read by screen readers as the element's description.
 * Never the only place important information lives.
 */
export function Tooltip({ content, children }: { content: ReactNode; children: Anchor }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [style, setStyle] = useState<CSSProperties>({});
  const anchor = useRef<HTMLSpanElement>(null);
  const tip = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const box = anchor.current?.getBoundingClientRect();
    const width = tip.current?.offsetWidth ?? 0;
    const height = tip.current?.offsetHeight ?? 0;
    if (box) {
      const above = box.top - GAP - height >= EDGE;
      setStyle({
        top: above ? box.top - GAP - height : box.bottom + GAP,
        left: Math.max(EDGE, Math.min(box.left + box.width / 2 - width / 2, window.innerWidth - width - EDGE)),
      });
    }
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && setOpen(false);
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open]);

  const show = () => setOpen(true);
  const hide = () => setOpen(false);
  return (
    <>
      <span ref={anchor} className="tooltip-anchor" onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}>
        {cloneElement(children, { 'aria-describedby': id })}
      </span>
      {createPortal(
        <div ref={tip} id={id} role="tooltip" className="tooltip" hidden={!open} style={style}>
          {content}
        </div>,
        document.body,
      )}
    </>
  );
}
