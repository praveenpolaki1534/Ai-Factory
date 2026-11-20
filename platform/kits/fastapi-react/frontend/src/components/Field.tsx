import clsx from 'clsx';
import { ChevronDown, CircleAlert } from 'lucide-react';
import {
  cloneElement,
  forwardRef,
  isValidElement,
  useId,
  type InputHTMLAttributes,
  type ReactElement,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from 'react';

import type { ControlSize } from './Button';

type ControlProps = {
  id?: string;
  'aria-invalid'?: boolean;
  'aria-describedby'?: string;
  'aria-required'?: boolean;
};

export interface FieldProps {
  /** The visible label, above the control. Unique on the screen: tests find the field by it. */
  label: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  required?: boolean;
  /** Says "(optional)" after the label, for the few optional fields of a mostly required form. */
  optional?: boolean;
  /** Columns taken in a FormGrid: 2 or "full" (one column on a phone either way). */
  span?: 1 | 2 | 'full';
  className?: string;
  /** One control: Input, Select, Textarea, SearchField... It gets the id and the descriptions. */
  children: ReactElement<ControlProps>;
}

/**
 * A labelled form control: label above, the control, then a hint or an error under it. Links
 * the three for screen readers. Every form field in the app is a Field.
 */
export function Field({ label, hint, error, required, optional, span = 1, className, children }: FieldProps) {
  const generated = useId();
  const id = (isValidElement(children) && children.props.id) || generated;
  const messageId = `${id}-message`;
  const message = error || hint;
  const control = isValidElement(children)
    ? cloneElement(children, {
        id,
        'aria-invalid': Boolean(error) || undefined,
        'aria-describedby': message ? messageId : undefined,
        'aria-required': required || undefined,
      })
    : children;
  return (
    <div
      className={clsx(
        'field',
        error && 'field-invalid',
        span === 2 && 'field-span-2',
        span === 'full' && 'field-span-full',
        className,
      )}
    >
      <label className="field-label" htmlFor={id}>
        {label}
        {required ? (
          <span className="field-required" aria-hidden>
            *
          </span>
        ) : optional ? (
          <span className="field-optional">(optional)</span>
        ) : null}
      </label>
      {control}
      {error ? (
        <p className="field-message field-error" id={messageId} role="alert">
          <CircleAlert size={14} aria-hidden />
          {error}
        </p>
      ) : hint ? (
        <p className="field-message field-hint" id={messageId}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  /** The control height: sm (filters in a dense toolbar), md (forms), lg (a sign-in page). */
  controlSize?: ControlSize;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input({ className, controlSize = 'md', ...rest }, ref) {
  return <input ref={ref} className={clsx('input', controlSize !== 'md' && `input-${controlSize}`, className)} {...rest} />;
});

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'size'> {
  controlSize?: ControlSize;
}

/** The native select (keyboard and screen readers work), drawn at the control height. */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select({ className, controlSize = 'md', ...rest }, ref) {
  return (
    <span className="select-wrap">
      <select ref={ref} className={clsx('input', 'select', controlSize !== 'md' && `input-${controlSize}`, className)} {...rest} />
      <ChevronDown className="select-icon" size={16} aria-hidden />
    </span>
  );
});

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea({ className, rows = 4, ...rest }, ref) {
    return <textarea ref={ref} rows={rows} className={clsx('input', 'textarea', className)} {...rest} />;
  },
);
