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
} from '@xyflow/react';
import {
  Crosshair,
  GitBranch,
  LoaderCircle,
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
import { IdValue } from '../components/IdValue';
import { PageHeader, Panel } from '../components/Panel';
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

interface KnowledgeNodeData extends Record<string, unknown> {
  title: string;
  kind: ResourceKind;
}

type KnowledgeNode = Node<KnowledgeNodeData, 'knowledge'>;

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
  selectedId: string | null,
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
      selected: selectedId === node.id,
      draggable: false,
      connectable: false,
    })),
    ...tags.map((node, index) => ({
      id: node.id,
      type: 'knowledge' as const,
      position: { x: 430, y: 30 + index * 92 },
      data: { title: node.title, kind: node.kind },
      selected: selectedId === node.id,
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
        fill: '#4b635d',
        fontSize: 10,
        fontFamily: 'var(--font-mono)',
      },
      labelBgStyle: { fill: '#fffdf7', fillOpacity: 0.9 },
      style: { stroke: '#9db5ae', strokeWidth: 1.2 },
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
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const source = version ? versionToken(version) : sourceToken({ snapshot });
  const previousSource = useRef(source);

  useEffect(() => {
    if (previousSource.current === source) {
      return;
    }
    previousSource.current = source;
    setSelectedId(null);
    setFocus(null);
    setSearch('');
  }, [source]);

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
    queryKey: queryKeys.resource(selectedId ?? 'none', source),
    queryFn: ({ signal }) =>
      api.resource(
        selectedId ?? '',
        {
          snapshot: version ? null : snapshot,
          version,
        },
        signal,
      ),
    enabled: Boolean(selectedId && (version || snapshot)),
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
    () => layoutNodes(nodes, selectedId),
    [nodes, selectedId],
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

  const selectedNode = selectedId
    ? nodes.find((node) => node.id === selectedId) ?? null
    : null;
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

  const selectedResource = resourceQuery.data?.resource ?? null;
  const expectedSnapshotId = firstPage?.snapshotId ?? snapshot;
  const resourceSnapshotMatches =
    !resourceQuery.data ||
    (expectedSnapshotId !== null &&
      resourceQuery.data.snapshotId === expectedSnapshotId);
  const showResource =
    selectedResource !== null &&
    selectedResource.id === selectedId &&
    resourceSnapshotMatches;

  const historyItems = historyQuery.data?.items ?? [];
  const versionCommit = version
    ? historyItems.find((commit) => commit.hash === version) ?? null
    : null;

  const changeVersion = (value: string): void => {
    navigate('knowledge', { version: value || null });
  };

  const focusOnSelected = (): void => {
    if (selectedId) {
      setFocus(selectedId);
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Knowledge graph"
        title="知识网络"
        description="标签与经验的二分图。节点、正文、关联均绑定同一快照或历史提交，不使用其他版本的正文顶替。"
        actions={
          <div className="header-controls">
            {version ? (
              <Chip tone="warn" dot>
                历史版本 · {shortId(version, 12)}
              </Chip>
            ) : (
              <Chip tone="active" dot>
                当前快照 · {shortId(snapshot, 12)}
              </Chip>
            )}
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
              刷新图
            </button>
          </div>
        }
      />

      {version ? (
        <InlineNotice tone="warn" title="正在查看历史版本">
          <code className="mono">{version}</code>
          {' '}的图与资源详情均来自该提交
          {versionCommit ? `（${formatDateTime(versionCommit.date)}）` : ''}
          ，不会回退到当前快照。
        </InlineNotice>
      ) : null}

      {historyQuery.isError && version ? (
        <InlineNotice tone="warn" title="历史提交元数据不可用">
          {historyQuery.error.message} 当前仍以 URL 中的提交哈希查询历史图。
        </InlineNotice>
      ) : null}

      {!version && !snapshot ? (
        <Panel>
          <EmptyState
            title="当前没有可用快照"
            message="LibView 尚未取得知识库快照，无法展示知识网络。窗口或历史版本也不可用时，不伪造空图结论。"
          />
        </Panel>
      ) : null}

      {(version || snapshot) && graphQuery.isPending ? (
        <Panel>
          <LoadingState label="正在加载知识图窗口…" />
        </Panel>
      ) : null}

      {(version || snapshot) && graphQuery.isError && !firstPage ? (
        <Panel>
          <ErrorState
            title="知识图加载失败"
            error={graphQuery.error}
            onRetry={() => void graphQuery.refetch()}
          />
        </Panel>
      ) : null}

      {firstPage && !consistentGraph ? (
        <Panel>
          <UnavailableState
            title="分页返回了不同快照，已停止合并"
            message="为防止把不同版本的节点和边拼在一起，当前不渲染混合图。请刷新 overview 或重新打开图。"
            issues={[...graphSnapshots]}
          />
        </Panel>
      ) : null}

      {firstPage && consistentGraph ? (
        <div className="knowledge-layout">
          <Panel
            className="knowledge-graph-panel"
            eyebrow="Bipartite graph"
            title={
              focus ? (
                <span className="title-with-chip">
                  一跳邻域
                  <Chip tone="info">{shortId(focus)}</Chip>
                </span>
              ) : (
                '当前图窗口'
              )
            }
            actions={
              <div className="graph-toolbar">
                <label className="search-box">
                  <Search size={15} aria-hidden="true" />
                  <input
                    type="search"
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    placeholder="搜索已载入节点标题或 id"
                    aria-label="搜索已载入节点"
                  />
                  {search ? (
                    <button
                      type="button"
                      className="search-box__clear"
                      onClick={() => setSearch('')}
                      aria-label="清除搜索"
                    >
                      <X size={13} />
                    </button>
                  ) : null}
                </label>
                {focus ? (
                  <button
                    type="button"
                    className="button button--ghost button--small"
                    onClick={() => setFocus(null)}
                  >
                    <X size={14} />
                    清除 focus
                  </button>
                ) : null}
              </div>
            }
          >
            <div className="graph-range">
              <span>
                已载入 <strong className="mono">{nodes.length}</strong> / 共{' '}
                <strong className="mono">{total}</strong> 节点
              </span>
              <span>边 {flowEdges.length}</span>
              <span>
                来源 <code className="mono">{shortId(firstPage.snapshotId, 14)}</code>
              </span>
              {truncated || focus ? (
                <Chip tone="warn">
                  {focus ? '邻域范围，非全库' : '窗口视图，非全库'}
                </Chip>
              ) : null}
              {graphQuery.isFetching ? (
                <span className="graph-range__loading">
                  <LoaderCircle size={13} className="spin" />
                  刷新中
                </span>
              ) : null}
            </div>

            {searchTerm ? (
              <div className="search-results" aria-live="polite">
                <div className="search-results__head">
                  在已载入的 {nodes.length} 个节点中搜索 “{search.trim()}”
                </div>
                {searchResults.length === 0 ? (
                  <p className="muted">
                    没有匹配。可继续展开加载更多节点后再搜索；这里不会声称全库无结果。
                  </p>
                ) : (
                  <div className="search-results__list">
                    {searchResults.map((node) => (
                      <button
                        type="button"
                        className="search-result"
                        key={node.id}
                        onClick={() => {
                          setSelectedId(node.id);
                          setFocus(node.id);
                          setSearch('');
                        }}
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
                  onNodeClick={(_event, node) => setSelectedId(node.id)}
                  fitView
                  fitViewOptions={{ padding: 0.15, maxZoom: 1 }}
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
                    color="#d4ddd8"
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
            {truncated ? (
              <p className="graph-footnote">
                当前只展示 API 窗口内的节点与两端均在窗口内的边，不代表全库完整图。
              </p>
            ) : null}
            {graphQuery.isError && firstPage ? (
              <InlineNotice tone="warn" title="图刷新失败，保留已加载窗口">
                {graphQuery.error.message}
              </InlineNotice>
            ) : null}
          </Panel>

          <Panel
            className="resource-panel"
            eyebrow="Resource detail"
            title="资源详情"
            actions={
              selectedId ? (
                <div className="toolbar-row">
                  <button
                    type="button"
                    className="button button--ghost button--small"
                    onClick={focusOnSelected}
                  >
                    <Crosshair size={14} />
                    聚焦一跳
                  </button>
                  <button
                    type="button"
                    className="button button--ghost button--small"
                    onClick={() => setSelectedId(null)}
                  >
                    <X size={14} />
                    取消选择
                  </button>
                </div>
              ) : null
            }
          >
            {!selectedId ? (
              <EmptyState
                title="选择一个节点"
                message="点击图中节点查看与当前图来源一致的资源正文、标签关系与理由。"
              />
            ) : (
              <>
                {selectedNode ? (
                  <div className="resource-panel__node">
                    <Chip tone={kindTone(selectedNode.kind)}>
                      {kindLabel(selectedNode.kind)}
                    </Chip>
                    <strong>{selectedNode.title}</strong>
                    <IdValue value={selectedNode.id} />
                  </div>
                ) : null}

                {!version && snapshot ? null : (
                  <p className="resource-panel__source mono">
                    版本来源 {version ?? '—'}
                  </p>
                )}

                {resourceQuery.isPending ? (
                  <LoadingState label="读取资源正文…" compact />
                ) : null}

                {resourceQuery.isError ? (
                  isNotFoundError(resourceQuery.error) ? (
                    <EmptyState
                      title="该资源不在此版本中"
                      message="当前快照或提交没有返回该资源；没有用当前正文替代。"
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
                    message="为避免把新快照的正文显示在旧 id 下，此处暂不渲染该资源。请刷新后重试。"
                  />
                ) : null}

                {showResource ? (
                  <ResourceView resource={selectedResource} />
                ) : null}

                {resourceQuery.data && resourceSnapshotMatches ? (
                  <p className="resource-panel__footnote">
                    正文来源快照{' '}
                    <code className="mono">
                      {shortId(resourceQuery.data.snapshotId, 16)}
                    </code>
                    {version
                      ? ` · 历史提交 ${shortId(version, 12)}`
                      : ' · 当前图来源'}
                  </p>
                ) : null}
              </>
            )}
          </Panel>
        </div>
      ) : null}

      <p className="page-footnote">
        人类查看完整知识图不会改变 controller 对工作中 Agent 的派生读取授权，也不会把可视化内容注入 Agent 上下文。
        {paused ? ' 自动轮询当前已暂停。' : ''}
      </p>
    </>
  );
}
