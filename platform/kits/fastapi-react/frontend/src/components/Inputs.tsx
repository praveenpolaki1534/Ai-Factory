import clsx from 'clsx';
import { Eye, EyeOff, Minus, Plus } from 'lucide-react';
import {
  forwardRef,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type FocusEventHandler,
  type KeyboardEvent,
  type ReactNode,
} from 'react';

import type { ControlSize } from './Button';
import { Input, type InputProps } from './Field';
import { useFormat } from './format';

type AriaProps = {
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false';
  'aria-required'?: boolean;
};

/* ------------------------------------------------------------------ NumberInput */

export interface NumberInputProps extends AriaProps {
  id?: string;
  /** Submitted with the form as plain digits ("1234.5"). */
  name?: string;
  value?: number | null;
  defaultValue?: number | null;
  onChange?: (value: number | null) => void;
  min?: number;
  max?: number;
  /** What the arrow keys and the stepper add (default 1; Shift or Page Up/Down: ten times). */
  step?: number;
  /** Decimal places kept and shown (0 for whole numbers). */
  precision?: number;
  /** Before the number, inside the control: "₹", "$". */
  prefix?: ReactNode;
  /** After it: "%", "kg", "days". */
  suffix?: ReactNode;
  /** − and + buttons at the end. */
  stepper?: boolean;
  /** Thousands separators while not editing (default true). */
  grouping?: boolean;
  placeholder?: string;
  disabled?: boolean;
  readOnly?: boolean;
  required?: boolean;
  form?: string;
  controlSize?: ControlSize;
  className?: string;
  onBlur?: FocusEventHandler<HTMLInputElement>;
}

function separators(locale: string) {
  const parts = new Intl.NumberFormat(locale).formatToParts(12345.6);
  return {
    group: parts.find((part) => part.type === 'group')?.value ?? ',',
    decimal: parts.find((part) => part.type === 'decimal')?.value ?? '.',
  };
}

/** A typed number in `locale` ("1,23,456.50", "1.234,5"), or null when it is not one. */
export function parseNumber(text: string, locale: string): number | null {
  const { group, decimal } = separators(locale);
  // \s also matches the no-break spaces that group digits in fr-FR ("1 234,5").
  let clean = text.trim().replace(/\s/g, '');
  if (!clean) return null;
  if (group.trim()) clean = clean.split(group).join('');
  clean = clean.replace(decimal, '.');
  if (!/^[-+]?(\d+\.?\d*|\.\d+)$/.test(clean)) return null;
  const number = Number(clean);
  return Number.isFinite(number) ? number : null;
}

/**
 * A number: typed freely in the person's number format, shown with separators, kept within
 * min/max and to `precision` decimals. Arrow keys step it (a spin button for screen readers);
 * `prefix`/`suffix` put a currency or a unit inside the control; `stepper` adds − and +.
 *
 *   <Field label="Price"><NumberInput prefix="₹" precision={2} min={0} value={price} onChange={setPrice} /></Field>
 */
export const NumberInput = forwardRef<HTMLInputElement, NumberInputProps>(function NumberInput(props, ref) {
  const {
    id,
    name,
    value,
    defaultValue,
    onChange,
    min,
    max,
    step = 1,
    precision,
    prefix,
    suffix,
    stepper,
    grouping = true,
    placeholder,
    disabled,
    readOnly,
    required,
    form,
    controlSize = 'md',
    className,
    onBlur,
    'aria-label': ariaLabel,
    'aria-labelledby': ariaLabelledBy,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const { numberLocale } = useFormat();
  const controlled = value !== undefined;
  const [own, setOwn] = useState<number | null>(defaultValue ?? null);
  const current = controlled ? (value ?? null) : own;
  const [text, setText] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => input.current as HTMLInputElement);

  const format = useMemo(
    () =>
      new Intl.NumberFormat(numberLocale, {
        useGrouping: grouping,
        minimumFractionDigits: precision,
        maximumFractionDigits: precision ?? 20,
      }),
    [numberLocale, grouping, precision],
  );
  const plain = useMemo(
    () => new Intl.NumberFormat(numberLocale, { useGrouping: false, maximumFractionDigits: precision ?? 20 }),
    [numberLocale, precision],
  );

  function tidy(number: number): number {
    let next = number;
    if (min !== undefined) next = Math.max(min, next);
    if (max !== undefined) next = Math.min(max, next);
    if (precision !== undefined) next = Number(next.toFixed(precision));
    return next;
  }

  function set(next: number | null) {
    if (!controlled) setOwn(next);
    if (next !== current) onChange?.(next);
  }

  function settle() {
    if (text === null) return;
    const parsed = parseNumber(text, numberLocale);
    if (text.trim() === '') set(null);
    else if (parsed !== null) set(tidy(parsed));
    setText(null);
  }

  function bump(direction: 1 | -1, times = 1) {
    if (disabled || readOnly) return;
    const base = text !== null ? (parseNumber(text, numberLocale) ?? current ?? 0) : (current ?? min ?? 0);
    const next = tidy(Number((base + direction * step * times).toFixed(10)));
    set(next);
    if (text !== null) setText(plain.format(next));
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    const key = event.key;
    if (key === 'ArrowUp' || key === 'ArrowDown') {
      event.preventDefault();
      bump(key === 'ArrowUp' ? 1 : -1, event.shiftKey ? 10 : 1);
    } else if (key === 'PageUp' || key === 'PageDown') {
      event.preventDefault();
      bump(key === 'PageUp' ? 1 : -1, 10);
    } else if (key === 'Home' && min !== undefined) {
      event.preventDefault();
      set(min);
      setText(null);
    } else if (key === 'End' && max !== undefined) {
      event.preventDefault();
      set(max);
      setText(null);
    } else if (key === 'Enter') {
      settle();
    }
  }

  const display = text ?? (current === null ? '' : format.format(current));
  const typedBad = text !== null && text.trim() !== '' && parseNumber(text, numberLocale) === null;
  return (
    <span
      className={clsx(
        'input',
        'affix-field',
        controlSize !== 'md' && `input-${controlSize}`,
        disabled && 'affix-disabled',
        (typedBad || ariaInvalid === true || ariaInvalid === 'true') && 'affix-invalid',
        className,
      )}
    >
      {prefix ? <span className="affix affix-prefix">{prefix}</span> : null}
      <input
        ref={input}
        id={id}
        type="text"
        inputMode={precision === 0 ? 'numeric' : 'decimal'}
        role="spinbutton"
        className="affix-input number-input"
        value={display}
        placeholder={placeholder}
        aria-valuenow={current ?? undefined}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuetext={current === null ? undefined : `${typeof prefix === 'string' ? prefix : ''}${format.format(current)}${typeof suffix === 'string' ? ` ${suffix}` : ''}`}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-describedby={ariaDescribedBy}
        aria-invalid={typedBad || ariaInvalid || undefined}
        aria-required={required || ariaRequired || undefined}
        disabled={disabled}
        readOnly={readOnly}
        autoComplete="off"
        onFocus={() => setText(current === null ? '' : plain.format(current))}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        onBlur={(event) => {
          settle();
          onBlur?.(event);
        }}
      />
      {suffix ? <span className="affix affix-suffix">{suffix}</span> : null}
      {stepper && !readOnly ? (
        <span className="spin-buttons">
          <button
            type="button"
            className="spin-button"
            tabIndex={-1}
            aria-label="Decrease"
            disabled={disabled || (min !== undefined && current !== null && current <= min)}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => bump(-1)}
          >
            <Minus size={14} aria-hidden />
          </button>
          <button
            type="button"
            className="spin-button"
            tabIndex={-1}
            aria-label="Increase"
            disabled={disabled || (max !== undefined && current !== null && current >= max)}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => bump(1)}
          >
            <Plus size={14} aria-hidden />
          </button>
        </span>
      ) : null}
      <input
        className="control-native"
        aria-hidden="true"
        tabIndex={-1}
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        value={current === null ? '' : String(current)}
        onChange={() => undefined}
        onFocus={() => input.current?.focus()}
      />
    </span>
  );
});

/* ------------------------------------------------------------------ PasswordInput */

const COMMON = ['password', 'passw0rd', '123456', '12345678', 'qwerty', 'letmein', 'welcome', 'admin', 'iloveyou', 'abc123', '111111'];

export interface PasswordStrength {
  /** 0 (very weak) to 4 (strong). */
  score: 0 | 1 | 2 | 3 | 4;
  label: 'Too short' | 'Weak' | 'Fair' | 'Good' | 'Strong';
  /** What would make it stronger, when it is not strong. */
  hint?: string;
}

/**
 * A quick estimate of a password's strength from its length and variety, lowered for common
 * passwords and repeats. A hint for the person, not a security check: the server decides.
 */
export function passwordStrength(password: string, minLength = 8): PasswordStrength {
  if (password.length < minLength) return { score: 0, label: 'Too short', hint: `Use at least ${minLength} characters.` };
  const lower = password.toLowerCase();
  let score = 1;
  if (password.length >= 12) score += 1;
  if (password.length >= 16) score += 1;
  const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((kind) => kind.test(password)).length;
  score += kinds >= 3 ? 1 : 0;
  score += kinds === 4 ? 1 : 0;
  if (COMMON.some((word) => lower.includes(word)) || /(.)\1{3,}/.test(password) || /^(?:0123|1234|2345|3456|4567|5678|6789|abcd)/i.test(password)) {
    score = Math.min(score, 1);
  }
  const clamped = Math.max(1, Math.min(4, score)) as 1 | 2 | 3 | 4;
  const labels = { 1: 'Weak', 2: 'Fair', 3: 'Good', 4: 'Strong' } as const;
  const hint =
    clamped >= 4
      ? undefined
      : password.length < 12
        ? 'A longer password, such as a short phrase, is stronger.'
        : 'Mix capitals, numbers and symbols, and avoid common words.';
  return { score: clamped, label: labels[clamped], hint };
}

export interface PasswordInputProps extends Omit<InputProps, 'type'> {
  /** A strength meter under the control (for a new password). */
  showStrength?: boolean;
  /** The length below which the meter says "Too short" (default 8). */
  minLength?: number;
}

/**
 * A password with a Show / Hide switch (the text stays private by default), a Caps Lock
 * warning, and optionally a strength meter for a new password. Pair `autoComplete=
 * "new-password"` or "current-password". The switch's name never says "password", so the field
 * stays the only element labelled Password (tests and browsers find the field by its label).
 */
export const PasswordInput = forwardRef<HTMLInputElement, PasswordInputProps>(function PasswordInput(
  { showStrength, minLength = 8, className, value, defaultValue, onChange, onKeyDown, onKeyUp, disabled, ...rest },
  ref,
) {
  const [visible, setVisible] = useState(false);
  const [caps, setCaps] = useState(false);
  const checkCaps = (event: KeyboardEvent<HTMLInputElement>) => setCaps(event.getModifierState?.('CapsLock') ?? false);
  const [own, setOwn] = useState(String(defaultValue ?? ''));
  const text = value !== undefined ? String(value) : own;
  const meterId = useId();
  const strength = showStrength && text ? passwordStrength(text, minLength) : null;
  const describedBy = clsx(rest['aria-describedby'], strength && meterId) || undefined;
  return (
    <span className={clsx('password-field', className)}>
      <span className="password-control">
        <Input
          ref={ref}
          {...rest}
          type={visible ? 'text' : 'password'}
          className="password-input"
          value={value}
          defaultValue={value === undefined ? defaultValue : undefined}
          disabled={disabled}
          aria-describedby={describedBy}
          spellCheck={false}
          autoCapitalize="off"
          onChange={(event) => {
            if (value === undefined) setOwn(event.target.value);
            onChange?.(event);
          }}
          onKeyDown={(event) => {
            checkCaps(event);
            onKeyDown?.(event);
          }}
          onKeyUp={(event) => {
            checkCaps(event);
            onKeyUp?.(event);
          }}
          onBlur={(event) => {
            setCaps(false);
            rest.onBlur?.(event);
          }}
        />
        <button
          type="button"
          className="password-toggle"
          aria-controls={rest.id}
          disabled={disabled}
          onClick={() => setVisible(!visible)}
        >
          {visible ? <EyeOff size={16} aria-hidden /> : <Eye size={16} aria-hidden />}
          <span>{visible ? 'Hide' : 'Show'}</span>
        </button>
      </span>
      {caps ? (
        <span className="password-caps" role="status">
          Caps Lock is on
        </span>
      ) : null}
      {strength ? (
        <span className={clsx('strength', `strength-${strength.score}`)} id={meterId} aria-live="polite">
          <span className="strength-bars" aria-hidden>
            {[1, 2, 3, 4].map((bar) => (
              <span key={bar} className={clsx('strength-bar', bar <= strength.score && 'strength-bar-on')} />
            ))}
          </span>
          <span className="strength-text">
            Strength: <strong>{strength.label}</strong>
            {strength.hint ? `. ${strength.hint}` : null}
          </span>
        </span>
      ) : null}
    </span>
  );
});
