import clsx from 'clsx';
import type { HTMLAttributes, ReactNode } from 'react';

/** A surface for one block of content: a form, a table, a summary. */
export function Card({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={clsx('card', className)} {...rest} />;
}

export function CardHeader({ title, description, actions }: { title: ReactNode; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="card-header">
      <div>
        <h3 className="card-title">{title}</h3>
        {description ? <p className="card-description">{description}</p> : null}
      </div>
      {actions ? <div className="card-actions">{actions}</div> : null}
    </div>
  );
}

export function CardBody({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={clsx('card-body', className)} {...rest} />;
}

/** The card's actions, right-aligned under a rule. */
export function CardFooter({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={clsx('card-footer', className)} {...rest} />;
}
