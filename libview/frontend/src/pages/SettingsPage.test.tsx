import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../api/client';
import type {
  AdminChecks,
  AdminModels,
  AdminSettingsValues,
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
    model: null,
    paths: {
      library: 'library',
      workDirectory: null,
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
  available: true,
  stale: false,
  discoveredAt: '2026-01-01T00:00:00Z',
  models: ['openai/gpt-5', 'cannbot/GLM-5'],
  entries: [
    {
      label: 'openai/gpt-5',
      provider: 'openai',
      name: 'gpt-5',
      reasoning: null,
      contextWindow: null,
    },
    {
      label: 'cannbot/GLM-5',
      provider: 'cannbot',
      name: 'GLM-5',
      reasoning: 'high',
      contextWindow: null,
    },
  ],
  reason: null,
};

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
  it('creates the default business configuration only after explicit action', async () => {
    const missing = makeView({
      exists: false,
      revision: null,
      values: makeValues({
        paths: {
          library: null,
          workDirectory: null,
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
  });

  it('saves the default model selection as OpenLibr configuration only', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockResolvedValue(models);
    const saved = makeView({
      revision: 'rev-2',
      values: makeValues({ model: 'openai/gpt-5' }),
    });
    const save = vi.spyOn(api, 'adminSaveSettings').mockResolvedValue(saved);

    renderPage();
    expect(
      await screen.findByText(/模型下拉选项来自 Agent 模型缓存/),
    ).toBeVisible();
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

  it('shows model-cache failure as a pointer to the Agent area without faking options', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue(checks);
    vi.spyOn(api, 'adminModels').mockRejectedValue(
      new ApiError(409, 'The Agent model cache is stale; refresh it before selecting a model'),
    );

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
