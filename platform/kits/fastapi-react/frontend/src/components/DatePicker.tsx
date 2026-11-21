import clsx from 'clsx';
import { CalendarDays, ChevronLeft, ChevronRight, X } from 'lucide-react';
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
  type ReactNode,
} from 'react';

import { Button, type ControlSize } from './Button';
import {
  addDays,
  addMonths,
  clampIso,
  endOfMonth,
  firstDayOfWeek,
  formatIso,
  formatPattern,
  monthGrid,
  monthNames,
  parseIso,
  parseIsoMonth,
  parseTyped,
  patternHint,
  startOfMonth,
  toIsoMonth,
  today,
  weekday,
  weekdayNames,
} from './dates';
import { useFormat } from './format';
import { PopoverPanel, trapTab, usePopover, type PopoverState } from './Popover';
import { Select, type SelectProps } from './Select';

type AriaProps = {
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false';
  'aria-required'?: boolean;
};

function mergeRefs<T>(...refs: (((node: T | null) => void) | { current: T | null } | null | undefined)[]) {
  return (node: T | null) => {
    for (const ref of refs) {
      if (typeof ref === 'function') ref(node);
      else if (ref) ref.current = node;
    }
  };
}

/* ------------------------------------------------------------------ the calendar grid */

export interface CalendarProps {
  /** The chosen day ("2026-11-21"). */
  value?: string;
  /** A range: its ends are marked and the days between shaded (DateRangePicker). */
  range?: { from?: string; to?: string };
  onSelect: (day: string) => void;
  min?: string;
  max?: string;
  /** Days that cannot be chosen (weekends, holidays). */
  isDateDisabled?: (day: string) => boolean;
  /** Months side by side (2 for a range on a wide screen). */
  months?: 1 | 2;
  /** Moves the focus to the calendar when it appears (in a popover). */
  autoFocus?: boolean;
  /** Called with the day under the pointer or the keyboard focus (range preview). */
  onFocusDay?: (day: string | null) => void;
}

/**
 * A month calendar: arrows move by day and week, Home/End to the week's ends, Page Up/Down by
 * month (with Shift by year), Enter or Space chooses. Weeks start on the locale's first day,
 * names and the title come from Intl, today is marked. Used inside the date pickers; also fine
 * on its own (a booking page).
 */
export function Calendar({ value, range, onSelect, min, max, isDateDisabled, months = 1, autoFocus, onFocusDay }: CalendarProps) {
  const { locale, timeZone } = useFormat();
  const now = today(timeZone);
  const start = clampIso(value ?? range?.from ?? now, min, max);
  const [focused, setFocused] = useState(start);
  const [shown, setShown] = useState(startOfMonth(start));
  const grid = useRef<HTMLDivElement>(null);
  const moved = useRef(Boolean(autoFocus));
  const firstDay = firstDayOfWeek(locale);
  const names = useMemo(() => weekdayNames(locale, firstDay, 'short'), [locale, firstDay]);
  const longNames = useMemo(() => weekdayNames(locale, firstDay, 'long'), [locale, firstDay]);

  const blocked = useCallback(
    (day: string) => Boolean((min && day < min) || (max && day > max) || isDateDisabled?.(day)),
    [min, max, isDateDisabled],
  );

  useEffect(() => {
    if (!moved.current) return;
    grid.current?.querySelector<HTMLButtonElement>(`[data-day="${focused}"]`)?.focus();
  }, [focused, shown]);

  function focusDay(day: string) {
    const next = clampIso(day, min, max);
    moved.current = true;
    setFocused(next);
    const last = endOfMonth(addMonths(shown, months - 1));
    if (next < shown) setShown(startOfMonth(next));
    else if (next > last) setShown(startOfMonth(addMonths(next, -(months - 1))));
    onFocusDay?.(next);
  }

  function onKeyDown(event: KeyboardEvent) {
    const offset = (weekday(focused) - firstDay + 7) % 7;
    const moves: Record<string, () => string> = {
      ArrowLeft: () => addDays(focused, -1),
      ArrowRight: () => addDays(focused, 1),
      ArrowUp: () => addDays(focused, -7),
      ArrowDown: () => addDays(focused, 7),
      Home: () => addDays(focused, -offset),
      End: () => addDays(focused, 6 - offset),
      PageUp: () => addMonths(focused, event.shiftKey ? -12 : -1),
      PageDown: () => addMonths(focused, event.shiftKey ? 12 : 1),
    };
    const move = moves[event.key];
    if (!move) return;
    event.preventDefault();
    focusDay(move());
  }

  function page(by: number) {
    moved.current = false;
    const next = startOfMonth(addMonths(shown, by));
    setShown(next);
    setFocused(clampIso(addMonths(focused, by), min, max));
  }

  const from = range?.from;
  const to = range?.to;
  const titles = Array.from({ length: months }, (_, i) => formatIso(addMonths(shown, i), locale, { month: 'long', year: 'numeric' }));

  return (
    <div className={clsx('calendar', months === 2 && 'calendar-two')} ref={grid}>
      <div className="calendar-head">
        <button
          type="button"
          className="icon-button icon-button-sm"
          aria-label="Previous month"
          disabled={Boolean(min && startOfMonth(min) >= shown)}
          onClick={() => page(-1)}
        >
          <ChevronLeft size={16} aria-hidden />
        </button>
        <div className="calendar-titles" aria-live="polite">
          {titles.map((title) => (
            <span key={title} className="calendar-title">
              {title}
            </span>
          ))}
        </div>
        <button
          type="button"
          className="icon-button icon-button-sm"
          aria-label="Next month"
          disabled={Boolean(max && endOfMonth(addMonths(shown, months - 1)) >= max)}
          onClick={() => page(1)}
        >
          <ChevronRight size={16} aria-hidden />
        </button>
      </div>
      <div className="calendar-months">
        {titles.map((title, index) => {
          const month = addMonths(shown, index);
          const days = monthGrid(month, firstDay);
          const monthKey = month.slice(0, 7);
          return (
            <table key={title} className="calendar-grid" role="grid" aria-label={title} onKeyDown={onKeyDown}>
              <thead>
                <tr>
                  {names.map((name, i) => (
                    <th key={name + i} scope="col" abbr={longNames[i]}>
                      {name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Array.from({ length: 6 }, (_, week) => (
                  <tr key={week}>
                    {days.slice(week * 7, week * 7 + 7).map((day) => {
                      const outside = day.slice(0, 7) !== monthKey;
                      if (outside && months === 2) return <td key={day} role="gridcell" />;
                      const selected = day === value || day === from || day === to;
                      const between = Boolean(from && to && day > from && day < to);
                      const disabled = blocked(day);
                      return (
                        <td
                          key={day}
                          role="gridcell"
                          aria-selected={selected || between || undefined}
                          className={clsx(between && 'calendar-between', day === from && to && 'calendar-from', day === to && from && 'calendar-to')}
                        >
                          <button
                            type="button"
                            data-day={day}
                            className={clsx(
                              'calendar-day',
                              outside && 'calendar-outside',
                              selected && 'calendar-selected',
                              day === now && 'calendar-today',
                            )}
                            tabIndex={day === focused ? 0 : -1}
                            aria-label={formatIso(day, locale, { dateStyle: 'full' })}
                            aria-current={day === now ? 'date' : undefined}
                            disabled={disabled}
                            onClick={() => onSelect(day)}
                            onMouseEnter={() => onFocusDay?.(day)}
                            onFocus={() => setFocused(day)}
                          >
                            {Number(day.slice(8))}
                          </button>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          );
        })}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ shared popover dialog */

function PickerDialog({
  popover,
  label,
  onClose,
  className,
  children,
}: {
  popover: PopoverState;
  label: string;
  onClose: () => void;
  className?: string;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  return (
    <PopoverPanel
      ref={panel}
      popover={popover}
      role="dialog"
      aria-label={label}
      className={clsx('picker-popover', className)}
      onBackdrop={onClose}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          onClose();
          return;
        }
        trapTab(event, panel.current);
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
      {children}
    </PopoverPanel>
  );
}

/* ------------------------------------------------------------------ DatePicker */

export interface DatePickerProps extends AriaProps {
  id?: string;
  /** Submitted with the form as ISO text ("2026-11-21"). */
  name?: string;
  /** ISO text, "" for none (the native date input's value). */
  value?: string;
  defaultValue?: string;
  onChange?: (value: string) => void;
  min?: string;
  max?: string;
  isDateDisabled?: (day: string) => boolean;
  disabled?: boolean;
  required?: boolean;
  form?: string;
  /** Default: the date pattern ("dd/mm/yyyy"). */
  placeholder?: string;
  controlSize?: ControlSize;
  className?: string;
  onBlur?: FocusEventHandler<HTMLInputElement>;
}

/**
 * A date: typed in the person's format ("21/11/2026", "21 Nov 2026", or ISO) or picked on the
 * calendar that the button (or Alt+Down) opens. Shown in the person's date format (Account >
 * Profile, else the locale's). The value is ISO text ("2026-11-21"), like a native date input.
 */
export const DatePicker = forwardRef<HTMLInputElement, DatePickerProps>(function DatePicker(props, ref) {
  const {
    id,
    name,
    value,
    defaultValue,
    onChange,
    min,
    max,
    isDateDisabled,
    disabled,
    required,
    form,
    placeholder,
    controlSize = 'md',
    className,
    onBlur,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const { locale, datePattern } = useFormat();
  const controlled = value !== undefined;
  const [own, setOwn] = useState(defaultValue ?? '');
  const current = controlled ? (value ?? '') : own;
  const [text, setText] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const native = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => input.current as HTMLInputElement);
  const close = useCallback((refocus = true) => {
    setOpen(false);
    if (refocus) input.current?.focus();
  }, []);
  const popover = usePopover({ open, onDismiss: () => close(false) });

  const typed = text === null ? null : text.trim() === '' ? '' : parseTyped(text, datePattern, locale);
  const outOfRange = Boolean(typed && ((min && typed < min) || (max && typed > max) || isDateDisabled?.(typed)));
  const badText = text !== null && text.trim() !== '' && (typed === null || outOfRange);

  useEffect(() => {
    native.current?.setCustomValidity(badText ? `Enter a date as ${patternHint(datePattern)}` : '');
  }, [badText, datePattern]);

  function set(next: string) {
    if (!controlled) setOwn(next);
    if (next !== current) onChange?.(next);
  }

  function settle() {
    if (text === null) return;
    if (typed !== null && !outOfRange) {
      set(typed);
      setText(null);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if ((event.altKey && event.key === 'ArrowDown') || (event.key === 'ArrowDown' && !text)) {
      event.preventDefault();
      setOpen(true);
    } else if (event.key === 'Enter' && text !== null) {
      event.preventDefault();
      settle();
    } else if (event.key === 'Escape' && text !== null) {
      event.preventDefault();
      setText(null);
    }
  }

  const display = text ?? formatPattern(current, datePattern, locale);
  const spoken = current ? formatIso(current, locale, { dateStyle: 'full' }) : '';
  return (
    <span className={clsx('select-wrap', 'date-field', className)} ref={popover.setReference}>
      <input
        ref={input}
        id={id}
        type="text"
        className={clsx('input', 'date-input', controlSize !== 'md' && `input-${controlSize}`)}
        value={display}
        placeholder={placeholder ?? patternHint(datePattern)}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        aria-invalid={badText || ariaInvalid || undefined}
        aria-required={required || ariaRequired || undefined}
        disabled={disabled}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        onBlur={(event) => {
          settle();
          onBlur?.(event);
        }}
      />
      <button
        type="button"
        className="date-button"
        aria-label={spoken ? `Change the date, ${spoken}` : 'Choose a date'}
        aria-haspopup="dialog"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <CalendarDays size={16} aria-hidden />
      </button>
      <input
        ref={native}
        className="control-native"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        value={current}
        onChange={() => undefined}
        onFocus={() => input.current?.focus()}
      />
      {open ? (
        <PickerDialog popover={popover} label="Choose a date" onClose={() => close()}>
          <Calendar
            value={parseIso(current) ? current : undefined}
            min={min}
            max={max}
            isDateDisabled={isDateDisabled}
            autoFocus
            onSelect={(day) => {
              set(day);
              setText(null);
              close();
            }}
          />
          <div className="picker-footer">
            <Button
              size="sm"
              variant="ghost"
              disabled={Boolean((min && today() < min) || (max && today() > max))}
              onClick={() => {
                set(today());
                setText(null);
                close();
              }}
            >
              Today
            </Button>
            {current && !required ? (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  set('');
                  setText(null);
                  close();
                }}
              >
                Clear
              </Button>
            ) : null}
          </div>
        </PickerDialog>
      ) : null}
    </span>
  );
});

/* ------------------------------------------------------------------ DateRangePicker */

export interface DateRange {
  from: string;
  to: string;
}

export interface RangePreset {
  label: string;
  range: (today: string) => DateRange;
}

export const DEFAULT_RANGE_PRESETS: RangePreset[] = [
  { label: 'Today', range: (t) => ({ from: t, to: t }) },
  { label: 'Last 7 days', range: (t) => ({ from: addDays(t, -6), to: t }) },
  { label: 'Last 30 days', range: (t) => ({ from: addDays(t, -29), to: t }) },
  { label: 'This month', range: (t) => ({ from: startOfMonth(t), to: endOfMonth(t) }) },
  { label: 'Last month', range: (t) => ({ from: startOfMonth(addMonths(t, -1)), to: endOfMonth(addMonths(t, -1)) }) },
  { label: 'This year', range: (t) => ({ from: `${t.slice(0, 4)}-01-01`, to: `${t.slice(0, 4)}-12-31` }) },
];

export interface DateRangePickerProps extends AriaProps {
  id?: string;
  value?: DateRange | null;
  defaultValue?: DateRange | null;
  onChange?: (range: DateRange | null) => void;
  min?: string;
  max?: string;
  isDateDisabled?: (day: string) => boolean;
  /** Quick ranges beside the calendar; `false` for none. */
  presets?: RangePreset[] | false;
  /** Submitted with the form as two fields: [from, to] names. */
  names?: [string, string];
  placeholder?: string;
  clearable?: boolean;
  disabled?: boolean;
  required?: boolean;
  controlSize?: ControlSize;
  className?: string;
}

function formatRange(range: DateRange, locale: string): string {
  const format = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeZone: 'UTC' }) as Intl.DateTimeFormat & {
    formatRange?: (a: Date, b: Date) => string;
  };
  const a = new Date(`${range.from}T00:00:00Z`);
  const b = new Date(`${range.to}T00:00:00Z`);
  return format.formatRange ? format.formatRange(a, b) : `${format.format(a)} – ${format.format(b)}`;
}

/**
 * A period: two months side by side (one on a phone), the first click its start, the second its
 * end (the days between shaded as the pointer moves), plus quick ranges ("Last 30 days").
 * The value is `{ from, to }` in ISO text, or null.
 */
export function DateRangePicker(props: DateRangePickerProps) {
  const {
    id,
    value,
    defaultValue,
    onChange,
    min,
    max,
    isDateDisabled,
    presets = DEFAULT_RANGE_PRESETS,
    names,
    placeholder = 'Choose dates',
    clearable = true,
    disabled,
    required,
    controlSize = 'md',
    className,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const { locale, timeZone } = useFormat();
  const controlled = value !== undefined;
  const [own, setOwn] = useState<DateRange | null>(defaultValue ?? null);
  const current = controlled ? (value ?? null) : own;
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const close = useCallback((refocus = true) => {
    setOpen(false);
    setStart(null);
    setHover(null);
    if (refocus) trigger.current?.focus();
  }, []);
  const popover = usePopover({ open, onDismiss: () => close(false) });

  function set(next: DateRange | null) {
    if (!controlled) setOwn(next);
    onChange?.(next);
  }

  function choose(day: string) {
    if (!start) {
      setStart(day);
      return;
    }
    set(day < start ? { from: day, to: start } : { from: start, to: day });
    close();
  }

  const preview = start ? (hover && hover !== start ? (hover < start ? { from: hover, to: start } : { from: start, to: hover }) : { from: start }) : current ?? undefined;
  const now = today(timeZone);
  return (
    <span className={clsx('select-wrap', className)}>
      <button
        ref={mergeRefs(trigger, popover.setReference)}
        id={id}
        type="button"
        className={clsx('input', 'select-trigger', controlSize !== 'md' && `input-${controlSize}`, clearable && current && 'select-clearable')}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        aria-invalid={ariaInvalid}
        aria-required={required || ariaRequired || undefined}
        disabled={disabled}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <span className="select-value">
          {current ? <span className="option-label">{formatRange(current, locale)}</span> : <span className="select-placeholder">{placeholder}</span>}
        </span>
        <CalendarDays className="select-icon" size={16} aria-hidden />
      </button>
      {clearable && current && !disabled ? (
        <button
          type="button"
          className="select-clear"
          tabIndex={-1}
          aria-label="Clear the dates"
          onClick={() => {
            set(null);
            trigger.current?.focus();
          }}
        >
          <X size={14} aria-hidden />
        </button>
      ) : null}
      {names ? (
        <>
          <input type="hidden" name={names[0]} value={current?.from ?? ''} />
          <input type="hidden" name={names[1]} value={current?.to ?? ''} />
        </>
      ) : null}
      {open ? (
        <PickerDialog popover={popover} label="Choose dates" onClose={() => close()} className="range-popover">
          <div className="range-body">
            {presets && presets.length ? (
              <div className="range-presets" role="group" aria-label="Quick ranges">
                {presets.map((preset) => {
                  const range = preset.range(now);
                  const chosen = current?.from === range.from && current?.to === range.to;
                  return (
                    <button
                      key={preset.label}
                      type="button"
                      className={clsx('range-preset', chosen && 'range-preset-active')}
                      aria-pressed={chosen}
                      onClick={() => {
                        set({ from: clampIso(range.from, min, max), to: clampIso(range.to, min, max) });
                        close();
                      }}
                    >
                      {preset.label}
                    </button>
                  );
                })}
              </div>
            ) : null}
            <div>
              <Calendar
                range={preview}
                min={min}
                max={max}
                isDateDisabled={isDateDisabled}
                months={popover.isSheet ? 1 : 2}
                autoFocus
                onSelect={choose}
                onFocusDay={(day) => start && setHover(day)}
              />
              <p className="range-hint" aria-live="polite">
                {start ? `From ${formatIso(start, locale, { dateStyle: 'medium' })}: now choose the last day.` : 'Choose the first day.'}
              </p>
            </div>
          </div>
        </PickerDialog>
      ) : null}
    </span>
  );
}

/* ------------------------------------------------------------------ MonthPicker */

export interface MonthPickerProps extends AriaProps {
  id?: string;
  name?: string;
  /** "2026-11", "" for none (the native month input's value). */
  value?: string;
  defaultValue?: string;
  onChange?: (value: string) => void;
  min?: string;
  max?: string;
  placeholder?: string;
  clearable?: boolean;
  disabled?: boolean;
  required?: boolean;
  form?: string;
  controlSize?: ControlSize;
  className?: string;
}

/**
 * A month ("November 2026"): a filter for a report or a statement period. Opens a year with
 * its twelve months; arrows move, Page Up/Down change the year, Enter chooses.
 */
export function MonthPicker(props: MonthPickerProps) {
  const {
    id,
    name,
    value,
    defaultValue,
    onChange,
    min,
    max,
    placeholder = 'Choose a month',
    clearable,
    disabled,
    required,
    form,
    controlSize = 'md',
    className,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const { locale, timeZone } = useFormat();
  const controlled = value !== undefined;
  const [own, setOwn] = useState(defaultValue ?? '');
  const current = controlled ? (value ?? '') : own;
  const parsed = parseIsoMonth(current);
  const now = today(timeZone).slice(0, 7);
  const [open, setOpen] = useState(false);
  const [focused, setFocused] = useState(current || now);
  const trigger = useRef<HTMLButtonElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const short = useMemo(() => monthNames(locale, 'short'), [locale]);
  const long = useMemo(() => monthNames(locale, 'long'), [locale]);
  const close = useCallback((refocus = true) => {
    setOpen(false);
    if (refocus) trigger.current?.focus();
  }, []);
  const popover = usePopover({ open, onDismiss: () => close(false) });

  useEffect(() => {
    if (open) grid.current?.querySelector<HTMLButtonElement>(`[data-month="${focused}"]`)?.focus();
  }, [open, focused]);

  function set(next: string) {
    if (!controlled) setOwn(next);
    if (next !== current) onChange?.(next);
  }

  function shift(month: string, by: number): string {
    const m = parseIsoMonth(month) ?? { y: 2026, m: 1 };
    const index = m.y * 12 + m.m - 1 + by;
    const next = toIsoMonth(Math.floor(index / 12), (index % 12) + 1);
    if (min && next < min) return min;
    if (max && next > max) return max;
    return next;
  }

  function onKeyDown(event: KeyboardEvent) {
    const m = parseIsoMonth(focused)?.m ?? 1;
    const moves: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -3, ArrowDown: 3, PageUp: -12, PageDown: 12, Home: 1 - m, End: 12 - m };
    if (!(event.key in moves)) return;
    event.preventDefault();
    setFocused(shift(focused, moves[event.key]));
  }

  const year = (parseIsoMonth(focused) ?? { y: Number(now.slice(0, 4)) }).y;
  const label = parsed ? formatIso(`${current}-01`, locale, { month: 'long', year: 'numeric' }) : '';
  return (
    <span className={clsx('select-wrap', className)}>
      <button
        ref={mergeRefs(trigger, popover.setReference)}
        id={id}
        type="button"
        className={clsx('input', 'select-trigger', controlSize !== 'md' && `input-${controlSize}`, clearable && parsed && 'select-clearable')}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        aria-invalid={ariaInvalid}
        aria-required={required || ariaRequired || undefined}
        disabled={disabled}
        onClick={() => {
          if (open) return close();
          setFocused(current || (min && now < min ? min : max && now > max ? max : now));
          setOpen(true);
        }}
      >
        <span className="select-value">{label ? <span className="option-label">{label}</span> : <span className="select-placeholder">{placeholder}</span>}</span>
        <CalendarDays className="select-icon" size={16} aria-hidden />
      </button>
      {clearable && parsed && !disabled ? (
        <button type="button" className="select-clear" tabIndex={-1} aria-label="Clear the month" onClick={() => set('')}>
          <X size={14} aria-hidden />
        </button>
      ) : null}
      <input
        className="control-native"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        value={current}
        onChange={() => undefined}
        onFocus={() => trigger.current?.focus()}
      />
      {open ? (
        <PickerDialog popover={popover} label="Choose a month" onClose={() => close()}>
          <div className="calendar month-calendar" ref={grid}>
            <div className="calendar-head">
              <button
                type="button"
                className="icon-button icon-button-sm"
                aria-label="Previous year"
                disabled={Boolean(min && Number(min.slice(0, 4)) >= year)}
                onClick={() => setFocused(shift(focused, -12))}
              >
                <ChevronLeft size={16} aria-hidden />
              </button>
              <span className="calendar-title" id={titleId} aria-live="polite">
                {year}
              </span>
              <button
                type="button"
                className="icon-button icon-button-sm"
                aria-label="Next year"
                disabled={Boolean(max && Number(max.slice(0, 4)) <= year)}
                onClick={() => setFocused(shift(focused, 12))}
              >
                <ChevronRight size={16} aria-hidden />
              </button>
            </div>
            <div className="month-grid" role="grid" aria-labelledby={titleId} onKeyDown={onKeyDown}>
              {[0, 1, 2, 3].map((row) => (
                <div key={row} role="row" className="month-row">
                  {[0, 1, 2].map((col) => {
                    const m = row * 3 + col + 1;
                    const month = toIsoMonth(year, m);
                    const blocked = Boolean((min && month < min) || (max && month > max));
                    return (
                      <span key={month} role="gridcell" aria-selected={month === current || undefined}>
                        <button
                          type="button"
                          data-month={month}
                          className={clsx('calendar-day', 'month-cell', month === current && 'calendar-selected', month === now && 'calendar-today')}
                          tabIndex={month === focused ? 0 : -1}
                          aria-label={`${long[m - 1]} ${year}`}
                          aria-current={month === now ? 'date' : undefined}
                          disabled={blocked}
                          onFocus={() => setFocused(month)}
                          onClick={() => {
                            set(month);
                            close();
                          }}
                        >
                          {short[m - 1]}
                        </button>
                      </span>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        </PickerDialog>
      ) : null}
    </span>
  );
}

/* ------------------------------------------------------------------ TimePicker */

export interface TimePickerProps extends Omit<SelectProps, 'options' | 'children' | 'onChange' | 'onValueChange' | 'searchable'> {
  /** "14:30", "" for none (the native time input's value). */
  onChange?: (value: string) => void;
  /** Minutes between the times listed (default 15). */
  step?: number;
  /** The first and last times listed ("09:00", "18:00"). */
  min?: string;
  max?: string;
}

function minutes(value: string | undefined, fallback: number): number {
  const match = /^(\d{2}):(\d{2})$/.exec(value ?? '');
  return match ? Number(match[1]) * 60 + Number(match[2]) : fallback;
}

/**
 * A time of day, chosen from a list every `step` minutes in the locale's clock (2:30 PM, 14:30);
 * typing filters it ("2:3"). The value is "HH:mm", like a native time input.
 */
export const TimePicker = forwardRef<HTMLSelectElement, TimePickerProps>(function TimePicker(
  { onChange, step = 15, min, max, value, defaultValue, placeholder = 'Choose a time', ...rest },
  ref,
) {
  const { locale } = useFormat();
  const options = useMemo(() => {
    // A 24-hour clock writes 09:00; a 12-hour one 9:00 AM.
    const cycle = (new Intl.DateTimeFormat(locale, { hour: 'numeric' }).resolvedOptions() as { hourCycle?: string }).hourCycle;
    const hour = cycle === 'h23' || cycle === 'h24' ? '2-digit' : 'numeric';
    const format = new Intl.DateTimeFormat(locale, { hour, minute: '2-digit', timeZone: 'UTC' });
    const label = (total: number) => format.format(new Date(Date.UTC(2000, 0, 1, Math.floor(total / 60), total % 60)));
    const iso = (total: number) => `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
    const list: { value: string; label: string }[] = [];
    for (let t = minutes(min, 0); t <= minutes(max, 24 * 60 - 1); t += Math.max(1, step)) list.push({ value: iso(t), label: label(t) });
    const chosen = value ?? defaultValue;
    if (chosen && !list.some((option) => option.value === chosen) && /^\d{2}:\d{2}$/.test(chosen)) {
      list.push({ value: chosen, label: label(minutes(chosen, 0)) });
      list.sort((a, b) => a.value.localeCompare(b.value));
    }
    return list;
  }, [locale, step, min, max, value, defaultValue]);
  return (
    <Select
      ref={ref}
      {...rest}
      value={value}
      defaultValue={defaultValue}
      placeholder={placeholder}
      options={options}
      searchPlaceholder="Type a time"
      onValueChange={(next) => onChange?.(next)}
    />
  );
});
