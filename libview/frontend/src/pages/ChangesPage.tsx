import { useQuery } from '@tanstack/react-query';
import { GitCompareArrows, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { useState } from 'react';
import {
  api,
  isExpiredSnapshotError,
} from '../api/client';
import {
  queryKeys,
  snapshotToken,
} from '../api/queryKeys';
import type { ChangeBasis, ChangeKind } from '../api/types';
import { ChangeCard } from '../components/ChangeCard';
import { Chip } from '../components/Chip';
import { PageHeader } from '../components/Panel';
import { Pagination } from '../components/Pagination';
import {
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
  UnavailableState,
} from '../components/States';
import { useExpiredSnapshotRetry } from '../hooks/useExpiredSnapshotRetry';
import { useMonitor } from '../hooks/useMonitor';
import { formatDateTime, shortId } from '../lib/format';
import { changeKindLabel } from '../lib/status';
import './LibraryPages.css';

const pageLimit = 30;

const kindOptions: { value: ChangeKind | null; label: string }[] = [
  { value: null, label: '全部类型' },
  { value: 'fact', label: '事实' },
  { value: 'derived', label: '派生' },
  { value: 'tag', label: '标签' },
];

const basisCopy: Record<ChangeBasis, string> = {
  iteration: '本轮已确认修改，尚未提交 Git。',
  working: '相对 Git HEAD 的工作区差异，不归因于本轮。',
};

export function ChangesPage(): JSX.Element {
  const {
    overview,
    paused,
    visible,
    inFlight,
    refreshOverview,
    refreshAll,
  } = useMonitor();
  const data = overview.data;
  const snapshot = data?.snapshotId ?? null;
  const [basis, setBasis] = useState<ChangeBasis>('iteration');
  const [kind, setKind] = useState<ChangeKind | null>(null);
  const [offset, setOffset] = useState(0);

  const source = snapshotToken(snapshot);
  const changesQuery = useQuery({
    queryKey: queryKeys.changes(source, basis, kind, offset, pageLimit),
    queryFn: ({ signal }) =>
      api.changes(
        {
          snapshot: snapshot ?? '',
          basis,
          kind,
          offset,
          limit: pageLimit,
        },
        signal,
      ),
    enabled: Boolean(snapshot),
    refetchInterval:
      !paused && visible ? (inFlight ? 10000 : 20000) : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: !paused,
    retry: (failureCount, error) =>
      !isExpiredSnapshotError(error) && failureCount < 1,
  });

  useExpiredSnapshotRetry(changesQuery.error, refreshOverview, source);

  const result = changesQuery.data;
  const resetAnd = (action: () => void): void => {
    setOffset(0);
    action();
  };

  return (
    <div className="library-page library-page--changes">
      <PageHeader
        eyebrow="知识库"
        title="修改与基线"
        description="按稳定资源 id 比较本轮或工作区差异。"
      />

      <section className="lib-toolbar lib-toolbar--changes" aria-label="比较工具栏">
        <div className="segmented" role="group" aria-label="比较基线">
          {(['iteration', 'working'] as const).map((value) => (
            <button
              key={value}
              type="button"
              className={`segmented__item ${
                basis === value ? 'segmented__item--active' : ''
              }`.trim()}
              aria-pressed={basis === value}
              onClick={() =>
                resetAnd(() => {
                  setBasis(value);
                })
              }
            >
              {value === 'iteration' ? '本轮修改' : '工作区差异'}
            </button>
          ))}
        </div>

        <label className="select-control">
          <span>
            <SlidersHorizontal size={14} aria-hidden="true" />
            类型
          </span>
          <select
            value={kind ?? 'all'}
            onChange={(event) => {
              const value = event.target.value;
              resetAnd(() =>
                setKind(value === 'all' ? null : (value as ChangeKind)),
              );
            }}
          >
            {kindOptions.map((option) => (
              <option
                key={option.value ?? 'all'}
                value={option.value ?? 'all'}
              >
                {option.label}
              </option>
            ))}
          </select>
        </label>

        <button
          type="button"
          className="button button--ghost button--small"
          onClick={() => void (snapshot ? changesQuery.refetch() : refreshAll())}
        >
          <RefreshCw
            size={14}
            className={changesQuery.isFetching ? 'spin' : undefined}
          />
          刷新修改
        </button>
      </section>

      <div className="lib-summary" aria-label="比较基线摘要">
        <p>{basisCopy[basis]}</p>
        <span>
          快照 <code className="mono">{shortId(snapshot) || '—'}</code>
        </span>
        {result ? (
          <>
            <span>{result.label}</span>
            <span className="mono">{formatDateTime(data?.observedAt)}</span>
            <span className="chip-row">
              <Chip tone="positive">新增 {result.counts.added}</Chip>
              <Chip tone="info">更新 {result.counts.updated}</Chip>
              <Chip tone="danger">删除 {result.counts.deleted}</Chip>
            </span>
          </>
        ) : (
          <span className="muted">等待基线信息…</span>
        )}
      </div>

      {!snapshot ? (
        <div className="lib-block">
          <EmptyState
            icon={<GitCompareArrows size={22} />}
            title="当前没有可用快照"
            message="尚未取得知识库快照。"
          />
        </div>
      ) : null}

      {snapshot && changesQuery.isPending ? (
        <div className="lib-block">
          <LoadingState label="正在比较知识快照…" />
        </div>
      ) : null}

      {snapshot && changesQuery.isError && !result ? (
        <div className="lib-block">
          <ErrorState
            title="修改视图加载失败"
            error={changesQuery.error}
            onRetry={() => void changesQuery.refetch()}
          />
        </div>
      ) : null}

      {result && !result.available ? (
        <div className="lib-block">
          {!data?.run && data?.issues.length === 0 ? (
            <EmptyState title="暂无可比较的修改" message="尚无运行或版本基线。" />
          ) : (
            <UnavailableState
              title="当前基线不可比较"
              message={result.reason ?? '缺少可核实的基线。'}
            />
          )}
        </div>
      ) : null}

      {result && result.available ? (
        <section className="lib-diff" aria-label="对象差异">
          {changesQuery.isError ? (
            <InlineNotice tone="warn" title="刷新失败，保留上次修改结果">
              {changesQuery.error?.message ?? '未知错误'}
            </InlineNotice>
          ) : null}

          {result.patch ? (
            <details className="patch-panel lib-patch">
              <summary>
                <GitCompareArrows size={15} />
                文本补丁
                <span className="mono">
                  {result.patch.split('\n').length} 行
                </span>
              </summary>
              <pre className="code-block code-block--patch">{result.patch}</pre>
            </details>
          ) : (
            <p className="muted lib-patch-empty">无文本补丁，按字段差异查看。</p>
          )}

          <div className="lib-diff__head">
            <h2>对象差异 · {result.items.length} / {result.total}</h2>
            <span>
              已选类型：{kind ? changeKindLabel(kind) : '全部'} ·{' '}
              {result.basis === 'iteration' ? '本轮' : '工作区'}
            </span>
          </div>

          {result.items.length === 0 ? (
            <EmptyState
              title="没有对象差异"
              message="所选类型下没有确定性字段变更。"
            />
          ) : (
            <div className="change-list">
              {result.items.map((change) => (
                <ChangeCard
                  key={`${change.change}-${change.kind}-${change.id}`}
                  change={change}
                />
              ))}
            </div>
          )}

          <Pagination
            offset={result.offset}
            limit={result.limit}
            total={result.total}
            onChange={setOffset}
            disabled={changesQuery.isFetching}
          />
        </section>
      ) : null}

      {result && result.available === false && result.items.length > 0 ? (
        <InlineNotice tone="warn" title="部分条目不可比较">
          这些条目未计入新增、更新或删除。
        </InlineNotice>
      ) : null}
    </div>
  );
}
