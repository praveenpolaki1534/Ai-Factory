import clsx from 'clsx';
import { Check, CircleAlert, Minus } from 'lucide-react';
import { forwardRef, useEffect, useId, useImperativeHandle, useRef, type InputHTMLAttributes, type ReactNode } from 'react';

interface ChoiceProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'size'> {
  /** The visible label, to the right of the box: clicking it toggles the control. */
  label: ReactNode;
  /** A second, muted line under the label. */
  description?: ReactNode;
}

function ChoiceText({ label, description, descriptionId }: { label: ReactNode; description?: ReactNode; descriptionId: string }) {
  return (
    <span className="choice-text">
      <span className="choice-label">{label}</span>
      {description ? (
        <span className="choice-description" id={descriptionId}>
          {description}
        </span>
      ) : null}
    </span>
  );
}

export interface CheckboxProps extends ChoiceProps {
  /** Some but not all of a group are checked (a "select all" box). */
  indeterminate?: boolean;
}

/** A checkbox with its label: for a yes/no choice that takes effect when the form is saved. */
export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(function Checkbox(
  { label, description, indeterminate = false, className, ...rest },
  ref,
) {
  const inner = useRef<HTMLInputElement>(null);
  const descriptionId = useId();
  useImperativeHandle(ref, () => inner.current as HTMLInputElement);
  useEffect(() => {
    if (inner.current) inner.current.indeterminate = indeterminate;
  }, [indeterminate]);
  return (
    <label className={clsx('choice', 'choice-checkbox', className)}>
      <input
        ref={inner}
        type="checkbox"
        className="choice-input"
        aria-describedby={description ? descriptionId : undefined}
        {...rest}
      />
      <span className="choice-box" aria-hidden>
        {indeterminate ? <Minus size={14} strokeWidth={3} /> : <Check size={14} strokeWidth={3} />}
      </span>
      <ChoiceText label={label} description={description} descriptionId={descriptionId} />
    </label>
  );
});

/** One option of a RadioGroup (or of your own group with a shared `name`). */
export const Radio = forwardRef<HTMLInputElement, ChoiceProps>(function Radio({ label, description, className, ...rest }, ref) {
  const descriptionId = useId();
  return (
    <label className={clsx('choice', 'choice-radio', className)}>
      <input ref={ref} type="radio" className="choice-input" aria-describedby={description ? descriptionId : undefined} {...rest} />
      <span className="choice-box" aria-hidden>
        <span className="choice-dot" />
      </span>
      <ChoiceText label={label} description={description} descriptionId={descriptionId} />
    </label>
  );
});

/** An on/off switch that takes effect at once (a setting), with its label. */
export const Switch = forwardRef<HTMLInputElement, ChoiceProps>(function Switch({ label, description, className, ...rest }, ref) {
  const descriptionId = useId();
  return (
    <label className={clsx('choice', 'switch', className)}>
      <input
        ref={ref}
        type="checkbox"
        role="switch"
        className="choice-input"
        aria-describedby={description ? descriptionId : undefined}
        {...rest}
      />
      <span className="switch-track" aria-hidden>
        <span className="switch-thumb" />
      </span>
      <ChoiceText label={label} description={description} descriptionId={descriptionId} />
    </label>
  );
});

export interface ChoiceGroupProps {
  /** The question the options answer, shown like a Field's label. */
  label: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  required?: boolean;
  /** Side by side (two or three short options) instead of one under the other. */
  inline?: boolean;
  span?: 1 | 2 | 'full';
  /** "radiogroup" for radios (RadioGroup sets it); "group" for checkboxes. */
  role?: 'group' | 'radiogroup';
  children: ReactNode;
}

/** Checkboxes or radios under one label, laid out like a Field (it lines up in a FormGrid). */
export function ChoiceGroup({ label, hint, error, required, inline, span = 1, role = 'group', children }: ChoiceGroupProps) {
  const id = useId();
  const message = error || hint;
  return (
    <div className={clsx('field', error && 'field-invalid', span === 2 && 'field-span-2', span === 'full' && 'field-span-full')}>
      <span className="field-label" id={`${id}-label`}>
        {label}
        {required ? (
          <span className="field-required" aria-hidden>
            *
          </span>
        ) : null}
      </span>
      <div
        role={role}
        aria-labelledby={`${id}-label`}
        aria-describedby={message ? `${id}-message` : undefined}
        aria-required={role === 'radiogroup' ? required || undefined : undefined}
        aria-invalid={role === 'radiogroup' ? Boolean(error) || undefined : undefined}
        className={clsx('choice-group', inline && 'choice-group-inline')}
      >
        {children}
      </div>
      {error ? (
        <p className="field-message field-error" id={`${id}-message`} role="alert">
          <CircleAlert size={14} aria-hidden />
          {error}
        </p>
      ) : hint ? (
        <p className="field-message field-hint" id={`${id}-message`}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export interface RadioOption {
  value: string;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
}

export interface RadioGroupProps extends Omit<ChoiceGroupProps, 'children' | 'role'> {
  name?: string;
  value: string;
  onChange: (value: string) => void;
  options: RadioOption[];
}

/** One choice out of a few (two to five) visible options; a Select for more. */
export function RadioGroup({ name, value, onChange, options, ...group }: RadioGroupProps) {
  const fallback = useId();
  return (
    <ChoiceGroup {...group} role="radiogroup">
      {options.map((option) => (
        <Radio
          key={option.value}
          name={name ?? fallback}
          value={option.value}
          label={option.label}
          description={option.description}
          disabled={option.disabled}
          checked={value === option.value}
          onChange={() => onChange(option.value)}
        />
      ))}
    </ChoiceGroup>
  );
}
