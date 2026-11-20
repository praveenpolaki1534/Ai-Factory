import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { useRef, type KeyboardEvent, type ReactNode } from 'react';

export interface TabItem {
  key: string;
  label: ReactNode;
  icon?: LucideIcon;
  /** A count shown beside the label ("Overdue 3"). */
  count?: number;
}

/**
 * Views of one page ("Details", "Lines", "History"). Arrow keys move between tabs; give each
 * panel `<TabPanel id={`${idBase}-${key}`}>` to link them for screen readers.
 */
export function Tabs({
  tabs,
  value,
  onChange,
  label,
  idBase,
}: {
  tabs: TabItem[];
  value: string;
  onChange: (key: string) => void;
  /** Names the tab list for screen readers ("Invoice sections"). */
  label?: string;
  idBase?: string;
}) {
  const list = useRef<HTMLDivElement>(null);

  function onKeyDown(event: KeyboardEvent) {
    const at = tabs.findIndex((tab) => tab.key === value);
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : step ? (at + step + tabs.length) % tabs.length : -1;
    if (index < 0) return;
    event.preventDefault();
    onChange(tabs[index].key);
    list.current?.querySelectorAll<HTMLElement>('[role="tab"]')[index]?.focus();
  }

  return (
    <div className="tabs" role="tablist" aria-label={label} ref={list} onKeyDown={onKeyDown}>
      {tabs.map(({ key, label: text, icon: Icon, count }) => {
        const selected = key === value;
        return (
          <button
            key={key}
            type="button"
            role="tab"
            id={idBase ? `${idBase}-tab-${key}` : undefined}
            aria-controls={idBase ? `${idBase}-${key}` : undefined}
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            className={clsx('tab', selected && 'tab-active')}
            onClick={() => onChange(key)}
          >
            {Icon ? <Icon size={16} aria-hidden /> : null}
            {text}
            {count !== undefined ? <span className="tab-count">{count}</span> : null}
          </button>
        );
      })}
    </div>
  );
}

export function TabPanel({ id, tabId, children }: { id?: string; tabId?: string; children: ReactNode }) {
  return (
    <div role="tabpanel" id={id} aria-labelledby={tabId} tabIndex={0}>
      {children}
    </div>
  );
}
