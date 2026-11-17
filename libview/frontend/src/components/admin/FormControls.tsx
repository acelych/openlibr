import type { ChangeEvent, ReactNode } from 'react';

export function FieldLabel({
  htmlFor,
  children,
  hint,
}: {
  htmlFor: string;
  children: ReactNode;
  hint?: ReactNode;
}): JSX.Element {
  return (
    <label className="form-label" htmlFor={htmlFor}>
      <span className="form-label__text">{children}</span>
      {hint ? <span className="form-label__hint">{hint}</span> : null}
    </label>
  );
}

export function TextInput({
  id,
  value,
  onChange,
  disabled,
  placeholder,
  mono = false,
  autoComplete,
  ariaLabel,
  type = 'text',
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  placeholder?: string;
  mono?: boolean;
  autoComplete?: string;
  ariaLabel?: string;
  type?: 'text' | 'password';
}): JSX.Element {
  return (
    <input
      id={id}
      className={`text-input ${mono ? 'mono' : ''}`.trim()}
      type={type}
      value={value}
      onChange={(event: ChangeEvent<HTMLInputElement>) =>
        onChange(event.target.value)
      }
      disabled={disabled}
      placeholder={placeholder}
      autoComplete={autoComplete ?? 'off'}
      spellCheck={false}
      aria-label={ariaLabel}
    />
  );
}

export function CheckLine({
  id,
  checked,
  onChange,
  disabled,
  children,
}: {
  id: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled: boolean;
  children: ReactNode;
}): JSX.Element {
  return (
    <label className="check-line" htmlFor={id}>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        disabled={disabled}
      />
      <span>{children}</span>
    </label>
  );
}

export function CollapsibleSection({
  title,
  hint,
  defaultOpen = false,
  children,
}: {
  title: string;
  hint?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}): JSX.Element {
  return (
    <details className="admin-details" open={defaultOpen || undefined}>
      <summary className="admin-details__summary">
        <span className="admin-details__title">{title}</span>
        {hint ? <span className="admin-details__hint">{hint}</span> : null}
      </summary>
      <div className="admin-details__body">{children}</div>
    </details>
  );
}

export function FieldError({ message }: { message: string }): JSX.Element {
  return (
    <p className="form-error" role="alert">
      {message}
    </p>
  );
}
