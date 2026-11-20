import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';
import { MoreHorizontal } from 'lucide-react';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';

const MenuContext = createContext<{ close: (refocus?: boolean) => void } | null>(null);
const GAP = 6;
const EDGE = 8;

function menuItems(panel: HTMLElement | null): HTMLElement[] {
  return [...(panel?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([aria-disabled="true"])') ?? [])];
}

export interface MenuProps {
  /** The trigger's accessible name ("Actions for INV-104"); its tooltip when it shows an icon only. */
  label: string;
  /** The icon of an icon-only trigger (a "…" by default). */
  icon?: LucideIcon;
  /** A trigger with visible content instead (the user's avatar and name); its name is that content. */
  trigger?: ReactNode;
  /** Classes of a custom trigger (default: a secondary button). */
  triggerClassName?: string;
  size?: 'sm' | 'md';
  /** Which edge of the trigger the menu lines up with. */
  align?: 'start' | 'end';
  /** MenuItem, MenuSeparator and MenuHeader. */
  children: ReactNode;
}

/**
 * A menu of actions behind one button: row actions ("…"), the user menu, "More". Opens below
 * (or above, near the bottom), above every layer; arrow keys move, Escape closes, and focus
 * returns to the button. Destructive and rare actions live here, not in a row of buttons.
 */
export function Menu({ label, icon: Icon = MoreHorizontal, trigger, triggerClassName, size = 'md', align = 'end', children }: MenuProps) {
  const [open, setOpen] = useState(false);
  const [style, setStyle] = useState<CSSProperties>({ visibility: 'hidden' });
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const close = useCallback((refocus = true) => {
    setOpen(false);
    if (refocus) button.current?.focus();
  }, []);

  useLayoutEffect(() => {
    if (!open || !button.current || !panel.current) return;
    const anchor = button.current.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = panel.current;
    const below = anchor.bottom + GAP + height <= window.innerHeight - EDGE || anchor.top - GAP - height < EDGE;
    const left = align === 'end' ? anchor.right - width : anchor.left;
    setStyle({
      top: below ? anchor.bottom + GAP : anchor.top - GAP - height,
      left: Math.max(EDGE, Math.min(left, window.innerWidth - width - EDGE)),
    });
    menuItems(panel.current)[0]?.focus();
  }, [open, align]);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !button.current?.contains(target)) close(false);
    };
    const away = () => close(false);
    document.addEventListener('mousedown', outside);
    window.addEventListener('resize', away);
    window.addEventListener('scroll', away, true);
    return () => {
      document.removeEventListener('mousedown', outside);
      window.removeEventListener('resize', away);
      window.removeEventListener('scroll', away, true);
    };
  }, [open, close]);

  function onKeyDown(event: ReactKeyboardEvent) {
    const list = menuItems(panel.current);
    const at = list.indexOf(document.activeElement as HTMLElement);
    const move = (index: number) => {
      event.preventDefault();
      list[(index + list.length) % list.length]?.focus();
    };
    if (event.key === 'ArrowDown') move(at + 1);
    else if (event.key === 'ArrowUp') move(at - 1);
    else if (event.key === 'Home') move(0);
    else if (event.key === 'End') move(list.length - 1);
    else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === 'Tab') close(false);
  }

  function toggle() {
    setStyle({ visibility: 'hidden' });
    setOpen(!open);
  }

  return (
    <>
      {trigger ? (
        <button
          ref={button}
          type="button"
          className={triggerClassName ?? 'btn btn-secondary'}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? menuId : undefined}
          onClick={toggle}
        >
          {trigger}
        </button>
      ) : (
        <button
          ref={button}
          type="button"
          className={clsx('icon-button', size === 'sm' && 'icon-button-sm')}
          aria-label={label}
          title={label}
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? menuId : undefined}
          onClick={toggle}
        >
          <Icon size={size === 'sm' ? 16 : 18} aria-hidden />
        </button>
      )}
      {open
        ? createPortal(
            <MenuContext.Provider value={{ close }}>
              <div ref={panel} id={menuId} className="menu" role="menu" aria-label={label} style={style} onKeyDown={onKeyDown}>
                {children}
              </div>
            </MenuContext.Provider>,
            document.body,
          )
        : null}
    </>
  );
}

export interface MenuItemProps {
  icon?: LucideIcon;
  /** What the item does; the menu closes after it. */
  onSelect?: () => void;
  /** A link instead of an action. */
  to?: string;
  danger?: boolean;
  disabled?: boolean;
  children: ReactNode;
}

export function MenuItem({ icon: Icon, onSelect, to, danger, disabled, children }: MenuItemProps) {
  const menu = useContext(MenuContext);
  const className = clsx('menu-item', danger && 'menu-item-danger');
  const content = (
    <>
      {Icon ? <Icon size={16} aria-hidden /> : null}
      <span>{children}</span>
    </>
  );
  if (to && !disabled) {
    return (
      <Link to={to} className={className} role="menuitem" tabIndex={-1} onClick={() => menu?.close(false)}>
        {content}
      </Link>
    );
  }
  return (
    <button
      type="button"
      className={className}
      role="menuitem"
      tabIndex={-1}
      disabled={disabled}
      aria-disabled={disabled || undefined}
      onClick={() => {
        menu?.close();
        onSelect?.();
      }}
    >
      {content}
    </button>
  );
}

export function MenuSeparator() {
  return <div className="menu-separator" role="separator" />;
}

/** A heading block at the top of a menu (who is signed in). */
export function MenuHeader({ children }: { children: ReactNode }) {
  return <div className="menu-head">{children}</div>;
}
