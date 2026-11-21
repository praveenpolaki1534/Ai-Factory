import { Check } from 'lucide-react';
import { useEffect, useRef, type CSSProperties, type ReactNode } from 'react';

import { APP_LOGO, APP_NAME } from '@/app/config';

import { AppPreview } from './AppPreview';
import { authDesign } from './design';
import { Illustration } from './illustrations';
import type { AuthDesign, AuthLayoutKind } from './types';

const PREVIEW: ReadonlySet<AuthLayoutKind> = new Set(['collage', 'bento']);
const LONGEST_WORD = Math.max(4, ...APP_NAME.split(/\s+/).map((word) => word.length));

/**
 * Pointer parallax for the layered layouts: --px / --py in [-1, 1] on the page, which the
 * collage's layers read at their own depth. Off for reduced motion and touch-only screens.
 */
function useParallax(enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!enabled || !node || !window.matchMedia) return undefined;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return undefined;
    if (!window.matchMedia('(hover: hover)').matches) return undefined;
    let frame = 0;
    const move = (event: PointerEvent) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const box = node.getBoundingClientRect();
        node.style.setProperty('--px', (((event.clientX - box.left) / box.width) * 2 - 1).toFixed(3));
        node.style.setProperty('--py', (((event.clientY - box.top) / box.height) * 2 - 1).toFixed(3));
      });
    };
    node.addEventListener('pointermove', move);
    return () => {
      cancelAnimationFrame(frame);
      node.removeEventListener('pointermove', move);
    };
  }, [enabled]);
  return ref;
}

function mark(layout: AuthLayoutKind, index: number): ReactNode {
  if (layout === 'editorial' || layout === 'minimal') return String(index + 1).padStart(2, '0');
  return <Check size={14} aria-hidden />;
}

/**
 * The sign-in pages' frame: the app's brand, headline, illustration, value points and (in the
 * layered layouts) a preview of its screens around the form, arranged by the UI style's layout
 * (src/auth/brand.ts). The form always sits in the upper half of the screen, clear of the
 * platform's preview controls in the bottom right corner.
 */
export function AuthLayout({
  title,
  subtitle,
  children,
  design,
}: {
  title: string;
  subtitle: string;
  children: ReactNode;
  /** The page's design; the platform's (brand.ts) by default. */
  design?: AuthDesign;
}) {
  const { layout, motif, headline, points, modules } = design ?? authDesign();
  const ref = useParallax(layout === 'collage');
  return (
    <div className="auth" data-layout={layout} data-motif={motif} ref={ref}>
      <div className="auth-backdrop" aria-hidden />
      <header className="auth-brandbar">
        <img className="brand-logo" src={APP_LOGO} alt="" />
        <span className="auth-brandname">{APP_NAME}</span>
      </header>
      {layout === 'poster' ? (
        // The name as large as its longest word fits: a word is never split across lines.
        <p className="auth-display" aria-hidden style={{ '--word-chars': LONGEST_WORD } as CSSProperties}>
          {APP_NAME}
        </p>
      ) : null}
      <div className="auth-intro">
        <p className="auth-headline">{headline}</p>
      </div>
      <figure className="auth-art" aria-hidden>
        <Illustration motif={motif} />
        {layout === 'editorial' ? <figcaption>Fig. 1 — {APP_NAME}</figcaption> : null}
      </figure>
      {points.length > 0 ? (
        <ul className="auth-points" aria-label={`What ${APP_NAME} does`}>
          {points.map((point, index) => (
            <li key={point.title} className="auth-point">
              <span className="auth-point-mark" aria-hidden>
                {mark(layout, index)}
              </span>
              <span className="auth-point-text">
                <strong>{point.title}</strong>
                {point.detail ? <span>{point.detail}</span> : null}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {PREVIEW.has(layout) ? <AppPreview modules={modules} variant={layout === 'collage' ? 'collage' : 'tile'} /> : null}
      <main className="auth-main">
        <div className="auth-card">
          <div className="auth-head">
            <h1>{title}</h1>
            <p className="auth-subtitle">{subtitle}</p>
          </div>
          {children}
        </div>
      </main>
      <footer className="auth-foot">
        © {new Date().getFullYear()} {APP_NAME}
      </footer>
    </div>
  );
}
