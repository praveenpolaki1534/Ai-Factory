import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { Search } from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';

export function PageHeader({ title, description, actions }: { title: ReactNode; description?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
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

export interface TabItem {
  key: string;
  label: ReactNode;
}

export function Tabs({ tabs, value, onChange }: { tabs: TabItem[]; value: string; onChange: (key: string) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((tab) => (
        <button
          key={tab.key}
          type="button"
          role="tab"
          aria-selected={tab.key === value}
          className={clsx('tab', tab.key === value && 'tab-active')}
          onClick={() => onChange(tab.key)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
}

/** A search box that reports its text after the person stops typing (300 ms). */
export function SearchInput({
  value,
  onChange,
  placeholder = 'Search',
  label = 'Search',
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  label?: string;
}) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  useEffect(() => {
    if (text === value) return undefined;
    const timer = window.setTimeout(() => onChange(text), 300);
    return () => window.clearTimeout(timer);
  }, [text, value, onChange]);
  return (
    <label className="search">
      <Search size={16} aria-hidden />
      <input className="input" type="search" value={text} placeholder={placeholder} aria-label={label} onChange={(event) => setText(event.target.value)} />
    </label>
  );
}
