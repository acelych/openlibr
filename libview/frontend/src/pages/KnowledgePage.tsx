import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type Viewport,
} from '@xyflow/react';
import {
  ArrowLeft,
  ChevronRight,
  Crosshair,
  GitBranch,
  List,
  LoaderCircle,
  Network,
  RefreshCw,
  Search,
  X,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  api,
  isExpiredSnapshotError,
  isNotFoundError,
} from '../api/client';
import {
  queryKeys,
  sourceToken,
  versionToken,
} from '../api/queryKeys';
import type {
  GraphLink,
  GraphNode,
  ResourceKind,
} from '../api/types';
import { Chip } from '../components/Chip';
import { PageHeader } from '../components/Panel';
import { ResourceView } from '../components/ResourceView';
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
import { navigate } from '../lib/routes';
import {
  kindLabel,
  kindTone,
} from '../lib/status';
import './LibraryPages.css';

interface KnowledgeNodeData extends Record<string, unknown> {
  title: string;
  kind: ResourceKind;
}

type KnowledgeNode = Node<KnowledgeNodeData, 'knowledge'>;

type BrowseMode = 'list' | 'graph';

function KnowledgeNodeView({ data }: NodeProps<KnowledgeNode>): JSX.Element {
  return (
    <div className={`knowledge-node knowledge-node--${data.kind}`}>
      <Handle type="target" position={Position.Left} className="knowledge-node__handle" />
      <span className={`knowledge-node__kind knowledge-node__kind--${data.kind}`}>
        {kindLabel(data.kind)}
      </span>
      <span className="knowledge-node__title" title={data.title}>
        {data.title}
      </span>
      <Handle type="source" position={Position.Right} className="knowledge-node__handle" />
    </div>
  );
}

const nodeTypes = { knowledge: KnowledgeNodeView };

function layoutNodes(
  nodes: GraphNode[],
  focusId: string | null,
): KnowledgeNode[] {
  const experiences = nodes
    .filter((node) => node.kind !== 'tag')
    .sort((a, b) => a.title.localeCompare(b.title, 'zh-CN'));
  const tags = nodes
    .filter((node) => node.kind === 'tag')
    .sort((a, b) => a.title.localeCompare(b.title, 'zh-CN'));

  return [
    ...experiences.map((node, index) => ({
      id: node.id,
      type: 'knowledge' as const,
      position: { x: 20, y: 30 + index * 92 },
      data: { title: node.title, kind: node.kind },
      selected: focusId === node.id,
      draggable: false,
      connectable: false,
    })),
    ...tags.map((node, index) => ({
      id: node.id,
      type: 'knowledge' as const,
      position: { x: 430, y: 30 + index * 92 },
      data: { title: node.title, kind: node.kind },
      selected: focusId === node.id,
      draggable: false,
      connectable: false,
    })),
  ];
}

function buildEdges(links: GraphLink[], nodeIds: Set<string>): Edge[] {
  const seen = new Set<string>();
  const edges: Edge[] = [];
  for (const link of links) {
    if (!nodeIds.has(link.source) || !nodeIds.has(link.target)) {
      continue;
    }
    const key = `${link.source}->${link.target}:${link.relation}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    edges.push({
      id: key,
      source: link.source,
      target: link.target,
      label: link.relation || undefined,
      type: 'smoothstep',
      animated: false,
      markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
      labelStyle: {
        fill: 'var(--muted)',
        fontSize: 10,
        fontFamily: 'var(--font-mono)',
      },
      labelBgStyle: { fill: 'var(--surface)', fillOpacity: 0.92 },
      style: { stroke: 'var(--line-strong)', strokeWidth: 1.2 },
    });
  }
  return edges;
}

function dedupeGraph(pages: { nodes: GraphNode[]; links: GraphLink[] }[]): {
  nodes: GraphNode[];
  links: GraphLink[];
} {
  const nodeMap = new Map<string, GraphNode>();
  const linkMap = new Map<string, GraphLink>();
  for (const page of pages) {
    for (const node of page.nodes) {
      if (!nodeMap.has(node.id)) {
        nodeMap.set(node.id, node);
      }
    }
    for (const link of page.links) {
      const key = `${link.source}->${link.target}:${link.relation}:${link.reason ?? ''}`;
      if (!linkMap.has(key)) {
        linkMap.set(key, link);
      }
    }
  }
  return { nodes: [...nodeMap.values()], links: [...linkMap.values()] };
}

const kindOrder: Record<ResourceKind, number> = {
  fact: 0,
  derived: 1,
  tag: 2,
};

export function KnowledgePage({ version }: { version: string | null }): JSX.Element {
  const {
    overview,
    paused,
    visible,
    inFlight,
    refreshOverview,
    refreshAll,
  } = useMonitor();
  const snapshot = overview.data?.snapshotId ?? null;
  const [mode, setMode] = useState<BrowseMode>('list');
  const [readerId, setReaderId] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [viewport, setViewport] = useState<Viewport | null>(null);
  const source = version ? versionToken(version) : sourceToken({ snapshot });
  const previousSource = useRef(source);
  const browseScroll = useRef(0);
  const restoreBrowseScroll = useRef(false);
  const previousReaderId = useRef<string | null>(null);

  useEffect(() => {
    if (previousSource.current === source) {
      return;
    }
    previousSource.current = source;
    restoreBrowseScroll.current = false;
    setReaderId(null);
    setMode('list');
    setFocus(null);
    setSearch('');
    setViewport(null);
  }, [source]);

  useEffect(() => {
    const previous = previousReaderId.current;
    previousReaderId.current = readerId;
    if (readerId) {
      if (readerId !== previous) {
        window.scrollTo(0, 0);
      }
      return;
    }
    if (previous !== null) {
      window.scrollTo(0, restoreBrowseScroll.current ? browseScroll.current : 0);
      restoreBrowseScroll.current = false;
    }
  }, [readerId]);

  useEffect(() => {
    setViewport(null);
  }, [focus]);

  const graphQuery = useInfiniteQuery({
    queryKey: queryKeys.graph(source, focus),
    queryFn: ({ pageParam, signal }) =>
      api.graph(
        {
          snapshot: version ? null : snapshot,
          version,
          focus,
          offset: pageParam,
          limit: 100,
        },
        signal,
      ),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, page) => sum + page.nodes.length, 0);
      return loaded < lastPage.total ? loaded : undefined;
    },
    enabled: Boolean(version || snapshot),
    refetchInterval:
      !paused && visible && !version && inFlight ? 30000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: !paused,
    staleTime: 5000,
    retry: (failureCount, error) =>
      !isExpiredSnapshotError(error) && failureCount < 1,
  });

  useExpiredSnapshotRetry(graphQuery.error, refreshOverview, source);

  const resourceQuery = useQuery({
    queryKey: queryKeys.resource(readerId ?? 'none', source),
    queryFn: ({ signal }) =>
      api.resource(
        readerId ?? '',
        {
          snapshot: version ? null : snapshot,
          version,
        },
        signal,
      ),
    enabled: Boolean(readerId && (version || snapshot)),
    refetchOnWindowFocus: !paused,
    retry: (failureCount, error) =>
      !isExpiredSnapshotError(error) &&
      !isNotFoundError(error) &&
      failureCount < 1,
  });

  useExpiredSnapshotRetry(resourceQuery.error, refreshOverview, source);

  const historyQuery = useQuery({
    queryKey: queryKeys.history(0, 100),
    queryFn: ({ signal }) => api.history({ offset: 0, limit: 100 }, signal),
    staleTime: 30000,
    refetchOnWindowFocus: !paused,
    retry: 1,
  });

  const pages = graphQuery.data?.pages ?? [];
  const firstPage = pages[0];
  const { nodes, links } = useMemo(() => dedupeGraph(pages), [pages]);
  const nodeIds = useMemo(() => new Set(nodes.map((node) => node.id)), [nodes]);
  const flowNodes = useMemo(
    () => layoutNodes(nodes, focus),
    [nodes, focus],
  );
  const flowEdges = useMemo(() => buildEdges(links, nodeIds), [links, nodeIds]);
  const total = firstPage?.total ?? 0;
  const graphSnapshots = new Set(
    pages.map((page) => page.snapshotId ?? 'null'),
  );
  const consistentGraph = graphSnapshots.size <= 1;
  const truncated = pages.some((page) => page.truncated) || nodes.length < total;
  const graphHeight = Math.max(
    520,
    Math.max(
      nodes.filter((node) => node.kind !== 'tag').length,
      nodes.filter((node) => node.kind === 'tag').length,
    ) *
      92 +
      120,
  );

  const searchTerm = search.trim().toLowerCase();
  const searchResults = searchTerm
    ? nodes
        .filter(
          (node) =>
            node.title.toLowerCase().includes(searchTerm) ||
            node.id.toLowerCase().includes(searchTerm),
        )
        .slice(0, 12)
    : [];
  const listNodes = useMemo(() => {
    const ordered = [...nodes].sort((a, b) => {
      const kindDelta = kindOrder[a.kind] - kindOrder[b.kind];
      return kindDelta !== 0
        ? kindDelta
        : a.title.localeCompare(b.title, 'zh-CN');
    });
    if (!searchTerm) {
      return ordered;
    }
    return ordered.filter(
      (node) =>
        node.title.toLowerCase().includes(searchTerm) ||
        node.id.toLowerCase().includes(searchTerm),
    );
  }, [nodes, searchTerm]);

  const readerResource = resourceQuery.data?.resource ?? null;
  const expectedSnapshotId = firstPage?.snapshotId ?? snapshot;
  const resourceSnapshotMatches =
    !resourceQuery.data ||
    (expectedSnapshotId !== null &&
      resourceQuery.data.snapshotId === expectedSnapshotId);
  const showResource =
    readerResource !== null &&
    readerResource.id === readerId &&
    resourceSnapshotMatches;

  const historyItems = historyQuery.data?.items ?? [];
  const versionCommit = version
    ? historyItems.find((commit) => commit.hash === version) ?? null
    : null;

  const changeVersion = (value: string): void => {
    navigate('knowledge', { version: value || null });
  };

  const openReader = (id: string): void => {
    browseScroll.current = window.scrollY;
    restoreBrowseScroll.current = true;
    setReaderId(id);
  };

  const closeReader = (): void => {
    setReaderId(null);
  };

  const focusReader = (): void => {
    if (!readerId) {
      return;
    }
    setFocus(readerId);
    setMode('graph');
    restoreBrowseScroll.current = false;
    setReaderId(null);
    setViewport(null);
  };

  const enterMode = (next: BrowseMode): void => {
    setMode(next);
    setReaderId(null);
  };

  return (
    <div className="library-page library-page--knowledge">
      <PageHeader
        eyebrow="知识库"
        title="资源浏览"
        description="按来源与版本查找事实、派生与标签。"
      />

      {version ? (
        <InlineNotice tone="warn" title="历史快照">
          <code className="mono">{version}</code>
          {versionCommit ? ` · ${formatDateTime(versionCommit.date)}` : ''}
        </InlineNotice>
      ) : null}

      {historyQuery.isError && version ? (
        <InlineNotice tone="warn" title="历史提交元数据不可用">
          {historyQuery.error.message} 仍按当前提交哈希查询。
        </InlineNotice>
      ) : null}

      {readerId ? (
        <section className="lib-reader" aria-label="资源阅读">
          <div className="lib-reader__bar">
            <button
              type="button"
              className="button button--ghost button--small"
              onClick={closeReader}
            >
              <ArrowLeft size={14} />
              返回{mode === 'graph' ? '关系图' : '资源列表'}
            </button>
            <button
              type="button"
              className="button button--ghost button--small"
              onClick={focusReader}
            >
              <Crosshair size={14} />
              在关系图中聚焦一跳
            </button>
            <span className="lib-reader__source">
              {version ? (
                <>
                  历史版本 <code className="mono">{shortId(version, 12)}</code>
                </>
              ) : (
                <>
                  当前快照 <code className="mono">{shortId(snapshot, 12)}</code>
                </>
              )}
            </span>
          </div>

          <div className="lib-reader__body">
            {resourceQuery.isPending ? (
              <LoadingState label="读取资源正文…" compact />
            ) : null}

            {resourceQuery.isError ? (
              isNotFoundError(resourceQuery.error) ? (
                <EmptyState
                  title="该资源不在此版本中"
                  message="当前快照或提交未包含该资源。"
                />
              ) : (
                <ErrorState
                  title="资源详情加载失败"
                  error={resourceQuery.error}
                  onRetry={() => void resourceQuery.refetch()}
                  compact
                />
              )
            ) : null}

            {resourceQuery.data && !resourceSnapshotMatches ? (
              <UnavailableState
                title="详情快照与请求不一致"
                message="已暂停渲染；请刷新后重试。"
              />
            ) : null}

            {showResource ? <ResourceView resource={readerResource} /> : null}

            {resourceQuery.data && resourceSnapshotMatches ? (
              <p className="lib-reader__footnote">
                正文来源快照{' '}
                <code className="mono">
                  {shortId(resourceQuery.data.snapshotId, 16)}
                </code>
                {version
                  ? ` · 历史提交 ${shortId(version, 12)}`
                  : ' · 当前图来源'}
              </p>
            ) : null}
          </div>
        </section>
      ) : (
        <>
          <section className="lib-toolbar" aria-label="资源浏览工具栏">
            <label className="lib-search">
              <Search size={15} aria-hidden="true" />
              <input
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="搜索已载入资源标题或 id"
                aria-label="搜索资源"
              />
              {search ? (
                <button
                  type="button"
                  className="lib-search__clear"
                  onClick={() => setSearch('')}
                  aria-label="清除搜索"
                >
                  <X size={13} />
                </button>
              ) : null}
            </label>

            <label className="select-control">
              <span>
                <GitBranch size={14} />
                图来源
              </span>
              <select
                value={version ?? ''}
                onChange={(event) => changeVersion(event.target.value)}
              >
                <option value="">当前快照</option>
                {historyItems.map((commit) => (
                  <option key={commit.hash} value={commit.hash}>
                    {commit.shortHash} · {commit.subject.slice(0, 36)}
                  </option>
                ))}
              </select>
            </label>

            <div className="lib-mode" role="group" aria-label="资源浏览方式">
              <button
                type="button"
                aria-pressed={mode === 'list'}
                onClick={() => enterMode('list')}
              >
                <List size={14} />
                列表
              </button>
              <button
                type="button"
                aria-pressed={mode === 'graph'}
                onClick={() => enterMode('graph')}
              >
                <Network size={14} />
                关系图
              </button>
            </div>

            <button
              type="button"
              className="button button--ghost button--small"
              onClick={() =>
                void (version || snapshot ? graphQuery.refetch() : refreshAll())
              }
            >
              <RefreshCw
                size={14}
                className={graphQuery.isFetching ? 'spin' : undefined}
              />
              刷新
            </button>
          </section>

          {version ? (
            <div className="lib-source-line">
              <Chip tone="warn" dot>
                历史版本 · {shortId(version, 12)}
              </Chip>
              {versionCommit ? (
                <span>{formatDateTime(versionCommit.date)}</span>
              ) : null}
            </div>
          ) : (
            <div className="lib-source-line">
              <Chip tone="active" dot>
                当前快照 · {shortId(snapshot, 12)}
              </Chip>
              {firstPage ? (
                <span>
                  已载入 <strong className="mono">{nodes.length}</strong> / 共{' '}
                  <strong className="mono">{total}</strong> 个资源
                </span>
              ) : null}
            </div>
          )}

          {!version && !snapshot ? (
            <div className="lib-block">
              <EmptyState
                title="当前没有可用快照"
                message="尚未取得知识库快照。"
              />
            </div>
          ) : null}

          {(version || snapshot) && graphQuery.isPending ? (
            <div className="lib-block">
              <LoadingState label="正在加载知识图窗口…" />
            </div>
          ) : null}

          {(version || snapshot) && graphQuery.isError && !firstPage ? (
            <div className="lib-block">
              <ErrorState
                title="知识图加载失败"
                error={graphQuery.error}
                onRetry={() => void graphQuery.refetch()}
              />
            </div>
          ) : null}

          {firstPage && !consistentGraph ? (
            <div className="lib-block">
              <UnavailableState
                title="分页快照不一致，已停止合并"
                message="请刷新后重新加载。"
                issues={[...graphSnapshots]}
              />
            </div>
          ) : null}

          {firstPage && consistentGraph && mode === 'list' ? (
            <section className="lib-browse" aria-label="资源列表">
              {listNodes.length === 0 ? (
                <EmptyState
                  title={searchTerm ? '没有匹配的资源' : '当前没有资源'}
                  message={
                    searchTerm
                      ? '已在载入的资源中搜索，可继续展开后重试。'
                      : '该快照或提交没有可展示的经验与标签。'
                  }
                />
              ) : (
                <div className="lib-resource-list">
                  {listNodes.map((node) => (
                    <button
                      type="button"
                      className="lib-resource-row"
                      key={node.id}
                      aria-label={`打开资源 ${node.title}`}
                      onClick={() => openReader(node.id)}
                    >
                      <Chip tone={kindTone(node.kind)}>{kindLabel(node.kind)}</Chip>
                      <span className="lib-resource-row__title">{node.title}</span>
                      <code className="lib-resource-row__id mono">
                        {shortId(node.id)}
                      </code>
                      <ChevronRight size={15} aria-hidden="true" />
                    </button>
                  ))}
                </div>
              )}

              <div className="lib-list-foot">
                <span>
                  已载入 <strong className="mono">{nodes.length}</strong> / 共{' '}
                  <strong className="mono">{total}</strong> 个资源
                  {truncated ? ' · 窗口视图' : ''}
                </span>
                <button
                  type="button"
                  className="button button--ghost button--small"
                  onClick={() => void graphQuery.fetchNextPage()}
                  disabled={!graphQuery.hasNextPage || graphQuery.isFetchingNextPage}
                >
                  {graphQuery.isFetchingNextPage ? (
                    <LoaderCircle size={14} className="spin" />
                  ) : null}
                  继续展开
                </button>
              </div>

              {graphQuery.isError && firstPage ? (
                <InlineNotice tone="warn" title="刷新失败，保留已加载资源">
                  {graphQuery.error.message}
                </InlineNotice>
              ) : null}
            </section>
          ) : null}

          {firstPage && consistentGraph && mode === 'graph' ? (
            <section className="lib-graph" aria-label="资源关系图">
              <div className="lib-graph__toolbar">
                <div className="graph-range">
                  <span>
                    已载入 <strong className="mono">{nodes.length}</strong> / 共{' '}
                    <strong className="mono">{total}</strong> 节点
                  </span>
                  <span>边 {flowEdges.length}</span>
                  <span>
                    来源 <code className="mono">{shortId(firstPage.snapshotId, 14)}</code>
                  </span>
                  {focus ? (
                    <Chip tone="info">
                      一跳邻域 · {shortId(focus, 12)}
                    </Chip>
                  ) : truncated ? (
                    <Chip tone="warn">窗口视图，非全库</Chip>
                  ) : null}
                  {graphQuery.isFetching ? (
                    <span className="graph-range__loading">
                      <LoaderCircle size={13} className="spin" />
                      刷新中
                    </span>
                  ) : null}
                </div>
                {focus ? (
                  <button
                    type="button"
                    className="button button--ghost button--small"
                    onClick={() => setFocus(null)}
                  >
                    <X size={14} />
                    清除聚焦
                  </button>
                ) : null}
              </div>

              {searchTerm ? (
                <div className="search-results" aria-live="polite">
                  <div className="search-results__head">
                    在已载入的 {nodes.length} 个节点中搜索 “{search.trim()}”
                  </div>
                  {searchResults.length === 0 ? (
                    <p className="muted">没有匹配。可展开更多节点后重试。</p>
                  ) : (
                    <div className="search-results__list">
                      {searchResults.map((node) => (
                        <button
                          type="button"
                          className="search-result"
                          key={node.id}
                          onClick={() => openReader(node.id)}
                        >
                          <Chip tone={kindTone(node.kind)}>{kindLabel(node.kind)}</Chip>
                          <span>{node.title}</span>
                          <code className="mono">{shortId(node.id)}</code>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : null}

              {nodes.length === 0 ? (
                <EmptyState
                  title="当前窗口没有节点"
                  message="该快照或提交没有可展示的经验与标签。"
                />
              ) : (
                <div className="knowledge-graph" style={{ height: graphHeight }}>
                  <ReactFlow
                    key={`${source}-${focus ?? 'all'}`}
                    nodes={flowNodes}
                    edges={flowEdges}
                    nodeTypes={nodeTypes}
                    defaultViewport={viewport ?? undefined}
                    fitView={!viewport}
                    fitViewOptions={{ padding: 0.15, maxZoom: 1 }}
                    onMoveEnd={(_event, nextViewport) => setViewport(nextViewport)}
                    onNodeClick={(_event, node) => openReader(node.id)}
                    minZoom={0.15}
                    maxZoom={1.7}
                    nodesDraggable={false}
                    nodesConnectable={false}
                    proOptions={{ hideAttribution: true }}
                  >
                    <Background
                      variant={BackgroundVariant.Dots}
                      gap={20}
                      size={1}
                      color="var(--line)"
                    />
                    <Controls showInteractive={false} />
                  </ReactFlow>
                </div>
              )}

              <div className="graph-footer">
                <div className="graph-footer__legend">
                  <span className="legend-dot legend-dot--fact" /> 事实
                  <span className="legend-dot legend-dot--derived" /> 派生
                  <span className="legend-dot legend-dot--tag" /> 标签
                  <span className="muted">边标签为 tagAsso relation</span>
                </div>
                <button
                  type="button"
                  className="button button--ghost button--small"
                  onClick={() => void graphQuery.fetchNextPage()}
                  disabled={!graphQuery.hasNextPage || graphQuery.isFetchingNextPage}
                >
                  {graphQuery.isFetchingNextPage ? (
                    <LoaderCircle size={14} className="spin" />
                  ) : null}
                  继续展开
                </button>
              </div>
              {graphQuery.isError && firstPage ? (
                <InlineNotice tone="warn" title="图刷新失败，保留已加载窗口">
                  {graphQuery.error.message}
                </InlineNotice>
              ) : null}
            </section>
          ) : null}

        </>
      )}
    </div>
  );
}
