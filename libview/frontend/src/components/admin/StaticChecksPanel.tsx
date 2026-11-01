import { RefreshCw, Terminal } from 'lucide-react';
import type { ReactNode } from 'react';
import { errorMessage } from '../../api/client';
import type { AdminCheck, AdminCheckStatus } from '../../api/types';
import { Chip } from '../Chip';
import { Panel } from '../Panel';
import {
  EmptyState,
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

function CheckRow({ check }: { check: AdminCheck }): JSX.Element {
  return (
    <div className="check-row">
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
      <InlineNotice
        tone="info"
        title={introTitle}
        icon={<Terminal size={17} />}
      >
        {intro}
      </InlineNotice>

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
          <EmptyState title="没有检查项" message={emptyMessage} />
        ) : (
          <div className="check-list">
            {checks.map((check) => (
              <CheckRow check={check} key={check.name} />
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
