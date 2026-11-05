import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  ChevronRight,
  FileCode2,
  GitBranch,
  Network,
  RefreshCw,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import { ChangeCard } from '../components/ChangeCard';
import { Chip } from '../components/Chip';
import { IdValue } from '../components/IdValue';
import { PageHeader } from '../components/Panel';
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
import './LibraryPages.css';

const historyLimit = 30;

export function GitPage(): JSX.Element {
  const { paused, visible } = useMonitor();
  const [offset, setOffset] = useState(0);
  const [selectedHash, setSelectedHash] = useState<string | null>(null);
  const listScroll = useRef(0);
  const restoreListScroll = useRef(false);
  const previousSelectedHash = useRef<string | null>(null);

  useEffect(() => {
    const previous = previousSelectedHash.current;
    previousSelectedHash.current = selectedHash;
    if (selectedHash) {
      if (selectedHash !== previous) {
        window.scrollTo(0, 0);
      }
      return;
    }
    if (previous !== null) {
      window.scrollTo(0, restoreListScroll.current ? listScroll.current : 0);
      restoreListScroll.current = false;
    }
  }, [selectedHash]);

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

  const commitQuery = useQuery({
    queryKey: queryKeys.commit(selectedHash ?? 'none'),
    queryFn: ({ signal }) => api.commit(selectedHash ?? '', signal),
    enabled: Boolean(selectedHash),
    refetchOnWindowFocus: !paused,
    retry: 1,
  });

  const detail = commitQuery.data;
  const commit = detail?.commit ?? null;

  const selectPage = (nextOffset: number): void => {
    setSelectedHash(null);
    setOffset(nextOffset);
  };

  const openCommit = (hash: string): void => {
    listScroll.current = window.scrollY;
    restoreListScroll.current = true;
    setSelectedHash(hash);
  };

  if (selectedHash) {
    return (
      <div className="library-page library-page--git">
        <PageHeader
          eyebrow="版本历史"
          title="提交阅读"
          description={
            <>
              提交 <code className="mono">{shortId(selectedHash, 12)}</code>
            </>
          }
          actions={
            <>
              <button
                type="button"
                className="button button--ghost button--small"
                onClick={() => setSelectedHash(null)}
              >
                <ArrowLeft size={14} />
                返回提交列表
              </button>
              <a
                className="button button--ghost button--small"
                href={pageHref('knowledge', {
                  version: selectedHash,
                  view: 'graph',
                })}
              >
                <Network size={14} />
                在网络图中查看该版本
              </a>
            </>
          }
        />

        <section className="lib-commit-reader" aria-label="提交阅读">
          {commitQuery.isPending ? (
            <LoadingState label="读取提交差异…" compact />
          ) : null}

          {commitQuery.isError && !detail ? (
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
                    message="该提交没有字段变更。"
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
                  <p className="muted">该提交无文本补丁，按字段差异查看。</p>
                )}
              </div>
            </>
          ) : null}
        </section>
      </div>
    );
  }

  return (
    <div className="library-page library-page--git">
      <PageHeader
        eyebrow="版本历史"
        title="Git 历史"
        description="知识库自身仓库的提交历史。"
        actions={
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void historyQuery.refetch()}
          >
            <RefreshCw
              size={14}
              className={historyQuery.isFetching ? 'spin' : undefined}
            />
            刷新历史
          </button>
        }
      />

      {history && history.head ? (
        <div className="lib-source-line">
          <span className="section-label">
            <GitBranch size={15} />
            当前 HEAD
          </span>
          <code className="mono">{history.head}</code>
          <span>
            共 {history.total} 个提交 · 当前页 {history.items.length} 个
          </span>
        </div>
      ) : null}

      <section className="lib-surface lib-commit-list" aria-label="提交列表">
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
                message="知识库尚无提交记录。"
              />
            ) : (
              <div className="lib-commit-table" role="table" aria-label="提交记录">
                <div className="lib-commit-table__head" role="row">
                  <span role="columnheader">提交</span>
                  <span role="columnheader">主题</span>
                  <span role="columnheader">时间</span>
                  <span role="columnheader">父提交</span>
                  <span role="columnheader">文件</span>
                </div>
                {history.items.map((item) => (
                  <div
                    className="lib-commit-table__row"
                    role="row"
                    key={item.hash}
                  >
                    <span role="cell">
                      <code className="mono lib-commit-table__hash">
                        {item.shortHash}
                      </code>
                    </span>
                    <span role="cell" className="lib-commit-table__subject-cell">
                      <button
                        type="button"
                        className="lib-commit-table__subject"
                        aria-label={`打开提交 ${item.shortHash}`}
                        onClick={() => openCommit(item.hash)}
                      >
                        {item.subject}
                        <ChevronRight size={14} aria-hidden="true" />
                      </button>
                    </span>
                    <span role="cell" className="lib-commit-table__time">
                      <time className="mono" dateTime={item.date}>
                        {formatDateTime(item.date)}
                      </time>
                    </span>
                    <span role="cell">
                      <code className="mono">{shortId(item.parent, 8)}</code>
                    </span>
                    <span role="cell">{item.files.length}</span>
                  </div>
                ))}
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
      </section>
    </div>
  );
}
