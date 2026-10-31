import type { ReactNode } from 'react';
import { AlertTriangle, Inbox, LoaderCircle, RefreshCw, WifiOff } from 'lucide-react';
import { errorMessage } from '../api/client';
import type { Tone } from '../lib/status';

export function LoadingState({
  label = '正在加载…',
  compact = false,
}: {
  label?: string;
  compact?: boolean;
}): JSX.Element {
  return (
    <div className={`state state--loading ${compact ? 'state--compact' : ''}`.trim()}>
      <LoaderCircle className="state__icon state__icon--spin" size={20} />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({
  title,
  message,
  icon,
  action,
}: {
  title: string;
  message?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
}): JSX.Element {
  return (
    <div className="state state--empty">
      <div className="state__icon">{icon ?? <Inbox size={22} />}</div>
      <div className="state__title">{title}</div>
      {message ? <div className="state__message">{message}</div> : null}
      {action ? <div className="state__action">{action}</div> : null}
    </div>
  );
}

export function ErrorState({
  title = '加载失败',
  error,
  onRetry,
  compact = false,
}: {
  title?: string;
  error: unknown;
  onRetry?: () => void;
  compact?: boolean;
}): JSX.Element {
  return (
    <div className={`state state--error ${compact ? 'state--compact' : ''}`.trim()}>
      <div className="state__icon">
        <WifiOff size={20} />
      </div>
      <div>
        <div className="state__title">{title}</div>
        <div className="state__message">{errorMessage(error)}</div>
      </div>
      {onRetry ? (
        <button type="button" className="button button--ghost" onClick={onRetry}>
          <RefreshCw size={15} />
          重试
        </button>
      ) : null}
    </div>
  );
}

export function UnavailableState({
  title,
  message,
  issues,
}: {
  title: string;
  message?: ReactNode;
  issues?: string[];
}): JSX.Element {
  return (
    <div className="state state--unavailable">
      <div className="state__icon">
        <AlertTriangle size={20} />
      </div>
      <div>
        <div className="state__title">{title}</div>
        {message ? <div className="state__message">{message}</div> : null}
        {issues && issues.length > 0 ? (
          <ul className="state__issues">
            {issues.map((issue, index) => (
              <li key={`${index}-${issue}`}>{issue}</li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}

export function InlineNotice({
  tone = 'info',
  title,
  children,
  icon,
}: {
  tone?: Tone;
  title?: ReactNode;
  children?: ReactNode;
  icon?: ReactNode;
}): JSX.Element {
  return (
    <div className={`notice notice--${tone}`}>
      {icon ? <div className="notice__icon">{icon}</div> : null}
      <div>
        {title ? <div className="notice__title">{title}</div> : null}
        {children ? <div className="notice__body">{children}</div> : null}
      </div>
    </div>
  );
}
