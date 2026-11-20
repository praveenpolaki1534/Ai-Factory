import clsx from 'clsx';
import { useId, type FormHTMLAttributes, type ReactNode } from 'react';

/**
 * A form's layout, built from these and nothing else:
 *
 *   <Form onSubmit={save}>
 *     <FormSection title="Buyer" description="Who the invoice is for.">
 *       <FormGrid columns={2}>
 *         <Field label="Buyer name" required><Input ... /></Field>
 *         <Field label="GSTIN"><Input ... /></Field>
 *         <Field label="Address" span="full"><Textarea ... /></Field>
 *       </FormGrid>
 *     </FormSection>
 *     <FormActions>
 *       <Button variant="secondary" onClick={cancel}>Cancel</Button>
 *       <Button type="submit" loading={saving}>Save invoice</Button>
 *     </FormActions>
 *   </Form>
 */
export function Form({ className, noValidate = true, ...rest }: FormHTMLAttributes<HTMLFormElement>) {
  return <form className={clsx('form', className)} noValidate={noValidate} {...rest} />;
}

/**
 * Fields on one grid: 1, 2 or 3 columns, one column below 768 px. Labels, controls and hints of
 * a row line up even when a label wraps or a field shows an error. A child that is not a Field
 * (an Alert, a Checkbox) takes the whole row.
 */
export function FormGrid({ columns = 2, className, children }: { columns?: 1 | 2 | 3; className?: string; children: ReactNode }) {
  return <div className={clsx('form-grid', `form-grid-${columns}`, className)}>{children}</div>;
}

/**
 * A titled group of fields ("Buyer", "Line items", "Payment"). `aside` puts the title beside the
 * fields on wide screens, for long settings pages.
 */
export function FormSection({
  title,
  description,
  aside,
  className,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  aside?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className={clsx('form-section', aside && 'form-section-aside', className)} aria-labelledby={id}>
      <header className="form-section-head">
        <h2 className="form-section-title" id={id}>
          {title}
        </h2>
        {description ? <p className="form-section-description">{description}</p> : null}
      </header>
      <div>{children}</div>
    </section>
  );
}

/**
 * The form's buttons in one row: cancel or secondary actions first, the primary (submit) last,
 * on the right. `sticky` keeps the row in view at the bottom of a long form; `plain` drops the
 * rule above it (a short form in a card or a dialog's body).
 */
export function FormActions({
  align = 'end',
  sticky,
  plain,
  className,
  children,
}: {
  align?: 'start' | 'end' | 'between';
  sticky?: boolean;
  plain?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={clsx(
        'form-actions',
        align === 'start' && 'form-actions-start',
        align === 'between' && 'form-actions-between',
        sticky && 'form-actions-sticky',
        plain && 'form-actions-plain',
        className,
      )}
    >
      {children}
    </div>
  );
}
