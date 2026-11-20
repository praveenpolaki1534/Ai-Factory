import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { CircleAlert, CircleCheck, Inbox, Info, RotateCw, TriangleAlert } from 'lucide-react';
import type { ReactNode } from 'react';

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger';

/** A status chip: a coloured label, optionally with a dot. Colour is never the only signal. */
export function Badge({ tone = 'neutral', dot, children }: { tone?: Tone; dot?: boolean; children: ReactNode }) {
  return (
    <span className={clsx('badge', `badge-${tone}`)}>
      {dot ? <span className="badge-dot" aria-hidden /> : null}
      {children}
    </span>
  );
}

/** A busy indicator. `label` names it for screen readers; `null` when the context says it. */
export function Spinner({ size = 18, label = 'Loading' }: { size?: number; label?: string | null }) {
  return label === null ? (
    <span className="spinner" style={{ width: size, height: size }} aria-hidden />
  ) : (
    <span className="spinner" style={{ width: size, height: size }} role="status" aria-label={label} />
  );
}

export function Skeleton({ width = '100%', height = 14, className }: { width?: number | string; height?: number | string; className?: string }) {
  return <span className={clsx('skeleton', className)} style={{ width, height }} aria-hidden />;
}

/** Placeholder lines in the shape of a paragraph or a short form while it loads. */
export function SkeletonText({ lines = 3 }: { lines?: number }) {
  return (
    <span className="skeleton-lines" aria-hidden>
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} width={i === lines - 1 ? '60%' : '100%'} />
      ))}
    </span>
  );
}

/** A centred spinner with a sentence, for a section that is loading as a whole. */
export function LoadingState({ label = 'Loading' }: { label?: string }) {
  return (
    <div className="loading-state" role="status" aria-live="polite">
      <Spinner size={24} label={null} />
      <p>{label}…</p>
    </div>
  );
}

const AVATAR_COLORS = 7;

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  return ((parts[0][0] ?? '') + (parts.length > 1 ? (parts[parts.length - 1][0] ?? '') : '')).toUpperCase();
}

/** A person: initials on a colour picked from the name (tokens --avatar-1 to --avatar-7). */
export function Avatar({ name, size = 32 }: { name: string; size?: number }) {
  const hash = [...name].reduce((sum, ch) => sum + ch.charCodeAt(0), 0);
  return (
    <span
      className="avatar"
      style={{ width: size, height: size, fontSize: size * 0.4, background: `var(--avatar-${(hash % AVATAR_COLORS) + 1})` }}
      aria-hidden
    >
      {initials(name)}
    </span>
  );
}

/** Nothing to show yet: an icon, a helpful sentence and the action that fills the space. */
export function EmptyState({
  icon: Icon = Inbox,
  title,
  description,
  action,
}: {
  icon?: LucideIcon;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <span className="empty-icon">
        <Icon size={24} aria-hidden />
      </span>
      <h3>{title}</h3>
      {description ? <p>{description}</p> : null}
      {action ? <div className="empty-action">{action}</div> : null}
    </div>
  );
}

/** Something failed: what happened, in a sentence, and a way to try again. */
export function ErrorState({
  title = 'Something went wrong',
  message,
  onRetry,
}: {
  title?: ReactNode;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="error-state" role="alert">
      <span className="error-icon">
        <TriangleAlert size={24} aria-hidden />
      </span>
      <h3>{title}</h3>
      <p>{message}</p>
      {onRetry ? (
        // The kit's own button markup: Button imports this file for its spinner.
        <button type="button" className="btn btn-secondary btn-sm error-action" onClick={onRetry}>
          <RotateCw size={14} aria-hidden />
          Try again
        </button>
      ) : null}
    </div>
  );
}

const ALERT_ICONS: Record<Exclude<Tone, 'neutral'>, LucideIcon> = {
  info: Info,
  success: CircleCheck,
  warning: TriangleAlert,
  danger: CircleAlert,
};

/**
 * A message inside the page: a form's error from the server, a warning above a table.
 * Errors and warnings are announced (role="alert"); the rest are polite status messages.
 */
export function Alert({
  tone = 'info',
  title,
  children,
}: {
  tone?: Exclude<Tone, 'neutral'>;
  title?: ReactNode;
  children?: ReactNode;
}) {
  const Icon = ALERT_ICONS[tone];
  return (
    <div className={clsx('alert', `alert-${tone}`)} role={tone === 'danger' || tone === 'warning' ? 'alert' : 'status'}>
      <Icon className="alert-icon" size={18} aria-hidden />
      <div className="alert-body">
        {title ? <p className="alert-title">{title}</p> : null}
        {children ? <div>{children}</div> : null}
      </div>
    </div>
  );
}
