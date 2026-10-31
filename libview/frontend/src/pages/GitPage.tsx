import { useQuery } from '@tanstack/react-query';
import {
  ChevronRight,
  FileCode2,
  GitBranch,
  Network,
  RefreshCw,
} from 'lucide-react';
import { useState } from 'react';
import { api } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { ChangeCard } from '../components/ChangeCard';
import { Chip } from '../components/Chip';
import { IdValue } from '../components/IdValue';
import { PageHeader, Panel } from '../components/Panel';
import { Pagination } from '../components/Pagination';
import {
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
} from '../components/States';
import { useMonitor } from '../hooks/useMonitor';
import { formatDateTime, shortId } from '../lib/format';
import { pageHref } from '../lib/routes';

const historyLimit = 30;

export function GitPage(): JSX.Element {
  const { paused, visible } = useMonitor();
  const [offset, setOffset] = useState(0);
  const [selectedHash, setSelectedHash] = useState<string | null>(null);

  const historyQuery = useQuery({
    queryKey: queryKeys.history(offset, historyLimit),
    queryFn: ({ signal }) =>
      api.history({ offset, limit: historyLimit }, signal),
    refetchInterval: !paused && visible ? 20000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: !paused,
    retry: 1,
  });

  const history = historyQuery.data;
  const activeHash = selectedHash ?? history?.items[0]?.hash ?? null;

  const commitQuery = useQuery({
    queryKey: queryKeys.commit(activeHash ?? 'none'),
    queryFn: ({ signal }) => api.commit(activeHash ?? '', signal),
    enabled: Boolean(activeHash),
    refetchOnWindowFocus: !paused,
    retry: 1,
  });

  const detail = commitQuery.data;
  const commit = detail?.commit ?? null;

  const selectPage = (nextOffset: number): void => {
    setSelectedHash(null);
    setOffset(nextOffset);
  };

  return (
    <>
      <PageHeader
        eyebrow="Knowledge Git"
        title="Git 历史"
        description="只读取知识库自身仓库。提交差异与补丁按所选 commit 查询，不读取父目录源码历史。"
        actions={
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void historyQuery.refetch()}
          >
            <RefreshCw size={14} className={historyQuery.isFetching ? 'spin' : undefined} />
            刷新历史
          </button>
        }
      />

      {history && history.head ? (
        <div className="git-headline">
          <span className="section-label">
            <GitBranch size={15} />
            当前 HEAD
          </span>
          <code className="mono">{history.head}</code>
          <span className="muted">
            共 {history.total} 个提交 · 当前页 {history.items.length} 个
          </span>
        </div>
      ) : null}

      <div className="git-layout">
        <Panel
          className="commit-list-panel"
          eyebrow="Commits"
          title="提交列表"
          actions={
            <span className="muted mono">
              {history ? `${history.offset + (history.items.length ? 1 : 0)}–${
                history.offset + history.items.length
              } / ${history.total}` : '—'}
            </span>
          }
        >
          {historyQuery.isPending && !history ? (
            <LoadingState label="读取提交历史…" compact />
          ) : null}

          {historyQuery.isError && !history ? (
            <ErrorState
              title="Git 历史不可用"
              error={historyQuery.error}
              onRetry={() => void historyQuery.refetch()}
              compact
            />
          ) : null}

          {history ? (
            <>
              {historyQuery.isError ? (
                <InlineNotice tone="warn" title="刷新失败，保留上次提交列表">
                  {historyQuery.error.message}
                </InlineNotice>
              ) : null}

              {history.items.length === 0 ? (
                <EmptyState
                  title="没有可读取的提交"
                  message="知识库尚未产生可展示的提交记录。"
                />
              ) : (
                <div className="commit-list">
                  {history.items.map((item) => {
                    const selected = item.hash === activeHash;
                    return (
                      <button
                        type="button"
                        key={item.hash}
                        className={`commit-row ${selected ? 'commit-row--selected' : ''}`.trim()}
                        aria-pressed={selected}
                        onClick={() => setSelectedHash(item.hash)}
                      >
                        <span className="commit-row__top">
                          <code className="mono commit-row__hash">
                            {item.shortHash}
                          </code>
                          <time className="mono" dateTime={item.date}>
                            {formatDateTime(item.date)}
                          </time>
                          <ChevronRight size={14} aria-hidden="true" />
                        </span>
                        <span className="commit-row__subject">{item.subject}</span>
                        <span className="commit-row__foot">
                          <span>
                            父提交 <code className="mono">{shortId(item.parent, 8)}</code>
                          </span>
                          <span>{item.files.length} 个文件</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              <Pagination
                offset={history.offset}
                limit={history.limit}
                total={history.total}
                onChange={selectPage}
                disabled={historyQuery.isFetching}
              />
            </>
          ) : null}
        </Panel>

        <Panel
          className="commit-detail-panel"
          eyebrow="Selected commit"
          title="提交详情"
          actions={
            commit ? (
              <a
                className="button button--ghost button--small"
                href={pageHref('knowledge', { version: commit.hash })}
              >
                <Network size={14} />
                在网络图中查看该版本
              </a>
            ) : null
          }
        >
          {!activeHash ? (
            <EmptyState
              title="选择一个提交"
              message="从左侧提交列表选择以查看完整对象变更、字段前后值与文本补丁。"
            />
          ) : null}

          {activeHash && commitQuery.isPending ? (
            <LoadingState label="读取提交差异…" compact />
          ) : null}

          {activeHash && commitQuery.isError && !detail ? (
            <ErrorState
              title="提交详情加载失败"
              error={commitQuery.error}
              onRetry={() => void commitQuery.refetch()}
              compact
            />
          ) : null}

          {commit && detail ? (
            <>
              {commitQuery.isError ? (
                <InlineNotice tone="warn" title="刷新失败，保留上次提交详情">
                  {commitQuery.error.message}
                </InlineNotice>
              ) : null}

              <div className="commit-hero">
                <div className="commit-hero__subject">{commit.subject}</div>
                <div className="commit-hero__ids">
                  <IdValue label="commit" value={commit.hash} />
                  <span className="commit-hero__parent">
                    父提交{' '}
                    {commit.parent ? (
                      <button
                        type="button"
                        className="link-button mono"
                        onClick={() => setSelectedHash(commit.parent)}
                      >
                        {commit.parent}
                      </button>
                    ) : (
                      <span className="muted">根提交（无父提交）</span>
                    )}
                  </span>
                </div>
                <div className="commit-hero__meta">
                  <span>
                    <time className="mono" dateTime={commit.date}>
                      {formatDateTime(commit.date)}
                    </time>
                  </span>
                  <span>
                    <FileCode2 size={14} /> {commit.files.length} 个文件变更
                  </span>
                  <span className="mono">{commit.shortHash}</span>
                </div>
                {commit.files.length > 0 ? (
                  <div className="commit-files">
                    {commit.files.map((file) => (
                      <code className="field-chip mono" key={file}>
                        {file}
                      </code>
                    ))}
                  </div>
                ) : (
                  <p className="muted">提交元数据未列出文件。</p>
                )}
              </div>

              <div className="commit-changes">
                <div className="section-heading">
                  <h3>对象变更</h3>
                  <Chip tone="info">{detail.changes.length} 项</Chip>
                </div>
                {detail.changes.length === 0 ? (
                  <EmptyState
                    title="没有对象差异"
                    message="该提交没有返回知识对象字段变更。"
                  />
                ) : (
                  <div className="change-list">
                    {detail.changes.map((change) => (
                      <ChangeCard
                        key={`${change.change}-${change.kind}-${change.id}`}
                        change={change}
                      />
                    ))}
                  </div>
                )}
              </div>

              <div className="commit-patch">
                <div className="section-heading">
                  <h3>文本补丁</h3>
                  <span className="muted">
                    {detail.patch
                      ? `${detail.patch.split('\n').length} 行`
                      : '接口未返回 patch'}
                  </span>
                </div>
                {detail.patch ? (
                  <pre className="code-block code-block--patch">{detail.patch}</pre>
                ) : (
                  <p className="muted">该提交详情没有文本补丁，请以上方字段差异为准。</p>
                )}
              </div>
            </>
          ) : null}
        </Panel>
      </div>

      <p className="page-footnote">
        提交差异只来自知识库 Git；LIBVIEW 不会 checkout 提交，也不会把最近提交自动称为当前运行的成果。
        {paused ? ' 自动轮询已暂停。' : ''}
      </p>
    </>
  );
}
