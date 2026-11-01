import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { SettingsView } from '../api/types';
import { setValue } from '../lib/admin';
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

function makeView(overrides: Partial<SettingsView> = {}): SettingsView {
  return {
    configPath: '/tmp/openlibr/config.json',
    exists: true,
    revision: 'rev-1',
    values: {
      defaultHarness: 'opencode',
      paths: { library: 'library', opencodeConfig: null },
      logging: { level: 'INFO' },
      environment: {
        common: { OPENAI_API_KEY: null, PLAIN: 'value' },
        opencode: { OPENCODE_DISABLE_PROJECT_CONFIG: 'true' },
      },
      executionEnvironment: {
        mode: 'sandbox',
        backendExecutable: 'bwrap',
        workspaceAccess: 'read-only',
        inheritEnvironment: ['PATH'],
        readOnlyPaths: [],
        writablePaths: [],
        runtimePaths: ['/usr'],
        bindings: [],
        network: true,
        persistSessions: true,
        retainOnFailure: false,
      },
      harnesses: {
        opencode: {
          executable: 'opencode',
          model: null,
          agent: 'openlibr',
          promptMode: 'append',
          permissions: null,
        },
      },
    },
    redactedFields: ['environment.common.OPENAI_API_KEY'],
    harnesses: [{ name: 'opencode', description: 'OpenCode CLI' }],
    library: {
      path: '/tmp/openlibr/library',
      exists: true,
      counts: { facts: 1, derived: 2, tags: 3 },
      git: true,
      checkpointPresent: false,
    },
    writable: true,
    blockedReason: null,
    ...overrides,
  };
}

function renderPage(): ReturnType<typeof render> & {
  client: QueryClient;
} {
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

describe('settings and lifecycle page', () => {
  it('keeps the create action available when the configuration is missing', async () => {
    const missing = makeView({
      exists: false,
      revision: null,
      writable: true,
      blockedReason: null,
      library: {
        path: null,
        exists: false,
        counts: null,
        git: false,
        checkpointPresent: false,
      },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(missing);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: '配置不存在',
    });
    const create = vi
      .spyOn(api, 'adminCreateConfig')
      .mockResolvedValue(makeView({ revision: 'rev-created' }));

    renderPage();

    const button = await screen.findByRole('button', {
      name: /创建默认配置/,
    });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
  });

  it('blocks configuration creation when the server reports it is not writable', async () => {
    const missing = makeView({
      exists: false,
      revision: null,
      writable: false,
      blockedReason: '配置目录不可写',
      library: {
        path: null,
        exists: false,
        counts: null,
        git: false,
        checkpointPresent: false,
      },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(missing);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: '配置不存在',
    });

    renderPage();

    const button = await screen.findByRole('button', {
      name: /创建默认配置/,
    });
    expect(button).toBeDisabled();
    expect(screen.getByText('当前不可创建：配置目录不可写')).toBeVisible();
  });

  it('does not overwrite a redacted value until an explicit replacement is typed', async () => {
    const view = makeView();
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: true,
      models: ['openai/gpt-5'],
      reason: null,
    });
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await screen.findByText('基础配置');
    expect(
      screen.getByText('已配置，保存时保留原值'),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole('button', { name: '替换此变量' }),
    );

    for (const button of screen.getAllByRole('button', {
      name: /保存更改/,
    })) {
      expect(button).toBeDisabled();
    }

    fireEvent.change(
      screen.getByLabelText('common 变量 OPENAI_API_KEY 的值'),
      { target: { value: 'new-secret' } },
    );
    expect(
      screen.getAllByText('（环境变量值已隐藏）').length,
    ).toBeGreaterThan(0);

    const saveButton = screen.getAllByRole('button', {
      name: /保存更改/,
    })[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        environment: {
          common: { OPENAI_API_KEY: 'new-secret' },
        },
      }),
    );
  });

  it('allows an explicit empty-string replacement without exposing the old secret', async () => {
    const view = makeView();
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: '不支持枚举',
    });
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await screen.findByText('基础配置');
    fireEvent.click(
      screen.getByRole('button', { name: '替换此变量' }),
    );
    fireEvent.click(
      screen.getByRole('button', { name: '设为空字符串' }),
    );

    const saveButton = screen.getAllByRole('button', {
      name: /保存更改/,
    })[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        environment: {
          common: { OPENAI_API_KEY: '' },
        },
      }),
    );
  });

  it('keeps local edits when an external revision arrives', async () => {
    const first = makeView();
    const second = makeView({
      revision: 'rev-2',
      values: {
        ...first.values,
        logging: { level: 'DEBUG' },
      },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(first);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });

    const { client } = renderPage();

    await screen.findByText('基础配置');
    const plain = screen.getByLabelText('common 变量 PLAIN 的值');
    fireEvent.change(plain, { target: { value: 'changed-local' } });

    vi.mocked(api.adminSettings).mockResolvedValue(second);
    await client.invalidateQueries({ queryKey: ['adminSettings'] });

    await screen.findByText('检测到外部配置变化');
    expect(
      (screen.getByLabelText('common 变量 PLAIN 的值') as HTMLInputElement)
        .value,
    ).toBe('changed-local');
  });

  it('saves a dotted environment variable name without splitting it', async () => {
    const view = makeView();
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await screen.findByText('基础配置');
    fireEvent.change(screen.getByLabelText('common 新变量名'), {
      target: { value: 'foo.bar' },
    });
    fireEvent.change(screen.getByLabelText('common 新变量值'), {
      target: { value: 'complete-key' },
    });
    fireEvent.click(
      screen.getAllByRole('button', { name: '添加变量' })[0],
    );

    expect(
      screen.getByLabelText('common 变量 foo.bar 的值'),
    ).toHaveValue('complete-key');

    const saveButton = screen.getAllByRole('button', {
      name: /保存更改/,
    })[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        environment: {
          common: { 'foo.bar': 'complete-key' },
        },
      }),
    );
  });

  it('offers initialization for an existing empty directory that has no knowledge files or Git', async () => {
    const view = makeView({
      library: {
        path: '/tmp/openlibr/empty-library',
        exists: false,
        counts: null,
        git: false,
        checkpointPresent: false,
      },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });

    renderPage();

    const init = await screen.findByRole('button', {
      name: '初始化空库',
    });
    expect(init).toBeEnabled();
  });

  it('syncs a clean JSON editor when an external snapshot replaces settings', async () => {
    const first = makeView();
    const second = makeView({
      revision: 'rev-2',
      values: setValue(
        first.values,
        'harnesses.opencode.permissions',
        { allow: ['read'] },
      ),
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(first);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });

    const { client } = renderPage();

    await screen.findByText('基础配置');
    const editor = screen.getByLabelText(
      /permissions（JSON/,
    ) as HTMLTextAreaElement;
    expect(editor.value).toBe('null');

    vi.mocked(api.adminSettings).mockResolvedValue(second);
    await client.invalidateQueries({ queryKey: ['adminSettings'] });

    await waitFor(() => expect(editor.value).toContain('"allow"'));
  });

  it('keeps invalid JSON input when a clean external snapshot arrives', async () => {
    const first = makeView();
    const second = makeView({
      revision: 'rev-2',
      values: setValue(
        first.values,
        'harnesses.opencode.permissions',
        { allow: ['read'] },
      ),
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(first);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });

    const { client } = renderPage();

    await screen.findByText('基础配置');
    const editor = screen.getByLabelText(
      /permissions（JSON/,
    ) as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: '{' } });
    expect(screen.getByText('JSON 格式无效。')).toBeVisible();

    vi.mocked(api.adminSettings).mockResolvedValue(second);
    await client.invalidateQueries({ queryKey: ['adminSettings'] });
    await waitFor(() =>
      expect(screen.getAllByText('rev-2').length).toBeGreaterThan(0),
    );

    expect(editor.value).toBe('{');
    expect(screen.getByText('JSON 格式无效。')).toBeVisible();
  });

  it('disables editing and other writes while a save mutation is pending', async () => {
    const view = makeView();
    let resolveSave: (value: SettingsView) => void = () => undefined;
    const pendingSave = new Promise<SettingsView>((resolve) => {
      resolveSave = resolve;
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });
    vi.spyOn(api, 'adminSaveSettings').mockReturnValue(pendingSave);

    renderPage();

    await screen.findByText('基础配置');
    const plain = screen.getByLabelText('common 变量 PLAIN 的值');
    fireEvent.change(plain, { target: { value: 'changed-local' } });

    const saveButton = screen.getAllByRole('button', {
      name: /保存更改/,
    })[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() => expect(plain).toBeDisabled());
    for (const button of screen.getAllByRole('button', {
      name: /保存更改/,
    })) {
      expect(button).toBeDisabled();
    }
    expect(screen.getByText('管理操作进行中')).toBeVisible();

    resolveSave(makeView({ revision: 'rev-2' }));
    await screen.findByText('配置已保存');
    expect(
      screen.getByLabelText('common 变量 PLAIN 的值'),
    ).not.toBeDisabled();
  });

  it('blocks library reset when JSON is invalid even though the draft is clean', async () => {
    const view = makeView();
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });

    renderPage();

    await screen.findByText('危险重置：删除旧知识库并重新初始化');
    fireEvent.change(
      screen.getByLabelText('输入上述完整路径以确认删除并重新初始化'),
      { target: { value: '/tmp/openlibr/library' } },
    );
    const reset = screen.getByRole('button', {
      name: /删除并重新初始化知识库/,
    });
    expect(reset).toBeEnabled();

    fireEvent.change(screen.getByLabelText(/permissions（JSON/), {
      target: { value: '{' },
    });
    expect(screen.getByText('JSON 格式无效。')).toBeVisible();
    await waitFor(() => expect(reset).toBeDisabled());
    expect(
      screen.getByText(/请先修正 JSON 错误/),
    ).toBeVisible();
  });

  it('requires the complete library path before enabling the dangerous reset', async () => {
    const view = makeView();
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    vi.spyOn(api, 'adminModels').mockResolvedValue({
      harness: 'opencode',
      available: false,
      models: [],
      reason: null,
    });

    renderPage();

    await screen.findByText('危险重置：删除旧知识库并重新初始化');
    const confirmation = screen.getByLabelText(
      '输入上述完整路径以确认删除并重新初始化',
    );
    const reset = screen.getByRole('button', {
      name: /删除并重新初始化知识库/,
    });
    expect(reset).toBeDisabled();

    fireEvent.change(confirmation, {
      target: { value: '/tmp/openlibr' },
    });
    expect(reset).toBeDisabled();

    fireEvent.change(confirmation, {
      target: { value: '/tmp/openlibr/library' },
    });
    expect(reset).toBeEnabled();
  });
});
