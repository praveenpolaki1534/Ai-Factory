import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { Check, X } from 'lucide-react';
import {
  Children,
  Fragment,
  forwardRef,
  isValidElement,
  useEffect,
  useRef,
  type KeyboardEventHandler,
  type ReactElement,
  type ReactNode,
  type Ref,
} from 'react';

import { Spinner } from './Feedback';
import { PopoverPanel, type PopoverState } from './Popover';

/** One choice of a Select, MultiSelect or Combobox. */
export interface SelectOption {
  value: string;
  /** The text shown, searched and typed to (type-to-select). */
  label: string;
  /** A second, muted line under the label. */
  description?: ReactNode;
  /** An icon before the label (lucide-react). */
  icon?: LucideIcon;
  /** A colour dot before the label: a token, such as `var(--color-success)`. */
  color?: string;
  disabled?: boolean;
  /** Options with the same group are listed under it as a heading. */
  group?: string;
}

/** An `<option>` that is only a prompt ("Choose a state"): hidden or disabled with no value. */
export interface ParsedOption extends SelectOption {
  placeholder?: boolean;
}

function text(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(text).join('');
  if (isValidElement<{ children?: ReactNode }>(node)) return text(node.props.children);
  return '';
}

type OptionElementProps = { value?: string | number; disabled?: boolean; hidden?: boolean; children?: ReactNode; label?: string };

/**
 * The options written as `<option>` and `<optgroup>` children (the native select's markup),
 * so screens written for the native select keep working with the custom one.
 */
export function optionsFromChildren(children: ReactNode, group?: string): ParsedOption[] {
  const out: ParsedOption[] = [];
  Children.forEach(children, (child) => {
    if (!isValidElement<OptionElementProps>(child)) return;
    if (child.type === Fragment) {
      out.push(...optionsFromChildren(child.props.children, group));
    } else if (child.type === 'optgroup') {
      out.push(...optionsFromChildren(child.props.children, child.props.label));
    } else if (child.type === 'option') {
      const label = text(child.props.children) || child.props.label || '';
      const value = child.props.value === undefined ? label : String(child.props.value);
      const placeholder = Boolean(child.props.hidden) || (value === '' && Boolean(child.props.disabled));
      out.push({ value, label, disabled: child.props.disabled, group, placeholder });
    }
  });
  return out;
}

/** Folds accents and case, so "sao" finds "São Paulo". */
export function fold(value: string): string {
  return value.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
}

/** The options whose label (or value) contains every word of `query`. */
export function filterOptions<T extends SelectOption>(options: T[], query: string): T[] {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return options;
  return options.filter((option) => {
    const haystack = fold(`${option.label} ${option.value}`);
    return words.every((word) => haystack.includes(word));
  });
}

/** The next enabled option from `from` in `step` direction, or `from` when there is none. */
export function nextEnabled(options: SelectOption[], from: number, step: 1 | -1): number {
  for (let i = from + step; i >= 0 && i < options.length; i += step) {
    if (!options[i].disabled) return i;
  }
  return from;
}

export function firstEnabled(options: SelectOption[], fromEnd = false): number {
  return fromEnd ? nextEnabled(options, options.length, -1) : nextEnabled(options, -1, 1);
}

/**
 * Type-to-select: letters typed within half a second build one search ("ka" -> Karnataka), and
 * the same letter again cycles through the options that start with it.
 */
export function useTypeahead() {
  const buffer = useRef('');
  const timer = useRef<number>();
  return {
    active: () => buffer.current.length > 0,
    find(key: string, options: SelectOption[], from: number): number {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        buffer.current = '';
      }, 500);
      const repeat = buffer.current.length > 0 && [...buffer.current].every((ch) => ch === key.toLowerCase());
      buffer.current = repeat ? key.toLowerCase() : buffer.current + key.toLowerCase();
      const search = fold(buffer.current);
      const start = repeat || buffer.current.length === 1 ? from + 1 : from;
      for (let i = 0; i < options.length; i += 1) {
        const index = (start + i) % options.length;
        const option = options[index];
        if (!option.disabled && fold(option.label).startsWith(search)) return index;
      }
      return -1;
    },
  };
}

/** The icon or colour dot, the label and the description of an option (in the list or the trigger). */
export function OptionContent({ option, compact }: { option: SelectOption; compact?: boolean }) {
  const Icon = option.icon;
  return (
    <>
      {Icon ? <Icon className="option-icon" size={16} aria-hidden /> : null}
      {!Icon && option.color ? <span className="option-dot" style={{ background: option.color }} aria-hidden /> : null}
      <span className="option-text">
        <span className="option-label">{option.label}</span>
        {!compact && option.description ? <span className="option-description">{option.description}</span> : null}
      </span>
    </>
  );
}

export interface ListboxPanelProps {
  popover: PopoverState;
  id: string;
  /** Names the list ("State"); also the sheet's title on a phone. */
  label: string;
  options: SelectOption[];
  activeIndex: number;
  isSelected: (value: string) => boolean;
  multiple?: boolean;
  onPick: (option: SelectOption) => void;
  onActivate: (index: number) => void;
  onClose: () => void;
  /** A search box above the list (a Select with many options). */
  search?: {
    value: string;
    onChange: (value: string) => void;
    onKeyDown: KeyboardEventHandler<HTMLInputElement>;
    placeholder?: string;
    inputRef: Ref<HTMLInputElement>;
  };
  loading?: boolean;
  emptyText?: string;
  /** A line under the list ("Showing 50 of 412: keep typing"). */
  footer?: ReactNode;
}

export function optionId(listbox: string, index: number): string {
  return `${listbox}-option-${index}`;
}

/** The popover with the options of a Select, MultiSelect or Combobox. */
export const ListboxPanel = forwardRef<HTMLDivElement, ListboxPanelProps>(function ListboxPanel(
  { popover, id, label, options, activeIndex, isSelected, multiple, onPick, onActivate, onClose, search, loading, emptyText = 'No matches', footer },
  ref,
) {
  const list = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (activeIndex < 0) return;
    const element = list.current ? document.getElementById(optionId(id, activeIndex)) : null;
    element?.scrollIntoView?.({ block: 'nearest' });
  }, [activeIndex, id]);

  const rows: ReactElement[] = [];
  let group: string | undefined;
  options.forEach((option, index) => {
    if (option.group && option.group !== group) {
      rows.push(
        <div key={`group-${option.group}-${index}`} className="listbox-group" role="presentation">
          {option.group}
        </div>,
      );
    }
    group = option.group;
    const selected = isSelected(option.value);
    rows.push(
      <div
        key={`${option.value}-${index}`}
        id={optionId(id, index)}
        role="option"
        aria-selected={selected}
        aria-disabled={option.disabled || undefined}
        className={clsx('listbox-option', index === activeIndex && 'listbox-option-active', selected && 'listbox-option-selected')}
        onMouseDown={(event) => event.preventDefault()}
        onMouseMove={() => index !== activeIndex && !option.disabled && onActivate(index)}
        onClick={() => !option.disabled && onPick(option)}
      >
        {multiple ? (
          <span className="listbox-check" aria-hidden>
            <Check size={12} strokeWidth={3} />
          </span>
        ) : null}
        <OptionContent option={option} />
        {!multiple && selected ? <Check className="listbox-tick" size={16} aria-hidden /> : null}
      </div>,
    );
  });

  return (
    <PopoverPanel
      ref={ref}
      popover={popover}
      className="listbox-popover"
      onBackdrop={onClose}
      // Focus stays in the control (or the search box) while the list is clicked or scrolled.
      onMouseDown={(event) => {
        if (!(event.target as HTMLElement).closest('input, button')) event.preventDefault();
      }}
    >
      {popover.isSheet ? (
        <div className="popover-sheet-head">
          <span>{label}</span>
          <button type="button" className="icon-button icon-button-sm" aria-label="Close" onClick={onClose}>
            <X size={16} aria-hidden />
          </button>
        </div>
      ) : null}
      {search ? (
        <div className="listbox-search">
          <input
            ref={search.inputRef}
            className="input input-sm"
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls={id}
            aria-autocomplete="list"
            aria-activedescendant={activeIndex >= 0 ? optionId(id, activeIndex) : undefined}
            aria-label={`Search ${label}`}
            placeholder={search.placeholder ?? 'Search'}
            value={search.value}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => search.onChange(event.target.value)}
            onKeyDown={search.onKeyDown}
          />
        </div>
      ) : null}
      <div ref={list} id={id} role="listbox" aria-label={label} aria-multiselectable={multiple || undefined} className="listbox" tabIndex={-1}>
        {rows}
        {loading ? (
          <div className="listbox-status" role="status">
            <Spinner size={14} label={null} /> Loading…
          </div>
        ) : options.length === 0 ? (
          <div className="listbox-status" role="status">
            {emptyText}
          </div>
        ) : null}
      </div>
      {footer ? <div className="listbox-footer">{footer}</div> : null}
    </PopoverPanel>
  );
});
