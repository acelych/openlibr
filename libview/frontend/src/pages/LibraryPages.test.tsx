import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  act,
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
import { ChangesPage } from './ChangesPage';
import { GitPage } from './GitPage';
import { KnowledgePage } from './KnowledgePage';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

const adapterMock = vi.hoisted(() => {
  const state = {
    mounts: 0,
    snapshot: null as unknown,
    snapshots: [] as unknown[],
    applyCalls: [] as { snapshot: unknown; options: unknown }[],
    viewportCalls: [] as unknown[],
    animatedViewportCalls: [] as unknown[],
    centerCalls: [] as string[],
    viewport: { x: 0, y: 0, zoom: 1 },
    viewportListener: null as (() => void) | null,
  };
  const reset = (): void => {
    state.mounts = 0;
    state.snapshot = null;
    state.snapshots = [];
    state.applyCalls = [];
    state.viewportCalls = [];
    state.animatedViewportCalls = [];
    state.centerCalls = [];
    state.viewport = { x: 0, y: 0, zoom: 1 };
    state.viewportListener = null;
  };
  return {
    state,
    reset,
    create: vi.fn(() => {
      state.mounts += 1;
      return {
        id: `core-${state.mounts}`,
        on: vi.fn(),
        off: vi.fn(),
        destroy: vi.fn(),
      };
    }),
    apply: vi.fn(
      (
        _core: unknown,
        snapshot: unknown,
        options: unknown,
      ): void => {
        state.snapshot = snapshot;
        state.snapshots.push(snapshot);
        state.applyCalls.push({ snapshot, options });
      },
    ),
    subscribe: vi.fn((_core: unknown, listener: () => void) => {
      state.viewportListener = listener;
      return () => {
        state.viewportListener = null;
      };
    }),
    readViewport: vi.fn(() => state.viewport),
    setViewport: vi.fn((_core: unknown, viewport: unknown): void => {
      state.viewportCalls.push(viewport);
      state.viewport = viewport as { x: number; y: number; zoom: number };
    }),
    animateViewport: vi.fn((_core: unknown, viewport: unknown): void => {
      state.viewportCalls.push(viewport);
      state.animatedViewportCalls.push(viewport);
      state.viewport = viewport as { x: number; y: number; zoom: number };
    }),
    centerNode: vi.fn((_core: unknown, id: string): void => {
      state.centerCalls.push(id);
    }),
    centerPoint: vi.fn(),
    zoom: vi.fn(),
    resize: vi.fn(),
    finish: vi.fn(),
    destroy: vi.fn(),
    moveViewport: (viewport: { x: number; y: number; zoom: number }): void => {
      state.viewport = viewport;
      state.viewportListener?.();
    },
  };
});

vi.mock('../lib/cytoscapeAdapter', () => ({
  createKnowledgeGraphCore: adapterMock.create,
  applyKnowledgeGraphSnapshot: adapterMock.apply,
  subscribeKnowledgeGraphViewport: adapterMock.subscribe,
  readKnowledgeGraphViewport: adapterMock.readViewport,
  setKnowledgeGraphViewport: adapterMock.setViewport,
  animateKnowledgeGraphViewport: adapterMock.animateViewport,
  centerKnowledgeGraphNode: adapterMock.centerNode,
  centerKnowledgeGraphPoint: adapterMock.centerPoint,
  zoomKnowledgeGraphCore: adapterMock.zoom,
  resizeKnowledgeGraphCore: adapterMock.resize,
  finishKnowledgeGraphAnimations: adapterMock.finish,
}));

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

function makeGraph(
  linkOverrides: Partial<GraphLink> = {},
): GraphResponse {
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
        relation: 'Primary',
        reason: '工作流关联',
        ...linkOverrides,
      },
    ],
    total: 2,
    truncated: false,
  });
}

const relationCases = [
  {
    relation: 'Primary',
    tagId: 'tag-primary',
    title: '主要标签',
    dashed: false,
  },
  {
    relation: 'Related',
    tagId: 'tag-related',
    title: '相关标签',
    dashed: true,
  },
] as const;

interface TestNode {
  id: string;
  kind: 'tag' | 'hyperedge';
  title: string;
  x: number;
  y: number;
  width: number;
  height: number;
  color: string;
  opacity: number;
  selected: boolean;
  dimmed: boolean;
  count: number;
  tagCount: number;
  label: string;
}

interface TestEdge {
  id: string;
  source: string;
  target: string;
  relation: string | null;
  label: string | null;
  dashed: boolean;
  composite: boolean;
  count: number;
  width: number;
  opacity: number;
  highlighted: boolean;
  dimmed: boolean;
}

interface TestSnapshot {
  layoutKey: string;
  nodes: TestNode[];
  edges: TestEdge[];
}

function currentSnapshot(): TestSnapshot | null {
  return adapterMock.state.snapshot as TestSnapshot | null;
}

function lastSnapshot(): TestSnapshot {
  const snapshotValue = currentSnapshot();
  if (!snapshotValue) {
    throw new Error('no graph snapshot applied');
  }
  return snapshotValue;
}

function makeGrowthGraph(): GraphResponse {
  return withMemberships({
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      { id: 'tag-22222222', kind: 'tag', title: '工作流' },
      { id: 'tag-00000000', kind: 'tag', title: '新标签' },
    ],
    links: [
      {
        source: 'exp-11111111',
        target: 'tag-22222222',
        relation: 'Primary',
        reason: '工作流关联',
      },
      {
        source: 'exp-11111111',
        target: 'tag-00000000',
        relation: 'Primary',
        reason: '新关联',
      },
    ],
    total: 3,
    truncated: false,
  });
}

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
        relation: 'Primary',
        reason: '可见事实关联',
      },
      {
        source: second.id,
        target: focusTag.id,
        relation: 'Primary',
        reason: '可见派生关联',
      },
    ],
    memberships: [
      {
        experience: first,
        associations: [
          {
            tag: focusTag,
            relation: 'Primary',
            reason: '可见事实关联',
          },
          { tag: tagA, relation: 'Related', reason: '事实完整关联 A' },
        ],
      },
      {
        experience: second,
        associations: [
          {
            tag: focusTag,
            relation: 'Primary',
            reason: '可见派生关联',
          },
          { tag: tagB, relation: 'Related', reason: '派生完整关联 B' },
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
        relation: 'Primary',
        reason: '事实关联甲',
      },
      {
        source: 'exp-11111111',
        target: 'tag-beta',
        relation: 'Primary',
        reason: '事实关联乙',
      },
      {
        source: 'exp-33333333',
        target: 'tag-alpha',
        relation: 'Primary',
        reason: '派生关联甲',
      },
      {
        source: 'exp-33333333',
        target: 'tag-beta',
        relation: 'Primary',
        reason: '派生关联乙',
      },
    ],
    total: 4,
    truncated: false,
  });
}

function makeCompositeGraph(): GraphResponse {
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
        relation: 'Related',
        reason: '依赖甲',
      },
      {
        source: 'exp-composite-b',
        target: 'tag-composite',
        relation: 'Related',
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
        relation: 'Related',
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
        relation: 'Primary',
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
  adapterMock.reset();
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get: () => 900,
  });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
    configurable: true,
    get: () => 600,
  });
  mockMonitor();
  vi.spyOn(api, 'layout').mockImplementation(async (tags, groups) => {
    const ids = new Set(tags.map((tag) => tag.id));
    for (const group of groups) {
      const tagIds = [...group.tagIds].sort();
      ids.add(
        `hyperedge:${tagIds.map((tag) => `${tag.length}:${tag}`).join('')}`,
      );
    }
    const sorted = [...ids].sort();
    return {
      positions: sorted.map((id, index) => [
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
  vi.unstubAllGlobals();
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

  it('sends aggregated tag records and hyperedge groups to layout', async () => {
    renderPage(<KnowledgePage version={null} />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => {
      const call = vi
        .mocked(api.layout)
        .mock.calls.find(
          ([tags, groups]) =>
            tags.length === 1 && tags[0].id === 'tag-22222222' && groups.length === 1,
        );
      expect(call).toBeDefined();
      expect(call![0]).toEqual([{ id: 'tag-22222222', title: '工作流' }]);
      expect(call![1]).toEqual([{ tagIds: ['tag-22222222'], count: 1 }]);
    });
  });

  it('reuses the layout when only relation or reason changes', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await within(graph).findByRole('button', {
      name: '节点 超边 · 1 个经验',
    });
    await waitFor(() => expect(api.layout).toHaveBeenCalled());
    const graphCallsBefore = vi.mocked(api.graph).mock.calls.length;
    vi.mocked(api.layout).mockClear();

    vi.mocked(api.graph).mockResolvedValue(
      makeGraph({ relation: 'Related', reason: '新的关联理由' }),
    );
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() =>
      expect(vi.mocked(api.graph).mock.calls.length).toBeGreaterThan(
        graphCallsBefore,
      ),
    );
    fireEvent.click(
      await within(graph).findByRole('button', {
        name: '节点 超边 · 1 个经验',
      }),
    );
    const inspector = await screen.findByRole('region', {
      name: '关系检查器',
    });
    await waitFor(() =>
      expect(within(inspector).getByText('新的关联理由')).toBeVisible(),
    );
    expect(within(inspector).getByText('相关')).toBeVisible();
    expect(api.layout).not.toHaveBeenCalled();
  });

  it('uses wheel input for graph zoom without scrolling the page', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const canvas = graph.querySelector('.knowledge-graph__canvas');
    const minimap = graph.querySelector('.knowledge-minimap');
    expect(canvas).not.toBeNull();
    expect(minimap).not.toBeNull();
    const pageWheel = vi.fn();
    document.body.addEventListener('wheel', pageWheel);
    for (const target of [canvas!, minimap!]) {
      const wheel = new WheelEvent('wheel', {
        bubbles: true,
        cancelable: true,
        clientX: 120,
        clientY: 90,
        deltaY: 100,
      });
      target.dispatchEvent(wheel);
      expect(wheel.defaultPrevented).toBe(true);
    }

    expect(pageWheel).not.toHaveBeenCalled();
    expect(adapterMock.zoom).toHaveBeenCalledTimes(2);
    expect(adapterMock.zoom).toHaveBeenLastCalledWith(
      expect.anything(),
      Math.exp(-0.25),
      { x: 120, y: 90 },
    );
    document.body.removeEventListener('wheel', pageWheel);
  });

  it('renders tags and hyperedges, highlights members, and locates a node from search', async () => {
    renderPage(<KnowledgePage version={null} />);

    fireEvent.click(await screen.findByRole('button', { name: '关系图' }));
    expect(window.location.hash).toBe('#/knowledge?view=graph');
    const graph = await screen.findByRole('region', { name: '资源关系图' });
    expect(
      graph.querySelector('.knowledge-graph__canvas'),
    ).toHaveAttribute('aria-hidden', 'true');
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

    fireEvent.keyDown(screen.getByTestId('knowledge-graph'), { key: 'Escape' });
    expect(screen.queryByRole('region', { name: '关系检查器' })).toBeNull();

    const search = screen.getByLabelText('搜索资源');
    fireEvent.change(search, { target: { value: '事实' } });
    const searchResults = screen
      .getByText(/在当前展示的 2 个节点中搜索/)
      .closest('.search-results') as HTMLElement;
    const hyperedgeId = lastSnapshot().nodes.find(
      (node) => node.kind === 'hyperedge',
    )!.id;
    fireEvent.click(
      within(searchResults).getByRole('button', {
        name: '在关系图中定位 超边 · 1 个经验',
      }),
    );
    await waitFor(() =>
      expect(adapterMock.state.centerCalls).toContain(hyperedgeId),
    );

    inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(screen.queryByRole('region', { name: '资源阅读' })).toBeNull();
    const readerViewport = { x: -320, y: -180, zoom: 0.8 };
    act(() => adapterMock.moveViewport(readerViewport));
    fireEvent.click(
      within(inspector).getByRole('button', { name: '阅读经验 事实甲' }),
    );
    const reader = await screen.findByRole('region', { name: '资源阅读' });
    expect(await within(reader).findByText('运行前的提示')).toBeVisible();
    fireEvent.click(within(reader).getByRole('button', { name: /返回关系图/ }));
    await waitFor(() =>
      expect(
        adapterMock.state.viewportCalls[
          adapterMock.state.viewportCalls.length - 1
        ],
      ).toEqual(readerViewport),
    );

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
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(4));
    expect(
      lastSnapshot().nodes.filter((node) => node.kind === 'hyperedge'),
    ).toHaveLength(2);
    expect(
      lastSnapshot()
        .nodes.filter((node) => node.kind === 'tag')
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

  it('highlights the selected neighborhood and dims unrelated nodes', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeFocusMembershipGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    const tagA = await within(graph).findByRole('button', {
      name: '节点 标签 A',
    });
    fireEvent.click(tagA);

    await waitFor(() =>
      expect(
        lastSnapshot().nodes.find((node) => node.id === 'tag-a')?.selected,
      ).toBe(true),
    );
    expect(
      lastSnapshot().nodes.find((node) => node.id === 'tag-b')?.dimmed,
    ).toBe(true);
    expect(
      within(graph).getByRole('button', { name: '节点 标签 B' }),
    ).toHaveAttribute('data-dimmed', 'true');
    expect(
      lastSnapshot().edges
        .filter((edge) => edge.highlighted)
        .every((edge) => edge.target === 'tag-a'),
    ).toBe(true);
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
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(2));
    const hyperedges = lastSnapshot().nodes.filter(
      (node) => node.kind === 'hyperedge',
    );
    expect(hyperedges).toHaveLength(1);
    expect(hyperedges[0].count).toBe(2);
    for (const edge of lastSnapshot().edges) {
      expect(edge.width).toBeCloseTo(3.1, 5);
      expect(edge.dashed).toBe(false);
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
    vi.mocked(api.graph).mockResolvedValue(makeCompositeGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(1));
    const edge = lastSnapshot().edges[0];
    expect(edge.dashed).toBe(false);
    expect(edge.width).toBeCloseTo(3.1, 5);

    fireEvent.click(
      within(graph).getByRole('button', { name: '节点 超边 · 2 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(within(inspector).getByText('依赖甲')).toBeVisible();
    expect(within(inspector).getByText('依赖乙')).toBeVisible();
  });

  it('drops the specific relation when a tag carries mixed relations', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeSharedTagRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(1));
    const edge = lastSnapshot().edges[0];
    expect(edge.relation).toBeNull();
    expect(edge.dashed).toBe(false);
    expect(edge.width).toBeCloseTo(1.3, 5);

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

    fireEvent.keyDown(screen.getByTestId('knowledge-graph'), { key: 'Escape' });
    expect(screen.queryByRole('region', { name: '关系检查器' })).toBeNull();
  });

  it('centers the graph on first entry and keeps the viewport on resize', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await within(graph).findByRole('button', { name: '节点 工作流' });
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    const initial = adapterMock.state.viewportCalls[0] as {
      x: number;
      y: number;
      zoom: number;
    };
    expect(initial.zoom).toBeGreaterThan(0.2);
    expect(initial.zoom).toBeLessThanOrEqual(1.1);
    expect(initial.x).toEqual(expect.any(Number));
    expect(initial.y).toEqual(expect.any(Number));
    expect(initial).not.toEqual({ x: 450, y: 300, zoom: 1 });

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

    await new Promise((resolve) => window.setTimeout(resolve, 25));
    expect(adapterMock.state.viewportCalls).toHaveLength(1);
    expect(adapterMock.resize).toHaveBeenCalled();
  });

  it('re-centers after leaving and re-entering graph mode', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    expect(adapterMock.state.mounts).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: '列表' }));
    await screen.findByRole('region', { name: '资源列表' });
    fireEvent.click(screen.getByRole('button', { name: '关系图' }));
    await screen.findByRole('region', { name: '资源关系图' });

    await waitFor(() =>
      expect(adapterMock.state.viewportCalls.length).toBeGreaterThan(1),
    );
    expect(adapterMock.state.mounts).toBe(2);
  });

  it('refetches and centers after an explicit refresh succeeds', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    const before = vi.mocked(api.graph).mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() =>
      expect(vi.mocked(api.graph).mock.calls.length).toBeGreaterThan(before),
    );
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls.length).toBeGreaterThan(1),
    );
    expect(adapterMock.state.animatedViewportCalls).toHaveLength(1);
  });

  it('keeps the last rendered graph visible while a new layout is pending', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await within(graph).findByRole('button', { name: '节点 工作流' });
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    const callsBefore = vi.mocked(api.layout).mock.calls.length;
    vi.mocked(api.layout).mockImplementation(() => new Promise(() => {}));
    vi.mocked(api.graph).mockResolvedValue(makeGrowthGraph());

    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() =>
      expect(vi.mocked(api.layout).mock.calls.length).toBeGreaterThan(
        callsBefore,
      ),
    );
    expect(adapterMock.state.viewportCalls).toHaveLength(1);
    expect(
      within(graph).getByRole('button', { name: '节点 工作流' }),
    ).toBeVisible();
    expect(
      within(graph).queryByRole('button', { name: '节点 新标签' }),
    ).toBeNull();
    expect(
      within(graph).queryByText('正在计算超边布局…'),
    ).toBeNull();
  });

  it('keeps the last graph after a layout failure and retries the same layout key', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await within(graph).findByRole('button', { name: '节点 工作流' });

    vi.mocked(api.graph).mockResolvedValue(makeGrowthGraph());
    vi.mocked(api.layout).mockRejectedValueOnce(new Error('layout unavailable'));
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    expect(
      await screen.findByText('超边布局失败，已保留上一次关系图'),
    ).toBeVisible();
    expect(
      within(graph).getByRole('button', { name: '节点 工作流' }),
    ).toBeVisible();
    expect(
      within(graph).queryByRole('button', { name: '节点 新标签' }),
    ).toBeNull();

    const failedCalls = vi.mocked(api.layout).mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() =>
      expect(vi.mocked(api.layout).mock.calls.length).toBeGreaterThan(
        failedCalls,
      ),
    );
    expect(
      await within(graph).findByRole('button', { name: '节点 新标签' }),
    ).toBeVisible();
    expect(
      screen.queryByText('超边布局失败，已保留上一次关系图'),
    ).toBeNull();
  });

  it('does not reset the viewport on an automatic update', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    const callsBefore = vi.mocked(api.graph).mock.calls.length;
    const realNow = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(realNow + 60_000);
    const originalVisibility = Object.getOwnPropertyDescriptor(
      document,
      'visibilityState',
    );
    let visibility: 'visible' | 'hidden' = 'visible';
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => visibility,
    });

    try {
      act(() => {
        visibility = 'hidden';
        window.dispatchEvent(new Event('visibilitychange'));
        document.dispatchEvent(new Event('visibilitychange'));
        visibility = 'visible';
        window.dispatchEvent(new Event('visibilitychange'));
        document.dispatchEvent(new Event('visibilitychange'));
      });

      await waitFor(() =>
        expect(vi.mocked(api.graph).mock.calls.length).toBeGreaterThan(
          callsBefore,
        ),
      );
      await new Promise((resolve) => window.setTimeout(resolve, 20));
      expect(adapterMock.state.viewportCalls).toHaveLength(1);
    } finally {
      if (originalVisibility) {
        Object.defineProperty(document, 'visibilityState', originalVisibility);
      } else {
        delete (document as { visibilityState?: string }).visibilityState;
      }
    }
  });

  it('resets to the initial viewport on explicit refresh after user zoom', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    const initialViewport = adapterMock.state.viewportCalls[0];

    fireEvent.click(screen.getByRole('button', { name: '刷新' }));

    await waitFor(() =>
      expect(adapterMock.state.viewportCalls.length).toBeGreaterThan(1),
    );
    expect(
      adapterMock.state.viewportCalls[
        adapterMock.state.viewportCalls.length - 1
      ],
    ).toEqual(initialViewport);
  });

  it('keeps one graph instance mounted across source changes and preserves the viewport', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeGraph());
    const view = renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(adapterMock.state.mounts).toBe(1));
    await waitFor(() =>
      expect(adapterMock.state.viewportCalls).toHaveLength(1),
    );
    const appliedBefore = adapterMock.state.applyCalls.length;

    view.rerender(
      <QueryClientProvider
        client={
          new QueryClient({
            defaultOptions: {
              queries: { retry: false },
              mutations: { retry: false },
            },
          })
        }
      >
        <KnowledgePage version="hash-1" view="graph" />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(
        vi.mocked(api.graph).mock.calls.some(
          ([params]) => params.version === 'hash-1',
        ),
      ).toBe(true),
    );
    expect(
      await screen.findByRole('region', { name: '资源关系图' }),
    ).toBeVisible();
    await waitFor(() =>
      expect(adapterMock.state.applyCalls.length).toBeGreaterThan(
        appliedBefore,
      ),
    );
    expect(adapterMock.state.mounts).toBe(1);
    expect(adapterMock.state.viewportCalls).toHaveLength(1);
  });

  it('renders an isolated minimap canvas and hides the loading hint after applying', async () => {
    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    expect(
      graph.querySelector('canvas.knowledge-minimap'),
    ).toHaveAttribute('aria-hidden', 'true');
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
    expect(screen.queryByText('历史快照')).toBeNull();
  });

  it('preserves each relation line style on spokes from one multi-tag hyperedge', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() =>
      expect(lastSnapshot().edges).toHaveLength(relationCases.length),
    );

    const edgeByTag = new Map(
      lastSnapshot().edges.map((edge) => [edge.target, edge]),
    );
    const sources = new Set(lastSnapshot().edges.map((edge) => edge.source));
    expect(sources.size).toBe(1);
    const [source] = [...sources];
    expect(source.startsWith('hyperedge:')).toBe(true);

    for (const relationCase of relationCases) {
      const edge = edgeByTag.get(relationCase.tagId);
      expect(edge).toBeDefined();
      if (!edge) {
        throw new Error(`missing edge for ${relationCase.relation}`);
      }
      expect(edge.relation).toBe(relationCase.relation);
      expect(edge.dashed).toBe(relationCase.dashed);
      expect(edge.composite).toBe(false);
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

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(1));
    expect(lastSnapshot().edges[0]).toMatchObject({
      source: expect.stringMatching(/^hyperedge:/),
      target: 'tag-22222222',
      relation: 'Related',
      dashed: true,
    });
  });

  it('caps aggregated spokes at 1600 and keeps the selected hyperedge incident spokes', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeSpokeDenseGraph(50, 50));

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(1600));
    expect(within(graph).getByText('隐藏 850 条关联边')).toBeVisible();

    const hyperedgeId = lastSnapshot().nodes.find(
      (node) => node.kind === 'hyperedge',
    )!.id;
    const hyperedgeButton = within(graph)
      .getAllByTestId('knowledge-graph-node')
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
    await waitFor(() => expect(lastSnapshot().edges).toHaveLength(1600));
    expect(
      lastSnapshot().edges.filter((edge) => edge.source === hyperedgeId),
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
    expect(within(graph).queryAllByTestId('knowledge-graph-node')).toHaveLength(0);
    expect(
      within(graph).getByRole('button', { name: '继续展开' }),
    ).not.toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: '列表' }));
    const list = await screen.findByRole('region', { name: '资源列表' });
    expect(
      within(list).getAllByRole('button', { name: /^打开资源 / }),
    ).toHaveLength(total);
  });

  it('applies the graph atomically when reduced motion is requested', async () => {
    const media = {
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
    };
    vi.stubGlobal('matchMedia', vi.fn(() => media));

    renderPage(<KnowledgePage version={null} view="graph" />);

    await screen.findByRole('region', { name: '资源关系图' });
    await waitFor(() => expect(adapterMock.state.applyCalls.length).toBeGreaterThan(0));
    expect(
      adapterMock.state.applyCalls[
        adapterMock.state.applyCalls.length - 1
      ].options,
    ).toMatchObject({ instant: true });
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
