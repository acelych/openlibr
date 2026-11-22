import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../api/client';
import type {
  AdminChecks,
  AdminModels,
  AdminSettingsValues,
  AgentSettingsView,
  SettingsView,
} from '../api/types';
import { SettingsPage } from './SettingsPage';

vi.mock('../hooks/useMonitor', () => ({
  useMonitor: () => ({
    overview: {
      data: {
        liveness: { status: 'stopped' },
      },
    },
  }),
}));

function makeValues(
  overrides: Partial<AdminSettingsValues> = {},
): AdminSettingsValues {
  return {
    harness: 'opencode',
    model: null,
    paths: {
      library: 'library',
      workspace: null,
      alwaysOn: null,
      temporary: 'tmp',
      artifacts: 'artifacts',
      logs: 'logs',
      state: 'state.json',
    },
    logging: { level: 'INFO' },
    ...overrides,
  };
}

function makeView(overrides: Partial<SettingsView> = {}): SettingsView {
  return {
    configPath: '/tmp/openlibr/config.json',
    exists: true,
    revision: 'rev-1',
    values: makeValues(),
    redactedFields: [],
    library: {
      path: '/tmp/openlibr/library',
      exists: true,
      counts: { facts: 1, derived: 2, tags: 3 },
      git: true,
      checkpointPresent: false,
      writable: true,
      blockedReason: null,
    },
    writable: true,
    blockedReason: null,
    editableFields: ['harness', 'model', 'paths', 'logging'],
    ...overrides,
  };
}

const checks: AdminChecks = {
  checks: [
    { name: 'python', status: 'ready', detail: 'Python 3.11' },
    { name: 'git', status: 'ready', detail: 'git version 2.43' },
    { name: 'path.config', status: 'ready', detail: 'config directory' },
    { name: 'path.library', status: 'ready', detail: 'library directory' },
    { name: 'path.state', status: 'ready', detail: 'state file' },
    { name: 'path.logs', status: 'ready', detail: 'logs directory' },
    { name: 'path.temporary', status: 'ready', detail: 'temporary directory' },
    { name: 'path.artifacts', status: 'ready', detail: 'artifacts directory' },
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

function makeAgentView(
  overrides: Partial<AgentSettingsView> = {},
): AgentSettingsView {
  return {
    configPath: '/home/user/.agents/adapter/config.json',
    contextsPath: '/home/user/.agents/adapter/contexts',
    exists: true,
    revision: 'agent-rev-1',
    writable: true,
    blockedReason: null,
    values: { provider_config: {} },
    redactedFields: [],
    harness: { name: 'opencode' },
    models,
    contexts: [],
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
      <SettingsPage />
    </QueryClientProvider>,
  );
  return { ...result, client };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('OpenLibr configuration page', () => {
  it('allows model and harness repair with a retained checkpoint', async () => {
    const view = makeView({
      editableFields: ['harness', 'model'],
      library: { ...makeView().library, checkpointPresent: true, writable: false, blockedReason: '保留 checkpoint' },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(view);
    renderPage();
    const harness = await screen.findByLabelText(/^Harness/);
    await screen.findByRole('option', { name: 'native' });
    expect(harness).toBeEnabled();
    expect(screen.getByLabelText(/^默认 model/)).toBeEnabled();
    expect(screen.getByLabelText(/^历史发现候选/)).toBeEnabled();
    expect(screen.getByLabelText(/^日志等级/)).toBeDisabled();
    expect(screen.getByLabelText(/^知识库路径/)).toBeDisabled();
    expect(screen.getByText('保留 checkpoint')).toBeVisible();
    fireEvent.change(harness, { target: { value: 'native' } });
    fireEvent.change(screen.getByLabelText(/^默认 model/), { target: { value: 'native/manual' } });
    fireEvent.click(screen.getAllByRole('button', { name: /^保存更改/ })[0]);
    await waitFor(() => expect(save).toHaveBeenCalledWith('rev-1', { harness: 'native', model: 'native/manual' }));
  });

  it('retains mixed drafts when permissions change and requires explicit removal', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(makeView());
    const { client } = renderPage();
    fireEvent.change(await screen.findByLabelText(/^日志等级/), { target: { value: 'DEBUG' } });
    fireEvent.change(screen.getByLabelText(/^默认 model/), { target: { value: 'custom/model' } });
    client.setQueryData(['adminSettings'], makeView({ editableFields: ['harness', 'model'] }));
    expect(await screen.findByText(/当前不能保存：logging/)).toBeVisible();
    expect(screen.getByLabelText(/^日志等级/)).toHaveValue('DEBUG');
    expect(screen.getAllByRole('button', { name: /^保存更改/ })[0]).toBeDisabled();
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '移除受限字段的修改' }));
    expect(screen.getByLabelText(/^日志等级/)).toHaveValue('INFO');
    fireEvent.click(screen.getAllByRole('button', { name: /^保存更改/ })[0]);
    await waitFor(() => expect(save).toHaveBeenCalledWith('rev-1', { model: 'custom/model' }));
  });

  it('keeps the draft after a PUT conflict and refreshes restrictions without discarding it', async () => {
    const get = vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const save = vi.spyOn(api, 'adminSaveSettings').mockRejectedValue(new ApiError(409, '运行状态已变化'));
    renderPage();
    fireEvent.change(await screen.findByLabelText(/^日志等级/), { target: { value: 'DEBUG' } });
    fireEvent.click(screen.getAllByRole('button', { name: /^保存更改/ })[0]);
    expect(await screen.findByText('运行状态已变化')).toBeVisible();
    get.mockResolvedValue(makeView({ editableFields: ['harness', 'model'] }));
    fireEvent.click(screen.getByRole('button', { name: '刷新状态并保留草稿' }));
    expect(await screen.findByText(/当前不能保存：logging/)).toBeVisible();
    expect(screen.getByLabelText(/^日志等级/)).toHaveValue('DEBUG');
    expect(save).toHaveBeenCalledTimes(1);
  });
  it('creates the default business configuration only after explicit action', async () => {
    const missing = makeView({
      exists: false,
      revision: null,
      values: makeValues({
        paths: {
          library: null,
          workspace: null,
          alwaysOn: null,
          temporary: 'tmp',
          artifacts: 'artifacts',
          logs: 'logs',
          state: 'state.json',
        },
      }),
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(missing);
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const create = vi.spyOn(api, 'adminCreateConfig').mockResolvedValue({
      ...makeView(),
      revision: 'rev-created',
    });

    renderPage();
    const button = await screen.findByRole('button', { name: /创建默认配置/ });
    fireEvent.click(button);
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('默认配置已创建')).toBeVisible();
  });

  it('shows every application check returned by the OpenLibr checks endpoint', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());

    renderPage();

    for (const name of [
      'python',
      'git',
      'path.config',
      'path.library',
      'path.state',
      'path.logs',
      'path.temporary',
      'path.artifacts',
    ]) {
      expect(await screen.findByText(name)).toBeVisible();
    }
    expect(
      screen.getByText(/检查 Python、Git 与 OpenLibr 配置/),
    ).toHaveClass('form-hint');
  });

  it('keeps the config path and revision in the collapsed advanced section', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());

    renderPage();

    const configPath = await screen.findByText('/tmp/openlibr/config.json');
    const details = configPath.closest('details');
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute('open');
    expect(
      within(details as HTMLElement).getByText('配置文件'),
    ).toBeInTheDocument();
    expect(
      within(details as HTMLElement).getByText('rev-1'),
    ).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Harness/)).toHaveLength(1);
    expect(screen.getAllByLabelText(/^默认 model/)).toHaveLength(1);
  });

  it('saves the default model selection as OpenLibr configuration only', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const saved = makeView({
      revision: 'rev-2',
      values: makeValues({ model: 'openai/gpt-5' }),
    });
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(saved);

    renderPage();
    expect(await screen.findByText(/手工输入模型 selector/)).toBeVisible();
    expect(screen.queryByText(/adapter 契约/)).toBeNull();
    expect(screen.queryByText(/reasoning 仅展示/)).toBeNull();
    const select = await screen.findByLabelText(/^默认 model/);
    fireEvent.change(select, { target: { value: 'openai/gpt-5' } });
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存更改/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toBe('rev-1');
    expect(save.mock.calls[0][1]).toEqual({ model: 'openai/gpt-5' });
    expect(save.mock.calls[0][1]).not.toHaveProperty('harness');
    expect(save.mock.calls[0][1]).not.toHaveProperty('environment');
    expect(save.mock.calls[0][1]).not.toHaveProperty('exec');
  });

  it('saves the model selector while displaying the adapter label', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const saved = makeView({
      revision: 'rev-2',
      values: makeValues({ model: 'cannbot/GLM-5' }),
    });
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(saved);

    renderPage();
    const select = await screen.findByLabelText(/^历史发现候选/);
    const option = await within(select).findByRole('option', { name: 'GLM-5' });
    expect(option).toHaveValue('cannbot/GLM-5');
    fireEvent.change(select, { target: { value: 'cannbot/GLM-5' } });
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存更改/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).toEqual({ model: 'cannbot/GLM-5' });
  });

  it('lists harness options from the Agent adapter products', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(
      makeView({ values: makeValues({ harness: 'opencode' }) }),
    );
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());

    renderPage();
    const select = await screen.findByLabelText(/^Harness/);
    await waitFor(() => {
      expect(within(select).getByRole('option', { name: 'native' })).toBeVisible();
    });
    expect(within(select).getByRole('option', { name: 'opencode' })).toBeVisible();
    expect(within(select).getAllByRole('option')).toHaveLength(2);
  });

  it('saves a harness update in the OpenLibr settings patch', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(
      makeView({ values: makeValues({ harness: 'opencode' }) }),
    );
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const saved = makeView({
      revision: 'rev-2',
      values: makeValues({ harness: 'native' }),
    });
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(saved);

    renderPage();
    const select = await screen.findByLabelText(/^Harness/);
    await waitFor(() => {
      expect(within(select).getByRole('option', { name: 'native' })).toBeVisible();
    });
    fireEvent.change(select, { target: { value: 'native' } });
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存更改/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toBe('rev-1');
    expect(save.mock.calls[0][1]).toEqual({ harness: 'native' });
    expect(save.mock.calls[0][1]).not.toHaveProperty('model');
    expect(save.mock.calls[0][1]).not.toHaveProperty('environment');
  });

  it.each([
    { available: false, stale: false, sourceRevision: null, reason: '缓存损坏' },
    { available: false, stale: true, sourceRevision: 1, reason: '缓存已过期' },
    { available: true, stale: false, sourceRevision: null, reason: '来源未知' },
  ])('allows a manual model when the cache has no valid source: $reason', async (cache) => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue({ ...models, ...cache });
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(makeView({ values: makeValues({ model: 'custom/model' }) }));
    renderPage();
    expect(await screen.findByText(cache.reason)).toBeVisible();
    expect(screen.queryByLabelText(/^历史发现候选/)).toBeNull();
    fireEvent.change(screen.getByLabelText(/^默认 model/), { target: { value: 'custom/model' } });
    fireEvent.click(screen.getAllByRole('button', { name: /^保存更改/ })[0]);
    await waitFor(() => expect(save).toHaveBeenCalledWith('rev-1', { model: 'custom/model' }));
    expect(await screen.findByText(/模型在实际运行环境中尚未验证/)).toBeVisible();
  });

  it('retains the model on harness change, hides old candidates, and shows the static validation error', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView({ values: makeValues({ model: 'openai/gpt-5' }) }));
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const save = vi.spyOn(api, 'adminSaveSettings').mockRejectedValue(new ApiError(422, '模型与所选 harness 不兼容'));
    renderPage();
    const harness = await screen.findByLabelText(/^Harness/);
    await screen.findByLabelText(/^历史发现候选/);
    fireEvent.change(harness, { target: { value: 'native' } });
    expect(screen.queryByLabelText(/^历史发现候选/)).toBeNull();
    expect(screen.getByLabelText(/^默认 model/)).toHaveValue('openai/gpt-5');
    fireEvent.click(screen.getAllByRole('button', { name: /^保存更改/ })[0]);
    await waitFor(() => expect(save).toHaveBeenCalledWith('rev-1', { harness: 'native' }));
    expect(await screen.findByText('模型与所选 harness 不兼容')).toBeVisible();
    fireEvent.change(screen.getByLabelText(/^默认 model/), { target: { value: '' } });
    fireEvent.click(screen.getAllByRole('button', { name: /^保存更改/ })[0]);
    await waitFor(() => expect(save).toHaveBeenLastCalledWith('rev-1', { harness: 'native', model: null }));
  });

  it('shows model-cache failure as a pointer to the Agent area without faking options', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockRejectedValue(
      new ApiError(409, 'The Agent model cache is stale; refresh it before selecting a model'),
    );
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());

    renderPage();
    expect(
      await screen.findByText('Agent 模型缓存不可用', {}, { timeout: 3000 }),
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Agent 配置' })).toHaveAttribute(
      'href',
      '#/agent',
    );
    expect(screen.queryByRole('option', { name: 'openai/gpt-5' })).toBeNull();
  });

  it('rejects a description that would write Agent fields through the OpenLibr patch', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    vi.spyOn(api, 'adminAgentSettings').mockResolvedValue(makeAgentView());
    const save = vi.spyOn(api, 'adminSaveSettings').mockRejectedValue(
      new ApiError(400, 'Unsupported configuration fields'),
    );

    renderPage();
    fireEvent.change(await screen.findByLabelText(/^日志等级/), {
      target: { value: 'DEBUG' },
    });
    fireEvent.click(
      screen.getAllByRole('button', { name: /^保存更改/ })[0],
    );

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][1]).toEqual({
      logging: { level: 'DEBUG' },
    });
    expect(await screen.findByText('保存失败')).toBeVisible();
  });
});
