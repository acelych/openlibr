import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { Overview } from '../api/types';
import { useMonitor } from '../hooks/useMonitor';
import type { PageKey } from '../lib/routes';
import { AppShell } from './Layout';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

const pages: PageKey[] = [
  'overview',
  'network',
  'knowledge',
  'changes',
  'git',
  'agent',
  'settings',
];

const missing: Overview = {
  observedAt: '2026-10-31T12:00:00Z', configuration: 'missing', snapshotId: null,
  source: { config: '/home/user/.config/openlibr/config.json', state: null, library: null, logs: null },
  issues: [], consistent: true,
  liveness: { status: 'unknown', pid: null, evidence: '暂无配置', lockHeld: null },
  run: null, stages: [], events: [], counts: null, changes: null,
  git: { available: false, head: null, branch: null, dirty: null, error: null },
};

const running: Overview = {
  ...missing,
  configuration: 'ready',
  snapshotId: 'snapshot-123456',
  source: {
    config: '/home/user/.config/openlibr/config.json',
    state: '/home/user/.config/openlibr/state.json',
    library: '/home/user/.config/openlibr/library',
    logs: '/home/user/.config/openlibr/logs',
  },
  liveness: {
    status: 'running',
    pid: 4321,
    evidence: '状态锁由 PID 4321 持有，启动时间匹配',
    lockHeld: true,
  },
};

const idle: Overview = {
  ...running,
  liveness: {
    status: 'stopped',
    pid: null,
    evidence: 'No run state and no state lock holder',
    lockHeld: false,
  },
};

const actualRun: NonNullable<Overview['run']> = {
  runId: 'run-1',
  operation: 'chat',
  status: 'running',
  activity: 'initialize_experience',
  action: 'prepare_input',
  startedAt: '2026-10-31T11:58:00Z',
  updatedAt: '2026-10-31T12:00:00Z',
  endedAt: null,
  reason: null,
  current: null,
  progress: {},
  checkpointPresent: true,
  historical: false,
};

function show(
  data: Overview | null,
  options: {
    active?: PageKey;
    paused?: boolean;
    isError?: boolean;
    isPending?: boolean;
    isFetching?: boolean;
    error?: Error;
  } = {},
): ReturnType<typeof render> {
  vi.mocked(useMonitor).mockReturnValue({
    overview: {
      data: data ?? undefined,
      isError: options.isError ?? false,
      isPending: options.isPending ?? false,
      isFetching: options.isFetching ?? false,
      error: options.error ?? null,
    },
    paused: options.paused ?? false,
    visible: true,
    inFlight: false,
    sampleIntervalMs: options.paused ? null : 2000,
    togglePaused: vi.fn(),
    setPaused: vi.fn(),
    refreshAll: vi.fn(),
    refreshOverview: vi.fn(),
  } as unknown as ReturnType<typeof useMonitor>);
  return render(
    <AppShell active={options.active ?? 'overview'}>
      <div>工作区内容</div>
    </AppShell>,
  );
}

describe('unified application chrome', () => {
  it('renders the same connection, pause and refresh on every route without diagnostics', () => {
    for (const active of pages) {
      const { container, unmount } = show(running, { active });
      expect(screen.getByLabelText('监控服务已连接')).toBeVisible();
      expect(screen.getByText('当前活性 · 运行中')).toBeVisible();
      expect(screen.getByText('实时')).toBeVisible();
      expect(screen.getByRole('button', { name: '暂停自动轮询' })).toBeVisible();
      expect(screen.getByRole('button', { name: '刷新监控数据' })).toBeVisible();
      expect(screen.queryByText('诊断')).toBeNull();
      expect(container.querySelector('.chrome-diagnostics')).toBeNull();
      expect(container.querySelector('details')).toBeNull();
      unmount();
    }
  });

  it('does not keep a sidebar or a route-specific shell theme', () => {
    for (const active of pages) {
      const { container, unmount } = show(running, { active });
      expect(container.querySelector('.sidebar')).toBeNull();
      expect(container.querySelector('.app-shell--overview')).toBeNull();
      expect(container.querySelector('.nav')).toBeNull();
      unmount();
    }
  });

  it('marks the primary group and the second-level item for the active route', () => {
    show(running, { active: 'network' });
    const primary = screen.getByRole('navigation', { name: '主导航' });
    expect(within(primary).getByRole('link', { name: '运行' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const sub = screen.getByRole('navigation', { name: '运行子导航' });
    expect(
      within(sub).getByRole('link', { name: '进程与连接' }),
    ).toHaveAttribute('aria-current', 'page');
    expect(
      within(sub).getByRole('link', { name: '运行现场' }),
    ).not.toHaveAttribute('aria-current');
  });

  it('switches the primary group for knowledge routes', () => {
    show(running, { active: 'changes' });
    const primary = screen.getByRole('navigation', { name: '主导航' });
    expect(within(primary).getByRole('link', { name: '知识库' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(primary).getByRole('link', { name: '运行' })).not.toHaveAttribute(
      'aria-current',
    );
    const sub = screen.getByRole('navigation', { name: '知识库子导航' });
    expect(within(sub).getByRole('link', { name: '修改' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(sub).getByRole('link', { name: '资源浏览' })).not.toHaveAttribute(
      'aria-current',
    );
  });

  it('splits settings into independent Agent and OpenLibr destinations', () => {
    const first = show(running, { active: 'settings' });
    const primary = screen.getByRole('navigation', { name: '主导航' });
    expect(within(primary).getByRole('link', { name: '设置' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const sub = screen.getByRole('navigation', { name: '设置子导航' });
    expect(within(sub).getByRole('link', { name: 'OpenLibr 配置' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(sub).getByRole('link', { name: 'Agent 配置' })).not.toHaveAttribute(
      'aria-current',
    );
    first.unmount();

    show(running, { active: 'agent' });
    const agentSub = screen.getByRole('navigation', { name: '设置子导航' });
    expect(within(agentSub).getByRole('link', { name: 'Agent 配置' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });
});

describe('configuration observations', () => {
  it('shows normal missing configuration without unknown liveness or error clutter', () => {
    const { container } = show(missing);
    expect(screen.queryByText('暂无 OpenLibr 数据')).not.toBeInTheDocument();
    expect(screen.queryByText('当前活性 · 未知')).not.toBeInTheDocument();
    expect(screen.queryByText('未运行')).not.toBeInTheDocument();
    expect(screen.getByLabelText('监控服务已连接')).toBeVisible();
    expect(container.querySelectorAll('.chip')).toHaveLength(0);
    expect(screen.queryByText('诊断')).toBeNull();
    expect(container.querySelector('.chrome-diagnostics')).toBeNull();
    expect(screen.queryByText('观测问题')).not.toBeInTheDocument();
    expect(screen.queryByText('采样过渡')).not.toBeInTheDocument();
    expect(container.querySelector('.notice--warn')).toBeNull();
    expect(container.querySelector('[role="alert"]')).toBeNull();
  });

  it('keeps missing configuration minimal on every route too', () => {
    for (const active of pages) {
      const { unmount } = show(missing, { active });
      expect(screen.queryByText('未运行')).not.toBeInTheDocument();
      expect(screen.queryByText('暂无 OpenLibr 数据')).not.toBeInTheDocument();
      expect(screen.getByText('已连接')).toBeVisible();
      unmount();
    }
  });

  it('keeps invalid configuration errors visible without calling them idle or a sampling transition', () => {
    show({ ...missing, configuration: 'invalid', consistent: false, issues: ['Invalid OpenLibr configuration: damaged JSON'] });
    expect(screen.getByText('观测问题')).toBeVisible();
    expect(screen.getByText(/damaged JSON/)).toBeVisible();
    expect(screen.getByText('配置无效')).toBeVisible();
    expect(screen.queryByText('未运行')).not.toBeInTheDocument();
    expect(screen.queryByText('采样过渡')).not.toBeInTheDocument();
  });
});

describe('compact live status', () => {
  it('shows current liveness and freshness on every route', () => {
    for (const active of pages) {
      const { unmount } = show(running, { active });
      expect(screen.getByText('当前活性 · 运行中')).toBeVisible();
      expect(screen.getByText('实时')).toBeVisible();
      unmount();
    }
  });

  it('does not expose sampled diagnostics, PID, lock or source paths', () => {
    const { container } = show(running, { active: 'changes' });
    expect(container.querySelector('.topbar__config')).toBeNull();
    expect(container.querySelector('.chrome-diagnostics')).toBeNull();
    expect(container.querySelector('details')).toBeNull();
    expect(screen.queryByText('诊断')).toBeNull();
    expect(
      screen.queryByText('状态锁由 PID 4321 持有，启动时间匹配'),
    ).toBeNull();
    expect(screen.queryByText('4321')).toBeNull();
    expect(
      screen.queryByText('/home/user/.config/openlibr/config.json'),
    ).toBeNull();
    expect(
      screen.queryByText('/home/user/.config/openlibr/library'),
    ).toBeNull();
  });

  it('marks paused snapshots as recent observation on every route', () => {
    for (const active of pages) {
      const { unmount } = show(running, { active, paused: true });
      expect(screen.getByText('最近活性 · 运行中')).toBeVisible();
      expect(screen.getByText(/已暂停 ·/)).toBeVisible();
      expect(screen.queryByText('已暂停自动采样')).not.toBeInTheDocument();
      expect(screen.queryByText('当前活性 · 运行中')).not.toBeInTheDocument();
      unmount();
    }
  });

  it('marks disconnected samples as stale while keeping the last liveness honest', () => {
    const error = new Error('fetch failed');
    show(running, { isError: true, error });
    expect(screen.getByText('上次活性 · 运行中')).toBeVisible();
    expect(screen.getByText(/旧快照 ·/)).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('监控服务断连 · 旧快照');
    expect(screen.getByRole('button', { name: '重新连接' })).toBeVisible();
    expect(screen.queryByText('当前活性 · 运行中')).not.toBeInTheDocument();
  });

  it('shows a transition without adding a permanent explanation banner', () => {
    const { container } = show({ ...running, consistent: false });
    expect(screen.getByText('过渡采样')).toBeVisible();
    expect(screen.queryByText('采样过渡')).not.toBeInTheDocument();
    expect(container.querySelector('.notice--warn')).toBeNull();
  });

  it('does not repeat configuration chrome or readonly-management boilerplate', () => {
    const { container } = show(running);
    expect(screen.queryByText('观测默认只读 · 设置页显式管理配置与知识库')).not.toBeInTheDocument();
    expect(screen.queryByText(/配置出现后会自动开始观测/)).not.toBeInTheDocument();
    expect(container.querySelector('.sidebar__foot')).toBeNull();
    expect(screen.queryAllByText('config.json')).toHaveLength(0);
  });
});

describe('idle and unknown states', () => {
  it('shows one operational idle chip on every route', () => {
    for (const active of pages) {
      const { container, unmount } = show(idle, { active });
      expect(screen.getByText('未运行')).toBeVisible();
      expect(screen.queryByText('当前活性 · 已停止')).not.toBeInTheDocument();
      expect(screen.getByText('实时')).toBeVisible();
      expect(container.querySelectorAll('.chip')).toHaveLength(1);
      unmount();
    }
  });

  it('never reports a read error as idle', () => {
    const error = new Error('fetch failed');
    show(idle, { active: 'changes', isError: true, error });
    expect(screen.queryByText('未运行')).not.toBeInTheDocument();
    expect(screen.getByText('上次活性 · 已停止')).toBeVisible();
    expect(screen.getByText(/旧快照 ·/)).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('监控服务断连 · 旧快照');
  });

  it('does not turn an actual run with unknown liveness into idle', () => {
    const unknownRun: Overview = {
      ...running,
      run: actualRun,
      liveness: {
        status: 'unknown',
        pid: null,
        evidence: 'Lock ownership is not observable',
        lockHeld: null,
      },
    };
    show(unknownRun, { active: 'changes' });
    expect(screen.getByText('当前活性 · 未知')).toBeVisible();
    expect(screen.queryByText('未运行')).not.toBeInTheDocument();
    expect(screen.queryByText('已连接')).not.toBeInTheDocument();
  });
});

describe('toolbar accessibility', () => {
  it('exposes explicit labels for icon-only mobile toolbar controls', () => {
    show(running);
    expect(screen.getByRole('button', { name: '暂停自动轮询' })).toBeVisible();
    expect(screen.getByRole('button', { name: '刷新监控数据' })).toBeVisible();
  });

  it('exposes the continue label while paused', () => {
    show(running, { paused: true });
    expect(screen.getByRole('button', { name: '继续自动轮询' })).toBeVisible();
  });
});
