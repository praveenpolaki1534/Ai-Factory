import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { ArrowLeft, Search } from 'lucide-react';
import { forwardRef, useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';

import type { ControlSize } from './Button';

/**
 * The top of every page: its title, one line saying what it is for, and its actions on the
 * right (one primary). `back` adds a link above the title on a detail page.
 */
export function PageHeader({
  title,
  description,
  actions,
  back,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  back?: { to: string; label: string };
}) {
  return (
    <header className="page-header">
      <div>
        {back ? (
          <Link to={back.to} className="page-back">
            <ArrowLeft size={14} aria-hidden />
            {back.label}
          </Link>
        ) : null}
        <h1>{title}</h1>
        {description ? <p className="page-description">{description}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

export function StatCard({
  label,
  value,
  icon: Icon,
  hint,
  tone = 'primary',
}: {
  label: ReactNode;
  value: ReactNode;
  icon?: LucideIcon;
  hint?: ReactNode;
  tone?: 'primary' | 'success' | 'warning' | 'info';
}) {
  return (
    <div className="stat-card">
      {Icon ? (
        <span className={clsx('stat-icon', `stat-icon-${tone}`)}>
          <Icon size={20} aria-hidden />
        </span>
      ) : null}
      <div>
        <p className="stat-label">{label}</p>
        <p className="stat-value">{value}</p>
        {hint ? <p className="stat-hint">{hint}</p> : null}
      </div>
    </div>
  );
}

/**
 * The row above a list: a SearchField, filters (Select with `aria-label`) and view actions, all
 * at the same control height. `ToolbarSpacer` pushes what follows to the right.
 */
export function Toolbar({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={clsx('toolbar', className)}>{children}</div>;
}

export function ToolbarSpacer() {
  return <span className="toolbar-spacer" aria-hidden />;
}

export interface SearchFieldProps {
  value: string;
  /** Called with the text after the person stops typing (300 ms). */
  onChange: (value: string) => void;
  placeholder?: string;
  /** The accessible name ("Search invoices"). */
  label?: string;
  controlSize?: ControlSize;
  className?: string;
}

/** A search box with its icon, debounced, at the control height of the filters beside it. */
export const SearchField = forwardRef<HTMLInputElement, SearchFieldProps>(function SearchField(
  { value, onChange, placeholder = 'Search', label = 'Search', controlSize = 'md', className },
  ref,
) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  useEffect(() => {
    if (text === value) return undefined;
    const timer = window.setTimeout(() => onChange(text), 300);
    return () => window.clearTimeout(timer);
  }, [text, value, onChange]);
  return (
    <span className={clsx('search', className)}>
      <Search size={16} aria-hidden />
      <input
        ref={ref}
        className={clsx('input', controlSize !== 'md' && `input-${controlSize}`)}
        type="search"
        value={text}
        placeholder={placeholder}
        aria-label={label}
        onChange={(event) => setText(event.target.value)}
      />
    </span>
  );
});

/** The earlier name of SearchField. */
export const SearchInput = SearchField;
