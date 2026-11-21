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
  type FocusEventHandler,
  type KeyboardEvent,
} from 'react';

import type { ControlSize } from './Button';
import { filterOptions, firstEnabled, ListboxPanel, nextEnabled, optionId, type SelectOption } from './Listbox';
import { usePopover } from './Popover';
import { labelOf } from './Select';

export interface ComboboxProps {
  id?: string;
  /** Submitted with the form (a hidden input carries the value). */
  name?: string;
  value?: string | null;
  defaultValue?: string | null;
  onChange?: (value: string | null, option: SelectOption | null) => void;
  /** The choices, filtered as the person types. */
  options?: SelectOption[];
  /** Or: the choices for what was typed, from the server (debounced; earlier requests aborted). */
  loadOptions?: (query: string, signal: AbortSignal) => Promise<SelectOption[]>;
  /** With `loadOptions`: the option of the current value, until the list is loaded. */
  selectedOption?: SelectOption | null;
  /** Letters to type before `loadOptions` is asked (default 1). */
  minChars?: number;
  debounceMs?: number;
  /** Text that matches no option becomes the value (a tag, a new city). */
  allowCustomValue?: boolean;
  /** At most this many options are listed (default 50); typing narrows the rest. */
  maxResults?: number;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
  form?: string;
  controlSize?: ControlSize;
  className?: string;
  emptyText?: string;
  onBlur?: FocusEventHandler<HTMLInputElement>;
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false';
  'aria-required'?: boolean;
}

/**
 * Type to find a value in a long list (time zones, customers, products), local or loaded from
 * the server as the person types. Arrows move, Enter chooses, Escape closes and then restores
 * the chosen value's text. Leaving the field with text that matches nothing restores the value
 * (or keeps the text with `allowCustomValue`); emptying it clears the value.
 *
 *   <Field label="Customer">
 *     <Combobox value={customerId} onChange={setCustomerId}
 *       loadOptions={(q, signal) => api.get('/customers', { search: q }).then(toOptions)} />
 *   </Field>
 */
export const Combobox = forwardRef<HTMLInputElement, ComboboxProps>(function Combobox(props, ref) {
  const {
    id,
    name,
    value,
    defaultValue,
    onChange,
    options = [],
    loadOptions,
    selectedOption,
    minChars = 1,
    debounceMs = 250,
    allowCustomValue,
    maxResults = 50,
    placeholder,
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
  const [own, setOwn] = useState<string | null>(defaultValue ?? null);
  const current = controlled ? (value ?? null) : own;
  const [known, setKnown] = useState<SelectOption | null>(selectedOption ?? null);
  const [text, setText] = useState<string | null>(null); // null: not typing, the value's label shows
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [label, setLabel] = useState('');
  const [loaded, setLoaded] = useState<SelectOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => input.current as HTMLInputElement);
  const listbox = useId();

  useEffect(() => {
    if (selectedOption) setKnown(selectedOption);
  }, [selectedOption]);

  const chosen =
    options.find((option) => option.value === current) ??
    loaded.find((option) => option.value === current) ??
    (known && known.value === current ? known : null);
  const shown = text ?? chosen?.label ?? (allowCustomValue && current ? current : '');
  const query = text ?? '';

  const matches = useMemo(() => (loadOptions ? loaded : filterOptions(options, query)), [loadOptions, loaded, options, query]);
  const visible = matches.slice(0, maxResults);

  // Server options: asked for after a pause in typing; a newer question cancels the older one.
  useEffect(() => {
    if (!loadOptions || !open) return undefined;
    if (query.trim().length < minChars) {
      setLoaded([]);
      setLoading(false);
      return undefined;
    }
    const controller = new AbortController();
    setLoading(true);
    setFailed(false);
    const timer = window.setTimeout(() => {
      loadOptions(query.trim(), controller.signal)
        .then((result) => {
          if (controller.signal.aborted) return;
          setLoaded(result);
          setActive(firstEnabled(result));
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setLoaded([]);
            setFailed(true);
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, debounceMs);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [loadOptions, open, query, minChars, debounceMs]);

  const close = useCallback(() => setOpen(false), []);
  const popover = usePopover({ open, onDismiss: close, matchWidth: true });

  function set(next: string | null, option: SelectOption | null) {
    if (option) setKnown(option);
    if (!controlled) setOwn(next);
    if (next !== current) onChange?.(next, option);
  }

  function openList() {
    if (disabled) return;
    setLabel(ariaLabel ?? labelOf(input.current, placeholder ?? 'Options'));
    const index = visible.findIndex((option) => option.value === current);
    setActive(index >= 0 ? index : firstEnabled(visible));
    setOpen(true);
  }

  function pick(option: SelectOption | undefined) {
    if (!option || option.disabled) return;
    set(option.value, option);
    setText(null);
    close();
  }

  /** Leaving the field: keep a match, a custom value, or put the chosen value's text back. */
  function settle() {
    if (text === null) return;
    const typed = text.trim();
    if (!typed) {
      set(null, null);
    } else {
      const exact = matches.find((option) => option.label.toLowerCase() === typed.toLowerCase());
      if (exact) set(exact.value, exact);
      else if (allowCustomValue) set(typed, null);
    }
    setText(null);
  }

  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    const key = event.key;
    if (key === 'ArrowDown' || key === 'ArrowUp') {
      event.preventDefault();
      if (!open) return openList();
      if (event.altKey && key === 'ArrowUp') return close();
      setActive((index) => (index < 0 ? firstEnabled(visible, key === 'ArrowUp') : nextEnabled(visible, index, key === 'ArrowDown' ? 1 : -1)));
    } else if (key === 'Enter') {
      if (open && active >= 0 && visible[active]) {
        event.preventDefault();
        pick(visible[active]);
      } else if (text !== null) {
        event.preventDefault();
        settle();
        close();
      }
    } else if (key === 'Escape') {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        close();
      } else if (text !== null) {
        event.preventDefault();
        setText(null);
      }
    } else if (key === 'Tab') {
      close();
    }
  }

  const footer =
    matches.length > visible.length ? `Showing ${visible.length} of ${matches.length}: keep typing to narrow the list` : undefined;
  const waiting = loadOptions && query.trim().length < minChars;

  return (
    <span className={clsx('select-wrap', 'combobox', className)} ref={popover.setReference}>
      <input
        ref={input}
        id={id}
        type="text"
        role="combobox"
        className={clsx('input', 'combobox-input', controlSize !== 'md' && `input-${controlSize}`, chosen && !disabled && 'combobox-clearable')}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listbox : undefined}
        aria-autocomplete="list"
        aria-activedescendant={open && active >= 0 && visible[active] ? optionId(listbox, active) : undefined}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        aria-invalid={ariaInvalid}
        aria-required={required || ariaRequired || undefined}
        placeholder={placeholder}
        value={shown}
        disabled={disabled}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => {
          setText(event.target.value);
          if (!loadOptions) setActive(firstEnabled(filterOptions(options, event.target.value)));
          if (!open) openList();
        }}
        onKeyDown={onKey}
        onBlur={(event) => {
          settle();
          close();
          onBlur?.(event);
        }}
      />
      {current && !disabled ? (
        <button
          type="button"
          className="select-clear"
          tabIndex={-1}
          aria-label="Clear"
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => {
            set(null, null);
            setText(null);
            input.current?.focus();
          }}
        >
          <X size={14} aria-hidden />
        </button>
      ) : null}
      <button
        type="button"
        className="combobox-toggle"
        tabIndex={-1}
        aria-label={open ? 'Close the list' : 'Open the list'}
        disabled={disabled}
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => {
          input.current?.focus();
          if (open) close();
          else openList();
        }}
      >
        <ChevronDown size={16} aria-hidden />
      </button>
      <input
        className="control-native"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        value={current ?? ''}
        onChange={() => undefined}
        onFocus={() => input.current?.focus()}
      />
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
          onClose={close}
          loading={Boolean(loadOptions) && loading}
          emptyText={waiting ? `Type ${minChars === 1 ? 'a letter' : `${minChars} letters`} to search` : failed ? 'The options could not be loaded' : emptyText}
          footer={footer}
        />
      ) : null}
    </span>
  );
});
