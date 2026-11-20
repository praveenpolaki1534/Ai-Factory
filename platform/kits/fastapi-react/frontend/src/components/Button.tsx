import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Link, type LinkProps } from 'react-router-dom';

import { Spinner } from './Feedback';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
/** The control heights (tokens --control-h-sm/md/lg), shared with inputs and selects. */
export type ControlSize = 'sm' | 'md' | 'lg';

const ICON_SIZE: Record<ControlSize, number> = { sm: 14, md: 16, lg: 18 };

function buttonClass(variant: ButtonVariant, size: ControlSize, block: boolean | undefined, className?: string) {
  return clsx('btn', `btn-${variant}`, size !== 'md' && `btn-${size}`, block && 'btn-block', className);
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ControlSize;
  /** A leading icon (lucide-react). */
  icon?: LucideIcon;
  /** A trailing icon, such as a chevron on a button that opens a menu. */
  iconEnd?: LucideIcon;
  /** Busy: shows a spinner and refuses clicks until the work is done. */
  loading?: boolean;
  /** Fills the width of its container. */
  block?: boolean;
}

/**
 * Every action is a Button: one primary per screen, secondary beside it, ghost for quiet ones,
 * danger to confirm a destructive step. Its text says what it does ("Create invoice").
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'primary', size = 'md', icon: Icon, iconEnd: IconEnd, loading = false, block, disabled, className, children, type, ...rest },
  ref,
) {
  const iconSize = ICON_SIZE[size];
  return (
    <button
      ref={ref}
      type={type ?? 'button'}
      className={buttonClass(variant, size, block, className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <Spinner size={iconSize} label={null} /> : Icon ? <Icon size={iconSize} aria-hidden /> : null}
      {children}
      {IconEnd ? <IconEnd size={iconSize} aria-hidden /> : null}
    </button>
  );
});

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children'> {
  icon: LucideIcon;
  /** The accessible name, also shown as the tooltip text by browsers (title). */
  label: string;
  size?: 'sm' | 'md';
}

/** A square button with only an icon; `label` is its name for screen readers and tests. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { icon: Icon, label, size = 'md', className, type, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type ?? 'button'}
      className={clsx('icon-button', size === 'sm' && 'icon-button-sm', className)}
      aria-label={label}
      title={label}
      {...rest}
    >
      <Icon size={size === 'sm' ? 16 : 18} aria-hidden />
    </button>
  );
});

export interface LinkButtonProps extends LinkProps {
  variant?: ButtonVariant;
  size?: ControlSize;
  icon?: LucideIcon;
  block?: boolean;
  children: ReactNode;
}

/** A link that looks like a button: navigation ("Back to invoices"), never an action. */
export function LinkButton({ variant = 'secondary', size = 'md', icon: Icon, block, className, children, ...rest }: LinkButtonProps) {
  return (
    <Link className={buttonClass(variant, size, block, typeof className === 'string' ? className : undefined)} {...rest}>
      {Icon ? <Icon size={ICON_SIZE[size]} aria-hidden /> : null}
      {children}
    </Link>
  );
}
