import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  api,
  buildQuery,
  isExpiredSnapshotError,
} from './client';

function mockResponse(
  status: number,
  body: string,
): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => body,
    json: async () => JSON.parse(body) as unknown,
  } as unknown as Response;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('buildQuery', () => {
  it('omits null and empty values and encodes ids', () => {
    expect(buildQuery({ snapshot: 'snap 1', offset: 0, empty: '' })).toBe(
      '?snapshot=snap+1&offset=0',
    );
    expect(buildQuery(undefined)).toBe('');
  });
});

describe('api errors', () => {
  it('surfaces backend error text and keeps 409 distinguishable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        mockResponse(409, '{"error":"snapshot expired"}'),
      ),
    );

    await expect(api.resource('exp-1', { snapshot: 's1' })).rejects.toMatchObject({
      status: 409,
      message: 'snapshot expired',
    });

    try {
      await api.resource('exp-1', { snapshot: 's1' });
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect(isExpiredSnapshotError(error)).toBe(true);
    }
  });

  it('maps fetch failure to a connection ApiError, not a fake empty result', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockRejectedValue(new TypeError('Failed to fetch')),
    );

    await expect(api.overview()).rejects.toMatchObject({
      status: 0,
      message: expect.stringContaining('无法连接 LibView 监控服务'),
    });
  });

  it('encodes resource ids in the request path', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(mockResponse(200, '{"snapshotId":"s1","resource":{}}'));
    vi.stubGlobal('fetch', fetchMock);

    await api.resource('exp/a b', { snapshot: 's 1' });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/resources/exp%2Fa%20b?snapshot=s+1',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('sends snapshot to changes, graph and resources, and never mixes it with version', async () => {
    const fetchMock = vi.fn().mockResolvedValue(mockResponse(200, '{}'));
    vi.stubGlobal('fetch', fetchMock);

    const paramsOf = (call: number): URLSearchParams => {
      const input = fetchMock.mock.calls[call][0] as string;
      return new URL(input, 'http://127.0.0.1').searchParams;
    };

    await api.changes({ snapshot: 'snap-1', basis: 'iteration' });
    expect(paramsOf(0).get('snapshot')).toBe('snap-1');

    await api.graph({
      snapshot: 'snap-1',
      version: null,
      focus: null,
      offset: 0,
      limit: 100,
    });
    expect(paramsOf(1).get('snapshot')).toBe('snap-1');
    expect(paramsOf(1).has('version')).toBe(false);

    await api.graph({ snapshot: null, version: 'commit-1' });
    expect(paramsOf(2).get('version')).toBe('commit-1');
    expect(paramsOf(2).has('snapshot')).toBe(false);

    await api.resource('exp-1', { snapshot: 'snap-1', version: null });
    expect(paramsOf(3).get('snapshot')).toBe('snap-1');
    expect(paramsOf(3).has('version')).toBe(false);

    await api.resource('exp-1', { snapshot: null, version: 'commit-1' });
    expect(paramsOf(4).get('version')).toBe('commit-1');
    expect(paramsOf(4).has('snapshot')).toBe(false);
  });
});
