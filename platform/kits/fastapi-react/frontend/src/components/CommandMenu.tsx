import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { CornerDownLeft, Search } from 'lucide-react';
import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';

import { filterOptions, fold } from './Listbox';
import { useDialog } from './Modal';

export interface CommandItem {
  key: string;
  label: string;
  /** The heading it is listed under ("Go to", "Account", "Actions"). */
  group?: string;
  icon?: LucideIcon;
  /** Other words that find it ("bill" for Invoices). */
  keywords?: string[];
  /** Shown on the right: a path, a shortcut. */
  hint?: ReactNode;
  /** Where it goes... */
  to?: string;
  /** ...or what it does. */
  onSelect?: () => void;
}

/** "Ctrl K" or "⌘ K", for the button that opens the menu. */
export function commandShortcut(): string {
  const mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  return mac ? '⌘ K' : 'Ctrl K';
}

/** The top bar's search box look-alike that opens the CommandMenu (an icon on a phone). */
export function CommandMenuButton({ onClick, label = 'Search' }: { onClick: () => void; label?: string }) {
  return (
    <button type="button" className="command-trigger" aria-label={`${label} (${commandShortcut()})`} aria-haspopup="dialog" onClick={onClick}>
      <Search size={16} aria-hidden />
      <span className="command-trigger-text">{label}…</span>
      <kbd className="command-kbd">{commandShortcut()}</kbd>
    </button>
  );
}

export interface CommandMenuProps {
  items: CommandItem[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  placeholder?: string;
  /** Ctrl+K / ⌘+K opens it from anywhere (default true). */
  hotkey?: boolean;
}

/**
 * Quick navigation, Ctrl+K (⌘+K on a Mac): type a few letters of a page or an action, arrows to
 * choose, Enter to go. The layout fills it with every screen the person's role can open (the
 * feature registry) and the account's pages; features may add their own actions.
 */
export function CommandMenu({ items, open, onOpenChange, placeholder = 'Search pages and actions', hotkey = true }: CommandMenuProps) {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const panel = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  const close = useCallback(() => onOpenChange(false), [onOpenChange]);
  useDialog(open, panel, close, '.command-search');

  useEffect(() => {
    if (!hotkey) return undefined;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        onOpenChange(!open);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [hotkey, open, onOpenChange]);

  useEffect(() => {
    if (open) {
      setQuery('');
      setActive(0);
    }
  }, [open]);

  const results = useMemo(() => {
    const searchable = items.map((item) => ({ ...item, value: [item.label, item.group, ...(item.keywords ?? [])].filter(Boolean).join(' ') }));
    const found = filterOptions(searchable, query);
    // Labels that start with the query first.
    const q = fold(query.trim());
    return q ? [...found].sort((a, b) => Number(!fold(a.label).startsWith(q)) - Number(!fold(b.label).startsWith(q))) : found;
  }, [items, query]);

  function run(item: CommandItem | undefined) {
    if (!item) return;
    close();
    if (item.to) navigate(item.to);
    item.onSelect?.();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      setActive((index) => (results.length ? (index + step + results.length) % results.length : 0));
    } else if (event.key === 'Home' || event.key === 'End') {
      event.preventDefault();
      setActive(event.key === 'Home' ? 0 : Math.max(0, results.length - 1));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      run(results[active]);
    }
  }

  useEffect(() => {
    document.getElementById(`${listId}-${active}`)?.scrollIntoView?.({ block: 'nearest' });
  }, [active, listId]);

  if (!open) return null;
  let group: string | undefined;
  return createPortal(
    <div className="modal-backdrop command-backdrop" onMouseDown={(event) => event.target === event.currentTarget && close()}>
      <div ref={panel} className="command" role="dialog" aria-modal="true" aria-label="Quick navigation" tabIndex={-1}>
        <div className="command-search">
          <Search size={18} aria-hidden />
          <input
            ref={input}
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={results[active] ? `${listId}-${active}` : undefined}
            aria-label="Search pages and actions"
            placeholder={placeholder}
            value={query}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
          />
          <kbd className="command-kbd">Esc</kbd>
        </div>
        <div id={listId} role="listbox" aria-label="Results" className="command-list">
          {results.length === 0 ? (
            <p className="command-empty" role="status">
              Nothing matches “{query}”.
            </p>
          ) : (
            results.map((item, index) => {
              const heading = item.group && item.group !== group ? item.group : null;
              group = item.group;
              const Icon = item.icon;
              return (
                <div key={item.key} role="presentation">
                  {heading ? (
                    <div className="command-group" role="presentation">
                      {heading}
                    </div>
                  ) : null}
                  <div
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={index === active}
                    className={clsx('command-item', index === active && 'command-item-active')}
                    onMouseMove={() => index !== active && setActive(index)}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => run(item)}
                  >
                    {Icon ? <Icon size={16} aria-hidden /> : <span className="command-icon-space" />}
                    <span className="command-label">{item.label}</span>
                    {item.hint ? <span className="command-hint">{item.hint}</span> : null}
                    {index === active ? <CornerDownLeft className="command-enter" size={14} aria-hidden /> : null}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
