import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { useId, type ReactNode } from 'react';

export interface Segment<T extends string> {
  value: T;
  label: ReactNode;
  icon?: LucideIcon;
  disabled?: boolean;
}

export interface SegmentedControlProps<T extends string> {
  value: T;
  onChange: (value: T) => void;
  options: Segment<T>[];
  /** Names the group for screen readers ("View", "Theme"). */
  label: string;
  /** Icons only: each option's label becomes its accessible name and tooltip. */
  iconOnly?: boolean;
  size?: 'sm' | 'md';
  /** Fills its container, the options sharing the width. */
  block?: boolean;
  name?: string;
  className?: string;
}

/**
 * Two to five mutually exclusive views or modes, side by side: List / Board, Day / Week /
 * Month, Light / Dark / System. Takes effect at once (a filter, a view); radios inside, so the
 * arrow keys move the choice. A RadioGroup for choices that are saved with a form.
 */
export function SegmentedControl<T extends string>({ value, onChange, options, label, iconOnly, size = 'md', block, name, className }: SegmentedControlProps<T>) {
  const fallback = useId();
  return (
    <div role="radiogroup" aria-label={label} className={clsx('segmented', size === 'sm' && 'segmented-sm', block && 'segmented-block', className)}>
      {options.map(({ value: option, label: text, icon: Icon, disabled }) => {
        const checked = option === value;
        return (
          <label
            key={option}
            className={clsx('segment', checked && 'segment-checked', disabled && 'segment-disabled')}
            title={iconOnly && typeof text === 'string' ? text : undefined}
          >
            <input
              type="radio"
              className="segment-input"
              name={name ?? fallback}
              value={option}
              checked={checked}
              disabled={disabled}
              aria-label={iconOnly && typeof text === 'string' ? text : undefined}
              onChange={() => onChange(option)}
            />
            {Icon ? <Icon size={size === 'sm' ? 14 : 16} aria-hidden /> : null}
            {iconOnly ? null : <span>{text}</span>}
          </label>
        );
      })}
    </div>
  );
}
