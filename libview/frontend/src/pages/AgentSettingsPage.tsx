import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  Save,
  ShieldAlert,
} from 'lucide-react';
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { api, errorMessage, isApiError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type {
  AdminJsonObject,
  AdminSettingsValues,
  AgentProduct,
  AgentSettingsView,
  JsonValue,
} from '../api/types';
import { Chip } from '../components/Chip';
import { FieldLabel, TextInput } from '../components/admin/FormControls';
import { StaticChecksPanel } from '../components/admin/StaticChecksPanel';
import { PageHeader, Panel } from '../components/Panel';
import {
  ErrorState,
  InlineNotice,
  LoadingState,
} from '../components/States';
import {
  adminFieldLabel,
  type AdminPath,
  cloneJson,
  deleteValue,
  diffValues,
  flattenDiff,
  formatAdminValue,
  getValue,
  isJsonObject,
  jsonEqual,
  setValue,
} from '../lib/admin';

interface EditState {
  draft: AdminJsonObject;
  baseline: AdminJsonObject;
  revision: string | null;
  externalRevision: string | null;
}

interface Flash {
  tone: 'positive' | 'info' | 'warn';
  title: string;
  body: ReactNode;
}

const execModes = [
  { value: 'sandbox', label: '沙箱隔离' },
  { value: 'host', label: '宿主机（仅可信开发）' },
];
const workspaceModes = [
  { value: 'none', label: '不挂载工作区' },
  { value: 'read-only', label: '只读' },
  { value: 'read-write', label: '可读写' },
];

function asObject(value: JsonValue | undefined): AdminJsonObject {
  return isJsonObject(value) ? value : {};
}

function asString(value: JsonValue | undefined, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function asBoolean(value: JsonValue | undefined, fallback = false): boolean {
  return typeof value === 'boolean' ? value : fallback;
}

function providerConfigurationProblem(
  product: AgentProduct | undefined,
  value: AdminJsonObject,
): string | null {
  const providerId = asString(value.provider).trim();
  const baseUrl = asString(value.base_url).trim();
  const apiKeyEnv = asString(value.api_key_env).trim();
  const configured = Boolean(providerId || baseUrl || apiKeyEnv);
  if (!configured) {
    if (product?.providerRequired) {
      const fixedId = product.providerId
        ? `，Provider ID 固定为 ${product.providerId}`
        : '';
      return `${product.name} 必须配置 Provider${fixedId}；请同时填写 Provider ID 与 Base URL。`;
    }
    return null;
  }
  if (!providerId || !baseUrl) {
    return 'Provider ID 与 Base URL 必须同时填写；只填写一项时不会保存 Provider 配置。';
  }
  if (product?.providerId && providerId !== product.providerId) {
    return `${product.name} 的 Provider ID 固定为 ${product.providerId}。`;
  }
  return null;
}

function providerFieldsHint(product: AgentProduct | undefined): string {
  if (!product) {
    return 'Provider 是否必填由所选 Harness 决定。配置时与 Base URL 同时填写。';
  }
  if (product.providerRequired) {
    const fixedId = product.providerId
      ? `，Provider ID 固定为 ${product.providerId}`
      : '';
    return `${product.name} 必须配置 Provider${fixedId}，并与 Base URL 同时填写。`;
  }
  return `${product.name} 的 Provider 可选；留空使用原生配置。配置时与 Base URL 同时填写。`;
}

function ProviderFields({
  value,
  product,
  disabled,
  onChange,
}: {
  value: AdminJsonObject;
  product: AgentProduct | undefined;
  disabled: boolean;
  onChange: (next: AdminJsonObject | null) => void;
}): JSX.Element {
  const [provider, setProvider] = useState(asString(value.provider));
  const [baseUrl, setBaseUrl] = useState(asString(value.base_url));
  const [apiKeyEnv, setApiKeyEnv] = useState(asString(value.api_key_env));

  useEffect(() => {
    setProvider(asString(value.provider));
    setBaseUrl(asString(value.base_url));
    setApiKeyEnv(asString(value.api_key_env));
  }, [value.provider, value.base_url, value.api_key_env]);

  const commit = (
    nextProvider: string,
    nextBaseUrl: string,
    nextKeyEnv: string,
  ): void => {
    const providerId = nextProvider.trim();
    const baseUrlValue = nextBaseUrl.trim();
    const keyEnvValue = nextKeyEnv.trim();
    if (!providerId && !baseUrlValue && !keyEnvValue) {
      onChange(null);
      return;
    }
    onChange({
      provider: providerId,
      base_url: baseUrlValue,
      api_key_env: keyEnvValue ? keyEnvValue : null,
    });
  };
  const problem = providerConfigurationProblem(product, {
    provider,
    base_url: baseUrl,
    api_key_env: apiKeyEnv,
  });

  return (
    <>
      <div className="form-field">
        <FieldLabel
          htmlFor="agent-provider-id"
          hint={providerFieldsHint(product)}
        >
          Provider ID
        </FieldLabel>
        <TextInput
          id="agent-provider-id"
          value={provider}
          onChange={(next) => {
            setProvider(next);
            commit(next, baseUrl, apiKeyEnv);
          }}
          disabled={disabled}
          placeholder={product?.providerId ?? 'provider-id'}
          mono
        />
      </div>
      <div className="form-field">
        <FieldLabel
          htmlFor="agent-provider-url"
          hint="配置 Provider 时必填；使用绝对 HTTP 或 HTTPS 端点。"
        >
          Base URL
        </FieldLabel>
        <TextInput
          id="agent-provider-url"
          value={baseUrl}
          onChange={(next) => {
            setBaseUrl(next);
            commit(provider, next, apiKeyEnv);
          }}
          disabled={disabled}
          placeholder="http://127.0.0.1:8080/v1"
          mono
        />
      </div>
      <div className="form-field">
        <FieldLabel
          htmlFor="agent-provider-key"
          hint="可选。只保存环境变量名，不保存凭据。"
        >
          API Key 环境变量（可选）
        </FieldLabel>
        <TextInput
          id="agent-provider-key"
          value={apiKeyEnv}
          onChange={(next) => {
            setApiKeyEnv(next);
            commit(provider, baseUrl, next);
          }}
          disabled={disabled}
          placeholder="API_KEY_ENV"
          mono
        />
      </div>
      {problem ? (
        <p className="form-error" role="alert">
          {problem}
        </p>
      ) : null}
    </>
  );
}

function EnvironmentEditor({
  title,
  hint,
  prefix,
  values,
  baseline,
  disabled,
  onChange,
  onDelete,
}: {
  title: string;
  hint: string;
  prefix: readonly string[];
  values: AdminJsonObject;
  baseline: AdminJsonObject;
  disabled: boolean;
  onChange: (path: AdminPath, value: JsonValue) => void;
  onDelete: (path: AdminPath) => void;
}): JSX.Element {
  const [name, setName] = useState('');
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | null>(null);
  const entries = Object.entries(values);

  const addVariable = (): void => {
    if (!name) {
      setError('变量名不能为空。');
      return;
    }
    if (name.includes('=') || name.includes('\0')) {
      setError('变量名不能包含 = 或 NUL。');
      return;
    }
    if (Object.prototype.hasOwnProperty.call(values, name)) {
      setError('同名变量已存在，请直接修改原值。');
      return;
    }
    onChange([...prefix, name], value);
    setName('');
    setValue('');
    setError(null);
  };

  return (
    <div className="env-scopes">
      <p className="form-hint">{hint}</p>
      {entries.length === 0 ? (
        <p className="muted">尚未配置环境变量。</p>
      ) : (
        <div className="env-list">
          {entries.map(([key, current]) => {
            const redacted = current === null;
            const isNew = !Object.prototype.hasOwnProperty.call(baseline, key);
            return (
              <div className="env-row" key={key}>
                <div className="env-row__name">
                  <code className="mono">{key}</code>
                  {redacted ? <Chip tone="warn">已脱敏</Chip> : null}
                  {isNew ? <Chip tone="info">新增</Chip> : null}
                </div>
                <div className="env-row__value">
                  <input
                    className="text-input mono"
                    type="text"
                    aria-label={`${title} ${key} 的值`}
                    value={typeof current === 'string' ? current : ''}
                    onChange={(event) =>
                      onChange([...prefix, key], event.target.value)
                    }
                    disabled={disabled}
                    placeholder={
                      redacted ? '输入替换值；留空会显式设为空字符串' : '变量值'
                    }
                    autoComplete="off"
                    spellCheck={false}
                  />
                </div>
                <div className="env-row__actions">
                  {isNew ? (
                    <button
                      type="button"
                      className="button button--ghost button--small"
                      disabled={disabled}
                      onClick={() => onDelete([...prefix, key])}
                    >
                      撤销新增
                    </button>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      )}
      <div className="env-add">
        <div>
          <input
            className="text-input mono"
            type="text"
            aria-label={`${title} 新变量名`}
            value={name}
            onChange={(event) => setName(event.target.value)}
            disabled={disabled}
            placeholder="变量名"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        <div>
          <input
            className="text-input mono"
            type="text"
            aria-label={`${title} 新变量值`}
            value={value}
            onChange={(event) => setValue(event.target.value)}
            disabled={disabled}
            placeholder="值"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        <button
          type="button"
          className="button button--ghost button--small"
          disabled={disabled}
          onClick={addVariable}
        >
          添加变量
        </button>
      </div>
      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function DefaultModelNotice(): JSX.Element {
  return (
    <InlineNotice tone="info" title="默认模型在 OpenLibr 配置页选择">
      默认模型由 OpenLibr 业务配置保存，Agent 配置和模型缓存由本页维护。
      请前往 <a href="#/settings">OpenLibr 配置</a> 选择默认模型。
    </InlineNotice>
  );
}

function AgentCreationPanel({
  agent,
  onCreated,
}: {
  agent: AgentSettingsView;
  onCreated: (view: AgentSettingsView) => void;
}): JSX.Element {
  const [harness, setHarness] = useState(
    agent.products[0]?.name ?? '',
  );
  const [workspace, setWorkspace] = useState('');
  const [executable, setExecutable] = useState('');
  const [configFile, setConfigFile] = useState('');
  const [providerDraft, setProviderDraft] = useState<AdminJsonObject>({});
  const [optionsText, setOptionsText] = useState('{}');
  const [formError, setFormError] = useState<string | null>(null);
  const product = agent.products.find((item) => item.name === harness);

  const createMutation = useMutation({
    mutationFn: (patch: AdminSettingsValues) =>
      api.adminCreateAgentSettings(patch),
    retry: false,
    onSuccess: onCreated,
  });

  const create = (): void => {
    if (!harness) {
      setFormError('请选择 harness 实现。');
      return;
    }
    const providerProblem = providerConfigurationProblem(product, providerDraft);
    if (providerProblem) {
      setFormError(providerProblem);
      return;
    }
    let options: JsonValue = {};
    try {
      const parsed = JSON.parse(optionsText || '{}') as unknown;
      if (
        parsed === null ||
        typeof parsed !== 'object' ||
        Array.isArray(parsed)
      ) {
        setFormError('options 必须是 JSON 对象。');
        return;
      }
      options = parsed as JsonValue;
    } catch {
      setFormError('options 不是合法 JSON。');
      return;
    }
    const harnessPatch: AdminJsonObject = { impl: harness, options };
    if (executable.trim()) {
      harnessPatch.executable = executable.trim();
    }
    if (configFile.trim()) {
      harnessPatch.config_file = configFile.trim();
    }
    if (Object.keys(providerDraft).length > 0) {
      harnessPatch.provider = providerDraft;
    }
    const patch: AdminSettingsValues = { harness: harnessPatch };
    if (workspace.trim()) {
      patch.paths = { workspace: workspace.trim() };
    }
    setFormError(null);
    createMutation.mutate(patch);
  };

  const disabled = !agent.writable || createMutation.isPending;

  return (
    <Panel
      eyebrow="Create"
      title="创建 Agent 配置"
      actions={
        <button
          type="button"
          className="button button--primary"
          onClick={create}
          disabled={disabled}
          title={agent.blockedReason ?? undefined}
        >
          <Save size={15} />
          {createMutation.isPending ? '创建中…' : '创建 Agent 配置'}
        </button>
      }
    >
      <p className="muted">
        还没有 Agent 配置。选择 Harness；Provider 是否必填、是否固定 Provider ID
        由所选 Harness 决定，未要求时留空使用原生配置。配置 Provider 时
        Provider ID 与 Base URL 同时填写；API Key 环境变量可选。LibView
        只在本次显式创建时写入{' '}
        <code className="mono">{agent.configPath}</code>，读取不会自动创建文件。
      </p>
      {agent.blockedReason ? (
        <InlineNotice tone="warn" title="当前不可创建">
          {agent.blockedReason}
        </InlineNotice>
      ) : null}
      {createMutation.error ? (
        <InlineNotice tone="danger" title="创建 Agent 配置失败">
          {errorMessage(createMutation.error)}
        </InlineNotice>
      ) : null}
      {formError ? (
        <InlineNotice tone="danger" title="创建表单无效">
          {formError}
        </InlineNotice>
      ) : null}
      <div className="admin-form-grid">
        <div className="form-field">
          <FieldLabel htmlFor="agent-create-harness" hint="选择执行产品">
            Harness
          </FieldLabel>
          <select
            id="agent-create-harness"
            className="select-input"
            value={harness}
            onChange={(event) => setHarness(event.target.value)}
            disabled={disabled}
          >
            {agent.products.length === 0 ? (
              <option value="">没有可用 Harness</option>
            ) : null}
            {agent.products.map((item) => (
              <option value={item.name} key={item.name}>
                {item.name}
              </option>
            ))}
          </select>
        </div>
        <ProviderFields
          value={providerDraft}
          product={product}
          disabled={disabled}
          onChange={(next) => setProviderDraft(next ?? {})}
        />
      </div>
      <details className="advanced-settings">
        <summary>高级 / 自动检测</summary>
        <div className="admin-form-grid">
          <div className="form-field">
            <FieldLabel htmlFor="agent-create-executable" hint="留空使用产品默认定位">
              可执行程序
            </FieldLabel>
            <TextInput
              id="agent-create-executable"
              value={executable}
              onChange={setExecutable}
              disabled={disabled}
              placeholder="opencode / python"
              mono
            />
          </div>
          <div className="form-field">
            <FieldLabel htmlFor="agent-create-config-file" hint="留空使用产品原生配置">
              原生配置文件
            </FieldLabel>
            <TextInput
              id="agent-create-config-file"
              value={configFile}
              onChange={setConfigFile}
              disabled={disabled}
              placeholder="绝对路径或相对 Agent 目录"
              mono
            />
          </div>
          <div className="form-field">
            <FieldLabel
              htmlFor="agent-create-workspace"
              hint="仅 standalone Agent 使用；OpenLibr workflow 始终使用自己的 work directory"
            >
              Workspace（standalone）
            </FieldLabel>
            <TextInput
              id="agent-create-workspace"
              value={workspace}
              onChange={setWorkspace}
              disabled={disabled}
              placeholder="留空使用服务当前工作目录"
              mono
            />
          </div>
        </div>
        <div className="form-field">
          <FieldLabel htmlFor="agent-create-options" hint="Harness options（JSON 对象）">
            Harness options
          </FieldLabel>
          <textarea
            id="agent-create-options"
            className="text-input mono"
            value={optionsText}
            onChange={(event) => setOptionsText(event.target.value)}
            disabled={disabled}
            rows={5}
            spellCheck={false}
          />
        </div>
      </details>
    </Panel>
  );
}

export function AgentSettingsPage(): JSX.Element {
  const queryClient = useQueryClient();
  const [edits, setEdits] = useState<EditState | null>(null);
  const [optionsText, setOptionsText] = useState('{}');
  const [optionsError, setOptionsError] = useState<string | null>(null);
  const [flash, setFlash] = useState<Flash | null>(null);

  const agentQuery = useQuery({
    queryKey: queryKeys.adminAgent,
    queryFn: ({ signal }) => api.adminAgentSettings(signal),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  const checksQuery = useQuery({
    queryKey: queryKeys.adminAgentChecks,
    queryFn: ({ signal }) => api.adminAgentChecks(signal),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  const agent = agentQuery.data;

  const applyView = useCallback(
    (view: AgentSettingsView): void => {
      queryClient.setQueryData(queryKeys.adminAgent, view);
      const values = view.values ?? {};
      setEdits({
        draft: cloneJson(values),
        baseline: cloneJson(values),
        revision: view.revision,
        externalRevision: null,
      });
      const options = asObject(
        asObject(getValue(values, 'harness')).options,
      );
      setOptionsText(JSON.stringify(options, null, 2));
      setOptionsError(null);
    },
    [queryClient],
  );

  useEffect(() => {
    if (!agent) {
      return;
    }
    setEdits((previous) => {
      if (!agent.values) {
        return previous;
      }
      const incoming = cloneJson(agent.values);
      if (!previous) {
        return {
          draft: incoming,
          baseline: incoming,
          revision: agent.revision,
          externalRevision: null,
        };
      }
      const dirty = !jsonEqual(previous.draft, previous.baseline);
      if (!dirty) {
        return {
          draft: incoming,
          baseline: incoming,
          revision: agent.revision,
          externalRevision: null,
        };
      }
      if (previous.revision === agent.revision) {
        return previous;
      }
      return { ...previous, externalRevision: agent.revision };
    });
  }, [agent]);

  useEffect(() => {
    if (!agent?.values) {
      return;
    }
    const options = asObject(
      asObject(getValue(agent.values, 'harness')).options,
    );
    setOptionsText(JSON.stringify(options, null, 2));
  }, [agent?.revision, agent?.values]);

  const draft = edits?.draft;
  const baseline = edits?.baseline;

  const saveMutation = useMutation({
    mutationFn: ({
      revision,
      patch,
    }: {
      revision: string;
      patch: AdminSettingsValues;
    }) => api.adminSaveAgentSettings(revision, patch),
    retry: false,
    onSuccess: (view) => {
      applyView(view);
      void queryClient.invalidateQueries({ queryKey: queryKeys.adminModels });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminAgentChecks,
      });
      setFlash({
        tone: 'positive',
        title: 'Agent 配置已保存',
        body: `配置写入 ${view.configPath}，并已把模型缓存标记为需要刷新；OpenLibr 业务配置未被修改。`,
      });
    },
  });

  const refreshMutation = useMutation({
    mutationFn: () => api.adminRefreshModels(),
    retry: false,
    onSuccess: (models) => {
      queryClient.setQueryData(queryKeys.adminModels, models);
      void queryClient.invalidateQueries({ queryKey: queryKeys.adminAgent });
      void queryClient.invalidateQueries({
        queryKey: queryKeys.adminAgentChecks,
      });
      setFlash({
        tone: 'positive',
        title: '模型缓存已刷新',
        body: '模型发现结果已写入 Agent 模型缓存，不包含凭据。',
      });
    },
  });

  const updateDraft = useCallback((path: AdminPath, value: JsonValue): void => {
    setFlash(null);
    setEdits((previous) =>
      previous
        ? { ...previous, draft: setValue(previous.draft, path, value) }
        : previous,
    );
  }, []);

  const deleteDraft = useCallback((path: AdminPath): void => {
    setFlash(null);
    setEdits((previous) =>
      previous
        ? { ...previous, draft: deleteValue(previous.draft, path) }
        : previous,
    );
  }, []);

  const dirty = edits ? !jsonEqual(edits.draft, edits.baseline) : false;
  const patch = useMemo(
    () => (edits ? diffValues(edits.baseline, edits.draft) : {}),
    [edits],
  );
  const changes = useMemo(() => flattenDiff(patch), [patch]);

  const updateOptions = (text: string): void => {
    setOptionsText(text);
    try {
      const parsed = JSON.parse(text) as unknown;
      if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        setOptionsError('options 必须是 JSON 对象。');
        return;
      }
      setOptionsError(null);
      updateDraft('harness.options', parsed as AdminJsonObject);
    } catch {
      setOptionsError('options 不是合法 JSON。');
    }
  };

  const fieldsDisabled = !agent?.exists || !agent.writable || saveMutation.isPending;
  const draftHarness = edits
    ? asObject(getValue(edits.draft, 'harness'))
    : {};
  const providerProblem = providerConfigurationProblem(
    agent?.products.find(
      (item) => item.name === asString(draftHarness.impl),
    ),
    asObject(draftHarness.provider),
  );

  const canSave = Boolean(
    agent?.exists &&
      agent.writable &&
      edits?.revision &&
      dirty &&
      !optionsError &&
      !providerProblem &&
      !saveMutation.isPending,
  );

  const reloadSettings = async (): Promise<void> => {
    saveMutation.reset();
    const result = await agentQuery.refetch();
    if (result.data) {
      const wasDirty = dirty;
      applyView(result.data);
      setFlash({
        tone: 'info',
        title: '已重新读取 Agent 配置',
        body: wasDirty
          ? '本地未保存修改已丢弃，当前显示服务端最新 Agent 配置。'
          : '当前显示服务端最新 Agent 配置。',
      });
    }
  };

  const saveSettings = (): void => {
    if (!edits?.revision || !canSave) {
      return;
    }
    saveMutation.mutate({ revision: edits.revision, patch });
  };

  if (agentQuery.isPending && !agent) {
    return (
      <>
        <PageHeader
          title="Agent 配置"
          description="读取 Agent 自有 config.json、模型缓存与上下文。"
        />
        <Panel>
          <LoadingState label="正在读取 Agent 配置…" />
        </Panel>
      </>
    );
  }

  if (agentQuery.isError && !agent) {
    return (
      <>
        <PageHeader
          title="Agent 配置"
          description="读取 Agent 自有 config.json、模型缓存与上下文。"
        />
        <Panel>
          <ErrorState
            title="无法读取 Agent 配置"
            error={agentQuery.error}
            onRetry={() => void agentQuery.refetch()}
          />
        </Panel>
      </>
    );
  }

  if (!agent) {
    return (
      <>
        <PageHeader
          title="Agent 配置"
          description="读取 Agent 自有 config.json、模型缓存与上下文。"
        />
        <Panel>
          <LoadingState label="正在整理 Agent 配置…" />
        </Panel>
      </>
    );
  }

  if (!agent.exists) {
    return (
      <>
        <PageHeader
          title="Agent 配置"
          description="读取 Agent 自有 config.json、模型缓存与上下文。"
        />
        <DefaultModelNotice />
        <AgentCreationPanel
          agent={agent}
          onCreated={(view) => {
            applyView(view);
            void queryClient.invalidateQueries({
              queryKey: queryKeys.adminAgentChecks,
            });
            void queryClient.invalidateQueries({
              queryKey: queryKeys.adminModels,
            });
            setFlash({
              tone: 'positive',
              title: 'Agent 配置已创建',
              body: '已写入 Agent 自有 config.json；请按需刷新模型缓存并在 OpenLibr 配置页选择默认 model。',
            });
          }}
        />
        <StaticChecksPanel
          eyebrow="Agent checks"
          title="Agent 环境检查"
          introTitle="Agent 静态环境可见性"
          intro="检查 Agent 自有配置、harness 安装资源、执行环境和模型缓存；只做静态探测，不调用模型。"
          loadingLabel="正在执行 Agent 环境检查…"
          emptyMessage="服务端未返回 Agent 环境检查结果。"
          checks={checksQuery.data?.checks}
          isPending={checksQuery.isPending && !checksQuery.data}
          isFetching={checksQuery.isFetching}
          error={checksQuery.error}
          onRefresh={() => void checksQuery.refetch()}
        />
      </>
    );
  }

  if (!agent.values || !edits || !draft || !baseline) {
    return (
      <>
        <PageHeader
          title="Agent 配置"
          description="读取 Agent 自有 config.json、模型缓存与上下文。"
        />
        <Panel>
          {agent.problem ? (
            <InlineNotice tone="danger" title="Agent 配置无效">
              {agent.problem}。请修正文件或重新创建 Agent 配置。
            </InlineNotice>
          ) : (
            <LoadingState label="正在整理 Agent 配置…" />
          )}
        </Panel>
      </>
    );
  }

  const harness = asObject(getValue(draft, 'harness'));
  const provider = asObject(harness.provider);
  const environment = asObject(getValue(draft, 'environment'));
  const baselineEnvironment = asObject(getValue(baseline, 'environment'));
  const harnessEnvironment = asObject(harness.environment);
  const baselineHarnessEnvironment = asObject(
    asObject(getValue(baseline, 'harness')).environment,
  );
  const exec = asObject(getValue(draft, 'exec'));
  const selectedHarness = asString(harness.impl);
  const product = agent.products.find((item) => item.name === selectedHarness);
  const models = agent.models;
  const agentChecks = checksQuery.data?.checks;
  const patchEntries = changes.map((entry) => ({
    ...entry,
    key: JSON.stringify(entry.segments),
    label: adminFieldLabel(entry.segments),
    before: getValue(baseline, entry.segments),
  }));
  const saveConflict =
    isApiError(saveMutation.error) && saveMutation.error.status === 409;

  return (
    <>
      <PageHeader
        title="Agent 配置"
        description="管理 Agent 自有的 Harness、Provider、options、exec、environment、模型缓存和上下文。保存不会写入 OpenLibr 业务 config.json。"
        actions={
          <div className="settings-toolbar">
            <span
              className={`settings-toolbar__state ${
                dirty ? 'settings-toolbar__state--dirty' : ''
              }`.trim()}
            >
              {dirty ? '有未保存修改' : '配置已同步'}
            </span>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => void reloadSettings()}
              disabled={agentQuery.isFetching || saveMutation.isPending}
            >
              <RefreshCw
                size={15}
                className={agentQuery.isFetching ? 'spin' : undefined}
              />
              {dirty ? '放弃修改并重读' : '重新读取'}
            </button>
            <button
              type="button"
              className="button button--primary"
              onClick={saveSettings}
              disabled={!canSave}
              title={agent.blockedReason ?? undefined}
            >
              <Save size={15} />
              保存 Agent 配置
            </button>
          </div>
        }
      />

      <DefaultModelNotice />

      {agentQuery.isError ? (
        <InlineNotice tone="warn" title="刷新失败，保留上次 Agent 配置">
          {errorMessage(agentQuery.error)}
        </InlineNotice>
      ) : null}

      {flash ? (
        <InlineNotice
          tone={flash.tone}
          title={flash.title}
          icon={<CheckCircle2 size={17} />}
        >
          {flash.body}
        </InlineNotice>
      ) : null}

      {saveMutation.error ? (
        <InlineNotice
          tone="danger"
          title={saveConflict ? '保存冲突，未覆盖任何内容' : '保存失败'}
          icon={<AlertTriangle size={17} />}
        >
          <p>{errorMessage(saveMutation.error)}</p>
          {saveConflict ? (
            <p>
              Agent 配置可能在编辑期间被外部修改。本地编辑仍保留；请重新读取并核对后再次编辑。
            </p>
          ) : null}
        </InlineNotice>
      ) : null}

      {edits.externalRevision ? (
        <InlineNotice
          tone="warn"
          title="检测到外部 Agent 配置变化"
          icon={<AlertTriangle size={17} />}
        >
          <p>
            服务端 revision 已从 <code className="mono break-all">{edits.revision ?? 'null'}</code>
            {' '}变为 <code className="mono break-all">{edits.externalRevision}</code>。
            本地编辑未被自动覆盖；使用旧 revision 保存会被拒绝。
          </p>
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void reloadSettings()}
            disabled={agentQuery.isFetching || saveMutation.isPending}
          >
            重新读取并丢弃本地修改
          </button>
        </InlineNotice>
      ) : null}

      {agent.problem ? (
        <InlineNotice tone="danger" title="Agent 配置无效">
          {agent.problem}。当前不能通过本页保存；请修正文件或重新创建 Agent 配置。
        </InlineNotice>
      ) : null}

      {agent.blockedReason ? (
        <InlineNotice tone="warn" title="Agent 配置不可写" icon={<ShieldAlert size={17} />}>
          {agent.blockedReason}
        </InlineNotice>
      ) : null}

      <Panel
        eyebrow="Agent configuration"
        title="Agent 自有配置"
        actions={
          <>
            <Chip tone={agent.exists ? 'positive' : 'warn'}>
              {agent.exists ? '配置已存在' : '配置缺失'}
            </Chip>
            <Chip tone={agent.writable ? 'info' : 'neutral'}>
              {agent.writable ? '配置可写' : '配置不可写'}
            </Chip>
            {dirty ? <Chip tone="active">有未保存修改</Chip> : null}
          </>
        }
      >
        <div className="admin-status-grid">
          <div>
            <span>Agent 配置文件</span>
            <code className="mono break-all">{agent.configPath}</code>
          </div>
          <div>
            <span>revision</span>
            <code className="mono break-all">{agent.revision ?? 'null'}</code>
          </div>
          <div>
            <span>上下文目录</span>
            <code className="mono break-all">{agent.contextsPath}</code>
          </div>
          <div>
            <span>当前 harness</span>
            <strong>{selectedHarness || '—'}</strong>
          </div>
        </div>
      </Panel>

      <Panel eyebrow="Harness" title="Harness 与 Provider">
        <div className="admin-form-grid">
          <div className="form-field">
            <FieldLabel htmlFor="agent-harness-impl" hint={product?.description ?? '选择执行产品'}>
              Harness
            </FieldLabel>
            <select
              id="agent-harness-impl"
              className="select-input"
              value={selectedHarness}
              onChange={(event) =>
                updateDraft('harness.impl', event.target.value)
              }
              disabled={fieldsDisabled}
            >
              {selectedHarness ? null : (
                <option value="">未选择</option>
              )}
              {agent.products.map((item) => (
                <option value={item.name} key={item.name}>
                  {item.name}
                </option>
              ))}
              {selectedHarness &&
              !agent.products.some((item) => item.name === selectedHarness) ? (
                <option value={selectedHarness}>
                  {selectedHarness}（未注册，仅保留当前配置）
                </option>
              ) : null}
            </select>
          </div>
          <ProviderFields
            value={provider}
            product={product}
            disabled={fieldsDisabled}
            onChange={(next) =>
              next === null
                ? deleteDraft('harness.provider')
                : updateDraft('harness.provider', next)
            }
          />
        </div>

        <details className="advanced-settings">
          <summary>高级 / 自动检测</summary>
          <div className="admin-form-grid">
            <div className="form-field">
              <FieldLabel htmlFor="agent-executable" hint="留空使用产品默认定位">
                可执行程序
              </FieldLabel>
              <TextInput
                id="agent-executable"
                value={asString(harness.executable)}
                onChange={(value) =>
                  updateDraft('harness.executable', value === '' ? null : value)
                }
                disabled={fieldsDisabled}
                placeholder="opencode / python"
                mono
              />
            </div>

            <div className="form-field">
              <FieldLabel htmlFor="agent-config-file" hint="留空使用产品原生配置">
                原生配置文件
              </FieldLabel>
              <TextInput
                id="agent-config-file"
                value={asString(harness.config_file)}
                onChange={(value) =>
                  updateDraft(
                    'harness.config_file',
                    value === '' ? null : value,
                  )
                }
                disabled={fieldsDisabled}
                placeholder="绝对路径或相对 Agent 目录"
                mono
              />
            </div>

            <div className="form-field">
              <FieldLabel
                htmlFor="agent-workspace"
                hint="仅 standalone Agent 使用；OpenLibr workflow 始终使用自己的 work directory"
              >
                Workspace（standalone）
              </FieldLabel>
              <TextInput
                id="agent-workspace"
                value={asString(getValue(draft, 'paths.workspace'))}
                onChange={(value) => updateDraft('paths.workspace', value)}
                disabled={fieldsDisabled}
                placeholder="绝对路径"
                mono
              />
            </div>
          </div>

          <div className="form-field">
            <FieldLabel htmlFor="agent-options" hint="Harness options（JSON 对象）">
              Harness options
            </FieldLabel>
            <textarea
              id="agent-options"
              className="text-input mono"
              value={optionsText}
              onChange={(event) => updateOptions(event.target.value)}
              disabled={fieldsDisabled}
              rows={6}
              spellCheck={false}
            />
            {optionsError ? (
              <p className="form-error" role="alert">
                {optionsError}
              </p>
            ) : null}
          </div>
        </details>
      </Panel>

      <Panel eyebrow="Execution environment" title="Exec 与执行策略">
        <div className="admin-form-grid">
          <div className="form-field">
            <FieldLabel htmlFor="agent-exec-mode" hint="sandbox 使用隔离运行；host 仅用于可信开发">
              执行模式
            </FieldLabel>
            <select
              id="agent-exec-mode"
              className="select-input"
              value={asString(exec.mode, 'sandbox')}
              onChange={(event) =>
                updateDraft('exec.mode', event.target.value)
              }
              disabled={fieldsDisabled}
            >
              {execModes.map((item) => (
                <option value={item.value} key={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <FieldLabel htmlFor="agent-exec-workspace">工作区访问权限</FieldLabel>
            <select
              id="agent-exec-workspace"
              className="select-input"
              value={asString(exec.workspace_access, 'read-only')}
              onChange={(event) =>
                updateDraft('exec.workspace_access', event.target.value)
              }
              disabled={fieldsDisabled}
            >
              {workspaceModes.map((item) => (
                <option value={item.value} key={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <FieldLabel htmlFor="agent-exec-backend" hint="沙箱模式使用的后端程序">
              沙箱后端程序
            </FieldLabel>
            <TextInput
              id="agent-exec-backend"
              value={asString(exec.backend_executable, 'bwrap')}
              onChange={(value) =>
                updateDraft('exec.backend_executable', value)
              }
              disabled={fieldsDisabled}
              mono
            />
          </div>

          <div className="form-field form-field--checks">
            <span className="form-label__text">执行开关</span>
            <label className="check-line">
              <input
                type="checkbox"
                checked={asBoolean(exec.network, true)}
                onChange={(event) =>
                  updateDraft('exec.network', event.target.checked)
                }
                disabled={fieldsDisabled}
              />
              允许沙箱网络访问
            </label>
            <label className="check-line">
              <input
                type="checkbox"
                checked={asBoolean(exec.persist_sessions, true)}
                onChange={(event) =>
                  updateDraft('exec.persist_sessions', event.target.checked)
                }
                disabled={fieldsDisabled}
              />
              保留会话数据
            </label>
          </div>
        </div>
        <p className="form-hint">
          高级 exec 路径、bindings、runtime paths 与 inherit environment 仍保存在 Agent
          config.json；本页只编辑常用开关，未提交字段保持原样。
        </p>
      </Panel>

      <Panel eyebrow="Environment" title="环境变量">
        <InlineNotice tone="info" title="敏感值保护" icon={<ShieldAlert size={17} />}>
          已脱敏变量在未显式替换时不会进入保存补丁；空白占位不会覆盖原秘密值。
        </InlineNotice>
        <div className="section-heading">
          <h3>通用 environment</h3>
          <span className="muted">AgentConfig.environment</span>
        </div>
        <EnvironmentEditor
          title="通用环境变量"
          hint="保存为 AgentConfig 根级 environment。"
          prefix={['environment']}
          values={environment}
          baseline={baselineEnvironment}
          disabled={fieldsDisabled}
          onChange={updateDraft}
          onDelete={deleteDraft}
        />
        <div className="section-heading">
          <h3>Harness environment</h3>
          <span className="muted">AgentConfig.harness.environment</span>
        </div>
        <EnvironmentEditor
          title="Harness 环境变量"
          hint="只作用于当前 harness；与通用 environment 合并时 harness 值优先。"
          prefix={['harness', 'environment']}
          values={harnessEnvironment}
          baseline={baselineHarnessEnvironment}
          disabled={fieldsDisabled}
          onChange={updateDraft}
          onDelete={deleteDraft}
        />
      </Panel>

      <StaticChecksPanel
        eyebrow="Agent checks"
        title="Agent 环境检查"
        introTitle="Agent 静态环境可见性"
        intro="检查 Agent 自有配置、harness 安装资源、执行环境和模型缓存；只做静态探测，不调用模型，也不根据 TCP 连接宣称模型可用。"
        loadingLabel="正在执行 Agent 环境检查…"
        emptyMessage="服务端未返回 Agent 环境检查结果。"
        checks={agentChecks}
        isPending={checksQuery.isPending && !checksQuery.data}
        isFetching={checksQuery.isFetching}
        error={checksQuery.error}
        onRefresh={() => void checksQuery.refetch()}
      />

      <Panel
        eyebrow="Model cache"
        title="模型缓存"
        actions={
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => refreshMutation.mutate()}
            disabled={refreshMutation.isPending || !agent.exists}
          >
            <RefreshCw
              size={14}
              className={refreshMutation.isPending ? 'spin' : undefined}
            />
            刷新模型
          </button>
        }
      >
        <p className="muted">
          缓存位于 <code className="mono">{agent.configPath.replace(/config\.json$/, 'models.json')}</code>，
          只保存模型列表、发现时间和失效标记等元数据，不含凭据。模型列表来自
          Harness 模型发现，不能在页面手工添加。reasoning 仅用于展示和执行，
          不参与 OpenLibr 默认 model 选择；context window 暂不提供，页面不展示。
          刷新模型会重新发现并更新缓存；保存 Agent 配置后缓存会标记为失效。
        </p>
        <div className="admin-status-grid">
          <div>
            <span>harness</span>
            <strong>{models.harness ?? '—'}</strong>
          </div>
          <div>
            <span>发现时间</span>
            <code className="mono">{models.discoveredAt ?? '未发现'}</code>
          </div>
          <div>
            <span>状态</span>
            <Chip tone={models.stale ? 'warn' : models.available ? 'positive' : 'neutral'}>
              {models.stale ? '已失效，需要刷新' : models.available ? '可用' : '不可用'}
            </Chip>
          </div>
        </div>
        {models.reason ? (
          <InlineNotice tone="warn" title="模型缓存提示">
            {models.reason}
          </InlineNotice>
        ) : null}
        {refreshMutation.error ? (
          <InlineNotice tone="danger" title="刷新模型失败">
            {errorMessage(refreshMutation.error)}
          </InlineNotice>
        ) : null}
        {models.entries.length > 0 ? (
          <div className="chip-row">
            {models.entries.map((entry) => (
              <Chip tone="neutral" key={entry.label}>
                {entry.label}
                {entry.reasoning ? ` · reasoning ${entry.reasoning}` : ''}
              </Chip>
            ))}
          </div>
        ) : (
          <p className="muted">缓存中没有模型；请刷新或检查 Agent harness 配置。</p>
        )}
      </Panel>

      <Panel eyebrow="Contexts" title="上下文">
        <p className="muted">
          上下文位于 <code className="mono">{agent.contextsPath}</code>，只列出已保存实例标识，不读取正文。
        </p>
        {agent.contexts.length === 0 ? (
          <p className="muted">还没有保存的上下文。</p>
        ) : (
          <ul className="plain-list">
            {agent.contexts.map((context) => (
              <li key={context}>
                <code className="mono">{context}</code>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {patchEntries.length > 0 ? (
        <Panel
          title="保存前变更"
          actions={
            <Chip tone={dirty ? 'active' : 'neutral'}>
              {patchEntries.length} 个字段
            </Chip>
          }
        >
          <p className="muted">
            仅提交下列 Agent 配置字段；未编辑字段保持原样，OpenLibr 业务 config.json 不会被修改。
          </p>
          <div className="change-review">
            {patchEntries.map((entry) => (
              <div className="change-review__row" key={entry.key}>
                <div className="change-review__labels">
                  <strong>{entry.label}</strong>
                  <code className="mono">{entry.path}</code>
                </div>
                <div className="change-review__values">
                  <div>
                    <span>保存前</span>
                    <code className="mono">
                      {formatAdminValue(entry.before)}
                    </code>
                  </div>
                  <div>
                    <span>保存后</span>
                    <code className="mono">
                      {formatAdminValue(entry.value)}
                    </code>
                  </div>
                </div>
              </div>
            ))}
          </div>
          {optionsError ? (
            <InlineNotice tone="danger" title="options 输入无效">
              请先修正 Harness options JSON 后再保存。
            </InlineNotice>
          ) : null}
          <div className="panel-actions-row">
            <button
              type="button"
              className="button button--ghost"
              onClick={() => void reloadSettings()}
              disabled={agentQuery.isFetching || saveMutation.isPending}
            >
              <RefreshCw size={15} />
              {dirty ? '放弃修改并重读' : '重新读取'}
            </button>
            <button
              type="button"
              className="button button--primary"
              onClick={saveSettings}
              disabled={!canSave}
            >
              <Save size={15} />
              {saveMutation.isPending ? '保存中…' : '保存 Agent 配置'}
            </button>
          </div>
        </Panel>
      ) : null}
    </>
  );
}
