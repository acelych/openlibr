import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type {
  AdminChecks,
  AdminJsonObject,
  AdminModels,
  AgentSettingsView,
} from '../api/types';
import { AgentSettingsPage } from './AgentSettingsPage';

function makeValues(
  overrides: Partial<AdminJsonObject> = {},
): AdminJsonObject {
  return {
    schemaVersion: 4,
    paths: {
      workspace: '/tmp/workspace',
      adapter: '/home/user/.agents/adapter',
    },
    environment: { OPENAI_API_KEY: null, PLAIN: 'value' },
    exec: {
      mode: 'sandbox',
      backend_executable: 'bwrap',
      workspace_access: 'read-only',
      network: true,
      persist_sessions: true,
    },
    harness: {
      impl: 'opencode',
      executable: 'opencode',
      gateway: null,
      config_file: null,
      options: { agent: 'openlibr' },
      environment: { OPENCODE_CONFIG: null },
    },
    revision: '0',
    ...overrides,
  };
}

const agentChecks: AdminChecks = {
  checks: [
    {
      name: 'agent.opencode',
      status: 'ready',
      detail: 'opencode settings are valid; no model request was made',
    },
    {
      name: 'agent.models',
      status: 'missing',
      detail: 'The Agent model cache has not been discovered yet',
    },
  ],
};

const models: AdminModels = {
  harness: 'opencode',
  available: true,
  stale: false,
  discoveredAt: '2026-01-01T00:00:00Z',
  models: ['openai/gpt-5', 'cannbot/GLM-5'],
  reason: null,
};

function makeView(overrides: Partial<AgentSettingsView> = {}): AgentSettingsView {
  return {
    configPath: '/home/user/.agents/adapter/config.json',
    contextsPath: '/home/user/.agents/adapter/contexts',
    exists: true,
    revision: 'agent-rev-1',
    writable: true,
    blockedReason: null,
    values: makeValues(),
    redactedFields: [
      'environment.OPENAI_API_KEY',
      'harness.environment.OPENCODE_CONFIG',
    ],
    harness: {
      name: 'opencode',
      executable: 'opencode',
      configFile: null,
      gateway: null,
      options: ['agent'],
      environment: ['OPENCODE_CONFIG'],
    },
    models,
    contexts: ['ctx-1', 'ctx-2'],
    products: [
      { name: 'native', description: 'Native harness' },
      { name: 'opencode', description: 'OpenCode CLI' },
    ],
    ...overrides,
  };
}

function renderPage(): ReturnType<typeof render> & { client: QueryClient } {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const result = render(
    <QueryClientProvider client={client}>
      <AgentSettingsPage />
    </QueryClientProvider>,
  );
  return { ...result, client };
}

beforeEach(() => {
  vi.spyOn(api, 'adminAgentChecks').mockResolvedValue(agentChecks);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Agent configuration page', () => {
  it('shows Agent-owned static checks without calling the OpenLibr checks endpoint', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const openLibrChecks = vi.spyOn(api, 'adminChecks');

    renderPage();

    expect(await screen.findByText('agent.opencode')).toBeVisible();
    expect(
      screen.getByText(/no model request was made/),
    ).toBeVisible();
    expect(screen.getByText('agent.models')).toBeVisible();
    expect(openLibrChecks).not.toHaveBeenCalled();
  });

  it('creates the first Agent configuration through the explicit Agent endpoint', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(
      makeView({
        exists: false,
        revision: null,
        values: null,
        redactedFields: [],
        harness: null,
        models: {
          harness: null,
          available: false,
          stale: true,
          discoveredAt: null,
          models: [],
          reason: 'The model cache has not been discovered yet',
        },
        contexts: [],
      }),
    );
    const create = vi
      .spyOn(api, 'adminCreateAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-created' }));

    renderPage();
    const select = await screen.findByLabelText(/^Harness 实现/);
    fireEvent.change(select, { target: { value: 'opencode' } });
    fireEvent.click(
      await screen.findByRole('button', { name: /^创建 Agent 配置/ }),
    );

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toEqual({
      harness: { impl: 'opencode', options: {} },
    });
    expect(await screen.findByText('Agent 配置已创建')).toBeVisible();
  });

  it('shows Agent config, model cache and contexts from the Agent boundary', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());

    renderPage();

    expect(
      await screen.findByText('/home/user/.agents/adapter/config.json'),
    ).toBeVisible();
    expect(screen.getByText('openai/gpt-5')).toBeVisible();
    expect(screen.getByText('cannbot/GLM-5')).toBeVisible();
    expect(screen.getByText('ctx-1')).toBeVisible();
    expect(screen.getByText('ctx-2')).toBeVisible();
    expect(screen.getAllByText('已脱敏').length).toBeGreaterThan(0);
  });

  it('saves Agent fields to the Agent endpoint without touching OpenLibr settings', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const save = vi
      .spyOn(api, 'adminSaveAgentSettings')
      .mockResolvedValue(makeView({
        revision: 'agent-rev-2',
        values: makeValues({
          harness: {
            ...(makeValues().harness as AdminJsonObject),
            executable: 'opencode-next',
          },
        }),
      }));
    const openLibrSave = vi.spyOn(api, 'adminSaveSettings');

    renderPage();
    fireEvent.change(await screen.findByLabelText(/^可执行程序/), {
      target: { value: 'opencode-next' },
    });
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存 Agent 配置/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toBe('agent-rev-1');
    expect(save.mock.calls[0][1]).toEqual({
      harness: { executable: 'opencode-next' },
    });
    expect(openLibrSave).not.toHaveBeenCalled();
  });

  it('does not resend redacted environment values unless the user replaces them', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const save = vi
      .spyOn(api, 'adminSaveAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-2' }));

    renderPage();
    fireEvent.change(await screen.findByLabelText(/^可执行程序/), {
      target: { value: 'opencode-next' },
    });
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存 Agent 配置/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).not.toHaveProperty('environment');
    expect(save.mock.calls[0][1]).not.toHaveProperty('harness.environment');
  });

  it('refreshes the Agent model cache through the Agent endpoint', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(
      makeView({
        models: {
          ...models,
          stale: true,
          available: true,
          reason: 'The model cache is stale; refresh it before selecting a model',
        },
      }),
    );
    const refresh = vi
      .spyOn(api, 'adminRefreshModels')
      .mockResolvedValue({ ...models, discoveredAt: '2026-02-01T00:00:00Z' });

    renderPage();
    expect(await screen.findByText('已失效，需要刷新')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /刷新模型/ }));

    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('模型缓存已刷新')).toBeVisible();
  });
});
