import clsx from 'clsx';
import { ChevronDown, X } from 'lucide-react';
import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type ChangeEventHandler,
  type FocusEventHandler,
  type KeyboardEvent,
  type ReactNode,
} from 'react';

import type { ControlSize } from './Button';
import {
  filterOptions,
  firstEnabled,
  ListboxPanel,
  nextEnabled,
  OptionContent,
  optionId,
  optionsFromChildren,
  useTypeahead,
  type SelectOption,
} from './Listbox';
import { usePopover } from './Popover';

/** A Select with this many options or more gets a search box. */
export const SEARCH_THRESHOLD = 8;
const PAGE = 10;

type AriaProps = {
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false';
  'aria-required'?: boolean;
};

/** The text of the label pointing at `element` (its Field's), without the required star. */
export function labelOf(element: HTMLElement | null, fallback: string): string {
  const labels = (element as HTMLInputElement | null)?.labels;
  const label = labels && labels.length > 0 ? labels[0] : null;
  const clone = label?.cloneNode(true) as HTMLElement | undefined;
  clone?.querySelectorAll('.field-required, .field-optional').forEach((node) => node.remove());
  return clone?.textContent?.trim() || fallback;
}

/** Sets a native control's value the way a person would, so React and forms see a change event. */
export function setNativeValue(element: HTMLSelectElement | HTMLInputElement, value: string): void {
  const prototype = element instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(prototype, 'value')?.set?.call(element, value);
  element.dispatchEvent(new Event('change', { bubbles: true }));
}

function mergeRefs<T>(...refs: (((node: T | null) => void) | { current: T | null } | null | undefined)[]) {
  return (node: T | null) => {
    for (const ref of refs) {
      if (typeof ref === 'function') ref(node);
      else if (ref) ref.current = node;
    }
  };
}

function moveBy(options: SelectOption[], from: number, by: number): number {
  const target = Math.max(0, Math.min(options.length - 1, from + by));
  if (!options[target]?.disabled) return target;
  const back = nextEnabled(options, target, by > 0 ? -1 : 1);
  return back === target ? nextEnabled(options, target, by > 0 ? 1 : -1) : back;
}

export interface SelectProps extends AriaProps {
  id?: string;
  /** Submitted with the form (a hidden native select carries the value). */
  name?: string;
  value?: string;
  defaultValue?: string;
  /** The native select's change event: `event.target.value` is the chosen value. */
  onChange?: ChangeEventHandler<HTMLSelectElement>;
  /** The chosen value and its option, without an event. */
  onValueChange?: (value: string, option: SelectOption | undefined) => void;
  /** The choices; or write `<option>` and `<optgroup>` children as for a native select. */
  options?: SelectOption[];
  children?: ReactNode;
  /** Shown when nothing is chosen (default: a disabled `<option value="">`'s text, else "Choose…"). */
  placeholder?: string;
  /** A search box above the list; on by default from SEARCH_THRESHOLD options. */
  searchable?: boolean;
  searchPlaceholder?: string;
  /** An × that empties the choice (also Delete or Backspace on the closed control). */
  clearable?: boolean;
  disabled?: boolean;
  required?: boolean;
  form?: string;
  /** The control height, shared with Input and Button. */
  controlSize?: ControlSize;
  className?: string;
  /** What the list says when the search matches nothing. */
  emptyText?: string;
  autoFocus?: boolean;
  title?: string;
  onBlur?: FocusEventHandler<HTMLButtonElement>;
  onFocus?: FocusEventHandler<HTMLButtonElement>;
}

/**
 * Choose one value from a list. The closed control is drawn like an Input (same heights, border,
 * focus ring, invalid and disabled states); the list opens in a popover under it (a sheet on a
 * phone) with keyboard support: arrows, Home/End, Page Up/Down, type-to-select, Enter, Escape.
 * Many options (SEARCH_THRESHOLD) get a search box. Works in a Field and in a native form: a
 * hidden select carries `name`, `required` and the value, and `onChange` gets its change event,
 * so `onChange={(e) => setState(e.target.value)}` and `<option>` children keep working.
 *
 *   <Field label="State" required>
 *     <Select value={state} onValueChange={setState} options={STATES} />
 *   </Field>
 */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(props, ref) {
  const {
    id,
    name,
    value,
    defaultValue,
    onChange,
    onValueChange,
    options,
    children,
    placeholder,
    searchable: searchableProp,
    searchPlaceholder,
    clearable,
    disabled,
    required,
    form,
    controlSize = 'md',
    className,
    emptyText,
    autoFocus,
    title,
    onBlur,
    onFocus,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const parsed = useMemo(() => options ?? optionsFromChildren(children), [options, children]);
  const listed = useMemo(() => parsed.filter((option) => !('placeholder' in option && option.placeholder)), [parsed]);
  const prompt =
    placeholder ?? parsed.find((option) => 'placeholder' in option && option.placeholder)?.label ?? 'Choose…';
  const controlled = value !== undefined;
  const [own, setOwn] = useState(defaultValue ?? '');
  const current = controlled ? String(value ?? '') : own;
  const selected = listed.find((option) => option.value === current);

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(-1);
  const [label, setLabel] = useState('');
  const searchable = searchableProp ?? listed.length >= SEARCH_THRESHOLD;
  const visible = useMemo(() => (searchable ? filterOptions(listed, query) : listed), [searchable, listed, query]);

  const trigger = useRef<HTMLButtonElement>(null);
  const native = useRef<HTMLSelectElement>(null);
  const search = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => native.current as HTMLSelectElement);
  const listbox = useId();
  const typeahead = useTypeahead();

  const close = useCallback((refocus = true) => {
    setOpen(false);
    setQuery('');
    if (refocus) trigger.current?.focus();
  }, []);
  const popover = usePopover({ open, onDismiss: () => close(false), matchWidth: true });

  useEffect(() => {
    if (open && searchable) search.current?.focus();
  }, [open, searchable]);

  // A form's reset button puts an uncontrolled Select back to its default.
  useEffect(() => {
    const owner = native.current?.form;
    if (!owner || controlled) return undefined;
    const reset = () => setOwn(defaultValue ?? '');
    owner.addEventListener('reset', reset);
    return () => owner.removeEventListener('reset', reset);
  }, [controlled, defaultValue]);

  function commit(option: SelectOption | undefined) {
    const next = option?.value ?? '';
    if (next === current || !native.current) return;
    setNativeValue(native.current, next);
  }

  function onNativeChange(event: ChangeEvent<HTMLSelectElement>) {
    const next = event.target.value;
    if (!controlled) setOwn(next);
    onChange?.(event);
    onValueChange?.(next, listed.find((option) => option.value === next));
  }

  function openList(at: 'selected' | 'first' | 'last' = 'selected', initialQuery = '') {
    if (disabled) return;
    setLabel(ariaLabel ?? labelOf(trigger.current, prompt));
    const pool = searchable ? filterOptions(listed, initialQuery) : listed;
    const chosen = pool.findIndex((option) => option.value === current);
    setQuery(initialQuery);
    setActive(at === 'last' ? firstEnabled(pool, true) : at === 'first' || chosen < 0 ? firstEnabled(pool) : chosen);
    setOpen(true);
  }

  function pick(option: SelectOption | undefined) {
    if (!option || option.disabled) return;
    commit(option);
    close();
  }

  function onListKey(event: KeyboardEvent, fromSearch: boolean) {
    const key = event.key;
    if (key === 'ArrowDown' || key === 'ArrowUp') {
      event.preventDefault();
      if (key === 'ArrowUp' && event.altKey) return pick(visible[active]);
      setActive((index) => (index < 0 ? firstEnabled(visible, key === 'ArrowUp') : nextEnabled(visible, index, key === 'ArrowDown' ? 1 : -1)));
    } else if ((key === 'Home' || key === 'End') && !fromSearch) {
      event.preventDefault();
      setActive(firstEnabled(visible, key === 'End'));
    } else if (key === 'PageDown' || key === 'PageUp') {
      event.preventDefault();
      setActive((index) => moveBy(visible, index, key === 'PageDown' ? PAGE : -PAGE));
    } else if (key === 'Enter' || (key === ' ' && !fromSearch && !typeahead.active())) {
      event.preventDefault();
      pick(visible[active]);
    } else if (key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (key === 'Tab') {
      close(fromSearch);
    } else if (!fromSearch && key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const found = typeahead.find(key, visible, active);
      if (found >= 0) setActive(found);
    }
  }

  function onTriggerKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (open) {
      if (!searchable) onListKey(event, false);
      return;
    }
    const key = event.key;
    if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === ' ') {
      event.preventDefault();
      openList();
    } else if (key === 'Home' || key === 'End') {
      event.preventDefault();
      openList(key === 'Home' ? 'first' : 'last');
    } else if ((key === 'Delete' || key === 'Backspace') && clearable && selected) {
      event.preventDefault();
      commit(undefined);
    } else if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      if (searchable) {
        openList('first', key);
      } else {
        const found = typeahead.find(key, listed, listed.findIndex((option) => option.value === current));
        openList();
        if (found >= 0) setActive(found);
      }
    }
  }

  return (
    <span className={clsx('select-wrap', className)}>
      <button
        ref={mergeRefs(trigger, popover.setReference)}
        id={id}
        type="button"
        role="combobox"
        className={clsx('input', 'select-trigger', controlSize !== 'md' && `input-${controlSize}`, clearable && selected && 'select-clearable')}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listbox : undefined}
        aria-activedescendant={open && !searchable && active >= 0 ? optionId(listbox, active) : undefined}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        aria-invalid={ariaInvalid}
        aria-required={required || ariaRequired || undefined}
        title={title}
        disabled={disabled}
        autoFocus={autoFocus}
        onClick={() => (open ? close() : openList())}
        onKeyDown={onTriggerKey}
        onBlur={onBlur}
        onFocus={onFocus}
      >
        <span className="select-value">
          {selected ? <OptionContent option={selected} compact /> : <span className="select-placeholder">{prompt}</span>}
        </span>
        <ChevronDown className="select-icon" size={16} aria-hidden />
      </button>
      {clearable && selected && !disabled ? (
        <button
          type="button"
          className="select-clear"
          tabIndex={-1}
          aria-label="Clear"
          onClick={() => {
            commit(undefined);
            trigger.current?.focus();
          }}
        >
          <X size={14} aria-hidden />
        </button>
      ) : null}
      <select
        ref={native}
        className="control-native"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        value={current}
        onChange={onNativeChange}
        onFocus={() => trigger.current?.focus()}
      >
        <option value="" />
        {listed.map((option, index) => (
          <option key={`${option.value}-${index}`} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
      </select>
      {open ? (
        <ListboxPanel
          popover={popover}
          id={listbox}
          label={label}
          options={visible}
          activeIndex={active}
          isSelected={(candidate) => candidate === current}
          onPick={pick}
          onActivate={setActive}
          onClose={() => close()}
          emptyText={emptyText}
          search={
            searchable
              ? {
                  value: query,
                  placeholder: searchPlaceholder,
                  inputRef: search,
                  onKeyDown: (event) => onListKey(event, true),
                  onChange: (next) => {
                    setQuery(next);
                    setActive(firstEnabled(filterOptions(listed, next)));
                  },
                }
              : undefined
          }
        />
      ) : null}
    </span>
  );
});

export interface MultiSelectProps extends AriaProps {
  id?: string;
  /** Submitted with the form, once per chosen value. */
  name?: string;
  value?: string[];
  defaultValue?: string[];
  onChange?: (values: string[], options: SelectOption[]) => void;
  options: SelectOption[];
  placeholder?: string;
  /** The most values that can be chosen. */
  max?: number;
  disabled?: boolean;
  required?: boolean;
  form?: string;
  controlSize?: ControlSize;
  className?: string;
  emptyText?: string;
  onBlur?: FocusEventHandler<HTMLInputElement>;
}

/**
 * Choose several values: they show as chips in the control, the list stays open while choosing,
 * typing filters it. Backspace in the empty search removes the last chip; Enter toggles the
 * highlighted option; Escape closes. For two to six options, checkboxes in a ChoiceGroup are
 * easier to scan.
 */
export const MultiSelect = forwardRef<HTMLInputElement, MultiSelectProps>(function MultiSelect(props, ref) {
  const {
    id,
    name,
    value,
    defaultValue,
    onChange,
    options,
    placeholder = 'Choose…',
    max,
    disabled,
    required,
    form,
    controlSize = 'md',
    className,
    emptyText,
    onBlur,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const controlled = value !== undefined;
  const [own, setOwn] = useState<string[]>(defaultValue ?? []);
  const current = controlled ? (value ?? []) : own;
  const chosen = current.map((v) => options.find((option) => option.value === v)).filter((o): o is SelectOption => Boolean(o));
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(-1);
  const [label, setLabel] = useState('');
  const visible = useMemo(() => filterOptions(options, query), [options, query]);
  const input = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => input.current as HTMLInputElement);
  const listbox = useId();
  const summary = useId();
  const full = max !== undefined && current.length >= max;

  const close = useCallback(() => {
    setOpen(false);
    setQuery('');
  }, []);
  const popover = usePopover({ open, onDismiss: close, matchWidth: true });

  function set(next: string[]) {
    if (!controlled) setOwn(next);
    onChange?.(next, next.map((v) => options.find((option) => option.value === v)).filter((o): o is SelectOption => Boolean(o)));
  }

  function toggle(option: SelectOption | undefined) {
    if (!option || option.disabled) return;
    if (current.includes(option.value)) set(current.filter((v) => v !== option.value));
    else if (!full) set([...current, option.value]);
  }

  function openList() {
    if (disabled || open) return;
    setLabel(ariaLabel ?? labelOf(input.current, placeholder));
    setActive(firstEnabled(visible));
    setOpen(true);
  }

  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    const key = event.key;
    if (key === 'ArrowDown' || key === 'ArrowUp') {
      event.preventDefault();
      if (!open) return openList();
      setActive((index) => (index < 0 ? firstEnabled(visible, key === 'ArrowUp') : nextEnabled(visible, index, key === 'ArrowDown' ? 1 : -1)));
    } else if (key === 'PageDown' || key === 'PageUp') {
      event.preventDefault();
      setActive((index) => moveBy(visible, index, key === 'PageDown' ? PAGE : -PAGE));
    } else if (key === 'Enter') {
      if (!open) return;
      event.preventDefault();
      toggle(visible[active]);
    } else if (key === 'Escape') {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        close();
      } else if (query) {
        event.preventDefault();
        setQuery('');
      }
    } else if (key === 'Backspace' && !query && current.length > 0) {
      set(current.slice(0, -1));
    } else if (key === 'Tab') {
      close();
    }
  }

  return (
    <span className={clsx('select-wrap', className)}>
      <span
        ref={popover.setReference}
        className={clsx('input', 'multiselect', controlSize !== 'md' && `input-${controlSize}`, disabled && 'multiselect-disabled')}
        aria-invalid={ariaInvalid}
        onMouseDown={(event) => {
          if ((event.target as HTMLElement).closest('.chip-remove')) return;
          event.preventDefault();
          input.current?.focus();
          if (open) close();
          else openList();
        }}
      >
        {chosen.map((option) => (
          <span key={option.value} className="chip">
            <OptionContent option={option} compact />
            {!disabled ? (
              <button
                type="button"
                className="chip-remove"
                tabIndex={-1}
                aria-label={`Remove ${option.label}`}
                onClick={() => set(current.filter((v) => v !== option.value))}
              >
                <X size={12} aria-hidden />
              </button>
            ) : null}
          </span>
        ))}
        <input
          ref={input}
          id={id}
          className="multiselect-input"
          type="text"
          role="combobox"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={open ? listbox : undefined}
          aria-autocomplete="list"
          aria-activedescendant={open && active >= 0 ? optionId(listbox, active) : undefined}
          aria-label={ariaLabel}
          aria-labelledby={ariaLabelledBy}
          aria-describedby={clsx(summary, ariaDescribedBy) || undefined}
          aria-invalid={ariaInvalid}
          aria-required={required || ariaRequired || undefined}
          placeholder={chosen.length ? '' : placeholder}
          value={query}
          disabled={disabled}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => {
            setQuery(event.target.value);
            setActive(firstEnabled(filterOptions(options, event.target.value)));
            if (!open) openList();
          }}
          onKeyDown={onKey}
          onBlur={onBlur}
        />
        <ChevronDown className="select-icon" size={16} aria-hidden />
      </span>
      <span id={summary} className="visually-hidden">
        {chosen.length ? `${chosen.length} chosen: ${chosen.map((o) => o.label).join(', ')}` : 'None chosen'}
      </span>
      <select
        className="control-native"
        aria-hidden="true"
        tabIndex={-1}
        multiple
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        value={current}
        onChange={() => undefined}
        onFocus={() => input.current?.focus()}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {open ? (
        <ListboxPanel
          popover={popover}
          id={listbox}
          label={label}
          options={visible.map((option) => (full && !current.includes(option.value) ? { ...option, disabled: true } : option))}
          activeIndex={active}
          multiple
          isSelected={(candidate) => current.includes(candidate)}
          onPick={toggle}
          onActivate={setActive}
          onClose={close}
          emptyText={emptyText}
          footer={max !== undefined ? `${current.length} of ${max} chosen` : undefined}
        />
      ) : null}
    </span>
  );
});
