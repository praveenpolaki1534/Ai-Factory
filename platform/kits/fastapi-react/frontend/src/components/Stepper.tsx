import clsx from 'clsx';
import { Check } from 'lucide-react';
import type { ReactNode } from 'react';

export interface StepItem {
  key: string;
  label: ReactNode;
  description?: ReactNode;
  optional?: boolean;
}

export interface StepperProps {
  steps: StepItem[];
  /** The key of the step being filled in. */
  current: string;
  /** Lets the person go back to a completed step (steps after the current one never open). */
  onStepClick?: (key: string) => void;
  orientation?: 'horizontal' | 'vertical';
  /** Names the steps for screen readers (default "Progress"). */
  label?: string;
  className?: string;
}

/**
 * The steps of a long form split in parts (Details, Items, Payment, Review): done, current and
 * to come, with "Step 2 of 4" on a phone. Keep the step's form below it and the Back/Next
 * buttons in its FormActions; `onStepClick` lets people jump back to a completed step.
 */
export function Stepper({ steps, current, onStepClick, orientation = 'horizontal', label = 'Progress', className }: StepperProps) {
  const at = Math.max(0, steps.findIndex((step) => step.key === current));
  return (
    <nav aria-label={label} className={clsx('stepper', `stepper-${orientation}`, className)}>
      <p className="stepper-compact" aria-hidden>
        Step {at + 1} of {steps.length}: <strong>{steps[at]?.label}</strong>
      </p>
      <ol className="stepper-list">
        {steps.map((step, index) => {
          const state = index < at ? 'done' : index === at ? 'current' : 'todo';
          const marker = (
            <>
              <span className="stepper-marker" aria-hidden>
                {state === 'done' ? <Check size={14} strokeWidth={3} /> : index + 1}
              </span>
              <span className="stepper-text">
                <span className="stepper-label">
                  {step.label}
                  {state === 'done' ? <span className="visually-hidden"> (completed)</span> : null}
                </span>
                {step.description || step.optional ? (
                  <span className="stepper-description">{step.description ?? 'Optional'}</span>
                ) : null}
              </span>
            </>
          );
          return (
            <li key={step.key} className={clsx('stepper-step', `stepper-${state}`)} aria-current={state === 'current' ? 'step' : undefined}>
              {state === 'done' && onStepClick ? (
                <button type="button" className="stepper-button" onClick={() => onStepClick(step.key)}>
                  {marker}
                </button>
              ) : (
                <span className="stepper-button">{marker}</span>
              )}
            </li>
          );
        })}
      </ol>
      <span className="stepper-meter" aria-hidden>
        <span style={{ width: `${((at + 1) / Math.max(1, steps.length)) * 100}%` }} />
      </span>
    </nav>
  );
}
