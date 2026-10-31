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
import { PageHeader, Panel } from '../components/Panel';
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

const pageLimit = 30;

const kindOptions: { value: ChangeKind | null; label: string }[] = [
  { value: null, label: '全部类型' },
  { value: 'fact', label: '事实' },
  { value: 'derived', label: '派生' },
  { value: 'tag', label: '标签' },
];

const basisCopy: Record<ChangeBasis, string> = {
  iteration:
    '本轮已确认修改：checkpoint.baseKnowledge → checkpoint.knowledge。尚未必提交 Git。',
  working:
    '库工作区修改：Git HEAD → 当前稳定读取快照。不会自动归因于当前这一轮。',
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
    <>
      <PageHeader
        eyebrow="Knowledge changes"
        title="修改与基线"
        description="按稳定资源 id 比较对象。基线不可读时明确不可比较，不把现有资源算作全新增。"
        actions={
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void (snapshot ? changesQuery.refetch() : refreshAll())}
          >
            <RefreshCw size={14} className={changesQuery.isFetching ? 'spin' : undefined} />
            刷新修改
          </button>
        }
      />

      <Panel
        className="changes-toolbar"
        eyebrow="Basis & filters"
        title="比较视图"
        actions={
          <div className="toolbar-row">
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
          </div>
        }
      >
        <div className="baseline-line">
          <span className="section-label">基线说明</span>
          <p>{basisCopy[basis]}</p>
        </div>
        <div className="baseline-meta">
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
      </Panel>

      {!snapshot ? (
        <Panel>
          <EmptyState
            icon={<GitCompareArrows size={22} />}
            title="当前没有可用快照"
            message="LibView 尚未取得知识库快照，无法比较修改。此状态不等于“全部新增”。"
          />
        </Panel>
      ) : null}

      {snapshot && changesQuery.isPending ? (
        <Panel>
          <LoadingState label="正在比较知识快照…" />
        </Panel>
      ) : null}

      {snapshot && changesQuery.isError && !result ? (
        <Panel>
          <ErrorState
            title="修改视图加载失败"
            error={changesQuery.error}
            onRetry={() => void changesQuery.refetch()}
          />
        </Panel>
      ) : null}

      {result && !result.available ? (
        <Panel>
          {!data?.run && data?.issues.length === 0 ? (
            <EmptyState title="暂无可比较的修改" message="尚无运行或版本基线。" />
          ) : (
            <UnavailableState
              title="当前基线不可比较"
              message={
                result.reason ??
                '本轮没有可核实的基线。不会把最近提交冒充本轮成果，也不会把所有现有资源标为新增。'
              }
            />
          )}
        </Panel>
      ) : null}

      {result && result.available ? (
        <>
          {changesQuery.isError ? (
            <InlineNotice tone="warn" title="刷新失败，保留上次修改结果">
              {changesQuery.error?.message ?? '未知错误'}
            </InlineNotice>
          ) : null}

          {result.patch ? (
            <details className="patch-panel">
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
            <p className="muted patch-empty">接口未返回文本补丁，以字段差异为准。</p>
          )}

          <Panel
            eyebrow={result.label}
            title={`对象差异 · ${result.items.length} / ${result.total}`}
            actions={
              <span className="muted">
                已选类型：{kind ? changeKindLabel(kind) : '全部'} ·{' '}
                {result.basis === 'iteration' ? '本轮' : '工作区'}
              </span>
            }
          >
            {result.items.length === 0 ? (
              <EmptyState
                title="没有对象差异"
                message="该基线与当前快照在所选类型下没有确定性字段变更。"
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
          </Panel>
        </>
      ) : null}

      {result && result.available === false && result.items.length > 0 ? (
        <InlineNotice tone="warn" title="已忽略不可比较的条目">
          后端标记基线不可比较；界面不会把这些条目展示为新增、更新或删除。
        </InlineNotice>
      ) : null}

      {data ? (
        <p className="page-footnote">
          变更计数来自 <code className="mono">{result?.snapshotId ?? snapshot}</code>。
          当前快照变更与运行—提交映射是不同事实；没有提交凭据时不会称为本轮 Git 成果。
        </p>
      ) : null}
    </>
  );
}
