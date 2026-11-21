import clsx from 'clsx';
import { X } from 'lucide-react';
import { useEffect, useId, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';

import { Button, IconButton } from './Button';
import { focusables } from './Popover';

/**
 * What every dialog does while open: focus moves into `panel` (its body's first field, else the
 * panel) and Tab cycles inside it; Escape calls `onClose`; the page behind does not scroll; on
 * close the focus returns where it was.
 */
export function useDialog(open: boolean, panel: RefObject<HTMLElement>, onClose: () => void, bodySelector = '.modal-body') {
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    if (!open) return undefined;
    const previous = document.activeElement as HTMLElement | null;
    // The first field of the body, else the dialog itself (never the close button).
    const body = panel.current?.querySelector<HTMLElement>(bodySelector) ?? null;
    const first = focusables(body)[0];
    (first ?? panel.current)?.focus();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.stopPropagation();
        close.current();
        return;
      }
      if (event.key !== 'Tab' || !panel.current) return;
      const items = focusables(panel.current);
      if (items.length === 0) return;
      const [head, tail] = [items[0], items[items.length - 1]];
      if (event.shiftKey && document.activeElement === head) {
        event.preventDefault();
        tail.focus();
      } else if (!event.shiftKey && document.activeElement === tail) {
        event.preventDefault();
        head.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = overflow;
      previous?.focus?.();
    };
  }, [open, panel, bodySelector]);
}

interface ModalProps {
  open: boolean;
  title: ReactNode;
  /** One line under the title: what the dialog is for. */
  description?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  /** The buttons: cancel first, the primary action last (on the right). */
  footer?: ReactNode;
  size?: 'sm' | 'md' | 'lg';
}

/**
 * A dialog over the page: Escape and the backdrop close it, focus moves into it and stays there
 * (Tab cycles inside), and returns where it was on close. A full-height sheet on a phone.
 * A form in a dialog: give the <Form> an id and the footer's submit button `form={id}`.
 */
export function Modal({ open, title, description, onClose, children, footer, size = 'md' }: ModalProps) {
  const titleId = useId();
  const descriptionId = useId();
  const panel = useRef<HTMLDivElement>(null);
  useDialog(open, panel, onClose);

  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div
        ref={panel}
        className={clsx('modal', `modal-${size}`)}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
      >
        <div className="modal-header">
          <div>
            <h2 id={titleId}>{title}</h2>
            {description ? (
              <p className="modal-description" id={descriptionId}>
                {description}
              </p>
            ) : null}
          </div>
          <IconButton icon={X} label="Close" onClick={onClose} />
        </div>
        <div className="modal-body">{children}</div>
        {footer ? <div className="modal-footer">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}

interface DrawerProps extends ModalProps {
  /** The edge it slides in from. */
  side?: 'right' | 'left';
}

/**
 * A panel that slides in from the side over the page: a record's details beside its list, a
 * filter panel, a quick edit. Behaves like a Modal (focus inside, Escape and the backdrop close
 * it); the full width on a phone. Sizes: sm 400 px, md 560 px, lg 720 px.
 */
export function Drawer({ open, title, description, onClose, children, footer, size = 'md', side = 'right' }: DrawerProps) {
  const titleId = useId();
  const descriptionId = useId();
  const panel = useRef<HTMLDivElement>(null);
  useDialog(open, panel, onClose);

  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop drawer-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div
        ref={panel}
        className={clsx('drawer', `drawer-${size}`, `drawer-${side}`)}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
      >
        <div className="modal-header">
          <div>
            <h2 id={titleId}>{title}</h2>
            {description ? (
              <p className="modal-description" id={descriptionId}>
                {description}
              </p>
            ) : null}
          </div>
          <IconButton icon={X} label="Close" onClick={onClose} />
        </div>
        <div className="modal-body">{children}</div>
        {footer ? <div className="modal-footer">{footer}</div> : null}
      </div>
    </div>,
    document.body,
  );
}

/** Another name for Drawer. */
export const SidePanel = Drawer;

interface ConfirmProps {
  open: boolean;
  title: ReactNode;
  message: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** "Delete this invoice?": the consequence in a sentence, cancel and the named action. */
export function ConfirmDialog({ open, title, message, confirmLabel = 'Confirm', cancelLabel = 'Cancel', danger, busy, onConfirm, onCancel }: ConfirmProps) {
  return (
    <Modal
      open={open}
      title={title}
      onClose={onCancel}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            {cancelLabel}
          </Button>
          <Button variant={danger ? 'danger' : 'primary'} onClick={onConfirm} loading={busy}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <p>{message}</p>
    </Modal>
  );
}
