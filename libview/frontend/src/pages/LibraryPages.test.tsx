import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type {
  Change,
  ChangesResponse,
  Commit,
  CommitDetail,
  GraphAssociation,
  GraphLink,
  GraphMembership,
  GraphNode,
  GraphResponse,
  HistoryResponse,
  Overview,
  Resource,
  ResourceResponse,
} from '../api/types';
import { useMonitor } from '../hooks/useMonitor';
import {
  buildExperienceHyperedges,
  tagNodeGeometry,
} from '../lib/hypergraphLayout';
import { ChangesPage } from './ChangesPage';
import { GitPage } from './GitPage';
import { KnowledgePage } from './KnowledgePage';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

const reactFlowMock = vi.hoisted(() => {
  const fitView = vi.fn();
  const setCenter = vi.fn();
  const setViewport = vi.fn();
  const captured = {
    nodeCount: 0,
    onlyRenderVisibleElements: undefined as boolean | undefined,
    nodes: [] as {
      id: string;
      variant?: string;
      dimmed?: boolean;
      count?: number;
    }[],
    edges: [] as {
      id: string;
      source: string;
      target: string;
      sourceHandle?: string;
      targetHandle?: string;
      markerEnd?: string;
      strokeDasharray?: string | number;
      strokeWidth?: number;
      opacity?: number;
    }[],
  };
  return {
    fitView,
    setCenter,
    setViewport,
    instance: { fitView, setCenter, setViewport },
    captured,
  };
});

vi.mock('@xyflow/react', async () => {
  const React = await import('react');
  return {
    Background: () => null,
    BackgroundVariant: { Dots: 'dots' },
    Controls: () => null,
    Handle: () => null,
    MiniMap: () => <div data-testid="react-flow-minimap" />,
    MarkerType: { ArrowClosed: 'arrowClosed' },
    Position: { Left: 'left', Right: 'right' },
    ReactFlow: ({
      nodes,
      edges = [],
      onNodeClick,
      onNodeDoubleClick,
      onPaneClick,
      onInit,
      onlyRenderVisibleElements,
      children,
    }: {
      nodes: {
        id: string;
        data: {
          title: string;
          variant?: string;
          dimmed?: boolean;
          count?: number;
        };
        selected?: boolean;
      }[];
      edges?: {
        id: string;
        source: string;
        target: string;
        sourceHandle?: string;
        targetHandle?: string;
        markerEnd?: string;
        style?: {
          strokeDasharray?: string | number;
          strokeWidth?: number;
          opacity?: number;
        };
      }[];
      onNodeClick?: (event: unknown, node: unknown) => void;
      onNodeDoubleClick?: (event: unknown, node: unknown) => void;
      onPaneClick?: (event: unknown) => void;
      onInit?: (instance: unknown) => void;
      onlyRenderVisibleElements?: boolean;
      children?: ReactNode;
    }) => {
      reactFlowMock.captured.nodeCount = nodes.length;
      reactFlowMock.captured.onlyRenderVisibleElements =
        onlyRenderVisibleElements;
      reactFlowMock.captured.nodes = nodes.map((node) => ({
        id: node.id,
        variant: node.data.variant,
        dimmed: node.data.dimmed,
        count: node.data.count,
      }));
      reactFlowMock.captured.edges = edges.map((edge) => ({
        id: edge.id,
        source: edge.source,
        target: edge.target,
        sourceHandle: edge.sourceHandle,
        targetHandle: edge.targetHandle,
        markerEnd: edge.markerEnd,
        strokeDasharray: edge.style?.strokeDasharray,
        strokeWidth: edge.style?.strokeWidth,
        opacity: edge.style?.opacity,
      }));
      React.useEffect(() => {
        onInit?.(reactFlowMock.instance);
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, []);
      return (
        <div
          data-testid="react-flow"
          data-only-render-visible-elements={String(
            Boolean(onlyRenderVisibleElements),
          )}
        >
          {nodes.map((node) => (
            <button
              key={node.id}
              type="button"
              data-testid="react-flow-node"
              data-node-id={node.id}
              data-node-variant={node.data.variant}
              data-dimmed={node.data.dimmed ? 'true' : 'false'}
              data-node-count={node.data.count}
              data-selected={node.selected ? 'true' : 'false'}
              aria-current={node.selected ? 'true' : undefined}
              onClick={() => onNodeClick?.({}, node)}
              onDoubleClick={() => onNodeDoubleClick?.({}, node)}
            >
              节点 {node.data.title}
            </button>
          ))}
          {edges.map((edge) => (
            <div
              key={edge.id}
              data-testid="react-flow-edge"
              data-edge-id={edge.id}
              data-source={edge.source}
              data-target={edge.target}
              data-source-handle={edge.sourceHandle}
              data-target-handle={edge.targetHandle}
              data-marker-end={
                typeof edge.markerEnd === 'string' ? edge.markerEnd : undefined
              }
              data-stroke-dasharray={
                edge.style?.strokeDasharray === undefined
                  ? undefined
                  : String(edge.style.strokeDasharray)
              }
              data-stroke-width={
                edge.style?.strokeWidth === undefined
                  ? undefined
                  : String(edge.style.strokeWidth)
              }
              data-opacity={
                edge.style?.opacity === undefined
                  ? undefined
                  : String(edge.style.opacity)
              }
            />
          ))}
          <button type="button" onClick={() => onPaneClick?.({})}>
            清空画布选择
          </button>
          {children}
        </div>
      );
    },
  };
});

const snapshot = 'snap-20261102';

function overview(): Overview {
  return {
    observedAt: '2026-11-02T10:00:00.000Z',
    configuration: 'ready',
    snapshotId: snapshot,
    source: {
      config: '/tmp/config.json',
      state: '/tmp/state.json',
      library: '/tmp/library',
      logs: '/tmp/logs',
    },
    issues: [],
    consistent: true,
    liveness: {
      status: 'stopped',
      pid: null,
      evidence: 'no lock owner',
      lockHeld: false,
    },
    run: null,
    stages: [],
    events: [],
    counts: { facts: 1, derived: 0, tags: 1 },
    changes: { added: 0, updated: 0, deleted: 0 },
    git: {
      available: true,
      head: 'head-commit',
      branch: 'main',
      dirty: false,
      error: null,
    },
  };
}

function mockMonitor(): void {
  vi.mocked(useMonitor).mockReturnValue({
    overview: {
      data: overview(),
      isError: false,
      isPending: false,
      isFetching: false,
      error: null,
    },
    paused: false,
    visible: true,
    inFlight: false,
    sampleIntervalMs: 2000,
    setPaused: vi.fn(),
    togglePaused: vi.fn(),
    refreshOverview: vi.fn(),
    refreshAll: vi.fn(),
  } as unknown as ReturnType<typeof useMonitor>);
}

function makeResource(overrides: Partial<Resource> = {}): Resource {
  return {
    id: 'exp-11111111',
    kind: 'fact',
    title: '事实甲',
    fields: {
      title: '事实甲',
      cue: '运行前的提示',
    },
    ...overrides,
  };
}

function buildMemberships(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
): GraphMembership[] {
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const associations = new Map<string, GraphAssociation[]>();
  const ensure = (id: string): GraphAssociation[] => {
    const current = associations.get(id);
    if (current) {
      return current;
    }
    const next: GraphAssociation[] = [];
    associations.set(id, next);
    return next;
  };

  for (const node of nodes) {
    if (node.kind === 'fact' || node.kind === 'derived') {
      ensure(node.id);
    }
  }

  for (const link of links) {
    const source = nodeById.get(link.source);
    const target = nodeById.get(link.target);
    if (!source || !target) {
      continue;
    }
    let experience: GraphNode;
    let tag: GraphNode;
    if (
      (source.kind === 'fact' || source.kind === 'derived') &&
      target.kind === 'tag'
    ) {
      experience = source;
      tag = target;
    } else if (
      source.kind === 'tag' &&
      (target.kind === 'fact' || target.kind === 'derived')
    ) {
      experience = target;
      tag = source;
    } else {
      continue;
    }
    const list = ensure(experience.id);
    const key = `${tag.id}\u0000${link.relation}\u0000${link.reason ?? ''}`;
    if (
      !list.some(
        (association) =>
          `${association.tag.id}\u0000${association.relation}\u0000${association.reason ?? ''}` ===
          key,
      )
    ) {
      list.push({
        tag: { id: tag.id, kind: 'tag', title: tag.title },
        relation: link.relation,
        reason: link.reason,
      });
    }
  }

  const memberships: GraphMembership[] = [];
  for (const [id, list] of associations) {
    const experience = nodeById.get(id);
    if (
      !experience ||
      (experience.kind !== 'fact' && experience.kind !== 'derived')
    ) {
      continue;
    }
    list.sort((left, right) => {
      const leftKey = `${left.tag.id}\u0000${left.relation}\u0000${left.reason ?? ''}`;
      const rightKey = `${right.tag.id}\u0000${right.relation}\u0000${right.reason ?? ''}`;
      return leftKey < rightKey ? -1 : leftKey > rightKey ? 1 : 0;
    });
    memberships.push({
      experience: {
        id: experience.id,
        kind: experience.kind,
        title: experience.title,
      },
      associations: list,
    });
  }
  memberships.sort((left, right) =>
    left.experience.id < right.experience.id
      ? -1
      : left.experience.id > right.experience.id
        ? 1
        : 0,
  );
  return memberships;
}

function withMemberships(
  response: Omit<GraphResponse, 'memberships'>,
): GraphResponse {
  return {
    ...response,
    memberships: buildMemberships(response.nodes, response.links),
  };
}

function makeGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      { id: 'tag-22222222', kind: 'tag', title: '工作流' },
    ],
    links: [
      {
        source: 'exp-11111111',
        target: 'tag-22222222',
        relation: 'Association',
        reason: '工作流关联',
      },
    ],
    total: 2,
    truncated: false,
  });
}

const relationCases = [
  {
    relation: 'Dependency',
    tagId: 'tag-dependency',
    title: '依赖标签',
    markerEnd: 'knowledge-edge-marker-dependency-normal',
    strokeDasharray: '5 4',
  },
  {
    relation: 'Association',
    tagId: 'tag-association',
    title: '关联标签',
    markerEnd: null,
    strokeDasharray: null,
  },
  {
    relation: 'Aggregation',
    tagId: 'tag-aggregation',
    title: '聚合标签',
    markerEnd: 'knowledge-edge-marker-aggregation-normal',
    strokeDasharray: null,
  },
  {
    relation: 'Composition',
    tagId: 'tag-composition',
    title: '组合标签',
    markerEnd: 'knowledge-edge-marker-composition-normal',
    strokeDasharray: null,
  },
  {
    relation: 'Generalization',
    tagId: 'tag-generalization',
    title: '泛化标签',
    markerEnd: 'knowledge-edge-marker-generalization-normal',
    strokeDasharray: null,
  },
  {
    relation: 'Realization',
    tagId: 'tag-realization',
    title: '实现标签',
    markerEnd: 'knowledge-edge-marker-realization-normal',
    strokeDasharray: '5 4',
  },
] as const;

function makeRelationGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      ...relationCases.map(({ tagId, title }) => ({
        id: tagId,
        kind: 'tag' as const,
        title,
      })),
    ],
    links: relationCases.map(({ relation, tagId }) => ({
      source: 'exp-11111111',
      target: tagId,
      relation,
      reason: `${relation} 关联`,
    })),
    total: relationCases.length + 1,
    truncated: false,
  });
}

function makeFocusMembershipGraph(): GraphResponse {
  const focusTag = { id: 'tag-focus', kind: 'tag' as const, title: '焦点标签' };
  const tagA = { id: 'tag-a', kind: 'tag' as const, title: '标签 A' };
  const tagB = { id: 'tag-b', kind: 'tag' as const, title: '标签 B' };
  const first = { id: 'exp-11111111', kind: 'fact' as const, title: '事实甲' };
  const second = { id: 'exp-33333333', kind: 'derived' as const, title: '派生乙' };
  return {
    snapshotId: snapshot,
    nodes: [first, second, focusTag],
    links: [
      {
        source: first.id,
        target: focusTag.id,
        relation: 'Association',
        reason: '可见事实关联',
      },
      {
        source: second.id,
        target: focusTag.id,
        relation: 'Association',
        reason: '可见派生关联',
      },
    ],
    memberships: [
      {
        experience: first,
        associations: [
          {
            tag: focusTag,
            relation: 'Association',
            reason: '可见事实关联',
          },
          { tag: tagA, relation: 'Dependency', reason: '事实完整关联 A' },
        ],
      },
      {
        experience: second,
        associations: [
          {
            tag: focusTag,
            relation: 'Association',
            reason: '可见派生关联',
          },
          { tag: tagB, relation: 'Aggregation', reason: '派生完整关联 B' },
        ],
      },
    ],
    total: 5,
    truncated: true,
  };
}

function makeSharedTagRelationGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      { id: 'tag-shared', kind: 'tag', title: '共享标签' },
    ],
    links: relationCases.map(({ relation }) => ({
      source: 'exp-11111111',
      target: 'tag-shared',
      relation,
      reason: `${relation} 共享关联`,
    })),
    total: 2,
    truncated: false,
  });
}

function makeAggregatedGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      { id: 'exp-33333333', kind: 'derived', title: '派生乙' },
      { id: 'tag-alpha', kind: 'tag', title: '标签甲' },
      { id: 'tag-beta', kind: 'tag', title: '标签乙' },
    ],
    links: [
      {
        source: 'exp-11111111',
        target: 'tag-alpha',
        relation: 'Association',
        reason: '事实关联甲',
      },
      {
        source: 'exp-11111111',
        target: 'tag-beta',
        relation: 'Association',
        reason: '事实关联乙',
      },
      {
        source: 'exp-33333333',
        target: 'tag-alpha',
        relation: 'Association',
        reason: '派生关联甲',
      },
      {
        source: 'exp-33333333',
        target: 'tag-beta',
        relation: 'Association',
        reason: '派生关联乙',
      },
    ],
    total: 4,
    truncated: false,
  });
}

function makeThreeHyperedgeGraph(): GraphResponse {
  const allExperiences = ['exp-all-1', 'exp-all-2', 'exp-all-3'];
  const tagIds = ['tag-a', 'tag-b', 'tag-c'];
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      ...allExperiences.map((id) => ({
        id,
        kind: 'fact' as const,
        title: id,
      })),
      { id: 'exp-ab', kind: 'fact', title: 'exp-ab' },
      { id: 'exp-bc', kind: 'fact', title: 'exp-bc' },
      ...tagIds.map((id) => ({ id, kind: 'tag' as const, title: id })),
    ],
    links: [
      ...allExperiences.flatMap((experienceId) =>
        tagIds.map((tagId) => ({
          source: experienceId,
          target: tagId,
          relation: 'Association',
          reason: null,
        })),
      ),
      ...['tag-a', 'tag-b'].map((tagId) => ({
        source: 'exp-ab',
        target: tagId,
        relation: 'Association',
        reason: null,
      })),
      ...['tag-b', 'tag-c'].map((tagId) => ({
        source: 'exp-bc',
        target: tagId,
        relation: 'Association',
        reason: null,
      })),
    ],
    total: 8,
    truncated: false,
  });
}

function makeCompositeDependencyGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-composite-a', kind: 'fact', title: '事实甲' },
      { id: 'exp-composite-b', kind: 'fact', title: '事实乙' },
      { id: 'tag-composite', kind: 'tag', title: '复合标签' },
    ],
    links: [
      {
        source: 'exp-composite-a',
        target: 'tag-composite',
        relation: 'Dependency',
        reason: '依赖甲',
      },
      {
        source: 'exp-composite-b',
        target: 'tag-composite',
        relation: 'Dependency',
        reason: '依赖乙',
      },
    ],
    total: 3,
    truncated: false,
  });
}

function makeReverseGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      { id: 'tag-22222222', kind: 'tag', title: '工作流' },
    ],
    links: [
      {
        source: 'tag-22222222',
        target: 'exp-11111111',
        relation: 'Dependency',
        reason: '反向输入',
      },
    ],
    total: 2,
    truncated: false,
  });
}

function makeLargeGraph(count: number): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: Array.from({ length: count }, (_value, index) => ({
      id: `exp-${String(index + 1).padStart(8, '0')}`,
      kind: 'fact' as const,
      title: `资源 ${index + 1}`,
    })),
    links: [],
    total: count,
    truncated: false,
  });
}

function makeSpokeDenseGraph(
  tagCount: number,
  hyperedgeCount: number,
): GraphResponse {
  const tags = Array.from({ length: tagCount }, (_value, index) => ({
    id: `tag-${String(index).padStart(3, '0')}`,
    kind: 'tag' as const,
    title: `标签 ${index}`,
  }));
  const experiences = Array.from({ length: hyperedgeCount }, (_value, index) => ({
    id: `exp-${String(index).padStart(8, '0')}`,
    kind: 'fact' as const,
    title: `经验 ${index}`,
  }));
  const links = experiences.flatMap((experience, index) =>
    tags
      .filter((_tag, tagIndex) => tagIndex !== index % tagCount)
      .map((tag) => ({
        source: experience.id,
        target: tag.id,
        relation: 'Association',
        reason: `经验 ${index} 与 ${tag.title}`,
      })),
  );
  return withMemberships({
    snapshotId: snapshot,
    nodes: [...experiences, ...tags],
    links,
    total: experiences.length + tags.length,
    truncated: false,
  });
}

function setScrollY(value: number): void {
  Object.defineProperty(window, 'scrollY', {
    configurable: true,
    value,
  });
}

function renderPage(element: ReactNode): ReturnType<typeof render> {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={client}>{element}</QueryClientProvider>,
  );
}

function makeCommit(index: number): Commit {
  return {
    hash: `hash-${index}`,
    shortHash: `c${String(index).padStart(7, '0')}`,
    parent: index === 1 ? null : `hash-${index - 1}`,
    date: '2026-11-02T09:00:00.000Z',
    subject: `提交 ${index}`,
    files: ['fact.jsonl'],
  };
}

function makeChange(): Change {
  const before = makeResource({
    fields: { title: '事实甲', cue: '旧提示' },
  });
  const after = makeResource({
    fields: { title: '事实甲', cue: '新提示' },
  });
  return {
    id: before.id,
    kind: 'fact',
    change: 'updated',
    title: '事实甲',
    fields: ['cue'],
    before,
    after,
  };
}

function changesResponse(
  basis: ChangesResponse['basis'] = 'iteration',
  kind: ChangesResponse['items'][number]['kind'] | null = null,
): ChangesResponse {
  return {
    items: [makeChange()],
    total: 1,
    offset: 0,
    limit: 30,
    snapshotId: snapshot,
    basis,
    label: basis === 'iteration' ? '本轮已确认修改' : '工作区差异',
    available: true,
    reason: null,
    counts: { added: 0, updated: 1, deleted: 0 },
    patch: '--- a/fact.jsonl\n+++ b/fact.jsonl',
    ...(kind
      ? { items: [makeChange()].filter((item) => item.kind === kind) }
      : {}),
  };
}

beforeEach(() => {
  window.location.hash = '';
  reactFlowMock.fitView.mockClear();
  reactFlowMock.setCenter.mockClear();
  reactFlowMock.setViewport.mockClear();
  reactFlowMock.captured.nodeCount = 0;
  reactFlowMock.captured.onlyRenderVisibleElements = undefined;
  reactFlowMock.captured.nodes = [];
  reactFlowMock.captured.edges = [];
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get: () => 900,
  });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
    configurable: true,
    get: () => 600,
  });
  mockMonitor();
  vi.spyOn(api, 'layout').mockImplementation(async (nodes, links) => {
    const ids = [
      ...new Set([
        ...nodes.map((node) => node.id),
        ...buildExperienceHyperedges(nodes, links).map(
          (hyperedge) => hyperedge.id,
        ),
      ]),
    ].sort();
    return {
      positions: ids.map((id, index) => [
        id,
        { x: (index % 3) * 300, y: Math.floor(index / 3) * 250 },
      ]) as [string, { x: number; y: number }][],
    };
  });
  setScrollY(0);
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
  vi.spyOn(api, 'history').mockResolvedValue({
    items: [],
    total: 0,
    offset: 0,
    limit: 100,
    head: null,
  });
  vi.spyOn(api, 'graph').mockResolvedValue(makeGraph());
  vi.spyOn(api, 'resource').mockResolvedValue({
    snapshotId: snapshot,
    resource: makeResource(),
  } satisfies ResourceResponse);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('knowledge browsing journey', () => {
  it('defaults to the graph and keeps list search when switching back', async () => {
    renderPage(<KnowledgePage version={null} />);

    await screen.findByRole('region', { name: '资源关系图' });
    expect(screen.queryByRole('region', { name: '资源列表' })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '列表' }));
    const row = await screen.findByRole('button', { name: '打开资源 事实甲' });
    expect(screen.queryByText('选择一个节点')).toBeNull();
    expect(screen.queryByText('资源详情')).toBeNull();

    const search = screen.getByLabelText('搜索资源');
    fireEvent.change(search, { target: { value: '事实' } });
    expect(screen.getByRole('button', { name: '打开资源 事实甲' })).toBeVisible();

    fireEvent.click(row);
    const reader = await screen.findByRole('region', { name: '资源阅读' });
    expect(await within(reader).findByText('运行前的提示')).toBeVisible();

    fireEvent.click(within(reader).getByRole('button', { name: /返回资源列表/ }));
    expect(await screen.findByRole('region', { name: '资源列表' })).toBeVisible();
    expect(search).toHaveValue('事实');
  });

  it('renders tags and hyperedges, highlights members on hyperedge click, and locates a hyperedge from grouped experience search', async () => {
    renderPage(<KnowledgePage version={null} />);

    fireEvent.click(await screen.findByRole('button', { name: '关系图' }));
    expect(window.location.hash).toBe('#/knowledge?view=graph');
    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const hyperedgeButton = await within(graph).findByRole('button', {
      name: '节点 超边 · 1 个经验',
    });
    const tagButton = within(graph).getByRole('button', {
      name: '节点 工作流',
    });
    expect(hyperedgeButton).toHaveAttribute('data-node-variant', 'hyperedge');
    expect(tagButton).toHaveAttribute('data-node-variant', 'tag');
    expect(hyperedgeButton).toHaveAttribute('data-selected', 'false');

    fireEvent.click(hyperedgeButton);
    let inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(screen.queryByRole('region', { name: '资源阅读' })).toBeNull();
    expect(hyperedgeButton).toHaveAttribute('data-selected', 'true');
    expect(tagButton).toHaveAttribute('data-dimmed', 'false');
    expect(within(inspector).getByText('超边')).toBeVisible();
    expect(within(inspector).getByText(/累计经验/)).toBeVisible();
    expect(within(inspector).getByText(/成员标签/)).toBeVisible();
    expect(within(inspector).getByText('事实甲')).toBeVisible();
    expect(within(inspector).getByText('工作流关联')).toBeVisible();
    expect(
      within(inspector).getByRole('button', { name: '阅读经验 事实甲' }),
    ).toBeVisible();
    expect(
      within(inspector).queryByRole('button', { name: /聚焦一跳/ }),
    ).toBeNull();
    expect(
      vi.mocked(api.graph).mock.calls.every(
        ([params]) => params.focus === null,
      ),
    ).toBe(true);

    fireEvent.click(within(graph).getByRole('button', { name: '清空画布选择' }));
    expect(screen.queryByRole('region', { name: '关系检查器' })).toBeNull();

    const search = screen.getByLabelText('搜索资源');
    fireEvent.change(search, { target: { value: '事实' } });
    const searchResults = screen
      .getByText(/在当前展示的 2 个节点中搜索/)
      .closest('.search-results') as HTMLElement;
    fireEvent.click(
      within(searchResults).getByRole('button', {
        name: '在关系图中定位 超边 · 1 个经验',
      }),
    );

    inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(screen.queryByRole('region', { name: '资源阅读' })).toBeNull();
    fireEvent.click(
      within(inspector).getByRole('button', { name: '阅读经验 事实甲' }),
    );
    const reader = await screen.findByRole('region', { name: '资源阅读' });
    expect(await within(reader).findByText('运行前的提示')).toBeVisible();
    fireEvent.click(within(reader).getByRole('button', { name: /返回关系图/ }));

    fireEvent.click(
      await screen.findByRole('button', { name: '节点 工作流' }),
    );
    fireEvent.click(
      await screen.findByRole('button', { name: '聚焦一跳 工作流' }),
    );
    await waitFor(() =>
      expect(
        vi.mocked(api.graph).mock.calls.some(
          ([params]) => params.focus === 'tag-22222222',
        ),
      ).toBe(true),
    );
    expect(await screen.findByText(/一跳邻域/)).toBeVisible();
  });

  it('opens the unique experience reader on double click of a single-experience hyperedge', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.doubleClick(
      await within(graph).findByRole('button', {
        name: '节点 超边 · 1 个经验',
      }),
    );

    const reader = await screen.findByRole('region', { name: '资源阅读' });
    expect(await within(reader).findByText('运行前的提示')).toBeVisible();
  });

  it('does not open a reader when double-clicking an aggregated hyperedge', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeAggregatedGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const hyperedgeButton = await within(graph).findByRole('button', {
      name: '节点 超边 · 2 个经验',
    });
    fireEvent.doubleClick(hyperedgeButton);

    expect(screen.queryByRole('region', { name: '资源阅读' })).toBeNull();
  });

  it('groups by complete memberships instead of truncated visible links', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeFocusMembershipGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(reactFlowMock.captured.edges).toHaveLength(4),
    );
    const hyperedges = reactFlowMock.captured.nodes.filter(
      (node) => node.variant === 'hyperedge',
    );
    expect(hyperedges).toHaveLength(2);
    expect(
      reactFlowMock.captured.nodes
        .filter((node) => node.variant === 'tag')
        .map((node) => node.id)
        .sort(),
    ).toEqual(['tag-a', 'tag-b', 'tag-focus']);
    expect(
      within(graph).getAllByRole('button', {
        name: '节点 超边 · 1 个经验',
      }),
    ).toHaveLength(2);
    expect(within(graph).getByRole('button', { name: '节点 标签 A' })).toBeVisible();
    expect(within(graph).getByRole('button', { name: '节点 标签 B' })).toBeVisible();
  });

  it('aggregates experiences with identical tag sets and thickens spokes by experience count', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeAggregatedGraph());
    vi.mocked(api.resource).mockImplementation(async (id) => ({
      snapshotId: snapshot,
      resource:
        id === 'exp-33333333'
          ? makeResource({
              id: 'exp-33333333',
              kind: 'derived',
              title: '派生乙',
              fields: { title: '派生乙', cue: '派生提示' },
            })
          : makeResource(),
    }));

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(within(graph).getAllByTestId('react-flow-edge')).toHaveLength(2),
    );
    const hyperedges = reactFlowMock.captured.nodes.filter(
      (node) => node.variant === 'hyperedge',
    );
    expect(hyperedges).toHaveLength(1);
    expect(hyperedges[0].count).toBe(2);
    for (const edge of within(graph).getAllByTestId('react-flow-edge')) {
      expect(Number(edge.getAttribute('data-stroke-width'))).toBeCloseTo(3.1, 5);
      expect(edge).not.toHaveAttribute('data-marker-end');
      expect(edge).not.toHaveAttribute('data-stroke-dasharray');
    }

    fireEvent.click(
      await within(graph).findByRole('button', {
        name: '节点 超边 · 2 个经验',
      }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(
      within(inspector).getByRole('button', { name: '阅读经验 事实甲' }),
    ).toBeVisible();
    expect(
      within(inspector).getByRole('button', { name: '阅读经验 派生乙' }),
    ).toBeVisible();

    fireEvent.click(
      within(inspector).getByRole('button', { name: '阅读经验 派生乙' }),
    );
    const reader = await screen.findByRole('region', { name: '资源阅读' });
    expect(await within(reader).findByText('派生提示')).toBeVisible();
  });

  it('draws composite spokes as one thick solid line without relation symbols', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeCompositeDependencyGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const edge = await within(graph).findByTestId('react-flow-edge');
    expect(edge).not.toHaveAttribute('data-marker-end');
    expect(edge).not.toHaveAttribute('data-stroke-dasharray');
    expect(Number(edge.getAttribute('data-stroke-width'))).toBeCloseTo(3.1, 5);

    fireEvent.click(
      within(graph).getByRole('button', { name: '节点 超边 · 2 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(within(inspector).getByText('依赖甲')).toBeVisible();
    expect(within(inspector).getByText('依赖乙')).toBeVisible();
  });

  it('drops the specific relation marker when a tag carries mixed relations', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeSharedTagRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const edge = await within(graph).findByTestId('react-flow-edge');
    expect(edge).not.toHaveAttribute('data-marker-end');
    expect(edge).not.toHaveAttribute('data-stroke-dasharray');
    expect(Number(edge.getAttribute('data-stroke-width'))).toBeCloseTo(1.3, 5);

    fireEvent.click(
      within(graph).getByRole('button', { name: '节点 超边 · 1 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    for (const relationCase of relationCases) {
      expect(
        within(inspector).getByText(`${relationCase.relation} 共享关联`),
      ).toBeVisible();
    }
  });

  it('clears graph selection with Escape', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(
      await within(graph).findByRole('button', {
        name: '节点 超边 · 1 个经验',
      }),
    );
    expect(await screen.findByRole('region', { name: '关系检查器' })).toBeVisible();

    fireEvent.keyDown(screen.getByTestId('react-flow'), { key: 'Escape' });
    expect(screen.queryByRole('region', { name: '关系检查器' })).toBeNull();
  });

  it('applies a label-scale viewport and only recomputes it when the canvas size changes', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await within(graph).findByRole('button', { name: '节点 工作流' });
    await waitFor(() =>
      expect(reactFlowMock.setViewport).toHaveBeenCalledTimes(1),
    );
    expect(reactFlowMock.setViewport).toHaveBeenCalledWith(
      expect.objectContaining({
        zoom: expect.any(Number),
        x: expect.any(Number),
        y: expect.any(Number),
      }),
      expect.objectContaining({ duration: 0 }),
    );
    const initial = reactFlowMock.setViewport.mock.calls[0][0] as {
      zoom: number;
    };
    expect(initial.zoom).toBeGreaterThan(0.2);
    expect(initial.zoom).toBeLessThanOrEqual(1.1);
    reactFlowMock.setViewport.mockClear();

    const container = document.querySelector('.knowledge-graph') as HTMLElement;
    Object.defineProperty(container, 'clientWidth', {
      configurable: true,
      get: () => 390,
    });
    Object.defineProperty(container, 'clientHeight', {
      configurable: true,
      get: () => 440,
    });
    fireEvent(window, new Event('resize'));

    await waitFor(() =>
      expect(reactFlowMock.setViewport).toHaveBeenCalledTimes(1),
    );
    const resized = reactFlowMock.setViewport.mock.calls[0][0] as {
      zoom: number;
    };
    expect(resized.zoom).toBeCloseTo(0.96, 5);

    fireEvent(window, new Event('resize'));
    await new Promise((resolve) => window.setTimeout(resolve, 25));
    expect(reactFlowMock.setViewport).toHaveBeenCalledTimes(1);
  });

  it('resets the viewport and refetches data when refreshing the graph', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(reactFlowMock.setViewport).toHaveBeenCalledTimes(1),
    );
    reactFlowMock.setViewport.mockClear();
    const before = vi.mocked(api.graph).mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() =>
      expect(reactFlowMock.setViewport).toHaveBeenCalledTimes(1),
    );
    expect(vi.mocked(api.graph).mock.calls.length).toBeGreaterThan(before);
  });

  it('renders the minimap and hides the loading hint after the viewport applies', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    expect(
      within(graph).getByTestId('react-flow-minimap'),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(within(graph).queryByText('正在加载关系图…')).toBeNull(),
    );
  });

  it('clears one-hop focus when leaving the graph for list mode', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(
      await within(graph).findByRole('button', { name: '节点 工作流' }),
    );
    fireEvent.click(
      await screen.findByRole('button', { name: '聚焦一跳 工作流' }),
    );
    expect(await screen.findByText(/一跳邻域/)).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: '列表' }));
    expect(await screen.findByRole('region', { name: '资源列表' })).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: /刷新/ }));
    await waitFor(() => {
      const calls = vi.mocked(api.graph).mock.calls;
      expect(calls[calls.length - 1]?.[0]?.focus).toBeNull();
    });

    fireEvent.click(screen.getByRole('button', { name: '关系图' }));
    await screen.findByRole('region', { name: '资源关系图' });
    expect(screen.queryByText(/一跳邻域/)).toBeNull();
  });

  it('labels inspector relations as a loaded window when the graph is truncated', async () => {
    vi.mocked(api.graph).mockResolvedValue({
      ...makeGraph(),
      total: 12,
      truncated: true,
    });

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(
      await within(graph).findByRole('button', { name: '节点 工作流' }),
    );

    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(within(inspector).getByText(/当前窗口关联数量/)).toBeVisible();
    expect(within(inspector).getByText(/可视窗口未覆盖全部节点/)).toBeVisible();
    expect(
      within(inspector).queryByText(/该标签没有经验与标签之间的关联/),
    ).toBeNull();
  });

  it('opens graph links directly and preserves graph mode across versions', async () => {
    const view = renderPage(<KnowledgePage version={null} view="graph" />);

    expect(
      await screen.findByRole('region', { name: '资源关系图' }),
    ).toBeVisible();
    expect(screen.getByText('边 1')).toBeVisible();

    view.rerender(
      <QueryClientProvider
        client={
          new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
          })
        }
      >
        <KnowledgePage version="hash-1" view="graph" />
      </QueryClientProvider>,
    );

    expect(
      await screen.findByRole('region', { name: '资源关系图' }),
    ).toBeVisible();
    await waitFor(() =>
      expect(
        vi.mocked(api.graph).mock.calls.some(
          ([params]) => params.version === 'hash-1',
        ),
      ).toBe(true),
    );
  });

  it('preserves each relation marker and line style on spokes from one multi-tag hyperedge', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const edges = await within(graph).findAllByTestId('react-flow-edge');
    expect(edges).toHaveLength(relationCases.length);

    const edgeByTag = new Map(
      edges.map((edge) => [edge.getAttribute('data-target') ?? '', edge]),
    );
    const sources = new Set(
      edges.map((edge) => edge.getAttribute('data-source') ?? ''),
    );
    expect(sources.size).toBe(1);
    const [source] = [...sources];
    expect(source.startsWith('hyperedge:')).toBe(true);

    for (const relationCase of relationCases) {
      const edge = edgeByTag.get(relationCase.tagId);
      expect(edge).toBeDefined();
      if (!edge) {
        throw new Error(`missing edge for ${relationCase.relation}`);
      }
      if (relationCase.markerEnd) {
        expect(edge).toHaveAttribute('data-marker-end', relationCase.markerEnd);
      } else {
        expect(edge).not.toHaveAttribute('data-marker-end');
      }
      if (relationCase.strokeDasharray) {
        expect(edge).toHaveAttribute(
          'data-stroke-dasharray',
          relationCase.strokeDasharray,
        );
      } else {
        expect(edge).not.toHaveAttribute('data-stroke-dasharray');
      }
      expect(edge.getAttribute('data-target-handle')).toMatch(
        /^target-(left|right|top|bottom)-\d+-\d+$/,
      );
    }

    fireEvent.click(
      within(graph).getByRole('button', { name: '节点 超边 · 1 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    for (const relationCase of relationCases) {
      expect(
        within(inspector).getByText(`${relationCase.relation} 关联`),
      ).toBeVisible();
    }
  });

  it('normalizes a reversed tag-to-experience link into an experience-to-tag edge', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeReverseGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const edge = await within(graph).findByTestId('react-flow-edge');
    expect(edge.getAttribute('data-source')).toMatch(/^hyperedge:/);
    expect(edge).toHaveAttribute('data-target', 'tag-22222222');
    expect(edge).toHaveAttribute(
      'data-marker-end',
      'knowledge-edge-marker-dependency-normal',
    );
    expect(reactFlowMock.captured.edges[0]).toMatchObject({
      target: 'tag-22222222',
      markerEnd: 'knowledge-edge-marker-dependency-normal',
    });
  });

  it('assigns paired four-direction handles from hypergraph layout instead of always using left and right', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(within(graph).getAllByTestId('react-flow-edge')).toHaveLength(
        relationCases.length,
      ),
    );
    const edges = within(graph).getAllByTestId('react-flow-edge');
    const opposite: Record<string, string> = {
      left: 'right',
      right: 'left',
      top: 'bottom',
      bottom: 'top',
    };
    for (const edge of edges) {
      const sourceHandle = edge.getAttribute('data-source-handle') ?? '';
      const targetHandle = edge.getAttribute('data-target-handle') ?? '';
      const sourceMatch = /^source-(left|right|top|bottom)-\d+-\d+$/.exec(
        sourceHandle,
      );
      const targetMatch = /^target-(left|right|top|bottom)-\d+-\d+$/.exec(
        targetHandle,
      );
      expect(sourceMatch).not.toBeNull();
      expect(targetMatch).not.toBeNull();
      expect(targetMatch![1]).toBe(opposite[sourceMatch![1]]);
    }
    expect(
      edges.some((edge) =>
        /^source-(top|bottom)-\d+-\d+$/.test(
          edge.getAttribute('data-source-handle') ?? '',
        ),
      ),
    ).toBe(true);
    expect(reactFlowMock.captured.edges).toHaveLength(relationCases.length);
    for (const edge of reactFlowMock.captured.edges) {
      expect(edge.sourceHandle).toMatch(
        /^source-(left|right|top|bottom)-\d+-\d+$/,
      );
      expect(edge.targetHandle).toMatch(
        /^target-(left|right|top|bottom)-\d+-\d+$/,
      );
    }
  });

  it('anchors spokes on the visible boundary of each endpoint node', async () => {
    const response = makeThreeHyperedgeGraph();
    vi.mocked(api.graph).mockResolvedValue(response);
    const titleById = new Map(
      response.nodes.map((node) => [node.id, node.title]),
    );

    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(reactFlowMock.captured.edges).toHaveLength(7));

    const pattern = /^(source|target)-(left|right|top|bottom)-(\d+)-(\d+)$/;
    const onBoundary = (
      handle: string,
      halfWidth: number,
      halfHeight: number,
    ): boolean => {
      const match = pattern.exec(handle);
      expect(match).not.toBeNull();
      const dx = ((Number(match![3]) / 100 - 50) / 50) * halfWidth;
      const dy = ((Number(match![4]) / 100 - 50) / 50) * halfHeight;
      return Math.abs(
        (dx / halfWidth) ** 2 + (dy / halfHeight) ** 2 - 1,
      ) < 0.02;
    };

    for (const edge of reactFlowMock.captured.edges) {
      expect(onBoundary(edge.sourceHandle ?? '', 13, 13)).toBe(true);
      const title = titleById.get(edge.target) ?? '';
      const geometry = tagNodeGeometry(title);
      expect(
        onBoundary(
          edge.targetHandle ?? '',
          geometry.width / 2,
          geometry.height / 2,
        ),
      ).toBe(true);

      const sourceMatch = pattern.exec(edge.sourceHandle ?? '');
      const targetMatch = pattern.exec(edge.targetHandle ?? '');
      const opposite: Record<string, string> = {
        left: 'right',
        right: 'left',
        top: 'bottom',
        bottom: 'top',
      };
      expect(targetMatch![2]).toBe(opposite[sourceMatch![2]]);
    }
  });

  it('caps aggregated spokes at 1600 and keeps the selected hyperedge incident spokes', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeSpokeDenseGraph(50, 50));

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(reactFlowMock.captured.edges).toHaveLength(1600),
    );
    expect(within(graph).getByText('隐藏 850 条关联边')).toBeVisible();

    const hyperedgeId = reactFlowMock.captured.nodes.find(
      (node) => node.variant === 'hyperedge',
    )!.id;
    const hyperedgeButton = within(graph)
      .getAllByTestId('react-flow-node')
      .find((node) => node.getAttribute('data-node-id') === hyperedgeId);
    expect(hyperedgeButton).toBeDefined();
    fireEvent.click(hyperedgeButton!);

    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(
      inspector.querySelector('.knowledge-inspector__summary'),
    ).toHaveTextContent('累计经验 1');
    expect(
      inspector.querySelector('.knowledge-inspector__summary'),
    ).toHaveTextContent('成员标签 49');
    expect(reactFlowMock.captured.edges).toHaveLength(1600);
    expect(
      reactFlowMock.captured.edges.filter((edge) => edge.source === hyperedgeId),
    ).toHaveLength(49);
    expect(within(inspector).getByText(/另隐藏 850 条关联边/)).toBeVisible();
    expect(within(inspector).getByText(/可视窗口未覆盖全部节点/)).toBeVisible();
  });

  it('keeps raw paging available when untagged experiences produce no visual nodes', async () => {
    const total = 401;
    vi.mocked(api.graph).mockResolvedValue({
      ...makeLargeGraph(total),
      total: 500,
      truncated: true,
    });

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    expect(within(graph).queryByText('可视窗口已达上限')).toBeNull();
    expect(graph.querySelector('.knowledge-graph__notice')).toHaveTextContent(
      '关系图只显示已关联标签的经验；另有 401 条无标签经验仍在列表中显示。',
    );
    expect(
      within(graph).getByText('当前窗口没有标签或超边'),
    ).toBeVisible();
    expect(within(graph).queryAllByTestId('react-flow-node')).toHaveLength(0);
    expect(
      within(graph).getByRole('button', { name: '继续展开' }),
    ).not.toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: '列表' }));
    const list = await screen.findByRole('region', { name: '资源列表' });
    expect(
      within(list).getAllByRole('button', { name: /^打开资源 / }),
    ).toHaveLength(total);
  });

  it('opens the reader at the top and restores the list scroll on return', async () => {
    renderPage(<KnowledgePage version={null} view="list" />);

    const row = await screen.findByRole('button', { name: '打开资源 事实甲' });
    setScrollY(640);
    fireEvent.click(row);

    const reader = await screen.findByRole('region', { name: '资源阅读' });
    await within(reader).findByText('运行前的提示');
    expect(window.scrollTo).toHaveBeenCalledWith(0, 0);

    fireEvent.click(screen.getByRole('button', { name: /返回资源列表/ }));
    await waitFor(() =>
      expect(window.scrollTo).toHaveBeenLastCalledWith(0, 640),
    );
  });

  it('closes the old reader when the snapshot source changes', async () => {
    const view = renderPage(<KnowledgePage version={null} view="list" />);

    fireEvent.click(await screen.findByRole('button', { name: '打开资源 事实甲' }));
    expect(await screen.findByText('运行前的提示')).toBeVisible();

    view.rerender(
      <QueryClientProvider
        client={
          new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
          })
        }
      >
        <KnowledgePage version="hash-1" view="list" />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(screen.queryByRole('region', { name: '资源阅读' })).toBeNull(),
    );
    expect(screen.queryByText('运行前的提示')).toBeNull();
    await waitFor(() =>
      expect(
        vi.mocked(api.graph).mock.calls.some(
          ([params]) => params.version === 'hash-1',
        ),
      ).toBe(true),
    );
  });
});

describe('changes toolbar journey', () => {
  it('keeps one compact toolbar and expands field differences in place', async () => {
    vi.spyOn(api, 'changes').mockImplementation(async (params) =>
      changesResponse(params.basis, params.kind ?? null),
    );

    renderPage(<ChangesPage />);

    await screen.findByText('事实甲');
    expect(screen.getByRole('region', { name: '比较工具栏' })).toBeVisible();
    expect(screen.queryByText('比较视图')).toBeNull();
    expect(screen.getByText('本轮已确认修改，尚未提交 Git。')).toBeVisible();
    const card = screen.getByText('事实甲').closest('details');
    expect(card).not.toBeNull();
    expect(card?.open).toBe(false);

    fireEvent.click(screen.getByText('事实甲'));
    expect(card?.open).toBe(true);
    expect(await screen.findByText('旧提示')).toBeVisible();
    expect(screen.getByText('新提示')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: '工作区差异' }));
    await waitFor(() =>
      expect(api.changes).toHaveBeenCalledWith(
        expect.objectContaining({ basis: 'working' }),
        expect.anything(),
      ),
    );
    expect(
      await screen.findByText('相对 Git HEAD 的工作区差异，不归因于本轮。'),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText(/类型/), {
      target: { value: 'tag' },
    });
    await waitFor(() =>
      expect(api.changes).toHaveBeenCalledWith(
        expect.objectContaining({ basis: 'working', kind: 'tag' }),
        expect.anything(),
      ),
    );
  });
});

describe('git version journey', () => {
  beforeEach(() => {
    vi.mocked(api.history).mockImplementation(async (params) => {
      const offset = params.offset ?? 0;
      return {
        items: Array.from({ length: 30 }, (_value, index) =>
          makeCommit(offset + index + 1),
        ),
        total: 60,
        offset,
        limit: 30,
        head: 'hash-60',
      } satisfies HistoryResponse;
    });
    vi.spyOn(api, 'commit').mockImplementation(async (hash) => {
      const index = Number(hash.replace('hash-', ''));
      const commit = makeCommit(index);
      return {
        commit,
        changes: [makeChange()],
        patch: 'diff --git a/fact.jsonl b/fact.jsonl',
      } satisfies CommitDetail;
    });
  });

  it('starts on the full-width commit list without opening the first commit', async () => {
    renderPage(<GitPage />);

    expect(
      await screen.findByRole('table', { name: '提交记录' }),
    ).toBeVisible();
    expect(screen.queryByText('选择一个提交')).toBeNull();
    expect(api.commit).not.toHaveBeenCalled();
    expect(
      screen.getByRole('button', { name: '打开提交 c0000001' }),
    ).toBeVisible();
  });

  it('opens each commit reader at the top, restores list scroll, and labels the version link by destination', async () => {
    renderPage(<GitPage />);

    const commitButton = await screen.findByRole('button', {
      name: '打开提交 c0000002',
    });
    setScrollY(800);
    fireEvent.click(commitButton);
    await waitFor(() => expect(window.scrollTo).toHaveBeenCalledWith(0, 0));

    const reader = await screen.findByRole('region', { name: '提交阅读' });
    expect(
      screen
        .getByRole('link', { name: /在网络图中查看该版本/ })
        .getAttribute('href'),
    ).toBe('#/knowledge?version=hash-2&view=graph');

    fireEvent.click(await within(reader).findByRole('button', { name: 'hash-1' }));
    await waitFor(() =>
      expect(api.commit).toHaveBeenCalledWith('hash-1', expect.anything()),
    );
    expect(window.scrollTo).toHaveBeenCalledTimes(2);
    expect(window.scrollTo).toHaveBeenLastCalledWith(0, 0);

    fireEvent.click(screen.getByRole('button', { name: /返回提交列表/ }));
    await waitFor(() =>
      expect(window.scrollTo).toHaveBeenLastCalledWith(0, 800),
    );
  });

  it('opens a commit reader, returns to the same page, and follows the parent version', async () => {
    renderPage(<GitPage />);

    await screen.findByRole('table', { name: '提交记录' });
    fireEvent.click(screen.getByRole('button', { name: /下一页/ }));
    await screen.findByText('31–60 / 共 60');

    fireEvent.click(
      screen.getByRole('button', { name: '打开提交 c0000045' }),
    );

    const reader = await screen.findByRole('region', { name: '提交阅读' });
    await waitFor(() => expect(api.commit).toHaveBeenCalledWith('hash-45', expect.anything()));
    expect(within(reader).getByText('提交 45')).toBeVisible();
    expect(
      screen
        .getByRole('link', { name: /在网络图中查看该版本/ })
        .getAttribute('href'),
    ).toBe('#/knowledge?version=hash-45&view=graph');

    fireEvent.click(within(reader).getByRole('button', { name: 'hash-44' }));
    await waitFor(() => expect(api.commit).toHaveBeenCalledWith('hash-44', expect.anything()));
    expect(await within(reader).findByText('提交 44')).toBeVisible();

    fireEvent.click(
      screen.getByRole('button', { name: /返回提交列表/ }),
    );
    expect(await screen.findByText('31–60 / 共 60')).toBeVisible();
    expect(
      vi.mocked(api.history).mock.calls.map(([params]) => params.offset),
    ).toContain(30);
  });
});
