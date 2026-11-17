import { RefreshCw } from 'lucide-react';
import type { ReactNode } from 'react';
import { errorMessage } from '../../api/client';
import type { AdminCheck, AdminCheckStatus } from '../../api/types';
import { Chip } from '../Chip';
import { Panel } from '../Panel';
import {
  ErrorState,
  InlineNotice,
  LoadingState,
} from '../States';

const checkStatusLabels: Record<AdminCheckStatus, string> = {
  ready: '正常',
  missing: '缺失',
  unsupported: '不支持',
  unavailable: '不可用',
};

function checkTone(status: AdminCheckStatus): 'positive' | 'danger' | 'warn' {
  if (status === 'ready') {
    return 'positive';
  }
  if (status === 'missing') {
    return 'danger';
  }
  return 'warn';
}

function CheckRow({
  check,
  compact,
}: {
  check: AdminCheck;
  compact: boolean;
}): JSX.Element {
  return (
    <div className={`check-row ${compact ? 'check-row--compact' : ''}`.trim()}>
      <div className="check-row__name">
        <strong>{check.name}</strong>
        <Chip tone={checkTone(check.status)}>
          {checkStatusLabels[check.status]}
        </Chip>
      </div>
      <p>{check.detail || '未提供说明。'}</p>
    </div>
  );
}

export function StaticChecksPanel({
  eyebrow,
  title,
  introTitle,
  intro,
  introAsText = false,
  compact = false,
  loadingLabel,
  emptyMessage,
  checks,
  isPending,
  isFetching,
  error,
  onRefresh,
}: {
  eyebrow: string;
  title: string;
  introTitle: string;
  intro: ReactNode;
  introAsText?: boolean;
  compact?: boolean;
  loadingLabel: string;
  emptyMessage: string;
  checks: AdminCheck[] | undefined;
  isPending: boolean;
  isFetching: boolean;
  error: unknown;
  onRefresh: () => void;
}): JSX.Element {
  return (
    <Panel
      eyebrow={eyebrow}
      title={title}
      actions={
        <button
          type="button"
          className="button button--ghost button--small"
          onClick={onRefresh}
          disabled={isFetching}
        >
          <RefreshCw
            size={14}
            className={isFetching ? 'spin' : undefined}
          />
          重新检查
        </button>
      }
    >
      {introAsText ? (
        <p className="form-hint check-intro">{intro}</p>
      ) : (
        <InlineNotice tone="info" title={introTitle}>
          {intro}
        </InlineNotice>
      )}

      {isPending ? <LoadingState label={loadingLabel} compact /> : null}
      {error && !checks ? (
        <ErrorState
          title="静态检查不可用"
          error={error}
          onRetry={onRefresh}
          compact
        />
      ) : null}
      {checks ? (
        checks.length === 0 ? (
          <p className="form-hint check-empty">{emptyMessage}</p>
        ) : (
          <div
            className={`check-list ${
              compact ? 'check-list--compact' : ''
            }`.trim()}
          >
            {checks.map((check) => (
              <CheckRow check={check} compact={compact} key={check.name} />
            ))}
          </div>
        )
      ) : null}
      {error && checks ? (
        <InlineNotice tone="warn" title="刷新失败，保留上次检查结果">
          {errorMessage(error)}
        </InlineNotice>
      ) : null}
    </Panel>
  );
}
