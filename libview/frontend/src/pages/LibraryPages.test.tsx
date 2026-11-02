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

vi.mock('@xyflow/react', () => ({
  Background: () => null,
  BackgroundVariant: { Dots: 'dots' },
  Controls: () => null,
  Handle: () => null,
  MarkerType: { ArrowClosed: 'arrowClosed' },
  Position: { Left: 'left', Right: 'right' },
  ReactFlow: ({
    nodes,
    onNodeClick,
    children,
  }: {
    nodes: { id: string; data: { title: string } }[];
    onNodeClick?: (event: unknown, node: unknown) => void;
    children?: ReactNode;
  }) => (
    <div data-testid="react-flow">
      {nodes.map((node) => (
        <button
          key={node.id}
          type="button"
          onClick={() => onNodeClick?.({}, node)}
        >
          节点 {node.data.title}
        </button>
      ))}
      {children}
    </div>
  ),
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

function makeGraph(): GraphResponse {
  return {
    snapshotId: snapshot,
    nodes: [
      { id: 'exp-11111111', kind: 'fact', title: '事实甲' },
      { id: 'tag-22222222', kind: 'tag', title: '工作流' },
    ],
    links: [],
    total: 2,
    truncated: false,
  };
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
  mockMonitor();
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
  it('defaults to the resource list without an empty side panel and keeps search on return', async () => {
    renderPage(<KnowledgePage version={null} />);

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

  it('opens a graph node in the reader, keeps search from setting focus, and focuses one hop explicitly', async () => {
    renderPage(<KnowledgePage version={null} />);

    fireEvent.click(await screen.findByRole('button', { name: '关系图' }));
    const graph = await screen.findByRole('region', { name: '资源关系图' });
    fireEvent.click(within(graph).getByRole('button', { name: '节点 事实甲' }));

    let reader = await screen.findByRole('region', { name: '资源阅读' });
    fireEvent.click(within(reader).getByRole('button', { name: /返回关系图/ }));

    const search = screen.getByLabelText('搜索资源');
    fireEvent.change(search, { target: { value: '事实' } });
    const searchResults = screen
      .getByText(/在已载入的 2 个节点中搜索/)
      .closest('.search-results') as HTMLElement;
    fireEvent.click(within(searchResults).getByRole('button', { name: /事实甲/ }));

    reader = await screen.findByRole('region', { name: '资源阅读' });
    fireEvent.click(within(reader).getByRole('button', { name: /返回关系图/ }));
    expect(screen.queryByText(/一跳邻域/)).toBeNull();
    expect(
      vi.mocked(api.graph).mock.calls.every(
        ([params]) => params.focus === null,
      ),
    ).toBe(true);

    fireEvent.click(
      within(screen.getByRole('region', { name: '资源关系图' })).getByRole(
        'button',
        { name: '节点 事实甲' },
      ),
    );
    reader = await screen.findByRole('region', { name: '资源阅读' });
    fireEvent.click(
      within(reader).getByRole('button', { name: /在关系图中聚焦一跳/ }),
    );

    await waitFor(() =>
      expect(
        vi.mocked(api.graph).mock.calls.some(
          ([params]) => params.focus === 'exp-11111111',
        ),
      ).toBe(true),
    );
    expect(await screen.findByText(/一跳邻域/)).toBeVisible();
  });

  it('opens the reader at the top and restores the list scroll on return', async () => {
    renderPage(<KnowledgePage version={null} />);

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
    const view = renderPage(<KnowledgePage version={null} />);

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
        <KnowledgePage version="hash-1" />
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
        .getByRole('link', { name: /浏览该版本资源/ })
        .getAttribute('href'),
    ).toBe('#/knowledge?version=hash-2');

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
        .getByRole('link', { name: /浏览该版本资源/ })
        .getAttribute('href'),
    ).toBe('#/knowledge?version=hash-45');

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
