import type { ReactNode } from 'react';
import type { Tone } from '../lib/status';

export function Chip({
  tone = 'neutral',
  children,
  dot = false,
  pulse = false,
  className = '',
}: {
  tone?: Tone;
  children: ReactNode;
  dot?: boolean;
  pulse?: boolean;
  className?: string;
}): JSX.Element {
  return (
    <span className={`chip chip--${tone} ${className}`.trim()}>
      {dot ? (
        <span
          className={`chip__dot ${pulse ? 'chip__dot--pulse' : ''}`.trim()}
          aria-hidden="true"
        />
      ) : null}
      <span>{children}</span>
    </span>
  );
}
