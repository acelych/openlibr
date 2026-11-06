import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query';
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
} from 'react';
import {
  api,
  errorMessage,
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
  GraphResponse,
  ResourceKind,
} from '../api/types';
import { Chip } from '../components/Chip';
import {
  KnowledgeGraph,
  type KnowledgeGraphCenterRequest,
} from '../components/KnowledgeGraph';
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
import {
  buildExperienceHyperedges,
  selectHypergraphWindow,
  tagClusterIndexes,
  type ExperienceHyperedge,
  type HyperedgeEntry,
  type LayoutPoint,
} from '../lib/hypergraphLayout';
import {
  buildKnowledgeGraphSnapshot,
  buildSpokes,
  selectVisibleSpokes,
  type Spoke,
} from '../lib/knowledgeGraphModel';
import type { KnowledgeGraphViewport } from '../lib/cytoscapeAdapter';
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

type BrowseMode = 'list' | 'graph';

const GRAPH_NODE_BUDGET = 400;
const GRAPH_EDGE_BUDGET = 1600;

function isAbortError(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    'name' in error &&
    (error as { name?: unknown }).name === 'AbortError'
  );
}

interface RenderedGraph {
  key: string;
  scope: string;
  positions: Map<string, LayoutPoint>;
  tags: GraphNode[];
  hyperedges: ExperienceHyperedge[];
  spokes: Spoke[];
  clusterIndexes: Map<string, number>;
  clusterCount: number;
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

const EMPTY_MEMBERSHIP_GRAPH: MembershipGraph = { nodes: [], links: [] };
const EMPTY_GRAPH_PAGES: GraphResponse[] = [];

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
    feed(`|t${tag.id.length}:${tag.id}:${tag.title.length}:${tag.title}`);
  }
  for (const hyperedge of hyperedges) {
    feed(
      `|h${hyperedge.id.length}:${hyperedge.id}:${hyperedge.count}:${hyperedge.tagIds.length}`,
    );
    for (const tagId of hyperedge.tagIds) {
      feed(`|g${tagId.length}:${tagId}`);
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
    view === 'list' ? 'list' : 'graph',
  );
  const [readerId, setReaderId] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [committedGraph, setCommittedGraph] = useState<RenderedGraph | null>(
    null,
  );
  const [centerRequest, setCenterRequest] =
    useState<KnowledgeGraphCenterRequest>({
      token: 0,
      nodeId: null,
      layoutKey: null,
    });
  const [layoutRetryToken, setLayoutRetryToken] = useState(0);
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
  const refreshPendingRef = useRef(false);
  const refreshStartedDataAtRef = useRef<number | null>(null);
  const previousModeRef = useRef<BrowseMode>(mode);
  const graphViewportRef = useRef<KnowledgeGraphViewport | null>(null);
  const restoreGraphViewportRef = useRef(false);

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
  }, [source]);

  useLayoutEffect(() => {
    const next = view === 'list' ? 'list' : 'graph';
    setMode(next);
    if (next === 'list') {
      setFocus(null);
      graphViewportRef.current = null;
      restoreGraphViewportRef.current = false;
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
      restoreGraphViewportRef.current = false;
    }
  }, [readerId]);

  useEffect(() => {
    if (previousModeRef.current === 'list' && mode === 'graph') {
      setCenterRequest((current) => ({
        token: current.token + 1,
        nodeId: null,
        layoutKey: null,
      }));
    }
    previousModeRef.current = mode;
  }, [mode]);

  const openReader = useCallback((id: string): void => {
    browseScroll.current = window.scrollY;
    restoreBrowseScroll.current = true;
    restoreGraphViewportRef.current = mode === 'graph';
    setReaderId(id);
  }, [mode]);

  const selectNode = useCallback(
    (id: string, center = false): void => {
      setSelectedId(id);
      if (center) {
        setCenterRequest((current) => ({
          token: current.token + 1,
          nodeId: id,
          layoutKey: null,
        }));
      }
    },
    [],
  );

  const handlePaneClick = useCallback((): void => {
    setSelectedId(null);
  }, []);

  const focusNode = useCallback(
    (id: string): void => {
      setFocus(id);
      setMode('graph');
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

  const pages = graphQuery.data?.pages ?? EMPTY_GRAPH_PAGES;
  const firstPage = pages[0];
  const { nodes, memberships } = useMemo(
    () => dedupeGraph(pages),
    [pages],
  );
  const membershipGraph = useMemo(
    () =>
      mode === 'graph'
        ? buildMembershipGraph(nodes, memberships)
        : EMPTY_MEMBERSHIP_GRAPH,
    [memberships, mode, nodes],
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
      mode === 'graph'
        ? memberships.filter(
            (membership) => membership.associations.length === 0,
          ).length
        : 0,
    [memberships, mode],
  );
  const hyperedgeExperienceCount = useMemo(
    () => hyperedges.reduce((total, hyperedge) => total + hyperedge.count, 0),
    [hyperedges],
  );
  const allSpokes = useMemo(
    () => committedGraph?.spokes ?? [],
    [committedGraph],
  );
  const selectedHyperedge = selectedId
    ? hyperedgeById.get(selectedId) ?? null
    : null;
  const selectedTagNode =
    selectedId && !selectedHyperedge && visibleTagIds.has(selectedId)
      ? graphNodeById.get(selectedId) ?? null
      : null;
  const selectedHyperedgeEntries = useMemo(() => {
    const byExperience = new Map<string, HyperedgeEntry[]>();
    if (!selectedHyperedge) {
      return byExperience;
    }
    for (const entry of selectedHyperedge.entries) {
      const entries = byExperience.get(entry.experienceId);
      if (entries) {
        entries.push(entry);
      } else {
        byExperience.set(entry.experienceId, [entry]);
      }
    }
    return byExperience;
  }, [selectedHyperedge]);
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
  const layoutTags = useMemo(
    () => tagNodes.map((node) => ({ id: node.id, title: node.title })),
    [tagNodes],
  );
  const layoutGroups = useMemo(
    () => hyperedges.map((hyperedge) => ({
      tagIds: hyperedge.tagIds,
      count: hyperedge.count,
    })),
    [hyperedges],
  );
  const layoutKey = useMemo(
    () => hashLayoutSignature(graphKey, tagNodes, hyperedges),
    [graphKey, tagNodes, hyperedges],
  );
  useEffect(() => {
    if (mode !== 'graph') {
      return;
    }
    if (layoutTags.length === 0) {
      const empty = new Map<string, LayoutPoint>();
      setLayoutState((current) =>
        current?.key === layoutKey && current.positions.size === 0
          ? current
          : { key: layoutKey, positions: empty },
      );
      setLayoutError((current) =>
        current?.key === layoutKey ? null : current,
      );
      refreshPendingRef.current = false;
      refreshStartedDataAtRef.current = null;
      return;
    }
    const cached = layoutCache.current.get(layoutKey);
    if (cached) {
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
    const controller = new AbortController();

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
      setLayoutState({ key: layoutKey, positions: next });
      setLayoutError((current) =>
        current?.key === layoutKey ? null : current,
      );
    };

    const fail = (message: string): void => {
      if (cancelled) {
        return;
      }
      refreshPendingRef.current = false;
      refreshStartedDataAtRef.current = null;
      setLayoutError({ key: layoutKey, message });
    };

    void api
      .layout(layoutTags, layoutGroups, controller.signal)
      .then((response) => {
        commit(new Map(response.positions));
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        if (isAbortError(error)) {
          return;
        }
        fail(errorMessage(error));
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [
    layoutGroups,
    layoutKey,
    layoutRetryToken,
    layoutTags,
    mode,
  ]);
  const positions =
    layoutState?.key === layoutKey ? layoutState.positions : null;
  const layoutErrorMessage =
    layoutError?.key === layoutKey ? layoutError.message : null;
  const graphPending = mode === 'graph' && positions === null;

  useEffect(() => {
    if (mode !== 'graph' || !positions) {
      return;
    }
    const clusters = tagClusterIndexes(tagNodes, hyperedges);
    let highest = 0;
    for (const index of clusters.values()) {
      highest = Math.max(highest, index + 1);
    }
    setCommittedGraph((current) => {
      if (
        current &&
        current.key === layoutKey &&
        current.positions === positions &&
        current.scope === graphKey &&
        current.tags === tagNodes &&
        current.hyperedges === hyperedges
      ) {
        return current;
      }
      return {
        key: layoutKey,
        scope: graphKey,
        positions,
        tags: tagNodes,
        hyperedges,
        spokes: buildSpokes(hyperedges),
        clusterIndexes: clusters,
        clusterCount: highest,
      };
    });
  }, [graphKey, hyperedges, layoutKey, mode, positions, tagNodes]);

  const graphSpokes = useMemo(
    () =>
      selectVisibleSpokes(
        allSpokes,
        GRAPH_EDGE_BUDGET,
        selectedId,
        selectedHyperedge,
        selectedTagNode?.id ?? null,
      ),
    [allSpokes, selectedId, selectedHyperedge, selectedTagNode],
  );

  const graphSnapshot = useMemo(
    () =>
      committedGraph
        ? buildKnowledgeGraphSnapshot(
            committedGraph.key,
            committedGraph,
            graphSpokes,
            {
              selectedId,
              highlightedTagIds,
              highlightedHyperedgeIds,
              highlightedSpokeIds,
            },
          )
        : null,
    [
      committedGraph,
      graphSpokes,
      highlightedHyperedgeIds,
      highlightedSpokeIds,
      highlightedTagIds,
      selectedId,
    ],
  );

  useEffect(() => {
    if (!refreshPendingRef.current) {
      return;
    }
    if (graphQuery.isFetching) {
      return;
    }
    const startedAt = refreshStartedDataAtRef.current;
    if (graphQuery.isError) {
      refreshPendingRef.current = false;
      refreshStartedDataAtRef.current = null;
      return;
    }
    if (
      startedAt === null ||
      graphQuery.dataUpdatedAt <= startedAt ||
      graphPending ||
      committedGraph?.key !== layoutKey
    ) {
      return;
    }
    refreshPendingRef.current = false;
    refreshStartedDataAtRef.current = null;
    if (layoutErrorMessage) {
      return;
    }
    setCenterRequest((current) => ({
      token: current.token + 1,
      nodeId: null,
      layoutKey,
    }));
  }, [
    graphPending,
    graphQuery.dataUpdatedAt,
    graphQuery.isError,
    graphQuery.isFetching,
    layoutErrorMessage,
    layoutKey,
    committedGraph,
  ]);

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
  const currentSpokeIds = useMemo(
    () => new Set(allSpokes.map((spoke) => spoke.id)),
    [allSpokes],
  );
  const visibleCurrentSpokeCount = graphSpokes.reduce(
    (count, spoke) => (currentSpokeIds.has(spoke.id) ? count + 1 : count),
    0,
  );
  const hiddenGraphEdgeCount = Math.max(
    0,
    allSpokes.length - visibleCurrentSpokeCount,
  );
  const graphIncomplete =
    graphTruncated || hiddenVisualNodeCount > 0 || hiddenGraphEdgeCount > 0;
  const graphBudgetReached = hiddenVisualNodeCount > 0;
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
      view: mode,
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
      graphViewportRef.current = null;
      restoreGraphViewportRef.current = false;
    }
    navigate('knowledge', {
      version: version || null,
      view: next,
    });
  };

  const refreshGraph = (): void => {
    refreshPendingRef.current = true;
    refreshStartedDataAtRef.current = graphQuery.dataUpdatedAt;
    setSelectedId(null);
    setLayoutRetryToken((value) => value + 1);
    void (version || snapshot ? graphQuery.refetch() : refreshAll());
  };

  return (
    <div className="library-page library-page--knowledge">
      <PageHeader
        eyebrow="知识库"
        title="资源浏览"
        description="按来源与版本查找事实、派生与标签，可切换关系图查看关联。"
      />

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
                aria-pressed={mode === 'graph'}
                onClick={() => enterMode('graph')}
              >
                <Network size={14} />
                关系图
              </button>
              <button
                type="button"
                aria-pressed={mode === 'list'}
                onClick={() => enterMode('list')}
              >
                <List size={14} />
                列表
              </button>
            </div>

            <button
              type="button"
              className="button button--ghost button--small"
              onClick={refreshGraph}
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
              {tagNodes.length === 0 &&
              hyperedges.length === 0 &&
              !graphPending &&
              (!committedGraph ||
                (committedGraph.tags.length === 0 &&
                  committedGraph.hyperedges.length === 0)) ? (
                <EmptyState
                  title="当前窗口没有标签或超边"
                  message="关系图只显示已关联标签的经验；无标签经验仍可在列表中查看。"
                />
              ) : layoutErrorMessage && !committedGraph ? (
                <UnavailableState
                  title="超边布局失败"
                  message={layoutErrorMessage}
                />
              ) : graphSnapshot ? (
                <KnowledgeGraph
                  snapshot={graphSnapshot}
                  centerRequest={centerRequest}
                  onSelectNode={selectNode}
                  onOpenNode={openGraphNode}
                  onPaneClick={handlePaneClick}
                  initialViewport={
                    restoreGraphViewportRef.current
                      ? graphViewportRef.current
                      : null
                  }
                  onViewportChange={(nextViewport) => {
                    graphViewportRef.current = nextViewport;
                  }}
                />
              ) : (
                <div
                  className="knowledge-graph knowledge-graph--loading"
                  aria-busy="true"
                >
                  <div className="knowledge-graph__loading" role="status">
                    <LoaderCircle size={16} className="spin" aria-hidden="true" />
                    <span>正在计算超边布局…</span>
                  </div>
                </div>
              )}

              {layoutErrorMessage && committedGraph ? (
                <InlineNotice
                  tone="warn"
                  title="超边布局失败，已保留上一次关系图"
                >
                  {layoutErrorMessage}
                </InlineNotice>
              ) : null}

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
                      const entries =
                        selectedHyperedgeEntries.get(experienceId) ?? [];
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
