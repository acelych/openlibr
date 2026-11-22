import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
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
    provider_config: {
      cannbot: {
        gateway: 'https://gateway.example/v1',
        api_key: 'secret',
        models: [
          {
            name: 'DeepSeek-V4',
            reasoning: 'high',
            context_window: 128000,
            max_tokens: 8192,
          },
        ],
      },
    },
    revision: 0,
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
  sourceRevision: 1,
  available: true,
  stale: false,
  discoveredAt: '2026-01-01T00:00:00Z',
  models: ['openai/gpt-5', 'cannbot/GLM-5'],
  entries: [
    {
      selector: 'openai/gpt-5',
      label: 'openai/gpt-5',
      provider: 'openai',
      name: 'gpt-5',
      reasoning: null,
      contextWindow: null,
    },
    {
      selector: 'cannbot/GLM-5',
      label: 'GLM-5',
      provider: 'cannbot',
      name: 'GLM-5',
      reasoning: 'high',
      contextWindow: null,
    },
  ],
  reason: null,
};

function makeView(overrides: Partial<AgentSettingsView> = {}): AgentSettingsView {
  return {
    configPath: '/home/user/.agents/adapter/config.json',
    contextsPath: '/home/user/.agents/adapter/contexts',
    exists: true,
    revision: '1',
    writable: true,
    blockedReason: null,
    values: makeValues(),
    redactedFields: [],
    harness: { name: 'opencode' },
    models,
    contexts: ['ctx-1', 'ctx-2'],
    products: [
      {
        name: 'native',
        description: 'Native harness',
        providerRequired: true,
        providerId: 'native',
      },
      {
        name: 'opencode',
        description: 'OpenCode CLI',
        providerRequired: false,
        providerId: null,
      },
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
          sourceRevision: null,
          available: false,
          stale: true,
          discoveredAt: null,
          models: [],
          entries: [],
          reason: 'The model cache has not been discovered yet',
        },
        contexts: [],
      }),
    );
    const create = vi
      .spyOn(api, 'adminCreateAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-created' }));

    renderPage();
    fireEvent.click(
      await screen.findByRole('button', { name: /^创建 Agent 配置/ }),
    );

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toEqual({});
    expect(await screen.findByText('Agent 配置已创建')).toBeVisible();
  });

  it('shows provider cards and their models from the Agent boundary', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());

    renderPage();

    const advanced = await screen.findByText('高级配置');
    fireEvent.click(advanced);
    expect(
      screen.getByText('/home/user/.agents/adapter/config.json'),
    ).toBeVisible();
    const provider = screen.getByRole('article', { name: 'Provider cannbot' });
    expect(within(provider).getByText('cannbot')).toBeVisible();
    expect(within(provider).getByLabelText(/^Gateway/)).toHaveValue(
      'https://gateway.example/v1',
    );
    const apiKey = within(provider).getByLabelText(/^API Key/);
    expect(apiKey).toHaveValue('secret');
    expect(within(provider).getByLabelText(/^Name/)).toHaveValue(
      'DeepSeek-V4',
    );
    expect(within(provider).getByText(/已配置 3 项/)).toBeVisible();
    const model = within(provider).getByRole('article', {
      name: '模型 DeepSeek-V4',
    });
    const removeProvider = within(provider).getByRole('button', {
      name: /删除 Provider cannbot/,
    });
    const removeModel = within(model).getByRole('button', {
      name: /删除模型 DeepSeek-V4/,
    });
    expect(removeProvider).toHaveAttribute('title', '删除 Provider');
    expect(removeProvider).toHaveTextContent('删除');
    expect(removeModel).toHaveAttribute('title', '删除模型');
    expect(removeModel).toHaveTextContent('删除');
    expect(screen.getByText('openai/gpt-5')).toBeVisible();
    expect(screen.getByText('GLM-5')).toBeVisible();
    expect(screen.getByText('reasoning high')).toBeVisible();
    const settingsLink = screen.getByRole('link', { name: 'OpenLibr 配置' });
    expect(settingsLink).toHaveAttribute('href', '#/settings');
    expect(
      screen.getAllByRole('link', { name: 'OpenLibr 配置' }),
    ).toHaveLength(1);
    expect(screen.getByText(/默认模型在/)).toBeVisible();
  });

  it('adds a provider and a model using the provider_config document shape', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const save = vi
      .spyOn(api, 'adminSaveAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-2' }));

    renderPage();
    fireEvent.click(
      await screen.findByRole('button', { name: /添加 Provider/ }),
    );
    const addCard = screen.getByRole('group', { name: '添加 Provider' });
    fireEvent.change(within(addCard).getByLabelText(/^Name/), {
      target: { value: 'second' },
    });
    fireEvent.change(within(addCard).getByLabelText(/^Gateway/), {
      target: { value: 'https://second.example/v1' },
    });
    fireEvent.change(within(addCard).getByLabelText(/^API Key/), {
      target: { value: 'second-secret' },
    });
    fireEvent.click(within(addCard).getByRole('button', { name: '添加' }));

    const provider = await screen.findByRole('article', {
      name: 'Provider second',
    });
    fireEvent.click(
      within(provider).getByRole('button', { name: /添加 Model/ }),
    );
    fireEvent.change(within(provider).getByLabelText(/^Name/), {
      target: { value: 'GLM-5' },
    });
    fireEvent.click(within(provider).getByText(/可选参数/));
    fireEvent.change(within(provider).getByLabelText(/^Reasoning/), {
      target: { value: 'high' },
    });
    fireEvent.change(within(provider).getByLabelText(/^Context Window/), {
      target: { value: '128000' },
    });
    fireEvent.change(within(provider).getByLabelText(/^Max Tokens/), {
      target: { value: '8192' },
    });

    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存 Agent 配置/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toBe('1');
    expect(save.mock.calls[0][1]).toEqual({
      provider_config: {
        cannbot: {
          gateway: 'https://gateway.example/v1',
          api_key: 'secret',
          models: [
            {
              name: 'DeepSeek-V4',
              reasoning: 'high',
              context_window: 128000,
              max_tokens: 8192,
            },
          ],
        },
        second: {
          gateway: 'https://second.example/v1',
          api_key: 'second-secret',
          models: [
            {
              name: 'GLM-5',
              reasoning: 'high',
              context_window: 128000,
              max_tokens: 8192,
            },
          ],
        },
      },
    });
  });

  it('removes a model from a provider', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const save = vi
      .spyOn(api, 'adminSaveAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-2' }));

    renderPage();
    const provider = await screen.findByRole('article', {
      name: 'Provider cannbot',
    });
    const model = within(provider).getByRole('article', {
      name: '模型 DeepSeek-V4',
    });
    fireEvent.click(
      within(model).getByRole('button', { name: /删除模型/ }),
    );

    expect(within(provider).getByText('暂无模型')).toBeVisible();
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存 Agent 配置/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).toEqual({
      provider_config: {
        cannbot: {
          gateway: 'https://gateway.example/v1',
          api_key: 'secret',
          models: [],
        },
      },
    });
  });

  it('removes a provider from the Agent configuration', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const save = vi
      .spyOn(api, 'adminSaveAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-2' }));

    renderPage();
    const provider = await screen.findByRole('article', {
      name: 'Provider cannbot',
    });
    fireEvent.click(
      within(provider).getByRole('button', { name: /删除 Provider/ }),
    );

    expect(
      screen.queryByRole('article', { name: 'Provider cannbot' }),
    ).toBeNull();
    expect(screen.getByText('暂无 Provider')).toBeVisible();
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存 Agent 配置/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).toEqual({ provider_config: {} });
  });

  it('blocks saving an invalid provider before calling the Agent endpoint', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView());
    const save = vi.spyOn(api, 'adminSaveAgentSettings');

    renderPage();
    const provider = await screen.findByRole('article', {
      name: 'Provider cannbot',
    });
    fireEvent.change(within(provider).getByLabelText(/^API Key/), {
      target: { value: '' },
    });

    expect(await screen.findByText(/API Key 不能为空/)).toBeVisible();
    expect(
      screen.getAllByRole('button', { name: /^保存 Agent 配置/ })[0],
    ).toBeDisabled();
    expect(save).not.toHaveBeenCalled();
  });

  it('requires a Native provider and fixes its provider name to native', async () => {
    const values = makeValues({ provider_config: {} });
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(
      makeView({
        values,
        harness: { name: 'native' },
        models: { ...models, harness: 'native' },
      }),
    );

    renderPage();
    expect(
      (await screen.findAllByText(/native 需要至少一个 Provider/)).length,
    ).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: /添加 Provider/ }));
    const addCard = screen.getByRole('group', { name: '添加 Provider' });
    expect(within(addCard).getByText(/固定名称：native/)).toBeVisible();
    fireEvent.change(within(addCard).getByLabelText(/^Name/), {
      target: { value: 'vendor' },
    });
    fireEvent.change(within(addCard).getByLabelText(/^Gateway/), {
      target: { value: 'https://gateway.example/v1' },
    });
    fireEvent.change(within(addCard).getByLabelText(/^API Key/), {
      target: { value: 'secret' },
    });
    fireEvent.click(within(addCard).getByRole('button', { name: '添加' }));

    expect(
      await screen.findByText(/native 需要名称为 native 的 Provider/),
    ).toBeVisible();
  });

  it('reads the selected harness from the top-level Agent view', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(
      makeView({
        values: makeValues({
          harness: { impl: 'opencode' },
          provider_config: {},
        }),
        harness: { name: 'native' },
        models: { ...models, harness: 'native' },
      }),
    );

    renderPage();
    expect(
      (await screen.findAllByText(/native 需要至少一个 Provider/)).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByText(/opencode 需要/)).toBeNull();
  });

  it('creates an Agent configuration with providers through the explicit Agent endpoint', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(
      makeView({
        exists: false,
        revision: null,
        values: null,
        redactedFields: [],
        harness: null,
        models: {
          harness: null,
          sourceRevision: null,
          available: false,
          stale: true,
          discoveredAt: null,
          models: [],
          entries: [],
          reason: 'The model cache has not been discovered yet',
        },
        contexts: [],
      }),
    );
    const create = vi
      .spyOn(api, 'adminCreateAgentSettings')
      .mockResolvedValue(makeView({ revision: 'agent-rev-created' }));

    renderPage();
    fireEvent.click(
      await screen.findByRole('button', { name: /添加 Provider/ }),
    );
    const addCard = screen.getByRole('group', { name: '添加 Provider' });
    fireEvent.change(within(addCard).getByLabelText(/^Name/), {
      target: { value: 'cannbot' },
    });
    fireEvent.change(within(addCard).getByLabelText(/^Gateway/), {
      target: { value: 'https://gateway.example/v1' },
    });
    fireEvent.change(within(addCard).getByLabelText(/^API Key/), {
      target: { value: 'secret' },
    });
    fireEvent.click(within(addCard).getByRole('button', { name: '添加' }));
    fireEvent.click(
      screen.getByRole('button', { name: /^创建 Agent 配置/ }),
    );

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][0]).toEqual({
      provider_config: {
        cannbot: {
          gateway: 'https://gateway.example/v1',
          api_key: 'secret',
          models: [],
        },
      },
    });
    expect(create.mock.calls[0][0]).not.toHaveProperty('harness');
    expect(await screen.findByText('Agent 配置已创建')).toBeVisible();
  });

  it('applies the selected harness provider rules when creating', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(
      makeView({
        exists: false,
        revision: null,
        values: null,
        redactedFields: [],
        harness: { name: 'native' },
        models: {
          harness: null,
          sourceRevision: null,
          available: false,
          stale: true,
          discoveredAt: null,
          models: [],
          entries: [],
          reason: 'The model cache has not been discovered yet',
        },
        contexts: [],
      }),
    );

    renderPage();
    expect(
      await screen.findByText(/native 需要至少一个 Provider/),
    ).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /添加 Provider/ }));
    const addCard = screen.getByRole('group', { name: '添加 Provider' });
    expect(within(addCard).getByText(/固定名称：native/)).toBeVisible();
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
    expect(await screen.findByText('已失效')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /刷新模型/ }));

    await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('模型缓存已刷新')).toBeVisible();
  });

  it('does not show historical entries from a different revision', async () => {
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeView({ revision: '2' }));
    renderPage();
    expect(await screen.findByText('无匹配候选')).toBeVisible();
    expect(screen.queryByText('GLM-5')).toBeNull();
    expect(screen.getByText(/实际运行环境和模型可用性尚未验证/)).toBeVisible();
  });
});
