import type { ReactNode } from 'react';

export function Panel({
  title,
  eyebrow,
  actions,
  children,
  className = '',
  id,
}: {
  title?: ReactNode;
  eyebrow?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
}): JSX.Element {
  return (
    <section className={`panel ${className}`.trim()} id={id}>
      {title || eyebrow || actions ? (
        <header className="panel__head">
          <div className="panel__titles">
            {eyebrow ? <div className="eyebrow">{eyebrow}</div> : null}
            {title ? <h2 className="panel__title">{title}</h2> : null}
          </div>
          {actions ? <div className="panel__actions">{actions}</div> : null}
        </header>
      ) : null}
      {children}
    </section>
  );
}

export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}): JSX.Element {
  return (
    <header className="page-header">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1 className="page-header__title">{title}</h1>
        {description ? (
          <p className="page-header__description">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="page-header__actions">{actions}</div> : null}
    </header>
  );
}

export function Stat({
  label,
  value,
  hint,
  mono = false,
  tone,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  mono?: boolean;
  tone?: 'positive' | 'danger' | 'warn' | 'muted';
}): JSX.Element {
  return (
    <div className="stat">
      <div className="stat__label">{label}</div>
      <div
        className={`stat__value ${mono ? 'mono' : ''} ${
          tone ? `stat__value--${tone}` : ''
        }`.trim()}
      >
        {value}
      </div>
      {hint ? <div className="stat__hint">{hint}</div> : null}
    </div>
  );
}
