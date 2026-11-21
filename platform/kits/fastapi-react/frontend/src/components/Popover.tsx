import { autoUpdate, flip, offset, shift, size, useFloating, type Placement } from '@floating-ui/react-dom';
import clsx from 'clsx';
import {
  cloneElement,
  forwardRef,
  isValidElement,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type HTMLAttributes,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactElement,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';

/** Below this width (the `sm` breakpoint) popovers open as a sheet from the bottom of the screen. */
export const SHEET_QUERY = '(max-width: 639px)';
const GAP = 6;
const EDGE = 8;

/** Whether a media query matches, following changes (false where matchMedia is missing). */
export function useMediaQuery(query: string): boolean {
  const get = () => (typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia(query).matches : false);
  const [matches, setMatches] = useState(get);
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined;
    const list = window.matchMedia(query);
    const onChange = () => setMatches(list.matches);
    onChange();
    list.addEventListener?.('change', onChange);
    return () => list.removeEventListener?.('change', onChange);
  }, [query]);
  return matches;
}

export interface UsePopoverOptions {
  open: boolean;
  /** Called on a click outside the trigger and the panel (Escape is the component's to handle). */
  onDismiss: () => void;
  placement?: Placement;
  /** The panel is exactly as wide as the trigger (lists); otherwise at least as wide. */
  matchWidth?: boolean;
  /** A bottom sheet on a phone (default true). */
  sheet?: boolean;
}

/**
 * Positions a panel against its trigger: below it, or above near the bottom of the window,
 * shifted to stay on screen, as wide as the trigger, and no taller than the room left (the
 * panel scrolls). Follows scrolling and resizing, in a dialog too. On a phone (`SHEET_QUERY`)
 * the panel is a sheet at the bottom of the screen instead.
 */
export function usePopover({ open, onDismiss, placement = 'bottom-start', matchWidth = false, sheet = true }: UsePopoverOptions) {
  const phone = useMediaQuery(SHEET_QUERY);
  const isSheet = sheet && phone;
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  const { refs, floatingStyles, isPositioned, elements } = useFloating({
    open: open && !isSheet,
    placement,
    strategy: 'fixed',
    whileElementsMounted: autoUpdate,
    middleware: [
      offset(GAP),
      flip({ padding: EDGE, fallbackAxisSideDirection: 'none' }),
      shift({ padding: EDGE }),
      size({
        padding: EDGE,
        apply({ availableHeight, rects, elements: { floating } }) {
          floating.style.setProperty('--popover-available-height', `${Math.max(120, Math.floor(availableHeight))}px`);
          floating.style.setProperty('--popover-anchor-width', `${Math.round(rects.reference.width)}px`);
        },
      }),
    ],
  });

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event: PointerEvent | MouseEvent) => {
      const target = event.target as Node;
      const reference = elements.reference as Element | null;
      if (elements.floating?.contains(target) || reference?.contains?.(target)) return;
      dismiss.current();
    };
    document.addEventListener('mousedown', outside);
    return () => document.removeEventListener('mousedown', outside);
  }, [open, elements.floating, elements.reference]);

  const style: CSSProperties | undefined = isSheet ? undefined : floatingStyles;
  return {
    setReference: refs.setReference,
    setFloating: refs.setFloating,
    reference: elements.reference as HTMLElement | null,
    floating: elements.floating,
    style,
    isSheet,
    isPositioned: isSheet || isPositioned,
    matchWidth,
  };
}

export type PopoverState = ReturnType<typeof usePopover>;

export interface PopoverPanelProps extends HTMLAttributes<HTMLDivElement> {
  popover: PopoverState;
  /** Called when the sheet's backdrop is tapped (phones). */
  onBackdrop?: () => void;
  children: ReactNode;
}

/**
 * The surface every popover draws on (Select, Combobox, the date pickers, Popover): the overlay
 * tokens (`--popover-*`), portalled above dialogs, a sheet with a backdrop on a phone.
 */
export const PopoverPanel = forwardRef<HTMLDivElement, PopoverPanelProps>(function PopoverPanel(
  { popover, onBackdrop, className, style, children, ...rest },
  ref,
) {
  const setRef = useCallback(
    (node: HTMLDivElement | null) => {
      popover.setFloating(node);
      if (typeof ref === 'function') ref(node);
      else if (ref) ref.current = node;
    },
    [popover, ref],
  );
  const panel = (
    <div
      ref={setRef}
      className={clsx('popover', popover.isSheet && 'popover-sheet', popover.matchWidth && !popover.isSheet && 'popover-match', className)}
      style={{ ...popover.style, ...style }}
      data-positioned={popover.isPositioned || undefined}
      {...rest}
    >
      {children}
    </div>
  );
  return createPortal(
    popover.isSheet ? (
      <>
        <div className="popover-scrim" aria-hidden onMouseDown={onBackdrop} />
        {panel}
      </>
    ) : (
      panel
    ),
    document.body,
  );
});

const FOCUSABLE =
  'a[href], button:not([disabled]):not([tabindex="-1"]), input:not([disabled]):not([type="hidden"]):not([tabindex="-1"]), select:not([disabled]):not([tabindex="-1"]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** The elements Tab reaches inside `root`, in order. */
export function focusables(root: HTMLElement | null): HTMLElement[] {
  return [...(root?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])].filter((el) => !el.closest('[aria-hidden="true"]'));
}

/** Keeps Tab inside `root` (a popover dialog); returns true when it handled the key. */
export function trapTab(event: ReactKeyboardEvent, root: HTMLElement | null): boolean {
  if (event.key !== 'Tab' || !root) return false;
  const items = focusables(root);
  if (items.length === 0) return false;
  const [first, last] = [items[0], items[items.length - 1]];
  const active = document.activeElement;
  if (event.shiftKey && (active === first || !root.contains(active))) {
    event.preventDefault();
    last.focus();
    return true;
  }
  if (!event.shiftKey && (active === last || !root.contains(active))) {
    event.preventDefault();
    first.focus();
    return true;
  }
  return false;
}

type TriggerProps = {
  ref?: unknown;
  onClick?: (event: ReactMouseEvent) => void;
  'aria-haspopup'?: 'dialog';
  'aria-expanded'?: boolean;
  'aria-controls'?: string;
};

export interface PopoverProps {
  /** The element that opens it: a Button or an IconButton. It gets the ARIA attributes. */
  trigger: ReactElement<TriggerProps>;
  /** The panel's content; a function gets `close`. */
  children: ReactNode | ((close: () => void) => ReactNode);
  /** Names the panel for screen readers ("Filters"). */
  label: string;
  placement?: Placement;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  className?: string;
}

/**
 * A small panel opened from a button: filters, a colour picker, quick settings, help. Escape
 * and a click outside close it, focus moves in and returns to the button, Tab stays inside.
 * The select and date components are built on the same surface.
 */
export function Popover({ trigger, children, label, placement = 'bottom-start', open: controlled, onOpenChange, className }: PopoverProps) {
  const [own, setOwn] = useState(false);
  const open = controlled ?? own;
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  const setOpen = useCallback(
    (next: boolean) => {
      if (controlled === undefined) setOwn(next);
      onOpenChange?.(next);
    },
    [controlled, onOpenChange],
  );
  const popover = usePopover({ open, onDismiss: () => setOpen(false), placement });
  const close = useCallback(() => {
    setOpen(false);
    popover.reference?.focus();
  }, [setOpen, popover.reference]);

  useEffect(() => {
    if (!open) return;
    const first = focusables(panel.current)[0];
    (first ?? panel.current)?.focus();
  }, [open]);

  if (!isValidElement(trigger)) return null;
  return (
    <>
      {cloneElement(trigger, {
        ref: popover.setReference,
        'aria-haspopup': 'dialog',
        'aria-expanded': open,
        'aria-controls': open ? id : undefined,
        onClick: (event: ReactMouseEvent) => {
          trigger.props.onClick?.(event);
          setOpen(!open);
        },
      })}
      {open ? (
        <PopoverPanel
          ref={panel}
          popover={popover}
          id={id}
          role="dialog"
          aria-label={label}
          tabIndex={-1}
          className={clsx('popover-dialog', className)}
          onBackdrop={close}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.preventDefault();
              event.stopPropagation();
              close();
              return;
            }
            trapTab(event, panel.current);
          }}
        >
          {typeof children === 'function' ? children(close) : children}
        </PopoverPanel>
      ) : null}
    </>
  );
}
