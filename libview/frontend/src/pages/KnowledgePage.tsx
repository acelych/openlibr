import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
  type Viewport,
} from '@xyflow/react';
import {
  ArrowLeft,
  BookOpen,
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
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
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
  GraphMembership,
  GraphNode,
  ResourceKind,
} from '../api/types';
import { Chip } from '../components/Chip';
import { KnowledgeEdgeMarkers } from '../components/KnowledgeEdgeMarkers';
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
import type {
  HypergraphWorkerRequest,
  HypergraphWorkerResponse,
} from '../lib/fa2.worker';
import {
  buildExperienceHyperedges,
  initialHypergraphViewport,
  layoutHypergraph,
  selectHypergraphWindow,
  shapeEndpoint,
  tagClusterColor,
  tagClusterIndexes,
  tagNodeGeometry,
  type ExperienceHyperedge,
  type HyperedgeEntry,
  type LayoutPoint,
} from '../lib/hypergraphLayout';
import {
  RELATION_KINDS,
  relationLabel,
  relationMarkerId,
  relationVisual,
} from '../lib/relations';
import { navigate } from '../lib/routes';
import {
  kindLabel,
  kindTone,
} from '../lib/status';
import './LibraryPages.css';

type PortSide = 'left' | 'right' | 'top' | 'bottom';

interface KnowledgePort {
  id: string;
  type: 'source' | 'target';
  side: PortSide;
  x: number;
  y: number;
}

interface TagNodeData extends Record<string, unknown> {
  variant: 'tag';
  title: string;
  kind: 'tag';
  width: number;
  height: number;
  color: string;
  dimmed: boolean;
  ports: KnowledgePort[];
  onSelect: (id: string) => void;
}

interface HyperedgeNodeData extends Record<string, unknown> {
  variant: 'hyperedge';
  title: string;
  count: number;
  tagCount: number;
  dimmed: boolean;
  ports: KnowledgePort[];
  onSelect: (id: string) => void;
}

type KnowledgeNodeData = TagNodeData | HyperedgeNodeData;

type KnowledgeNode = Node<KnowledgeNodeData, 'knowledge'>;

type BrowseMode = 'list' | 'graph';

const GRAPH_NODE_BUDGET = 400;
const GRAPH_EDGE_BUDGET = 1600;

function KnowledgeNodeView({
  id,
  data,
  selected,
}: NodeProps<KnowledgeNode>): JSX.Element {
  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>): void => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      event.stopPropagation();
      data.onSelect(id);
    }
  };
  const isHyperedge = data.variant === 'hyperedge';
  const ariaLabel = isHyperedge
    ? `超边：${data.count} 个经验，${data.tagCount} 个标签。回车或空格选择。`
    : `标签：${data.title}。回车或空格选择，双击阅读资源。`;
  const tagStyle = isHyperedge
    ? undefined
    : {
        width: data.width,
        height: data.height,
        backgroundColor: data.color,
        borderColor: data.color,
      };
  return (
    <div
      className={[
        'knowledge-node',
        `knowledge-node--${data.variant}`,
        selected ? 'is-selected' : '',
        data.dimmed ? 'is-dimmed' : '',
      ]
        .filter(Boolean)
        .join(' ')}
      style={tagStyle}
      role="button"
      tabIndex={0}
      aria-label={ariaLabel}
      aria-current={selected ? 'true' : undefined}
      onKeyDown={handleKeyDown}
      title={
        isHyperedge
          ? `超边：${data.count} 个经验，${data.tagCount} 个标签`
          : data.title
      }
    >
      {isHyperedge ? (
        <span className="knowledge-hyperedge__count" aria-hidden="true">
          {data.count}
        </span>
      ) : (
        <span className="knowledge-node__title" title={data.title}>
          {data.title}
        </span>
      )}
      {data.ports.map((port) => (
        <Handle
          key={port.id}
          id={port.id}
          type={port.type}
          position={
            port.side === 'left'
              ? Position.Left
              : port.side === 'right'
                ? Position.Right
                : port.side === 'top'
                  ? Position.Top
                  : Position.Bottom
          }
          style={{
            left: `${port.x}%`,
            top: `${port.y}%`,
            transform: 'translate(-50%, -50%)',
          }}
          className="knowledge-node__handle"
        />
      ))}
    </div>
  );
}

const nodeTypes = { knowledge: KnowledgeNodeView };

interface EdgeRenderData {
  edges: Edge[];
  portsByNode: Map<string, KnowledgePort[]>;
}

interface Spoke {
  id: string;
  hyperedgeId: string;
  tagId: string;
  relation: string | null;
  count: number;
  composite: boolean;
}

function buildSpokes(hyperedges: readonly ExperienceHyperedge[]): Spoke[] {
  const spokes: Spoke[] = [];
  for (const hyperedge of hyperedges) {
    const composite = hyperedge.count > 1;
    for (const tagId of hyperedge.tagIds) {
      const entries = hyperedge.entries.filter(
        (entry) => entry.tagId === tagId,
      );
      const relations = new Set(entries.map((entry) => entry.relation));
      const single = relations.size === 1 ? [...relations][0] : null;
      spokes.push({
        id: `spoke:${hyperedge.id}->${tagId}`,
        hyperedgeId: hyperedge.id,
        tagId,
        relation: composite ? null : single,
        count: hyperedge.count,
        composite,
      });
    }
  }
  spokes.sort((left, right) =>
    left.id < right.id ? -1 : left.id > right.id ? 1 : 0,
  );
  return spokes;
}

function spokeWidth(
  count: number,
  highlighted: boolean,
  composite: boolean,
): number {
  const base = composite
    ? Math.min(7, 2 + 1.1 * Math.log2(Math.max(2, count)))
    : 1.3;
  return highlighted ? Math.min(7, base + 1.2) : base;
}

function buildSpokeEdges(
  spokes: readonly Spoke[],
  positions: ReadonlyMap<string, LayoutPoint>,
  extents: ReadonlyMap<string, { x: number; y: number }>,
  selectedId: string | null,
  highlightedSpokeIds: ReadonlySet<string>,
): EdgeRenderData {
  const edges: Edge[] = [];
  const portsByNode = new Map<string, KnowledgePort[]>();
  const portIds = new Map<string, string>();
  const handles = new Map<string, { source: string; target: string }>();

  const portFor = (
    nodeId: string,
    type: 'source' | 'target',
    endpoint: { side: PortSide; x: number; y: number },
  ): string => {
    const x = Math.round(endpoint.x * 100) / 100;
    const y = Math.round(endpoint.y * 100) / 100;
    const key = `${nodeId}|${type}|${endpoint.side}|${x}|${y}`;
    const existing = portIds.get(key);
    if (existing) {
      return existing;
    }
    const id = `${type}-${endpoint.side}-${Math.round(x * 100)}-${Math.round(y * 100)}`;
    portIds.set(key, id);
    const ports = portsByNode.get(nodeId) ?? [];
    ports.push({ id, type, side: endpoint.side, x, y });
    portsByNode.set(nodeId, ports);
    return id;
  };

  for (const spoke of spokes) {
    const sourcePoint = positions.get(spoke.hyperedgeId);
    const targetPoint = positions.get(spoke.tagId);
    if (!sourcePoint || !targetPoint) {
      continue;
    }
    const sourceExtent = extents.get(spoke.hyperedgeId) ?? { x: 13, y: 13 };
    const targetExtent = extents.get(spoke.tagId) ?? { x: 13, y: 13 };
    const sourceEndpoint = shapeEndpoint(
      targetPoint.x - sourcePoint.x,
      targetPoint.y - sourcePoint.y,
      sourceExtent.x,
      sourceExtent.y,
    );
    const targetEndpoint = shapeEndpoint(
      sourcePoint.x - targetPoint.x,
      sourcePoint.y - targetPoint.y,
      targetExtent.x,
      targetExtent.y,
    );
    handles.set(spoke.id, {
      source: portFor(spoke.hyperedgeId, 'source', sourceEndpoint),
      target: portFor(spoke.tagId, 'target', targetEndpoint),
    });
  }

  for (const spoke of spokes) {
    const highlighted = Boolean(
      selectedId && highlightedSpokeIds.has(spoke.id),
    );
    const visual = spoke.composite
      ? null
      : relationVisual(spoke.relation);
    const edgeHandles = handles.get(spoke.id);
    if (!edgeHandles) {
      continue;
    }
    edges.push({
      id: spoke.id,
      source: spoke.hyperedgeId,
      target: spoke.tagId,
      sourceHandle: edgeHandles.source,
      targetHandle: edgeHandles.target,
      type: 'straight',
      animated: false,
      markerEnd: !visual
        ? undefined
        : highlighted
          ? visual.activeMarkerId ?? undefined
          : visual.markerId ?? undefined,
      label: highlighted && visual ? visual.label : undefined,
      labelStyle: highlighted
        ? {
            fill: 'var(--teal-strong)',
            fontSize: 10,
            fontWeight: 600,
          }
        : undefined,
      labelBgStyle: highlighted
        ? { fill: 'var(--surface)', fillOpacity: 0.94 }
        : undefined,
      labelBgPadding: highlighted ? [4, 2] : undefined,
      labelBgBorderRadius: highlighted ? 4 : undefined,
      style: {
        stroke: highlighted ? 'var(--teal-strong)' : 'var(--line-strong)',
        strokeWidth: spokeWidth(
          spoke.count,
          highlighted,
          spoke.composite,
        ),
        strokeDasharray: visual?.dashed ? '5 4' : undefined,
        opacity: selectedId ? (highlighted ? 1 : 0.18) : 0.72,
      },
    });
  }
  return { edges, portsByNode };
}

function dedupeGraph(
  pages: {
    nodes: GraphNode[];
    links: GraphLink[];
    memberships: GraphMembership[];
  }[],
): {
  nodes: GraphNode[];
  links: GraphLink[];
  memberships: GraphMembership[];
} {
  const nodeMap = new Map<string, GraphNode>();
  const linkMap = new Map<string, GraphLink>();
  const membershipMap = new Map<string, GraphMembership>();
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
    for (const membership of page.memberships) {
      if (!membershipMap.has(membership.experience.id)) {
        membershipMap.set(membership.experience.id, membership);
      }
    }
  }
  return {
    nodes: [...nodeMap.values()],
    links: [...linkMap.values()],
    memberships: [...membershipMap.values()],
  };
}

interface MembershipGraph {
  nodes: GraphNode[];
  links: GraphLink[];
}

function buildMembershipGraph(
  nodes: readonly GraphNode[],
  memberships: readonly GraphMembership[],
): MembershipGraph {
  const nodeMap = new Map<string, GraphNode>();
  const linkMap = new Map<string, GraphLink>();
  for (const node of nodes) {
    nodeMap.set(node.id, node);
  }
  for (const membership of memberships) {
    nodeMap.set(membership.experience.id, membership.experience);
    for (const association of membership.associations) {
      nodeMap.set(association.tag.id, association.tag);
      const link: GraphLink = {
        source: membership.experience.id,
        target: association.tag.id,
        relation: association.relation,
        reason: association.reason,
      };
      const key = `${link.source}->${link.target}:${link.relation}:${link.reason ?? ''}`;
      if (!linkMap.has(key)) {
        linkMap.set(key, link);
      }
    }
  }
  return {
    nodes: [...nodeMap.values()].sort((left, right) =>
      left.id < right.id ? -1 : left.id > right.id ? 1 : 0,
    ),
    links: [...linkMap.values()].sort((left, right) => {
      const leftKey = `${left.source}->${left.target}:${left.relation}:${left.reason ?? ''}`;
      const rightKey = `${right.source}->${right.target}:${right.relation}:${right.reason ?? ''}`;
      return leftKey < rightKey ? -1 : leftKey > rightKey ? 1 : 0;
    }),
  };
}

function buildVisibleLayoutGraph(
  tags: readonly GraphNode[],
  hyperedges: readonly ExperienceHyperedge[],
  nodeById: ReadonlyMap<string, GraphNode>,
): MembershipGraph {
  const nodeMap = new Map<string, GraphNode>();
  for (const tag of tags) {
    nodeMap.set(tag.id, tag);
  }
  const linkMap = new Map<string, GraphLink>();
  for (const hyperedge of hyperedges) {
    for (const experienceId of hyperedge.experienceIds) {
      if (!nodeMap.has(experienceId)) {
        nodeMap.set(
          experienceId,
          nodeById.get(experienceId) ?? {
            id: experienceId,
            kind: 'fact',
            title: experienceId,
          },
        );
      }
    }
    for (const entry of hyperedge.entries) {
      const link: GraphLink = {
        source: entry.experienceId,
        target: entry.tagId,
        relation: entry.relation,
        reason: entry.reason,
      };
      const key = `${link.source}->${link.target}:${link.relation}:${link.reason ?? ''}`;
      if (!linkMap.has(key)) {
        linkMap.set(key, link);
      }
    }
  }
  return {
    nodes: [...nodeMap.values()].sort((left, right) =>
      left.id < right.id ? -1 : left.id > right.id ? 1 : 0,
    ),
    links: [...linkMap.values()].sort((left, right) => {
      const leftKey = `${left.source}->${left.target}:${left.relation}:${left.reason ?? ''}`;
      const rightKey = `${right.source}->${right.target}:${right.relation}:${right.reason ?? ''}`;
      return leftKey < rightKey ? -1 : leftKey > rightKey ? 1 : 0;
    }),
  };
}

function hashLayoutSignature(
  graphKey: string,
  tags: readonly GraphNode[],
  hyperedges: readonly ExperienceHyperedge[],
): string {
  let first = 2166136261 >>> 0;
  let second = 5381 >>> 0;
  const feed = (value: string): void => {
    for (let index = 0; index < value.length; index += 1) {
      const code = value.charCodeAt(index);
      first = Math.imul(first ^ code, 16777619) >>> 0;
      second = (Math.imul(second, 33) ^ code) >>> 0;
    }
  };
  feed(graphKey);
  feed(`|t${tags.length}|h${hyperedges.length}`);
  for (const tag of tags) {
    feed(`|t${tag.id.length}:${tag.id}`);
  }
  for (const hyperedge of hyperedges) {
    feed(
      `|h${hyperedge.id.length}:${hyperedge.id}:${hyperedge.count}:${hyperedge.tagIds.length}:${hyperedge.entries.length}`,
    );
    for (const entry of hyperedge.entries) {
      feed(
        `|e${entry.experienceId.length}:${entry.experienceId}:${entry.tagId.length}:${entry.tagId}:${entry.relation.length}:${entry.relation}:${entry.reason?.length ?? -1}:${entry.reason ?? ''}`,
      );
    }
  }
  return `${first.toString(16)}-${second.toString(16)}-${tags.length}-${hyperedges.length}`;
}

const kindOrder: Record<ResourceKind, number> = {
  fact: 0,
  derived: 1,
  tag: 2,
};

export function KnowledgePage({
  version,
  view = null,
}: {
  version: string | null;
  view?: string | null;
}): JSX.Element {
  const {
    overview,
    paused,
    visible,
    inFlight,
    refreshOverview,
    refreshAll,
  } = useMonitor();
  const snapshot = overview.data?.snapshotId ?? null;
  const [mode, setMode] = useState<BrowseMode>(
    view === 'graph' ? 'graph' : 'list',
  );
  const [readerId, setReaderId] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [flowInstance, setFlowInstance] = useState<ReactFlowInstance<
    KnowledgeNode,
    Edge
  > | null>(null);
  const [viewport, setViewport] = useState<Viewport | null>(null);
  const [readyLayoutKey, setReadyLayoutKey] = useState<string | null>(null);
  const source = version ? versionToken(version) : sourceToken({ snapshot });
  const graphKey = `${source}|${focus ?? 'all'}`;
  const previousSource = useRef(source);
  const browseScroll = useRef(0);
  const restoreBrowseScroll = useRef(false);
  const previousReaderId = useRef<string | null>(null);
  const layoutCache = useRef(new Map<string, Map<string, LayoutPoint>>());
  const [layoutState, setLayoutState] = useState<{
    key: string;
    positions: Map<string, LayoutPoint>;
  } | null>(null);
  const [layoutError, setLayoutError] = useState<{
    key: string;
    message: string;
  } | null>(null);
  const layoutWorkerRef = useRef<Worker | null>(null);
  const layoutRequestRef = useRef(0);
  const activePositions = useRef(new Map<string, LayoutPoint>());
  const graphContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (previousSource.current === source) {
      return;
    }
    previousSource.current = source;
    restoreBrowseScroll.current = false;
    setReaderId(null);
    setSelectedId(null);
    setFocus(null);
    setSearch('');
    setViewport(null);
  }, [source]);

  useLayoutEffect(() => {
    const next = view === 'graph' ? 'graph' : 'list';
    setMode(next);
    if (next === 'list') {
      setFocus(null);
    }
  }, [view]);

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

  const openReader = useCallback((id: string): void => {
    browseScroll.current = window.scrollY;
    restoreBrowseScroll.current = true;
    setReaderId(id);
  }, []);

  const selectNode = useCallback(
    (id: string, center = false): void => {
      setSelectedId(id);
      if (!center || !flowInstance) {
        return;
      }
      const point = activePositions.current.get(id);
      if (point) {
        flowInstance.setCenter(point.x, point.y, { zoom: 1.1, duration: 0 });
      }
    },
    [flowInstance],
  );

  const focusNode = useCallback(
    (id: string): void => {
      setFocus(id);
      setMode('graph');
      setViewport(null);
      navigate('knowledge', {
        version: version || null,
        view: 'graph',
      });
    },
    [version],
  );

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
    placeholderData: keepPreviousData,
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
  const { nodes, memberships } = useMemo(
    () => dedupeGraph(pages),
    [pages],
  );
  const membershipGraph = useMemo(
    () => buildMembershipGraph(nodes, memberships),
    [nodes, memberships],
  );
  const graphNodeById = useMemo(
    () => new Map(membershipGraph.nodes.map((node) => [node.id, node])),
    [membershipGraph.nodes],
  );
  const membershipTags = useMemo(
    () => membershipGraph.nodes.filter((node) => node.kind === 'tag'),
    [membershipGraph.nodes],
  );
  const allHyperedges = useMemo(
    () =>
      buildExperienceHyperedges(membershipGraph.nodes, membershipGraph.links),
    [membershipGraph.nodes, membershipGraph.links],
  );
  const visibleWindow = useMemo(
    () =>
      selectHypergraphWindow(
        membershipTags,
        allHyperedges,
        GRAPH_NODE_BUDGET,
        focus,
      ),
    [membershipTags, allHyperedges, focus],
  );
  const tagNodes = visibleWindow.tags;
  const hyperedges = visibleWindow.hyperedges;
  const visibleTagIds = useMemo(
    () => new Set(tagNodes.map((node) => node.id)),
    [tagNodes],
  );
  const hyperedgeById = useMemo(
    () => new Map(hyperedges.map((hyperedge) => [hyperedge.id, hyperedge])),
    [hyperedges],
  );
  const openGraphNode = useCallback(
    (id: string): void => {
      const hyperedge = hyperedgeById.get(id);
      if (hyperedge) {
        if (hyperedge.count === 1) {
          openReader(hyperedge.experienceIds[0]);
        }
        return;
      }
      openReader(id);
    },
    [hyperedgeById, openReader],
  );
  const untaggedExperienceCount = useMemo(
    () =>
      memberships.filter(
        (membership) => membership.associations.length === 0,
      ).length,
    [memberships],
  );
  const hyperedgeExperienceCount = useMemo(
    () => hyperedges.reduce((total, hyperedge) => total + hyperedge.count, 0),
    [hyperedges],
  );
  const allSpokes = useMemo(() => buildSpokes(hyperedges), [hyperedges]);
  const selectedHyperedge = selectedId
    ? hyperedgeById.get(selectedId) ?? null
    : null;
  const selectedTagNode =
    selectedId && !selectedHyperedge && visibleTagIds.has(selectedId)
      ? graphNodeById.get(selectedId) ?? null
      : null;
  useEffect(() => {
    if (!selectedId) {
      return;
    }
    if (hyperedgeById.has(selectedId) || visibleTagIds.has(selectedId)) {
      return;
    }
    setSelectedId(null);
  }, [hyperedgeById, selectedId, visibleTagIds]);
  const highlightedHyperedgeIds = useMemo(() => {
    const ids = new Set<string>();
    if (selectedHyperedge) {
      ids.add(selectedHyperedge.id);
    } else if (selectedTagNode) {
      for (const hyperedge of hyperedges) {
        if (hyperedge.tagIds.includes(selectedTagNode.id)) {
          ids.add(hyperedge.id);
        }
      }
    }
    return ids;
  }, [selectedHyperedge, selectedTagNode, hyperedges]);
  const highlightedTagIds = useMemo(() => {
    const ids = new Set<string>();
    if (selectedHyperedge) {
      for (const tagId of selectedHyperedge.tagIds) {
        ids.add(tagId);
      }
    } else if (selectedTagNode) {
      ids.add(selectedTagNode.id);
    }
    return ids;
  }, [selectedHyperedge, selectedTagNode]);
  const highlightedSpokeIds = useMemo(() => {
    const ids = new Set<string>();
    if (selectedHyperedge) {
      for (const spoke of allSpokes) {
        if (spoke.hyperedgeId === selectedHyperedge.id) {
          ids.add(spoke.id);
        }
      }
    } else if (selectedTagNode) {
      for (const spoke of allSpokes) {
        if (spoke.tagId === selectedTagNode.id) {
          ids.add(spoke.id);
        }
      }
    }
    return ids;
  }, [allSpokes, selectedHyperedge, selectedTagNode]);
  const graphSpokes = useMemo(() => {
    if (allSpokes.length <= GRAPH_EDGE_BUDGET) {
      return allSpokes;
    }
    if (!selectedId) {
      return allSpokes.slice(0, GRAPH_EDGE_BUDGET);
    }
    const incident = allSpokes.filter(
      (spoke) =>
        (selectedHyperedge !== null &&
          spoke.hyperedgeId === selectedHyperedge.id) ||
        (selectedTagNode !== null && spoke.tagId === selectedTagNode.id),
    );
    const incidentIds = new Set(incident.map((spoke) => spoke.id));
    const remaining = allSpokes.filter(
      (spoke) => !incidentIds.has(spoke.id),
    );
    return [...incident, ...remaining].slice(0, GRAPH_EDGE_BUDGET);
  }, [
    allSpokes,
    selectedId,
    selectedHyperedge,
    selectedTagNode,
  ]);
  const layoutGraph = useMemo(
    () => buildVisibleLayoutGraph(tagNodes, hyperedges, graphNodeById),
    [tagNodes, hyperedges, graphNodeById],
  );
  const layoutKey = useMemo(
    () => hashLayoutSignature(graphKey, tagNodes, hyperedges),
    [graphKey, tagNodes, hyperedges],
  );
  useEffect(() => {
    if (mode !== 'graph') {
      return;
    }
    if (layoutGraph.nodes.length === 0) {
      return;
    }
    const cached = layoutCache.current.get(layoutKey);
    if (cached) {
      activePositions.current = cached;
      setLayoutState((current) =>
        current?.key === layoutKey && current.positions === cached
          ? current
          : { key: layoutKey, positions: cached },
      );
      setLayoutError((current) =>
        current?.key === layoutKey ? null : current,
      );
      return;
    }

    let cancelled = false;
    const requestId = `${layoutKey}:${(layoutRequestRef.current += 1)}`;

    const commit = (next: Map<string, LayoutPoint>): void => {
      if (cancelled) {
        return;
      }
      layoutCache.current.set(layoutKey, next);
      if (layoutCache.current.size > 8) {
        const oldest = layoutCache.current.keys().next().value;
        if (oldest) {
          layoutCache.current.delete(oldest);
        }
      }
      activePositions.current = next;
      setLayoutState({ key: layoutKey, positions: next });
      setLayoutError((current) =>
        current?.key === layoutKey ? null : current,
      );
    };

    const fail = (message: string): void => {
      if (cancelled) {
        return;
      }
      setLayoutError({ key: layoutKey, message });
    };

    const syncFallback = (): void => {
      try {
        commit(
          layoutHypergraph(layoutGraph.nodes, layoutGraph.links),
        );
      } catch (error) {
        fail(error instanceof Error ? error.message : String(error));
      }
    };

    if (typeof Worker === 'undefined') {
      syncFallback();
      return () => {
        cancelled = true;
      };
    }

    let worker: Worker | null = null;
    try {
      worker = new Worker(
        new URL('../lib/fa2.worker.ts', import.meta.url),
        { type: 'module' },
      );
    } catch {
      worker = null;
    }
    if (!worker) {
      syncFallback();
      return () => {
        cancelled = true;
      };
    }

    layoutWorkerRef.current = worker;
    worker.onmessage = (event: MessageEvent<HypergraphWorkerResponse>) => {
      if (cancelled) {
        return;
      }
      const message = event.data;
      if (!message || message.requestId !== requestId) {
        return;
      }
      if ('positions' in message) {
        commit(new Map(message.positions));
      } else {
        fail(message.message || 'Worker 布局计算失败');
      }
      worker?.terminate();
      if (layoutWorkerRef.current === worker) {
        layoutWorkerRef.current = null;
      }
    };
    worker.onerror = () => {
      if (cancelled) {
        return;
      }
      fail('Worker 布局计算失败');
      worker?.terminate();
      if (layoutWorkerRef.current === worker) {
        layoutWorkerRef.current = null;
      }
    };
    const request: HypergraphWorkerRequest = {
      requestId,
      nodes: layoutGraph.nodes,
      links: layoutGraph.links,
    };
    worker.postMessage(request);

    return () => {
      cancelled = true;
      worker?.terminate();
      if (layoutWorkerRef.current === worker) {
        layoutWorkerRef.current = null;
      }
    };
  }, [layoutGraph.links, layoutGraph.nodes, layoutKey, mode]);
  const positions =
    layoutState?.key === layoutKey ? layoutState.positions : null;
  const layoutErrorMessage =
    layoutError?.key === layoutKey ? layoutError.message : null;
  const tagIds = useMemo(() => tagNodes.map((node) => node.id), [tagNodes]);
  const tagWidths = useMemo(
    () => tagNodes.map((node) => tagNodeGeometry(node.title).width),
    [tagNodes],
  );
  const graphReady = readyLayoutKey === layoutKey;
  useLayoutEffect(() => {
    if (mode !== 'graph' || !positions || !flowInstance) {
      return;
    }
    const container = graphContainerRef.current;
    if (!container) {
      return;
    }
    let width = 0;
    let height = 0;
    const apply = (): void => {
      const nextWidth = container.clientWidth;
      const nextHeight = container.clientHeight;
      if (nextWidth <= 0 || nextHeight <= 0) {
        return;
      }
      if (nextWidth === width && nextHeight === height) {
        return;
      }
      width = nextWidth;
      height = nextHeight;
      const next = initialHypergraphViewport(
        positions,
        tagIds,
        tagWidths,
        nextWidth,
        nextHeight,
      );
      flowInstance.setViewport(next, { duration: 0 });
      setViewport(next);
      setReadyLayoutKey(layoutKey);
    };
    const observer =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(apply)
        : null;
    observer?.observe(container);
    window.addEventListener('resize', apply);
    apply();
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', apply);
    };
  }, [flowInstance, layoutKey, mode, positions, tagIds, tagWidths]);
  const clusterIndexes = useMemo(
    () => tagClusterIndexes(layoutGraph.nodes, layoutGraph.links),
    [layoutGraph.nodes, layoutGraph.links],
  );
  const clusterCount = useMemo(() => {
    let highest = 0;
    for (const index of clusterIndexes.values()) {
      highest = Math.max(highest, index + 1);
    }
    return highest;
  }, [clusterIndexes]);
  const selectedRelations = useMemo(() => {
    if (!selectedTagNode) {
      return [];
    }
    return membershipGraph.links
      .filter(
        (link) =>
          link.source === selectedTagNode.id ||
          link.target === selectedTagNode.id,
      )
      .map((link) => {
        const otherId =
          link.source === selectedTagNode.id ? link.target : link.source;
        const other = graphNodeById.get(otherId) ?? null;
        return { link, other, otherId };
      });
  }, [membershipGraph.links, graphNodeById, selectedTagNode]);
  const total = firstPage?.total ?? 0;
  const graphSnapshots = new Set(
    pages.map((page) => page.snapshotId ?? 'null'),
  );
  const consistentGraph = graphSnapshots.size <= 1;
  const truncated = nodes.length < total || Boolean(graphQuery.hasNextPage);
  const hiddenVisualNodeCount = visibleWindow.hiddenNodeCount;
  const graphTruncated = truncated;
  const hiddenGraphEdgeCount = allSpokes.length - graphSpokes.length;
  const graphIncomplete =
    graphTruncated || hiddenVisualNodeCount > 0 || hiddenGraphEdgeCount > 0;
  const graphBudgetReached = hiddenVisualNodeCount > 0;
  const nodeExtents = useMemo(() => {
    const extents = new Map<string, { x: number; y: number }>();
    for (const node of tagNodes) {
      const geometry = tagNodeGeometry(node.title);
      extents.set(node.id, {
        x: geometry.width / 2,
        y: geometry.height / 2,
      });
    }
    for (const hyperedge of hyperedges) {
      extents.set(hyperedge.id, { x: 13, y: 13 });
    }
    return extents;
  }, [tagNodes, hyperedges]);
  const edgeRenderData = useMemo(
    () =>
      buildSpokeEdges(
        graphSpokes,
        positions ?? new Map<string, LayoutPoint>(),
        nodeExtents,
        selectedId,
        highlightedSpokeIds,
      ),
    [graphSpokes, positions, nodeExtents, selectedId, highlightedSpokeIds],
  );
  const flowNodes = useMemo<KnowledgeNode[]>(() => {
    const points = positions ?? new Map<string, LayoutPoint>();
    const nextNodes: KnowledgeNode[] = [];
    for (const node of tagNodes) {
      const isSelected = node.id === selectedId;
      const geometry = tagNodeGeometry(node.title);
      nextNodes.push({
        id: node.id,
        type: 'knowledge' as const,
        position: points.get(node.id) ?? { x: 0, y: 0 },
        width: geometry.width,
        height: geometry.height,
        selected: isSelected,
        draggable: false,
        connectable: false,
        data: {
          variant: 'tag',
          title: node.title,
          kind: 'tag',
          width: geometry.width,
          height: geometry.height,
          color: tagClusterColor(
            clusterIndexes.get(node.id) ?? 0,
            clusterCount,
          ),
          dimmed:
            Boolean(selectedId) && !highlightedTagIds.has(node.id),
          ports: edgeRenderData.portsByNode.get(node.id) ?? [],
          onSelect: (id: string) => selectNode(id),
        },
      });
    }
    for (const hyperedge of hyperedges) {
      const isSelected = hyperedge.id === selectedId;
      nextNodes.push({
        id: hyperedge.id,
        type: 'knowledge' as const,
        position: points.get(hyperedge.id) ?? { x: 0, y: 0 },
        width: 26,
        height: 26,
        selected: isSelected,
        draggable: false,
        connectable: false,
        data: {
          variant: 'hyperedge',
          title: `超边 · ${hyperedge.count} 个经验`,
          count: hyperedge.count,
          tagCount: hyperedge.tagIds.length,
          dimmed:
            Boolean(selectedId) && !highlightedHyperedgeIds.has(hyperedge.id),
          ports: edgeRenderData.portsByNode.get(hyperedge.id) ?? [],
          onSelect: (id: string) => selectNode(id),
        },
      });
    }
    return nextNodes;
  }, [
    tagNodes,
    hyperedges,
    positions,
    selectedId,
    highlightedTagIds,
    highlightedHyperedgeIds,
    clusterIndexes,
    clusterCount,
    edgeRenderData.portsByNode,
    selectNode,
  ]);
  const flowEdges = edgeRenderData.edges;

  const searchTerm = search.trim().toLowerCase();
  const searchResults = useMemo(() => {
    if (!searchTerm) {
      return [] as {
        id: string;
        title: string;
        variant: 'tag' | 'hyperedge';
      }[];
    }
    const results: {
      id: string;
      title: string;
      variant: 'tag' | 'hyperedge';
    }[] = [];
    const seen = new Set<string>();
    for (const node of tagNodes) {
      if (
        node.title.toLowerCase().includes(searchTerm) ||
        node.id.toLowerCase().includes(searchTerm)
      ) {
        results.push({ id: node.id, title: node.title, variant: 'tag' });
        seen.add(node.id);
      }
    }
    for (const hyperedge of hyperedges) {
      if (seen.has(hyperedge.id)) {
        continue;
      }
      const matched =
        hyperedge.id.toLowerCase().includes(searchTerm) ||
        hyperedge.experienceIds.some((experienceId) => {
          const experience = graphNodeById.get(experienceId);
          if (!experience) {
            return experienceId.toLowerCase().includes(searchTerm);
          }
          return (
            experience.title.toLowerCase().includes(searchTerm) ||
            experience.id.toLowerCase().includes(searchTerm)
          );
        });
      if (matched) {
        results.push({
          id: hyperedge.id,
          title: `超边 · ${hyperedge.count} 个经验`,
          variant: 'hyperedge',
        });
        seen.add(hyperedge.id);
      }
    }
    return results.slice(0, 12);
  }, [searchTerm, tagNodes, hyperedges, graphNodeById]);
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
    navigate('knowledge', {
      version: value || null,
      view: mode === 'graph' ? 'graph' : null,
    });
  };

  const closeReader = (): void => {
    setReaderId(null);
  };

  const focusReader = (): void => {
    if (!readerId) {
      return;
    }
    focusNode(readerId);
    restoreBrowseScroll.current = false;
    setReaderId(null);
  };

  const enterMode = (next: BrowseMode): void => {
    setMode(next);
    setReaderId(null);
    setSelectedId(null);
    if (next === 'list') {
      setFocus(null);
      setViewport(null);
    }
    navigate('knowledge', {
      version: version || null,
      view: next === 'graph' ? 'graph' : null,
    });
  };

  return (
    <div className="library-page library-page--knowledge">
      <PageHeader
        eyebrow="知识库"
        title="资源浏览"
        description="按来源与版本查找事实、派生与标签，可切换关系图查看关联。"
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
                    标签 <strong className="mono">{tagNodes.length}</strong> · 超边{' '}
                    <strong className="mono">{hyperedges.length}</strong> ·
                    累计经验（已载入）{' '}
                    <strong className="mono">{hyperedgeExperienceCount}</strong>
                  </span>
                  <span>边 {graphSpokes.length}</span>
                  <span>
                    已载入 <strong className="mono">{nodes.length}</strong> / 共{' '}
                    <strong className="mono">{total}</strong> 个资源
                  </span>
                  <span>
                    来源 <code className="mono">{shortId(firstPage.snapshotId, 14)}</code>
                  </span>
                  {focus ? (
                    <Chip tone="info">
                      一跳邻域 · {shortId(focus, 12)}
                    </Chip>
                  ) : null}
                  {graphTruncated ? (
                    <Chip tone="warn">窗口视图，非全库</Chip>
                  ) : null}
                  {graphBudgetReached ? (
                    <Chip tone="warn">可视窗口已达上限</Chip>
                  ) : null}
                  {hiddenVisualNodeCount > 0 ? (
                    <Chip tone="warn">
                      隐藏 {hiddenVisualNodeCount} 个可视节点
                    </Chip>
                  ) : null}
                  {hiddenGraphEdgeCount > 0 ? (
                    <Chip tone="warn">
                      隐藏 {hiddenGraphEdgeCount} 条关联边
                    </Chip>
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

              {untaggedExperienceCount > 0 ? (
                <p className="knowledge-graph__notice">
                  关系图只显示已关联标签的经验；另有 {untaggedExperienceCount}{' '}
                  条无标签经验仍在列表中显示。
                </p>
              ) : null}

              {searchTerm ? (
                <div className="search-results" aria-live="polite">
                  <div className="search-results__head">
                    在当前展示的 {tagNodes.length + hyperedges.length} 个节点中搜索 “
                    {search.trim()}”
                  </div>
                  {searchResults.length === 0 ? (
                    <p className="muted">
                      {graphBudgetReached
                        ? '当前拓扑窗口没有匹配，可从标签聚焦一跳，或切换列表搜索。'
                        : '没有匹配。可展开更多节点后重试。'}
                    </p>
                  ) : (
                    <div className="search-results__list">
                      {searchResults.map((result) => (
                        <button
                          type="button"
                          className="search-result"
                          key={result.id}
                          aria-label={`在关系图中定位 ${result.title}`}
                          onClick={() => selectNode(result.id, true)}
                        >
                          <Chip
                            tone={result.variant === 'tag' ? 'warn' : 'active'}
                          >
                            {result.variant === 'tag' ? '标签' : '超边'}
                          </Chip>
                          <span>{result.title}</span>
                          <code className="mono">{shortId(result.id)}</code>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : null}

              <KnowledgeEdgeMarkers />
              {tagNodes.length === 0 && hyperedges.length === 0 ? (
                <EmptyState
                  title="当前窗口没有标签或超边"
                  message="关系图只显示已关联标签的经验；无标签经验仍可在列表中查看。"
                />
              ) : layoutErrorMessage ? (
                <UnavailableState
                  title="超边布局失败"
                  message={layoutErrorMessage}
                />
              ) : positions === null ? (
                <div
                  className="knowledge-graph knowledge-graph--loading"
                  aria-busy="true"
                >
                  <div className="knowledge-graph__loading" role="status">
                    <LoaderCircle size={16} className="spin" aria-hidden="true" />
                    <span>正在计算超边布局…</span>
                  </div>
                </div>
              ) : (
                <div
                  ref={graphContainerRef}
                  className="knowledge-graph"
                  onKeyDown={(event) => {
                    if (event.key === 'Escape') {
                      setSelectedId(null);
                    }
                  }}
                >
                  <ReactFlow
                    key={graphKey}
                    nodes={flowNodes}
                    edges={flowEdges}
                    nodeTypes={nodeTypes}
                    nodeOrigin={[0.5, 0.5]}
                    defaultViewport={viewport ?? undefined}
                    fitView={false}
                    onInit={(instance) => setFlowInstance(instance)}
                    onMoveEnd={(_event, nextViewport) => setViewport(nextViewport)}
                    onNodeClick={(_event, node) => selectNode(node.id)}
                    onNodeDoubleClick={(_event, node) =>
                      openGraphNode(node.id)
                    }
                    onPaneClick={() => setSelectedId(null)}
                    zoomOnDoubleClick={false}
                    nodesFocusable={false}
                    edgesFocusable={false}
                    minZoom={0.2}
                    maxZoom={2}
                    nodesDraggable={false}
                    nodesConnectable={false}
                    onlyRenderVisibleElements
                    proOptions={{ hideAttribution: true }}
                  >
                    <Background
                      variant={BackgroundVariant.Dots}
                      gap={20}
                      size={1}
                      color="var(--line)"
                    />
                    <Controls showInteractive={false} />
                    <MiniMap
                      className="knowledge-minimap"
                      position="bottom-right"
                      pannable
                      zoomable
                      nodeColor={(node) => {
                        const data = node.data as {
                          variant?: string;
                          color?: string;
                        };
                        return data.variant === 'tag'
                          ? data.color ?? '#0f766e'
                          : '#8c8c8c';
                      }}
                      nodeStrokeWidth={3}
                      maskColor="rgba(15, 118, 110, 0.12)"
                      style={{ width: 168, height: 112 }}
                    />
                  </ReactFlow>
                  {!graphReady ? (
                    <div
                      className="knowledge-graph__loading"
                      role="status"
                      aria-live="polite"
                    >
                      <LoaderCircle size={16} className="spin" aria-hidden="true" />
                      <span>正在加载关系图…</span>
                    </div>
                  ) : null}
                </div>
              )}

              {selectedHyperedge ? (
                <section
                  className="knowledge-inspector"
                  aria-label="关系检查器"
                  aria-live="polite"
                  aria-atomic="false"
                >
                  <div className="knowledge-inspector__head">
                    <div className="knowledge-inspector__identity">
                      <Chip tone="active">超边</Chip>
                      <h3 className="knowledge-inspector__title">
                        超边 · {selectedHyperedge.count} 个经验
                      </h3>
                      <code className="knowledge-inspector__id mono">
                        {selectedHyperedge.id}
                      </code>
                    </div>
                  </div>
                  <p className="knowledge-inspector__summary">
                    累计经验{' '}
                    <strong className="mono">{selectedHyperedge.count}</strong> ·
                    成员标签{' '}
                    <strong className="mono">
                      {selectedHyperedge.tagIds.length}
                    </strong>
                  </p>
                  {graphIncomplete ? (
                    <p className="knowledge-inspector__partial">
                      可视窗口未覆盖全部节点（标签 {tagNodes.length} / 超边{' '}
                      {hyperedges.length} / 已载入 {nodes.length} 个资源
                      {hiddenVisualNodeCount > 0
                        ? `，另隐藏 ${hiddenVisualNodeCount} 个可视节点`
                        : ''}
                      {hiddenGraphEdgeCount > 0
                        ? `，另隐藏 ${hiddenGraphEdgeCount} 条关联边`
                        : ''}
                      ），以下经验仅统计当前可视窗口。
                    </p>
                  ) : null}
                  <ul className="knowledge-inspector__experiences">
                    {selectedHyperedge.experienceIds.map((experienceId) => {
                      const experience = graphNodeById.get(experienceId);
                      const entries = selectedHyperedge.entries.filter(
                        (entry) => entry.experienceId === experienceId,
                      );
                      const title = experience?.title ?? experienceId;
                      return (
                        <li
                          key={experienceId}
                          className="knowledge-inspector__experience"
                        >
                          <div className="knowledge-inspector__experience-head">
                            {experience ? (
                              <Chip tone={kindTone(experience.kind)}>
                                {kindLabel(experience.kind)}
                              </Chip>
                            ) : (
                              <Chip tone="neutral">经验</Chip>
                            )}
                            <span className="knowledge-inspector__experience-title">
                              {title}
                            </span>
                            <code className="knowledge-inspector__id mono">
                              {experienceId}
                            </code>
                            <button
                              type="button"
                              className="button button--ghost button--small"
                              aria-label={`阅读经验 ${title}`}
                              onClick={() => openReader(experienceId)}
                            >
                              <BookOpen size={14} />
                              阅读
                            </button>
                          </div>
                          <ul className="knowledge-inspector__entry-list">
                            {entries.map((entry: HyperedgeEntry) => {
                              const tag = graphNodeById.get(entry.tagId);
                              return (
                                <li
                                  key={`${entry.experienceId}-${entry.tagId}-${entry.relation}-${entry.reason ?? ''}`}
                                  className="knowledge-inspector__entry"
                                >
                                  <div className="knowledge-inspector__relation-head">
                                    <span className="knowledge-inspector__relation-name">
                                      {relationLabel(entry.relation)}
                                    </span>
                                    <span className="knowledge-inspector__relation-target">
                                      标签 · {tag?.title ?? entry.tagId}
                                    </span>
                                  </div>
                                  <p className="knowledge-inspector__reason">
                                    {entry.reason || '未记录理由'}
                                  </p>
                                </li>
                              );
                            })}
                          </ul>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ) : selectedTagNode ? (
                <section
                  className="knowledge-inspector"
                  aria-label="关系检查器"
                  aria-live="polite"
                  aria-atomic="false"
                >
                  <div className="knowledge-inspector__head">
                    <div className="knowledge-inspector__identity">
                      <Chip tone={kindTone(selectedTagNode.kind)}>
                        {kindLabel(selectedTagNode.kind)}
                      </Chip>
                      <h3 className="knowledge-inspector__title">
                        {selectedTagNode.title}
                      </h3>
                      <code className="knowledge-inspector__id mono">
                        {selectedTagNode.id}
                      </code>
                    </div>
                    <div className="knowledge-inspector__actions">
                      <button
                        type="button"
                        className="button button--ghost button--small"
                        aria-label={`阅读资源 ${selectedTagNode.title}`}
                        onClick={() => openReader(selectedTagNode.id)}
                      >
                        <BookOpen size={14} />
                        阅读资源
                      </button>
                      <button
                        type="button"
                        className="button button--ghost button--small"
                        aria-label={`聚焦一跳 ${selectedTagNode.title}`}
                        onClick={() => focusNode(selectedTagNode.id)}
                      >
                        <Crosshair size={14} />
                        聚焦一跳
                      </button>
                    </div>
                  </div>
                  <p className="knowledge-inspector__summary">
                    {graphIncomplete ? '当前窗口关联数量' : '关联数量'}{' '}
                    <strong className="mono">{selectedRelations.length}</strong>
                  </p>
                  {graphIncomplete ? (
                    <p className="knowledge-inspector__partial">
                      可视窗口未覆盖全部节点（标签 {tagNodes.length} / 超边{' '}
                      {hyperedges.length} / 已载入 {nodes.length} 个资源
                      {hiddenVisualNodeCount > 0
                        ? `，另隐藏 ${hiddenVisualNodeCount} 个可视节点`
                        : ''}
                      {hiddenGraphEdgeCount > 0
                        ? `，另隐藏 ${hiddenGraphEdgeCount} 条关联边`
                        : ''}
                      ），以下关联仅统计当前可视窗口。
                    </p>
                  ) : null}
                  {selectedRelations.length === 0 ? (
                    <p className="muted">
                      {graphIncomplete
                        ? '当前窗口未载入该标签的关联，不能据此判断该标签没有关联。'
                        : '该标签没有经验与标签之间的关联。'}
                    </p>
                  ) : (
                    <ul className="knowledge-inspector__relations">
                      {selectedRelations.map(({ link, other, otherId }) => (
                        <li
                          key={`${link.source}-${link.target}-${link.relation}-${link.reason ?? ''}`}
                          className="knowledge-inspector__relation"
                        >
                          <div className="knowledge-inspector__relation-head">
                            <span className="knowledge-inspector__relation-name">
                              {relationLabel(link.relation)}
                            </span>
                            {other ? (
                              <span className="knowledge-inspector__relation-target">
                                {kindLabel(other.kind)} · {other.title}
                              </span>
                            ) : (
                              <code className="mono">{otherId}</code>
                            )}
                          </div>
                          <p className="knowledge-inspector__reason">
                            {link.reason || '未记录理由'}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              ) : (
                <p className="knowledge-graph__hint">
                  单击标签或超边查看关联；双击标签或单经验超边可阅读资源。
                </p>
              )}

              <div className="graph-footer">
                <div
                  className="graph-footer__legend"
                  role="group"
                  aria-label="图例"
                >
                  <span className="legend-item">
                    <span className="legend-shape legend-shape--tag" aria-hidden="true">
                      <span className="legend-shape__marker legend-shape__marker--tag" />
                    </span>
                    标签
                  </span>
                  <span className="legend-item">
                    <span
                      className="legend-shape legend-shape--hyperedge"
                      aria-hidden="true"
                    >
                      超
                    </span>
                    超边
                  </span>
                  <span className="legend-item legend-note">线宽代表累计经验</span>
                  {RELATION_KINDS.map((relation) => {
                    const visual = relationVisual(relation);
                    const markerId = relationMarkerId(relation);
                    return (
                      <span className="legend-item" key={relation}>
                        <svg
                          className="legend-relation"
                          viewBox="0 0 38 14"
                          aria-hidden="true"
                        >
                          <line
                            x1="2"
                            y1="7"
                            x2={markerId ? '26' : '36'}
                            y2="7"
                            stroke="var(--line-strong)"
                            strokeWidth="1.4"
                            strokeDasharray={visual.dashed ? '4 3' : undefined}
                            markerEnd={markerId ? `url(#${markerId})` : undefined}
                          />
                        </svg>
                        {visual.label}
                      </span>
                    );
                  })}
                </div>
                <button
                  type="button"
                  className="button button--ghost button--small"
                  onClick={() => void graphQuery.fetchNextPage()}
                  disabled={
                    graphBudgetReached ||
                    !graphQuery.hasNextPage ||
                    graphQuery.isFetchingNextPage
                  }
                  title={
                    graphBudgetReached
                      ? '已达关系图窗口上限，请选择标签后聚焦一跳'
                      : undefined
                  }
                >
                  {graphQuery.isFetchingNextPage ? (
                    <LoaderCircle size={14} className="spin" />
                  ) : null}
                  {graphBudgetReached ? '请聚焦一跳' : '继续展开'}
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
