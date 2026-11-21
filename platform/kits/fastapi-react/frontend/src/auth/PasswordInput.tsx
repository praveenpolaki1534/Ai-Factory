import { Eye, EyeOff } from 'lucide-react';
import { forwardRef, useState, type KeyboardEvent } from 'react';

import { Button, Input, type InputProps } from '@/components';

/**
 * A password input with a Show / Hide switch and a Caps Lock warning. It takes the Field's id
 * and descriptions like any control. The switch's name never says "password", so the field
 * stays the only element labelled Password (tests and screen readers find it by that label).
 */
export const PasswordInput = forwardRef<HTMLInputElement, Omit<InputProps, 'type'>>(function PasswordInput(
  { onKeyDown, onKeyUp, ...rest },
  ref,
) {
  const [shown, setShown] = useState(false);
  const [caps, setCaps] = useState(false);
  const check = (event: KeyboardEvent<HTMLInputElement>) => setCaps(event.getModifierState?.('CapsLock') ?? false);
  return (
    <span className="password-field">
      <Input
        ref={ref}
        {...rest}
        type={shown ? 'text' : 'password'}
        onKeyDown={(event) => {
          check(event);
          onKeyDown?.(event);
        }}
        onKeyUp={(event) => {
          check(event);
          onKeyUp?.(event);
        }}
      />
      <Button
        variant="ghost"
        size="sm"
        icon={shown ? EyeOff : Eye}
        className="password-toggle"
        aria-controls={rest.id}
        onClick={() => setShown((value) => !value)}
      >
        {shown ? 'Hide' : 'Show'}
      </Button>
      {caps ? (
        <span className="password-caps" role="status">
          Caps Lock is on
        </span>
      ) : null}
    </span>
  );
});
