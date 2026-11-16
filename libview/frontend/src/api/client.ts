import type {
  AdminChecks,
  AdminModels,
  AdminSettingsValues,
  AgentSettingsView,
  ChangeBasis,
  ChangeKind,
  ChangesResponse,
  CommitDetail,
  GraphLayoutGroup,
  GraphLayoutResponse,
  GraphLayoutTag,
  GraphResponse,
  HistoryResponse,
  LibraryMutation,
  NetworkResponse,
  Overview,
  ResourceResponse,
  RunDetail,
  RunsPage,
  SettingsView,
} from './types';

const API_BASE = '/api';

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export type QueryValue = string | number | boolean | null | undefined;
export type QueryParams = { [key: string]: QueryValue };

export function buildQuery(params: QueryParams | undefined): string {
  if (!params) {
    return '';
  }
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') {
      continue;
    }
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

async function readError(response: Response): Promise<string> {
  const fallback = `请求失败（HTTP ${response.status}）`;
  try {
    const text = await response.text();
    if (!text) {
      return fallback;
    }
    try {
      const parsed = JSON.parse(text) as unknown;
      if (
        parsed !== null &&
        typeof parsed === 'object' &&
        'error' in parsed &&
        typeof (parsed as { error: unknown }).error === 'string'
      ) {
        return (parsed as { error: string }).error;
      }
      if (
        parsed !== null &&
        typeof parsed === 'object' &&
        'detail' in parsed &&
        typeof (parsed as { detail: unknown }).detail === 'string'
      ) {
        return (parsed as { detail: string }).detail;
      }
    } catch {
      return text.slice(0, 500);
    }
    return fallback;
  } catch {
    return fallback;
  }
}

async function request<T>(
  path: string,
  init: {
    method: 'GET' | 'POST' | 'PUT';
    params?: QueryParams;
    body?: unknown;
    signal?: AbortSignal;
  },
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (init.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}${buildQuery(init.params)}`, {
      method: init.method,
      headers,
      credentials: 'same-origin',
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: init.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiError(
      0,
      '无法连接 LibView 监控服务。服务可能未启动或浏览器网络不可达。',
    );
  }

  if (!response.ok) {
    throw new ApiError(response.status, await readError(response));
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError(
      response.status,
      'LibView 服务返回了无法解析的 JSON 响应。',
    );
  }
}

export function apiRequest<T>(
  path: string,
  params?: QueryParams,
  signal?: AbortSignal,
): Promise<T> {
  return request<T>(path, { method: 'GET', params, signal });
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export function isExpiredSnapshotError(error: unknown): boolean {
  return isApiError(error) && error.status === 409;
}

export function isNotFoundError(error: unknown): boolean {
  return isApiError(error) && error.status === 404;
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return '未知错误';
}

export const api = {
  overview(signal?: AbortSignal): Promise<Overview> {
    return apiRequest<Overview>('/overview', undefined, signal);
  },

  runs(
    params: { offset?: number; limit?: number },
    signal?: AbortSignal,
  ): Promise<RunsPage> {
    return apiRequest<RunsPage>('/runs', params, signal);
  },

  run(runId: string, signal?: AbortSignal): Promise<RunDetail> {
    return apiRequest<RunDetail>(
      `/runs/${encodeURIComponent(runId)}`,
      undefined,
      signal,
    );
  },

  changes(
    params: {
      snapshot: string;
      basis: ChangeBasis;
      kind?: ChangeKind | null;
      offset?: number;
      limit?: number;
    },
    signal?: AbortSignal,
  ): Promise<ChangesResponse> {
    return apiRequest<ChangesResponse>('/changes', params, signal);
  },

  graph(
    params: {
      snapshot?: string | null;
      version?: string | null;
      focus?: string | null;
      offset?: number;
      limit?: number;
    },
    signal?: AbortSignal,
  ): Promise<GraphResponse> {
    return apiRequest<GraphResponse>('/graph', params, signal);
  },

  layout(
    tags: GraphLayoutTag[],
    groups: GraphLayoutGroup[],
    signal?: AbortSignal,
  ): Promise<GraphLayoutResponse> {
    return request<GraphLayoutResponse>('/layout', {
      method: 'POST',
      body: { tags, groups },
      signal,
    });
  },

  resource(
    resourceId: string,
    params: { snapshot?: string | null; version?: string | null },
    signal?: AbortSignal,
  ): Promise<ResourceResponse> {
    return apiRequest<ResourceResponse>(
      `/resources/${encodeURIComponent(resourceId)}`,
      params,
      signal,
    );
  },

  history(
    params: { offset?: number; limit?: number },
    signal?: AbortSignal,
  ): Promise<HistoryResponse> {
    return apiRequest<HistoryResponse>('/history', params, signal);
  },

  commit(hash: string, signal?: AbortSignal): Promise<CommitDetail> {
    return apiRequest<CommitDetail>(
      `/commits/${encodeURIComponent(hash)}`,
      undefined,
      signal,
    );
  },

  network(signal?: AbortSignal): Promise<NetworkResponse> {
    return apiRequest<NetworkResponse>('/network', undefined, signal);
  },

  adminSettings(signal?: AbortSignal): Promise<SettingsView> {
    return apiRequest<SettingsView>('/admin/settings', undefined, signal);
  },

  adminSaveSettings(
    revision: string,
    patch: AdminSettingsValues,
    signal?: AbortSignal,
  ): Promise<SettingsView> {
    return request<SettingsView>('/admin/settings', {
      method: 'PUT',
      body: { revision, patch },
      signal,
    });
  },

  adminCreateConfig(signal?: AbortSignal): Promise<SettingsView> {
    return request<SettingsView>('/admin/config', {
      method: 'POST',
      body: { revision: null },
      signal,
    });
  },

  adminChecks(signal?: AbortSignal): Promise<AdminChecks> {
    return apiRequest<AdminChecks>('/admin/checks', undefined, signal);
  },

  adminAgentChecks(signal?: AbortSignal): Promise<AdminChecks> {
    return apiRequest<AdminChecks>('/admin/agent/checks', undefined, signal);
  },

  adminModels(signal?: AbortSignal): Promise<AdminModels> {
    return apiRequest<AdminModels>('/admin/models', undefined, signal);
  },

  adminRefreshModels(signal?: AbortSignal): Promise<AdminModels> {
    return request<AdminModels>('/admin/agent/models/refresh', {
      method: 'POST',
      signal,
    });
  },

  adminAgentSettings(signal?: AbortSignal): Promise<AgentSettingsView> {
    return apiRequest<AgentSettingsView>('/admin/agent', undefined, signal);
  },

  adminSaveAgentSettings(
    revision: string,
    patch: AdminSettingsValues,
    signal?: AbortSignal,
  ): Promise<AgentSettingsView> {
    return request<AgentSettingsView>('/admin/agent', {
      method: 'PUT',
      body: { revision, patch },
      signal,
    });
  },

  adminCreateAgentSettings(
    patch: AdminSettingsValues,
    signal?: AbortSignal,
  ): Promise<AgentSettingsView> {
    return request<AgentSettingsView>('/admin/agent', {
      method: 'POST',
      body: patch,
      signal,
    });
  },

  adminInitializeLibrary(
    revision: string,
    signal?: AbortSignal,
  ): Promise<LibraryMutation> {
    return request<LibraryMutation>('/admin/library/initialize', {
      method: 'POST',
      body: { revision },
      signal,
    });
  },

  adminResetLibrary(
    revision: string,
    confirmation: string,
    signal?: AbortSignal,
  ): Promise<LibraryMutation> {
    return request<LibraryMutation>('/admin/library/reset', {
      method: 'POST',
      body: { revision, confirmation },
      signal,
    });
  },
};
