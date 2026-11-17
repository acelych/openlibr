import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { vi } from 'vitest';
import type {
  Change,
  ChangesResponse,
  Commit,
  GraphAssociation,
  GraphLink,
  GraphMembership,
  GraphNode,
  GraphResponse,
  Overview,
  Resource,
} from '../api/types';
import { useMonitor } from '../hooks/useMonitor';

const adapterState = {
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

export const adapterMock = {
  state: adapterState,
  reset: (): void => {
    adapterState.mounts = 0;
    adapterState.snapshot = null;
    adapterState.snapshots = [];
    adapterState.applyCalls = [];
    adapterState.viewportCalls = [];
    adapterState.animatedViewportCalls = [];
    adapterState.centerCalls = [];
    adapterState.viewport = { x: 0, y: 0, zoom: 1 };
    adapterState.viewportListener = null;
  },
  create: vi.fn(() => {
    adapterState.mounts += 1;
    return {
      id: `core-${adapterState.mounts}`,
      on: vi.fn(),
      off: vi.fn(),
      destroy: vi.fn(),
    };
  }),
  apply: vi.fn(
    (_core: unknown, snapshot: unknown, options: unknown): void => {
      adapterState.snapshot = snapshot;
      adapterState.snapshots.push(snapshot);
      adapterState.applyCalls.push({ snapshot, options });
    },
  ),
  subscribe: vi.fn((_core: unknown, listener: () => void) => {
    adapterState.viewportListener = listener;
    return () => {
      adapterState.viewportListener = null;
    };
  }),
  readViewport: vi.fn(() => adapterState.viewport),
  setViewport: vi.fn((_core: unknown, viewport: unknown): void => {
    adapterState.viewportCalls.push(viewport);
    adapterState.viewport = viewport as { x: number; y: number; zoom: number };
  }),
  animateViewport: vi.fn((_core: unknown, viewport: unknown): void => {
    adapterState.viewportCalls.push(viewport);
    adapterState.animatedViewportCalls.push(viewport);
    adapterState.viewport = viewport as { x: number; y: number; zoom: number };
  }),
  centerNode: vi.fn((_core: unknown, id: string): void => {
    adapterState.centerCalls.push(id);
  }),
  centerPoint: vi.fn(),
  zoom: vi.fn(),
  resize: vi.fn(),
  finish: vi.fn(),
  destroy: vi.fn(),
  moveViewport: (viewport: { x: number; y: number; zoom: number }): void => {
    adapterState.viewport = viewport;
    adapterState.viewportListener?.();
  },
};

export function cytoscapeAdapterModule(): Record<string, unknown> {
  return {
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
  };
}

export const SNAPSHOT_ID = 'snap-20261102';

export function overview(): Overview {
  return {
    observedAt: '2026-11-02T10:00:00.000Z',
    configuration: 'ready',
    snapshotId: SNAPSHOT_ID,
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

export function mockMonitor(): void {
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

export function makeResource(overrides: Partial<Resource> = {}): Resource {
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

export function buildMemberships(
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

export function withMemberships(
  response: Omit<GraphResponse, 'memberships'>,
): GraphResponse {
  return {
    ...response,
    memberships: buildMemberships(response.nodes, response.links),
  };
}

export function makeGraph(
  linkOverrides: Partial<GraphLink> = {},
): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export const relationCases = [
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

export interface TestNode {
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

export interface TestEdge {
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

export interface TestSnapshot {
  layoutKey: string;
  nodes: TestNode[];
  edges: TestEdge[];
}

export function currentSnapshot(): TestSnapshot | null {
  return adapterMock.state.snapshot as TestSnapshot | null;
}

export function lastSnapshot(): TestSnapshot {
  const snapshotValue = currentSnapshot();
  if (!snapshotValue) {
    throw new Error('no graph snapshot applied');
  }
  return snapshotValue;
}

export function makeGrowthGraph(): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeRelationGraph(): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeFocusMembershipGraph(): GraphResponse {
  const focusTag = { id: 'tag-focus', kind: 'tag' as const, title: '焦点标签' };
  const tagA = { id: 'tag-a', kind: 'tag' as const, title: '标签 A' };
  const tagB = { id: 'tag-b', kind: 'tag' as const, title: '标签 B' };
  const first = { id: 'exp-11111111', kind: 'fact' as const, title: '事实甲' };
  const second = { id: 'exp-33333333', kind: 'derived' as const, title: '派生乙' };
  return {
    snapshotId: SNAPSHOT_ID,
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

export function makeSharedTagRelationGraph(): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeAggregatedGraph(): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeCompositeGraph(): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeReverseGraph(): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeLargeGraph(count: number): GraphResponse {
  return withMemberships({
    snapshotId: SNAPSHOT_ID,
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

export function makeSpokeDenseGraph(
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
    snapshotId: SNAPSHOT_ID,
    nodes: [...experiences, ...tags],
    links,
    total: experiences.length + tags.length,
    truncated: false,
  });
}

export function setScrollY(value: number): void {
  Object.defineProperty(window, 'scrollY', {
    configurable: true,
    value,
  });
}

export function renderPage(element: ReactNode): ReturnType<typeof render> {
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

export function makeCommit(index: number): Commit {
  return {
    hash: `hash-${index}`,
    shortHash: `c${String(index).padStart(7, '0')}`,
    parent: index === 1 ? null : `hash-${index - 1}`,
    date: '2026-11-02T09:00:00.000Z',
    subject: `提交 ${index}`,
    files: ['fact.jsonl'],
  };
}

export function makeChange(): Change {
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

export function changesResponse(
  basis: ChangesResponse['basis'] = 'iteration',
  kind: ChangesResponse['items'][number]['kind'] | null = null,
): ChangesResponse {
  return {
    items: [makeChange()],
    total: 1,
    offset: 0,
    limit: 30,
    snapshotId: SNAPSHOT_ID,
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
