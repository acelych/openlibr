import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { ResourceResponse } from '../api/types';
import { KnowledgePage } from './KnowledgePage';
import {
  SNAPSHOT_ID,
  adapterMock,
  lastSnapshot,
  makeAggregatedGraph,
  makeCompositeGraph,
  makeFocusMembershipGraph,
  makeGraph,
  makeGrowthGraph,
  makeLargeGraph,
  makeRelationGraph,
  makeResource,
  makeSharedTagRelationGraph,
  makeSpokeDenseGraph,
  mockMonitor,
  relationCases,
  renderPage,
  setScrollY,
} from '../test/libraryTestHarness';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

vi.mock('../lib/cytoscapeAdapter', async () => {
  const { cytoscapeAdapterModule } = await import('../test/libraryTestHarness');
  return cytoscapeAdapterModule();
});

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
    snapshotId: SNAPSHOT_ID,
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

  it('aggregates experiences with identical tag sets', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeAggregatedGraph());
    vi.mocked(api.resource).mockImplementation(async (id) => ({
      snapshotId: SNAPSHOT_ID,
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

  it('shows both reasons for a composite hyperedge', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeCompositeGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(
      await within(graph).findByRole('button', { name: '节点 超边 · 2 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(within(inspector).getByText('依赖甲')).toBeVisible();
    expect(within(inspector).getByText('依赖乙')).toBeVisible();
  });

  it('shows every shared relation reason when a tag carries mixed relations', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeSharedTagRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(
      await within(graph).findByRole('button', { name: '节点 超边 · 1 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    for (const relationCase of relationCases) {
      expect(
        within(inspector).getByText(`${relationCase.relation} 共享关联`),
      ).toBeVisible();
    }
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

    await waitFor(() => expect(adapterMock.resize).toHaveBeenCalled());
    expect(adapterMock.state.viewportCalls).toHaveLength(1);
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

  it('shows each relation label for spokes from one multi-tag hyperedge', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeRelationGraph());

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(
      await within(graph).findByRole('button', { name: '节点 超边 · 1 个经验' }),
    );
    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    for (const relationCase of relationCases) {
      expect(
        within(inspector).getByText(`${relationCase.relation} 关联`),
      ).toBeVisible();
    }
  });

  it('caps aggregated spokes and keeps the selected hyperedge visible', async () => {
    vi.mocked(api.graph).mockResolvedValue(makeSpokeDenseGraph(50, 50));

    renderPage(<KnowledgePage version={null} view="graph" />);

    const graph = await screen.findByRole('region', { name: '资源关系图' });
    expect(await within(graph).findByText('隐藏 850 条关联边')).toBeVisible();

    const hyperedgeButton = within(graph).getAllByRole('button', {
      name: '节点 超边 · 1 个经验',
    })[0];
    fireEvent.click(hyperedgeButton);

    const inspector = await screen.findByRole('region', { name: '关系检查器' });
    expect(
      inspector.querySelector('.knowledge-inspector__summary'),
    ).toHaveTextContent('累计经验 1');
    expect(
      inspector.querySelector('.knowledge-inspector__summary'),
    ).toHaveTextContent('成员标签 49');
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
