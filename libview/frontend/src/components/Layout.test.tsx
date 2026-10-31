import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { Overview } from '../api/types';
import { useMonitor } from '../hooks/useMonitor';
import { AppShell } from './Layout';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

const missing: Overview = {
  observedAt: '2026-10-31T12:00:00Z', configuration: 'missing', snapshotId: null,
  source: { config: '/home/user/.config/openlibr/config.json', state: null, library: null, logs: null },
  issues: [], consistent: true,
  liveness: { status: 'unknown', pid: null, evidence: '暂无配置', lockHeld: null },
  run: null, stages: [], events: [], counts: null, changes: null,
  git: { available: false, head: null, branch: null, dirty: null, error: null },
};

function show(data: Overview): ReturnType<typeof render> {
  vi.mocked(useMonitor).mockReturnValue({
    overview: { data, isError: false, isPending: false, isFetching: false },
    paused: false, visible: true, inFlight: false, sampleIntervalMs: 8000,
    togglePaused: vi.fn(), setPaused: vi.fn(),
    refreshAll: vi.fn(), refreshOverview: vi.fn(),
  } as unknown as ReturnType<typeof useMonitor>);
  return render(<AppShell active="overview"><div>监控内容</div></AppShell>);
}

describe('configuration observations', () => {
  it('shows missing configuration as a normal empty state, not an error or transition', () => {
    const { container } = show(missing);
    expect(screen.getAllByText('暂无 OpenLibr 数据').length).toBeGreaterThan(0);
    expect(screen.getByText(/配置出现后会自动开始观测/)).toBeVisible();
    expect(screen.queryByText('观测提示')).not.toBeInTheDocument();
    expect(screen.queryByText('采样过渡')).not.toBeInTheDocument();
    expect(container.querySelector('.notice--warn')).toBeNull();
    expect(container.querySelector('[role="alert"]')).toBeNull();
  });

  it('keeps invalid configuration errors visible without calling them a sampling transition', () => {
    show({ ...missing, configuration: 'invalid', consistent: false, issues: ['Invalid OpenLibr configuration: damaged JSON'] });
    expect(screen.getByText('观测提示')).toBeVisible();
    expect(screen.getByText(/damaged JSON/)).toBeVisible();
    expect(screen.queryByText('采样过渡')).not.toBeInTheDocument();
    expect(screen.queryByText(/配置出现后会自动开始观测/)).not.toBeInTheDocument();
  });
});
