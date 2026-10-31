import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { snapshotToken } from '../api/queryKeys';
import { MonitorProvider, useMonitor } from './useMonitor';
import { useExpiredSnapshotRetry } from './useExpiredSnapshotRetry';

function mockResponse(status: number, body: string): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => body,
    json: async () => JSON.parse(body) as unknown,
  } as unknown as Response;
}

function overviewPayload(snapshotId: string): string {
  return JSON.stringify({
    observedAt: '2026-10-31T12:00:00.000Z',
    snapshotId,
    source: {
      config: '/tmp/config.json',
      state: null,
      library: null,
      logs: null,
    },
    issues: [],
    consistent: true,
    liveness: {
      status: 'stopped',
      pid: null,
      evidence: 'test',
      lockHeld: false,
    },
    run: null,
    stages: [],
    events: [],
    counts: { facts: 0, derived: 0, tags: 0 },
    changes: null,
    git: {
      available: false,
      head: null,
      branch: null,
      dirty: null,
      error: null,
    },
  });
}

function Probe(): JSX.Element {
  const { overview, refreshOverview } = useMonitor();
  const snapshot = overview.data?.snapshotId ?? null;
  const source = snapshotToken(snapshot);
  const detail = useQuery({
    queryKey: ['probe-graph', source],
    queryFn: () => api.graph({ snapshot }),
    enabled: Boolean(snapshot),
    retry: false,
    refetchOnWindowFocus: false,
  });
  useExpiredSnapshotRetry(detail.error, refreshOverview, source);
  return <div data-testid="probe">{detail.data?.nodes[0]?.title ?? ''}</div>;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('expired snapshot recovery', () => {
  it('refreshes overview and requests the new snapshot once without looping', async () => {
    let overviewCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://127.0.0.1');
      if (url.pathname === '/api/overview') {
        overviewCalls += 1;
        return mockResponse(
          200,
          overviewPayload(overviewCalls === 1 ? 'S1' : 'S2'),
        );
      }
      if (url.pathname === '/api/graph') {
        const snapshot = url.searchParams.get('snapshot');
        if (snapshot === 'S1') {
          return mockResponse(409, '{"error":"snapshot expired"}');
        }
        if (snapshot === 'S2') {
          return mockResponse(
            200,
            JSON.stringify({
              snapshotId: 'S2',
              nodes: [{ id: 'exp-1', kind: 'fact', title: '节点二' }],
              links: [],
              total: 1,
              truncated: false,
            }),
          );
        }
      }
      return mockResponse(404, '{"error":"unexpected request"}');
    });
    vi.stubGlobal('fetch', fetchMock);

    const client = new QueryClient({
      defaultOptions: {
        queries: { retry: false, refetchOnWindowFocus: false },
      },
    });

    render(
      <QueryClientProvider client={client}>
        <MonitorProvider>
          <Probe />
        </MonitorProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('probe')).toHaveTextContent('节点二');
    });
    await new Promise((resolve) => setTimeout(resolve, 30));

    const graphSnapshots = fetchMock.mock.calls
      .map(([input]) => new URL(String(input), 'http://127.0.0.1'))
      .filter((url) => url.pathname === '/api/graph')
      .map((url) => url.searchParams.get('snapshot'));

    expect(graphSnapshots).toEqual(['S1', 'S2']);
    expect(overviewCalls).toBe(2);
    client.clear();
  });
});
