import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { CircleAlert, CircleCheck, Inbox, Info, RotateCw, TriangleAlert } from 'lucide-react';
import { useState, type ReactNode } from 'react';

export type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'primary';

export interface BadgeProps {
  tone?: Tone;
  /** soft (tinted, the default), solid (filled, for counts and strong states) or outline. */
  variant?: 'soft' | 'solid' | 'outline';
  size?: 'sm' | 'md';
  dot?: boolean;
  icon?: LucideIcon;
  className?: string;
  children: ReactNode;
}

/** A status chip: a coloured label, optionally with a dot or an icon. Colour is never the only signal. */
export function Badge({ tone = 'neutral', variant = 'soft', size = 'md', dot, icon: Icon, className, children }: BadgeProps) {
  return (
    <span className={clsx('badge', `badge-${tone}`, variant !== 'soft' && `badge-${variant}`, size === 'sm' && 'badge-sm', className)}>
      {dot ? <span className="badge-dot" aria-hidden /> : null}
      {Icon ? <Icon size={size === 'sm' ? 12 : 14} aria-hidden /> : null}
      {children}
    </span>
  );
}

/**
 * The state of a record in a list or a header: a dot and the state's name ("Paid", "Overdue").
 * `pulse` for a state that is in progress right now ("Running", "Live").
 */
export function StatusPill({ tone = 'neutral', pulse, children }: { tone?: Tone; pulse?: boolean; children: ReactNode }) {
  return (
    <span className={clsx('badge', 'status-pill', `badge-${tone}`, pulse && 'status-pill-pulse')}>
      <span className="badge-dot" aria-hidden />
      {children}
    </span>
  );
}

export interface ProgressProps {
  /** Done so far, out of `max` (100). Leave out for work of unknown length. */
  value?: number;
  max?: number;
  /** Names the bar for screen readers ("Uploading invoice.pdf"). */
  label: string;
  /** Shows the percentage (or `valueText`) beside the label above the bar. */
  showValue?: boolean;
  valueText?: string;
  tone?: 'primary' | 'success' | 'warning' | 'danger';
  size?: 'sm' | 'md';
  className?: string;
}

/** How far along a task is: an upload, an import, a profile's completeness. */
export function Progress({ value, max = 100, label, showValue, valueText, tone = 'primary', size = 'md', className }: ProgressProps) {
  const known = value !== undefined && Number.isFinite(value);
  const percent = known ? Math.max(0, Math.min(100, ((value as number) / max) * 100)) : 0;
  const text = valueText ?? (known ? `${Math.round(percent)}%` : undefined);
  return (
    <div className={clsx('progress', `progress-${tone}`, size === 'sm' && 'progress-sm', className)}>
      {showValue ? (
        <div className="progress-head">
          <span>{label}</span>
          {text ? <span className="progress-value">{text}</span> : null}
        </div>
      ) : null}
      <div
        className={clsx('progress-track', !known && 'progress-indeterminate')}
        role="progressbar"
        aria-label={label}
        aria-valuemin={known ? 0 : undefined}
        aria-valuemax={known ? max : undefined}
        aria-valuenow={known ? value : undefined}
        aria-valuetext={known ? text : undefined}
      >
        <span className="progress-bar" style={known ? { width: `${percent}%` } : undefined} />
      </div>
    </div>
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

export interface AvatarProps {
  name: string;
  /** The person's picture; initials when it is missing or fails to load. */
  src?: string | null;
  size?: number;
  /** Read out instead of hidden: for an avatar shown without the name beside it. */
  label?: string;
  className?: string;
}

/**
 * A person: their picture, or their initials on a colour picked from the name (tokens
 * --avatar-1 to --avatar-7). Hidden from screen readers unless `label` is given, as the name
 * is usually beside it.
 */
export function Avatar({ name, src, size = 32, label, className }: AvatarProps) {
  const [failed, setFailed] = useState<string | null>(null);
  const hash = [...name].reduce((sum, ch) => sum + ch.charCodeAt(0), 0);
  const image = src && failed !== src ? src : null;
  return (
    <span
      className={clsx('avatar', image && 'avatar-image', className)}
      style={{ width: size, height: size, fontSize: size * 0.4, background: image ? undefined : `var(--avatar-${(hash % AVATAR_COLORS) + 1})` }}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      {image ? <img src={image} alt="" onError={() => setFailed(image)} /> : initials(name)}
    </span>
  );
}

/**
 * Nothing to show yet: an icon (or an illustration), a helpful sentence and the action that
 * fills the space. `size="sm"` inside a card or a panel.
 */
export function EmptyState({
  icon: Icon = Inbox,
  illustration,
  title,
  description,
  action,
  secondaryAction,
  size = 'md',
}: {
  icon?: LucideIcon;
  /** An image or SVG drawn in the theme's colours (currentColor), instead of the icon. */
  illustration?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  secondaryAction?: ReactNode;
  size?: 'sm' | 'md';
}) {
  return (
    <div className={clsx('empty-state', size === 'sm' && 'empty-state-sm')}>
      {illustration ? (
        <span className="empty-illustration" aria-hidden>
          {illustration}
        </span>
      ) : (
        <span className="empty-icon">
          <Icon size={24} aria-hidden />
        </span>
      )}
      <h3>{title}</h3>
      {description ? <p>{description}</p> : null}
      {action || secondaryAction ? (
        <div className="empty-action">
          {secondaryAction}
          {action}
        </div>
      ) : null}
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

type AlertTone = 'info' | 'success' | 'warning' | 'danger';

const ALERT_ICONS: Record<AlertTone, LucideIcon> = {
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
  tone?: AlertTone;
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
