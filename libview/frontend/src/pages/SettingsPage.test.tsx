import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type { AdminSettingsValues, SettingsView } from '../api/types';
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
    ...overrides,
  };
}

function makeView(overrides: Partial<SettingsView> = {}): SettingsView {
  return {
    configPath: '/tmp/openlibr/config.json',
    exists: true,
    revision: 'rev-1',
    values: makeValues(),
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

async function waitForExecutionPage(): Promise<void> {
  await screen.findByLabelText(/^执行 harness/);
}

function openApplicationTab(): void {
  fireEvent.click(screen.getByRole('tab', { name: /OpenLibr 应用/ }));
}

function openExecutionTab(): void {
  fireEvent.click(screen.getByRole('tab', { name: /Agent 执行系统/ }));
}

function mockModels(
  modelsByHarness: Record<string, string[]> = { opencode: ['openai/gpt-5'] },
): void {
  vi.spyOn(api, 'adminModels').mockImplementation(async (harness) => {
    const models = modelsByHarness[harness];
    return models
      ? { harness, available: true, models, reason: null }
      : {
          harness,
          available: false,
          models: [],
          reason: '没有可查询的模型',
        };
  });
}

function saveButtons(): HTMLElement[] {
  return screen.getAllByRole('button', { name: /保存更改/ });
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
    mockModels();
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
    mockModels();

    renderPage();

    const button = await screen.findByRole('button', {
      name: /创建默认配置/,
    });
    expect(button).toBeDisabled();
    expect(screen.getByText('当前不可创建：配置目录不可写')).toBeVisible();
  });

  it('separates the agent execution system from the OpenLibr application', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    renderPage();

    await waitForExecutionPage();
    expect(
      screen.getByRole('tab', { name: /Agent 执行系统/ }),
    ).toHaveAttribute('aria-selected', 'true');
    expect(
      document.getElementById('settings-panel-execution'),
    ).not.toHaveAttribute('hidden');
    expect(
      document.getElementById('settings-panel-application'),
    ).toHaveAttribute('hidden');
    expect(screen.getByText('OpenCode 专属设置')).toBeVisible();

    openApplicationTab();

    expect(
      document.getElementById('settings-panel-execution'),
    ).toHaveAttribute('hidden');
    expect(
      document.getElementById('settings-panel-application'),
    ).not.toHaveAttribute('hidden');
    expect(screen.getByText('应用设置')).toBeVisible();
    expect(screen.getByText('知识库管理')).toBeVisible();
  });

  it('lists only registered harnesses and does not apply the OpenCode form to another adapter', async () => {
    const view = makeView({
      values: makeValues({
        harnesses: {
          opencode: {
            executable: 'opencode',
            model: 'openai/gpt-5',
            agent: 'openlibr',
            promptMode: 'append',
            permissions: null,
          },
          fixture: { model: 'fixture/model' },
        },
      }),
      harnesses: [
        { name: 'opencode', description: 'OpenCode CLI' },
        { name: 'fixture', description: 'Fixture adapter' },
      ],
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels({ opencode: ['openai/gpt-5'] });

    renderPage();

    const select = (await screen.findByLabelText(
      /^执行 harness/,
    )) as HTMLSelectElement;
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      'opencode',
      'fixture',
    ]);
    expect(screen.getByText('OpenCode 专属设置')).toBeVisible();
    expect(screen.getByLabelText(/^模型/)).toHaveValue('openai/gpt-5');

    fireEvent.change(select, { target: { value: 'fixture' } });

    await screen.findByText('该 harness 暂无专属设置表单');
    expect(screen.queryByText('OpenCode 专属设置')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^模型/)).not.toBeInTheDocument();
    expect(screen.getByText('fixture 专属')).toBeVisible();

    fireEvent.change(screen.getByLabelText(/^执行 harness/), {
      target: { value: 'opencode' },
    });

    await screen.findByText('OpenCode 专属设置');
    expect(screen.getByLabelText(/^模型/)).toHaveValue('openai/gpt-5');
  });

  it('hides internal harness options, keeps their values out of the patch, and preserves a custom executable', async () => {
    const view = makeView({
      values: makeValues({
        harnesses: {
          opencode: {
            executable: '/opt/custom/opencode',
            model: null,
            agent: 'custom-agent',
            promptMode: 'replace',
            permissions: { allow: ['read'] },
          },
        },
      }),
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    expect(screen.queryByLabelText(/^agent/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^promptMode/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^permissions/)).not.toBeInTheDocument();
    expect(
      screen.getByText('底层 OpenCode 集成覆盖（只读）'),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText('common 变量 PLAIN 的值'), {
      target: { value: 'changed-local' },
    });

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        environment: { common: { PLAIN: 'changed-local' } },
      }),
    );
    const patch = save.mock.calls[0][1];
    expect(patch).not.toHaveProperty('harnesses');
  });

  it('edits paths and bindings with structured controls instead of JSON', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    fireEvent.click(screen.getByRole('button', { name: '新增只读路径' }));
    fireEvent.change(screen.getByLabelText('只读路径 1'), {
      target: { value: '/data/read-only' },
    });

    fireEvent.click(screen.getByRole('button', { name: '新增路径绑定' }));
    fireEvent.change(screen.getByLabelText('源路径'), {
      target: { value: '/data/source' },
    });
    fireEvent.change(screen.getByLabelText('目标位置'), {
      target: { value: 'home' },
    });
    fireEvent.change(screen.getByLabelText('访问模式'), {
      target: { value: 'writable' },
    });

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        executionEnvironment: {
          readOnlyPaths: ['/data/read-only'],
          bindings: [
            { source: '/data/source', target: '${HOME}', writable: true },
          ],
        },
      }),
    );
  });

  it('keeps the native configuration path hidden until a server file is explicitly chosen', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    expect(
      screen.queryByLabelText('服务器配置文件路径'),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/沙箱下使用原生默认模型/),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText(/^服务器配置文件/), {
      target: { value: 'file' },
    });

    fireEvent.change(
      await screen.findByLabelText('服务器配置文件路径'),
      { target: { value: '/etc/opencode/opencode.json' } },
    );

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        paths: { opencodeConfig: '/etc/opencode/opencode.json' },
      }),
    );
  });

  it('does not overwrite a redacted value until an explicit replacement is typed', async () => {
    const view = makeView();
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    expect(screen.getByText('已配置，保存时保留原值')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '替换此变量' }));

    for (const button of saveButtons()) {
      expect(button).toBeDisabled();
    }

    fireEvent.change(
      screen.getByLabelText('common 变量 OPENAI_API_KEY 的值'),
      { target: { value: 'new-secret' } },
    );
    expect(
      screen.getAllByText('（环境变量值已隐藏）').length,
    ).toBeGreaterThan(0);

    const saveButton = saveButtons()[0];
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
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels({ opencode: [] });
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    fireEvent.click(screen.getByRole('button', { name: '替换此变量' }));
    fireEvent.click(screen.getByRole('button', { name: '设为空字符串' }));

    const saveButton = saveButtons()[0];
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
      values: makeValues({ logging: { level: 'DEBUG' } }),
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(first);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    const { client } = renderPage();

    await waitForExecutionPage();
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
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels({ opencode: [] });
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    fireEvent.change(screen.getByLabelText('common 新变量名'), {
      target: { value: 'foo.bar' },
    });
    fireEvent.change(screen.getByLabelText('common 新变量值'), {
      target: { value: 'complete-key' },
    });
    fireEvent.click(screen.getAllByRole('button', { name: '添加变量' })[0]);

    expect(
      screen.getByLabelText('common 变量 foo.bar 的值'),
    ).toHaveValue('complete-key');

    const saveButton = saveButtons()[0];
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

  it('keeps invalid form input and blocks saving and library management', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    renderPage();

    await waitForExecutionPage();
    fireEvent.click(screen.getByRole('button', { name: '新增路径绑定' }));
    fireEvent.change(screen.getByLabelText('源路径'), {
      target: { value: '/data/source' },
    });
    fireEvent.change(screen.getByLabelText('目标位置'), {
      target: { value: 'custom' },
    });

    expect(
      await screen.findByText('路径绑定第 1 项目标路径不能为空。'),
    ).toBeVisible();
    for (const button of saveButtons()) {
      expect(button).toBeDisabled();
    }

    openApplicationTab();
    fireEvent.change(
      screen.getByLabelText('输入上述完整路径以确认删除并重新初始化'),
      { target: { value: '/tmp/openlibr/library' } },
    );
    expect(
      screen.getByRole('button', { name: /删除并重新初始化知识库/ }),
    ).toBeDisabled();
    expect(
      screen.getByText(/请先修正表单中的未完成或无效输入/),
    ).toBeVisible();

    openExecutionTab();
    expect(screen.getByLabelText('源路径')).toHaveValue('/data/source');
    expect(screen.getByLabelText('目标位置')).toHaveValue('custom');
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
    mockModels();

    renderPage();

    await waitForExecutionPage();
    openApplicationTab();
    const init = await screen.findByRole('button', {
      name: '初始化空库',
    });
    expect(init).toBeEnabled();
  });

  it('disables editing and other writes while a save mutation is pending', async () => {
    const view = makeView();
    let resolveSave: (value: SettingsView) => void = () => undefined;
    const pendingSave = new Promise<SettingsView>((resolve) => {
      resolveSave = resolve;
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    vi.spyOn(api, 'adminSaveSettings').mockReturnValue(pendingSave);

    renderPage();

    await waitForExecutionPage();
    const plain = screen.getByLabelText('common 变量 PLAIN 的值');
    fireEvent.change(plain, { target: { value: 'changed-local' } });

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() => expect(plain).toBeDisabled());
    for (const button of saveButtons()) {
      expect(button).toBeDisabled();
    }
    expect(screen.getByText('管理操作进行中')).toBeVisible();

    resolveSave(makeView({ revision: 'rev-2' }));
    await screen.findByText('配置已保存');
    expect(
      screen.getByLabelText('common 变量 PLAIN 的值'),
    ).not.toBeDisabled();
  });

  it('keeps a pending environment variable form across tab switches', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    renderPage();

    await waitForExecutionPage();
    fireEvent.change(screen.getByLabelText('common 新变量名'), {
      target: { value: 'PENDING_NAME' },
    });
    fireEvent.change(screen.getByLabelText('common 新变量值'), {
      target: { value: 'pending-value' },
    });

    openApplicationTab();
    openExecutionTab();

    expect(screen.getByLabelText('common 新变量名')).toHaveValue(
      'PENDING_NAME',
    );
    expect(screen.getByLabelText('common 新变量值')).toHaveValue(
      'pending-value',
    );
  });

  it('keeps an explicit secret replacement across tabs and resets it after a successful save', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue(makeView({ revision: 'rev-2' }));

    renderPage();

    await waitForExecutionPage();
    fireEvent.click(screen.getByRole('button', { name: '替换此变量' }));
    fireEvent.change(
      screen.getByLabelText('common 变量 OPENAI_API_KEY 的值'),
      { target: { value: 'cross-tab-secret' } },
    );

    openApplicationTab();
    openExecutionTab();

    expect(
      screen.getByLabelText('common 变量 OPENAI_API_KEY 的值'),
    ).toHaveValue('cross-tab-secret');

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        environment: {
          common: { OPENAI_API_KEY: 'cross-tab-secret' },
        },
      }),
    );
    await screen.findByText('配置已保存');
    expect(screen.getByText('已配置，保存时保留原值')).toBeVisible();
    expect(
      screen.queryByLabelText('common 变量 OPENAI_API_KEY 的值'),
    ).not.toBeInTheDocument();
  });

  it('treats explicit empty OpenCode choices as incomplete and preserves them across tabs', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    renderPage();

    await waitForExecutionPage();

    fireEvent.change(screen.getByLabelText(/^服务器配置文件/), {
      target: { value: 'file' },
    });
    expect(
      await screen.findByText('服务器配置文件路径不能为空。'),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText(/^OpenCode 程序定位/), {
      target: { value: 'custom' },
    });
    expect(
      screen.getByLabelText('自定义 OpenCode 程序路径'),
    ).toHaveValue('');
    expect(
      screen.getByText('自定义 OpenCode 程序路径不能为空。'),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText(/^模型/), {
      target: { value: '__custom__' },
    });
    expect(screen.getByLabelText('手工模型 ID')).toHaveValue('');
    expect(screen.getByText('手工模型 ID 不能为空。')).toBeVisible();

    for (const button of saveButtons()) {
      expect(button).toBeDisabled();
    }

    openApplicationTab();
    fireEvent.change(
      screen.getByLabelText('输入上述完整路径以确认删除并重新初始化'),
      { target: { value: '/tmp/openlibr/library' } },
    );
    expect(
      screen.getByRole('button', { name: /删除并重新初始化知识库/ }),
    ).toBeDisabled();
    expect(
      screen.getByText(/请先修正表单中的未完成或无效输入/),
    ).toBeVisible();

    openExecutionTab();
    expect(
      screen.getByRole('combobox', { name: /^服务器配置文件/ }),
    ).toHaveValue('file');
    expect(screen.getByLabelText(/^OpenCode 程序定位/)).toHaveValue(
      'custom',
    );
    expect(screen.getByLabelText(/^模型/)).toHaveValue('__custom__');
    expect(
      screen.getByLabelText('自定义 OpenCode 程序路径'),
    ).toHaveValue('');
  });

  it('validates binding targets and directly edited inherited variable rows', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    renderPage();

    await waitForExecutionPage();
    fireEvent.click(screen.getByRole('button', { name: '新增路径绑定' }));
    fireEvent.change(screen.getByLabelText('源路径'), {
      target: { value: '/data/source' },
    });
    fireEvent.change(screen.getByLabelText('目标位置'), {
      target: { value: 'custom' },
    });

    const target = screen.getByLabelText('绑定 1 自定义目标路径');
    fireEvent.change(target, {
      target: { value: '${UNKNOWN}/target' },
    });
    expect(
      await screen.findByText(/且不能包含 \.\./),
    ).toBeVisible();

    fireEvent.change(target, {
      target: { value: '/data/../target' },
    });
    expect(screen.getByText(/且不能包含 \.\./)).toBeVisible();

    fireEvent.change(target, {
      target: { value: '/data/target' },
    });
    await waitFor(() =>
      expect(screen.queryByText(/且不能包含 \.\./)).not.toBeInTheDocument(),
    );

    fireEvent.change(screen.getByLabelText('继承变量 1'), {
      target: { value: '' },
    });
    expect(
      screen.getByText('继承的环境变量第 1 项不能为空。'),
    ).toBeVisible();

    fireEvent.change(screen.getByLabelText('继承变量 1'), {
      target: { value: 'BAD=NAME' },
    });
    expect(
      screen.getByText('继承的环境变量第 1 项不能包含 = 或 NUL。'),
    ).toBeVisible();
    for (const button of saveButtons()) {
      expect(button).toBeDisabled();
    }

    fireEvent.change(screen.getByLabelText('继承变量 1'), {
      target: { value: 'GOOD_NAME' },
    });
    await waitFor(() => expect(saveButtons()[0]).toBeEnabled());
  });

  it('saves execution settings when the library path is not configured and disables library actions', async () => {
    const view = makeView({
      library: {
        path: null,
        exists: false,
        counts: null,
        git: false,
        checkpointPresent: false,
        writable: false,
        blockedReason: '知识库路径尚未配置',
      },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue({ ...view, revision: 'rev-2' });

    renderPage();

    await waitForExecutionPage();
    fireEvent.change(screen.getByLabelText(/^模型/), {
      target: { value: 'openai/gpt-5' },
    });

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        harnesses: { opencode: { model: 'openai/gpt-5' } },
      }),
    );

    openApplicationTab();
    expect(screen.getByText('尚未配置知识库路径')).toBeVisible();
    expect(
      screen.getByRole('button', { name: '初始化空库' }),
    ).toBeDisabled();
    expect(
      screen.getAllByText('库操作不可用').length,
    ).toBeGreaterThan(0);
  });

  it('repairs a bad library path and keeps a new secret edit despite library-specific blocking', async () => {
    const view = makeView({
      writable: true,
      blockedReason: null,
      library: {
        path: '/tmp/openlibr/bad-library',
        exists: true,
        counts: { facts: 0, derived: 0, tags: 0 },
        git: false,
        checkpointPresent: false,
        writable: false,
        blockedReason: '知识库目录包含外来条目',
      },
    });
    vi.spyOn(api, 'adminSettings').mockResolvedValue(view);
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();
    const save = vi
      .spyOn(api, 'adminSaveSettings')
      .mockResolvedValue({ ...view, revision: 'rev-2' });

    renderPage();

    await waitForExecutionPage();
    fireEvent.click(screen.getByRole('button', { name: '替换此变量' }));
    fireEvent.change(
      screen.getByLabelText('common 变量 OPENAI_API_KEY 的值'),
      { target: { value: 'new-secret' } },
    );

    openApplicationTab();
    expect(screen.getByText('知识库目录包含外来条目')).toBeVisible();
    fireEvent.change(screen.getByLabelText(/^知识库路径/), {
      target: { value: '/tmp/openlibr/repaired-library' },
    });

    const saveButton = saveButtons()[0];
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('rev-1', {
        paths: { library: '/tmp/openlibr/repaired-library' },
        environment: {
          common: { OPENAI_API_KEY: 'new-secret' },
        },
      }),
    );
  });

  it('keeps application resource checks in the OpenLibr application panel', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({
      checks: [
        { name: 'python', status: 'ready', detail: 'ok' },
        { name: 'harness.opencode', status: 'ready', detail: 'ok' },
        { name: 'path.config', status: 'ready', detail: 'ok' },
        { name: 'path.library', status: 'ready', detail: 'ok' },
        { name: 'path.logs', status: 'ready', detail: 'ok' },
        { name: 'path.state', status: 'ready', detail: 'ok' },
        { name: 'path.temporary', status: 'ready', detail: 'ok' },
      ],
    });
    mockModels();

    renderPage();

    await waitForExecutionPage();
    const executionPanel = document.getElementById('settings-panel-execution');
    const applicationPanel = document.getElementById(
      'settings-panel-application',
    );
    expect(executionPanel).not.toBeNull();
    expect(applicationPanel).not.toBeNull();

    await waitFor(() =>
      expect(
        within(executionPanel as HTMLElement).getByText('path.config'),
      ).toBeVisible(),
    );
    expect(
      within(executionPanel as HTMLElement).getByText('path.temporary'),
    ).toBeVisible();
    expect(
      within(executionPanel as HTMLElement).queryByText('path.library'),
    ).not.toBeInTheDocument();
    expect(
      within(executionPanel as HTMLElement).queryByText('path.logs'),
    ).not.toBeInTheDocument();
    expect(
      within(executionPanel as HTMLElement).queryByText('path.state'),
    ).not.toBeInTheDocument();

    expect(
      within(applicationPanel as HTMLElement).getByText('应用资源检查'),
    ).toBeInTheDocument();
    expect(
      within(applicationPanel as HTMLElement).getByText('path.library'),
    ).toBeInTheDocument();
    expect(
      within(applicationPanel as HTMLElement).getByText('path.logs'),
    ).toBeInTheDocument();
    expect(
      within(applicationPanel as HTMLElement).getByText('path.state'),
    ).toBeInTheDocument();
    expect(
      within(applicationPanel as HTMLElement).queryByText('path.config'),
    ).not.toBeInTheDocument();
  });

  it('requires the complete library path before enabling the dangerous reset', async () => {
    vi.spyOn(api, 'adminSettings').mockResolvedValue(makeView());
    vi.spyOn(api, 'adminChecks').mockResolvedValue({ checks: [] });
    mockModels();

    renderPage();

    await waitForExecutionPage();
    openApplicationTab();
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
