import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Plus,
  RefreshCw,
  Save,
  ShieldAlert,
  Trash2,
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
import {
  CollapsibleSection,
  FieldLabel,
  TextInput,
} from '../components/admin/FormControls';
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

interface AgentProviderModelDraft {
  name: string;
  reasoning?: string;
  context_window?: number;
  max_tokens?: number;
}

interface AgentProviderDraft {
  name: string;
  gateway: string;
  api_key: string;
  models: AgentProviderModelDraft[];
}

type OptionalModelField = 'reasoning' | 'context_window' | 'max_tokens';

function asObject(value: JsonValue | undefined): AdminJsonObject {
  return isJsonObject(value) ? value : {};
}

function asString(value: JsonValue | undefined, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function asPositiveInteger(value: JsonValue | undefined): number | undefined {
  return typeof value === 'number' && Number.isInteger(value) && value > 0
    ? value
    : undefined;
}

function modelDrafts(value: JsonValue | undefined): AgentProviderModelDraft[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.flatMap((entry) => {
    if (!isJsonObject(entry)) {
      return [];
    }
    const model: AgentProviderModelDraft = { name: asString(entry.name) };
    if (typeof entry.reasoning === 'string' && entry.reasoning.trim()) {
      model.reasoning = entry.reasoning;
    }
    const contextWindow = asPositiveInteger(entry.context_window);
    if (contextWindow !== undefined) {
      model.context_window = contextWindow;
    }
    const maxTokens = asPositiveInteger(entry.max_tokens);
    if (maxTokens !== undefined) {
      model.max_tokens = maxTokens;
    }
    return [model];
  });
}

function providerDrafts(value: JsonValue | undefined): AgentProviderDraft[] {
  const config = isJsonObject(value) ? value : {};
  return Object.entries(config).flatMap(([name, raw]) => {
    if (!isJsonObject(raw)) {
      return [];
    }
    return [{
      name,
      gateway: asString(raw.gateway),
      api_key: asString(raw.api_key),
      models: modelDrafts(raw.models),
    }];
  });
}

function providerConfigValue(
  providers: AgentProviderDraft[],
): AdminJsonObject {
  const config: AdminJsonObject = {};
  for (const provider of providers) {
    config[provider.name] = {
      gateway: provider.gateway,
      api_key: provider.api_key,
      models: provider.models.map((model) => {
        const entry: AdminJsonObject = { name: model.name };
        if (model.reasoning !== undefined) {
          entry.reasoning = model.reasoning;
        }
        if (model.context_window !== undefined) {
          entry.context_window = model.context_window;
        }
        if (model.max_tokens !== undefined) {
          entry.max_tokens = model.max_tokens;
        }
        return entry;
      }),
    };
  }
  return config;
}

function providerNameProblem(
  name: string,
  existing: readonly string[],
): string | null {
  const trimmed = name.trim();
  if (!trimmed) {
    return 'Provider 名称不能为空。';
  }
  if (/[\s\u0000-\u001f\u007f]/.test(trimmed)) {
    return 'Provider 名称不能包含空白或控制字符。';
  }
  if (existing.includes(trimmed)) {
    return 'Provider 名称已存在。';
  }
  return null;
}

function gatewayProblem(value: string): string | null {
  const gateway = value.trim();
  if (!gateway) {
    return 'Gateway 不能为空。';
  }
  if (/[\s\u0000-\u001f\u007f]/.test(gateway)) {
    return 'Gateway 不能包含空白或控制字符。';
  }
  let url: URL;
  try {
    url = new URL(gateway);
  } catch {
    return 'Gateway 必须是 HTTP 或 HTTPS 地址。';
  }
  if (!['http:', 'https:'].includes(url.protocol) || !url.hostname) {
    return 'Gateway 必须是 HTTP 或 HTTPS 地址。';
  }
  if (url.username || url.password || url.search || url.hash) {
    return 'Gateway 不能包含用户信息、查询或片段。';
  }
  return null;
}

function apiKeyProblem(value: string): string | null {
  return value.trim() ? null : 'API Key 不能为空。';
}

function modelNameProblems(
  models: readonly AgentProviderModelDraft[],
): string[] {
  const problems: string[] = [];
  const seen = new Set<string>();
  models.forEach((model, index) => {
    const name = model.name.trim();
    if (!name) {
      problems.push(`模型 ${index + 1} 需要名称。`);
      return;
    }
    if (seen.has(name)) {
      problems.push(`模型名称重复：${name}`);
      return;
    }
    seen.add(name);
  });
  return problems;
}

function providerEntryProblems(
  provider: AgentProviderDraft,
): string[] {
  const problems: string[] = [];
  const gateway = gatewayProblem(provider.gateway);
  if (gateway) {
    problems.push(gateway);
  }
  const apiKey = apiKeyProblem(provider.api_key);
  if (apiKey) {
    problems.push(apiKey);
  }
  problems.push(...modelNameProblems(provider.models));
  return problems;
}

function providerRequirementProblem(
  product: AgentProduct | undefined,
  providers: readonly AgentProviderDraft[],
): string | null {
  if (product?.providerRequired && providers.length === 0) {
    const fixedId = product.providerId
      ? `，名称必须为 ${product.providerId}`
      : '';
    return `${product.name} 需要至少一个 Provider${fixedId}。`;
  }
  if (
    product?.providerId &&
    !providers.some((provider) => provider.name === product.providerId)
  ) {
    return `${product.name} 需要名称为 ${product.providerId} 的 Provider。`;
  }
  return null;
}

function providerConfigurationProblem(
  product: AgentProduct | undefined,
  providers: readonly AgentProviderDraft[],
): string | null {
  const requirement = providerRequirementProblem(product, providers);
  if (requirement) {
    return requirement;
  }
  for (const provider of providers) {
    const problems = providerEntryProblems(provider);
    if (problems.length > 0) {
      return `${provider.name}：${problems[0]}`;
    }
  }
  return null;
}

function updatedModels(
  models: readonly AgentProviderModelDraft[],
  index: number,
  field: OptionalModelField | 'name',
  value: string | number | undefined,
): AgentProviderModelDraft[] {
  return models.map((model, current) => {
    if (current !== index) {
      return model;
    }
    const next = { ...model };
    if (field === 'name') {
      next.name = String(value ?? '');
      return next;
    }
    if (value === undefined) {
      delete next[field];
      return next;
    }
    if (field === 'reasoning') {
      next.reasoning = String(value);
      return next;
    }
    next[field] = Number(value);
    return next;
  });
}

function AddProviderForm({
  names,
  product,
  disabled,
  onAdd,
  onCancel,
}: {
  names: readonly string[];
  product: AgentProduct | undefined;
  disabled: boolean;
  onAdd: (provider: AgentProviderDraft) => void;
  onCancel: () => void;
}): JSX.Element {
  const [name, setName] = useState('');
  const [gateway, setGateway] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [error, setError] = useState<string | null>(null);

  const reset = (): void => {
    setName('');
    setGateway('');
    setApiKey('');
    setError(null);
  };

  const cancel = (): void => {
    reset();
    onCancel();
  };

  const add = (): void => {
    const nameIssue = providerNameProblem(name, names);
    if (nameIssue) {
      setError(nameIssue);
      return;
    }
    const gatewayIssue = gatewayProblem(gateway);
    if (gatewayIssue) {
      setError(gatewayIssue);
      return;
    }
    const keyIssue = apiKeyProblem(apiKey);
    if (keyIssue) {
      setError(keyIssue);
      return;
    }
    onAdd({
      name: name.trim(),
      gateway: gateway.trim(),
      api_key: apiKey.trim(),
      models: [],
    });
    reset();
  };

  return (
    <div
      className="provider-add-card"
      role="group"
      aria-label="添加 Provider"
    >
      <div className="admin-form-grid provider-add-card__fields">
        <div className="form-field">
          <FieldLabel
            htmlFor="agent-new-provider-name"
            hint={
              product?.providerId
                ? `固定名称：${product.providerId}`
                : undefined
            }
          >
            Name *
          </FieldLabel>
          <TextInput
            id="agent-new-provider-name"
            value={name}
            onChange={setName}
            disabled={disabled}
            placeholder={product?.providerId ?? 'provider-name'}
            mono
          />
        </div>
        <div className="form-field">
          <FieldLabel htmlFor="agent-new-provider-gateway">
            Gateway *
          </FieldLabel>
          <TextInput
            id="agent-new-provider-gateway"
            value={gateway}
            onChange={setGateway}
            disabled={disabled}
            placeholder="https://gateway.example/v1"
            mono
          />
        </div>
        <div className="form-field form-field--wide">
          <FieldLabel htmlFor="agent-new-provider-key">
            API Key *
          </FieldLabel>
          <TextInput
            id="agent-new-provider-key"
            value={apiKey}
            onChange={setApiKey}
            disabled={disabled}
            placeholder="API key"
            mono
            type="password"
          />
        </div>
      </div>
      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="provider-add-card__actions">
        <button
          type="button"
          className="button button--ghost button--small"
          onClick={cancel}
          disabled={disabled}
        >
          取消
        </button>
        <button
          type="button"
          className="button button--primary button--small"
          onClick={add}
          disabled={disabled}
        >
          添加
        </button>
      </div>
    </div>
  );
}

function ModelOptionalFields({
  model,
  providerIndex,
  modelIndex,
  disabled,
  onChange,
}: {
  model: AgentProviderModelDraft;
  providerIndex: number;
  modelIndex: number;
  disabled: boolean;
  onChange: (field: OptionalModelField, value: string | number | undefined) => void;
}): JSX.Element {
  const [reasoning, setReasoning] = useState(model.reasoning ?? '');
  const [contextWindow, setContextWindow] = useState(
    model.context_window?.toString() ?? '',
  );
  const [maxTokens, setMaxTokens] = useState(
    model.max_tokens?.toString() ?? '',
  );
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setReasoning(model.reasoning ?? '');
  }, [model.reasoning]);

  useEffect(() => {
    setContextWindow(model.context_window?.toString() ?? '');
  }, [model.context_window]);

  useEffect(() => {
    setMaxTokens(model.max_tokens?.toString() ?? '');
  }, [model.max_tokens]);

  const changeInteger = (
    text: string,
    setter: (value: string) => void,
    field: 'context_window' | 'max_tokens',
  ): void => {
    setter(text);
    const trimmed = text.trim();
    if (trimmed === '') {
      setError(null);
      onChange(field, undefined);
      return;
    }
    if (!/^\d+$/.test(trimmed) || Number(trimmed) <= 0) {
      setError('context_window 和 max_tokens 必须是正整数。');
      return;
    }
    setError(null);
    onChange(field, Number(trimmed));
  };

  const prefix = `agent-provider-${providerIndex}-model-${modelIndex}`;

  return (
    <div className="model-optional-fields">
      <div className="admin-form-grid">
        <div className="form-field">
          <FieldLabel htmlFor={`${prefix}-reasoning`}>
            Reasoning
          </FieldLabel>
          <TextInput
            id={`${prefix}-reasoning`}
            value={reasoning}
            onChange={(value) => {
              setReasoning(value);
              onChange('reasoning', value.trim() ? value : undefined);
            }}
            disabled={disabled}
            placeholder="high"
            mono
          />
        </div>
        <div className="form-field">
          <FieldLabel htmlFor={`${prefix}-context`}>
            Context Window
          </FieldLabel>
          <TextInput
            id={`${prefix}-context`}
            value={contextWindow}
            onChange={(value) =>
              changeInteger(value, setContextWindow, 'context_window')
            }
            disabled={disabled}
            placeholder="128000"
            mono
          />
        </div>
        <div className="form-field">
          <FieldLabel htmlFor={`${prefix}-max-tokens`}>
            Max Tokens
          </FieldLabel>
          <TextInput
            id={`${prefix}-max-tokens`}
            value={maxTokens}
            onChange={(value) =>
              changeInteger(value, setMaxTokens, 'max_tokens')
            }
            disabled={disabled}
            placeholder="8192"
            mono
          />
        </div>
      </div>
      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function ModelRow({
  model,
  providerIndex,
  modelIndex,
  disabled,
  onChange,
  onRemove,
}: {
  model: AgentProviderModelDraft;
  providerIndex: number;
  modelIndex: number;
  disabled: boolean;
  onChange: (
    field: OptionalModelField | 'name',
    value: string | number | undefined,
  ) => void;
  onRemove: () => void;
}): JSX.Element {
  const [expanded, setExpanded] = useState(false);
  const label = model.name.trim() || String(modelIndex + 1);
  const optionalCount = [
    model.reasoning,
    model.context_window,
    model.max_tokens,
  ].filter((value) => value !== undefined && value !== '').length;
  const optionalId = `agent-provider-${providerIndex}-model-${modelIndex}-optional`;

  return (
    <article className="model-row" aria-label={`模型 ${label}`}>
      <div className="model-row__line">
        <span className="model-row__index" aria-hidden="true">
          {modelIndex + 1}
        </span>
        <div className="model-row__name">
          <FieldLabel
            htmlFor={`agent-provider-${providerIndex}-model-${modelIndex}-name`}
          >
            Name *
          </FieldLabel>
          <TextInput
            id={`agent-provider-${providerIndex}-model-${modelIndex}-name`}
            value={model.name}
            onChange={(value) => onChange('name', value)}
            disabled={disabled}
            placeholder="model-id"
            mono
          />
        </div>
        <button
          type="button"
          className="model-row__toggle"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
          aria-controls={optionalId}
          disabled={disabled}
        >
          可选参数
          {optionalCount > 0 ? `（已配置 ${optionalCount} 项）` : ''}
        </button>
        <button
          type="button"
          className="button button--ghost button--small icon-button model-row__remove"
          onClick={onRemove}
          disabled={disabled}
          title="删除模型"
          aria-label={`删除模型 ${label}`}
        >
          <Trash2 size={13} />
          <span>删除</span>
        </button>
      </div>
      {expanded ? (
        <div className="model-row__optional" id={optionalId}>
          <ModelOptionalFields
            model={model}
            providerIndex={providerIndex}
            modelIndex={modelIndex}
            disabled={disabled}
            onChange={onChange}
          />
        </div>
      ) : null}
    </article>
  );
}

function ProviderCard({
  provider,
  index,
  disabled,
  onChange,
  onAddModel,
  onChangeModel,
  onRemoveModel,
  onRemove,
}: {
  provider: AgentProviderDraft;
  index: number;
  disabled: boolean;
  onChange: (field: 'gateway' | 'api_key', value: string) => void;
  onAddModel: () => void;
  onChangeModel: (
    modelIndex: number,
    field: OptionalModelField | 'name',
    value: string | number | undefined,
  ) => void;
  onRemoveModel: (modelIndex: number) => void;
  onRemove: () => void;
}): JSX.Element {
  const problems = providerEntryProblems(provider);
  return (
    <article
      className="provider-card"
      aria-label={`Provider ${provider.name}`}
    >
      <header className="provider-card__head">
        <h3 className="provider-card__name">{provider.name}</h3>
        <div className="provider-card__meta">
          <span className="provider-card__count">
            {provider.models.length} 个模型
          </span>
          <button
            type="button"
            className="button button--ghost button--small icon-button"
            onClick={onRemove}
            disabled={disabled}
            title="删除 Provider"
            aria-label={`删除 Provider ${provider.name}`}
          >
            <Trash2 size={14} />
            <span>删除</span>
          </button>
        </div>
      </header>
      <div className="admin-form-grid provider-card__fields">
        <div className="form-field">
          <FieldLabel htmlFor={`agent-provider-${index}-gateway`}>
            Gateway *
          </FieldLabel>
          <TextInput
            id={`agent-provider-${index}-gateway`}
            value={provider.gateway}
            onChange={(value) => onChange('gateway', value)}
            disabled={disabled}
            placeholder="https://gateway.example/v1"
            mono
          />
        </div>
        <div className="form-field">
          <FieldLabel htmlFor={`agent-provider-${index}-key`}>
            API Key *
          </FieldLabel>
          <TextInput
            id={`agent-provider-${index}-key`}
            value={provider.api_key}
            onChange={(value) => onChange('api_key', value)}
            disabled={disabled}
            placeholder="API key"
            mono
          />
        </div>
      </div>
      <section className="provider-models">
        <div className="provider-models__head">
          <h4>Models</h4>
          <button
            type="button"
            className="button button--ghost button--small add-action"
            onClick={onAddModel}
            disabled={disabled}
          >
            <Plus size={14} />
            添加 Model
          </button>
        </div>
        {provider.models.length === 0 ? (
          <p className="provider-empty">暂无模型</p>
        ) : (
          <div className="model-list">
            {provider.models.map((model, modelIndex) => (
              <ModelRow
                key={`${provider.name}-${modelIndex}`}
                model={model}
                providerIndex={index}
                modelIndex={modelIndex}
                disabled={disabled}
                onChange={(field, value) =>
                  onChangeModel(modelIndex, field, value)
                }
                onRemove={() => onRemoveModel(modelIndex)}
              />
            ))}
          </div>
        )}
      </section>
      {problems.length > 0 ? (
        <ul className="provider-card__errors">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      ) : null}
    </article>
  );
}

function ProviderConfigEditor({
  providers,
  product,
  disabled,
  onChange,
}: {
  providers: AgentProviderDraft[];
  product: AgentProduct | undefined;
  disabled: boolean;
  onChange: (next: AgentProviderDraft[]) => void;
}): JSX.Element {
  const problem = providerRequirementProblem(product, providers);
  const updateProvider = (
    index: number,
    field: 'gateway' | 'api_key',
    value: string,
  ): void => {
    onChange(
      providers.map((provider, current) =>
        current === index ? { ...provider, [field]: value } : provider,
      ),
    );
  };
  const addModel = (index: number): void => {
    onChange(
      providers.map((provider, current) =>
        current === index
          ? { ...provider, models: [...provider.models, { name: '' }] }
          : provider,
      ),
    );
  };
  const changeModel = (
    providerIndex: number,
    modelIndex: number,
    field: OptionalModelField | 'name',
    value: string | number | undefined,
  ): void => {
    onChange(
      providers.map((provider, current) =>
        current === providerIndex
          ? {
              ...provider,
              models: updatedModels(provider.models, modelIndex, field, value),
            }
          : provider,
      ),
    );
  };
  const removeProvider = (index: number): void => {
    onChange(providers.filter((_, current) => current !== index));
  };
  const removeModel = (providerIndex: number, modelIndex: number): void => {
    onChange(
      providers.map((provider, current) =>
        current === providerIndex
          ? {
              ...provider,
              models: provider.models.filter(
                (_, modelCurrent) => modelCurrent !== modelIndex,
              ),
            }
          : provider,
      ),
    );
  };
  return (
    <div className="provider-editor">
      {providers.length === 0 ? (
        <div className="provider-empty-card">
          <strong>暂无 Provider</strong>
        </div>
      ) : (
        <div className="provider-list">
          {providers.map((provider, index) => (
            <ProviderCard
              key={provider.name}
              provider={provider}
              index={index}
              disabled={disabled}
              onChange={(field, value) =>
                updateProvider(index, field, value)
              }
              onAddModel={() => addModel(index)}
              onChangeModel={(modelIndex, field, value) =>
                changeModel(index, modelIndex, field, value)
              }
              onRemoveModel={(modelIndex) => removeModel(index, modelIndex)}
              onRemove={() => removeProvider(index)}
            />
          ))}
        </div>
      )}
      {problem ? (
        <p className="form-error" role="alert">
          {problem}
        </p>
      ) : null}
    </div>
  );
}

function ProviderPanel({
  providers,
  product,
  disabled,
  onChange,
}: {
  providers: AgentProviderDraft[];
  product: AgentProduct | undefined;
  disabled: boolean;
  onChange: (next: AgentProviderDraft[]) => void;
}): JSX.Element {
  const [adding, setAdding] = useState(false);

  const addProvider = (provider: AgentProviderDraft): void => {
    onChange([...providers, provider]);
    setAdding(false);
  };

  return (
    <Panel
      title="Provider 与模型"
      actions={
        <div className="provider-panel__actions">
          <span className="provider-panel__count">
            {providers.length} 个
          </span>
          <button
            type="button"
            className="button button--ghost button--small add-action"
            onClick={() => setAdding(true)}
            disabled={disabled || adding}
          >
            <Plus size={15} />
            添加 Provider
          </button>
        </div>
      }
    >
      {adding ? (
        <AddProviderForm
          names={providers.map((provider) => provider.name)}
          product={product}
          disabled={disabled}
          onAdd={addProvider}
          onCancel={() => setAdding(false)}
        />
      ) : null}
      <ProviderConfigEditor
        providers={providers}
        product={product}
        disabled={disabled}
        onChange={onChange}
      />
    </Panel>
  );
}

function AgentCreationPanel({
  agent,
  onCreated,
}: {
  agent: AgentSettingsView;
  onCreated: (view: AgentSettingsView) => void;
}): JSX.Element {
  const [providers, setProviders] = useState<AgentProviderDraft[]>([]);
  const [adding, setAdding] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const addProvider = (provider: AgentProviderDraft): void => {
    setProviders((previous) => [...previous, provider]);
    setAdding(false);
  };

  const createMutation = useMutation({
    mutationFn: (patch: AdminSettingsValues) =>
      api.adminCreateAgentSettings(patch),
    retry: false,
    onSuccess: onCreated,
  });

  const create = (): void => {
    const patch: AdminSettingsValues = {};
    if (providers.length > 0) {
      patch.provider_config = providerConfigValue(providers);
    }
    setFormError(null);
    createMutation.mutate(patch);
  };

  const disabled = !agent.writable || createMutation.isPending;
  const selectedHarness = agent.harness?.name ?? '';
  const product = agent.products.find(
    (item) => item.name === selectedHarness,
  );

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
        按需添加 Provider；创建时写入{' '}
        <code className="mono">{agent.configPath}</code>。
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
      {adding ? (
        <AddProviderForm
          names={providers.map((provider) => provider.name)}
          product={product}
          disabled={disabled}
          onAdd={addProvider}
          onCancel={() => setAdding(false)}
        />
      ) : (
        <button
          type="button"
          className="button button--ghost button--small provider-add-button add-action"
          onClick={() => setAdding(true)}
          disabled={disabled}
        >
          <Plus size={15} />
          添加 Provider
        </button>
      )}
      <ProviderConfigEditor
        providers={providers}
        product={product}
        disabled={disabled}
        onChange={setProviders}
      />
    </Panel>
  );
}

export function AgentSettingsPage(): JSX.Element {
  const queryClient = useQueryClient();
  const [edits, setEdits] = useState<EditState | null>(null);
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
        body: `配置已写入 ${view.configPath}；模型缓存需要刷新。`,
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
        body: '管理环境的历史发现已写入缓存；实际运行环境和模型可用性尚未验证。',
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

  const updateProviders = useCallback(
    (next: AgentProviderDraft[]): void => {
      updateDraft('provider_config', providerConfigValue(next));
    },
    [updateDraft],
  );

  const dirty = edits ? !jsonEqual(edits.draft, edits.baseline) : false;
  const patch = useMemo(() => {
    if (!edits) {
      return {};
    }
    const next = diffValues(edits.baseline, edits.draft);
    const providerConfigChanged = !jsonEqual(
      asObject(edits.baseline.provider_config),
      asObject(edits.draft.provider_config),
    );
    if (providerConfigChanged) {
      next.provider_config = cloneJson(asObject(edits.draft.provider_config));
    }
    return next;
  }, [edits]);
  const changes = useMemo(() => flattenDiff(patch), [patch]);

  const fieldsDisabled = !agent?.exists || !agent.writable || saveMutation.isPending;
  const providers = providerDrafts(
    edits ? getValue(edits.draft, 'provider_config') : undefined,
  );
  const selectedHarness = agent?.harness?.name ?? '';
  const selectedProduct = agent?.products.find(
    (item) => item.name === selectedHarness,
  );
  const providerProblem = providerConfigurationProblem(
    selectedProduct, providers,
  );

  const canSave = Boolean(
    agent?.exists &&
      agent.writable &&
      edits?.revision &&
      dirty &&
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
          description="读取 Agent 配置。"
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
          description="读取 Agent 配置。"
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
          description="读取 Agent 配置。"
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
          description="读取 Agent 配置。"
        />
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
              body: '已写入 Agent config.json，可刷新模型缓存。',
            });
          }}
        />
        <StaticChecksPanel
          eyebrow="Agent checks"
          title="Agent 环境检查"
          introTitle="Agent 静态环境可见性"
          intro="检查 Agent 自有配置、harness 安装资源、执行环境和模型缓存。"
          introAsText
          compact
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
          description="读取 Agent 配置。"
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

  const product = agent.products.find((item) => item.name === selectedHarness);
  const models = agent.models;
  const cacheMatches = models.available && !models.stale &&
    models.sourceRevision != null && String(models.sourceRevision) === agent.revision &&
    models.harness === selectedHarness;
  const modelEntries = cacheMatches ? models.entries : [];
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
        description="管理 Provider 与模型。"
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
          {agent.problem}。请修正文件或重新创建 Agent 配置。
        </InlineNotice>
      ) : null}

      {agent.blockedReason ? (
        <InlineNotice tone="warn" title="Agent 配置不可写" icon={<ShieldAlert size={17} />}>
          {agent.blockedReason}
        </InlineNotice>
      ) : null}

      <ProviderPanel
        providers={providers}
        product={product}
        disabled={fieldsDisabled}
        onChange={updateProviders}
      />

      <StaticChecksPanel
        eyebrow="Agent checks"
        title="Agent 环境检查"
        introTitle="Agent 静态环境可见性"
        intro="检查 Agent 自有配置、harness 安装资源、执行环境和模型缓存。"
        introAsText
        compact
        loadingLabel="正在执行 Agent 环境检查…"
        emptyMessage="服务端未返回 Agent 环境检查结果。"
        checks={agentChecks}
        isPending={checksQuery.isPending && !checksQuery.data}
        isFetching={checksQuery.isFetching}
        error={checksQuery.error}
        onRefresh={() => void checksQuery.refetch()}
      />

      <Panel
        eyebrow="Models"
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
        <p className="model-cache-hint">
          默认模型在 <a href="#/settings">OpenLibr 配置</a> 手工输入或选择历史候选。
          这些候选来自管理环境的历史发现，实际运行环境和模型可用性尚未验证；构造 Agent 时实时发现。
        </p>
        <div className="model-cache-summary">
          <Chip tone="neutral">{models.harness ?? '未发现'}</Chip>
          <span>{modelEntries.length} 个历史候选</span>
          <span>更新于 {models.discoveredAt ?? '未发现'}</span>
          <Chip tone={models.stale ? 'warn' : cacheMatches ? 'positive' : 'neutral'}>
            {models.stale ? '已失效' : cacheMatches ? '来源匹配' : '无匹配候选'}
          </Chip>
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
        {modelEntries.length > 0 ? (
          <div className="model-cache-table">
            <div className="model-cache-table__head">
              <span>模型</span>
              <span>推理</span>
            </div>
            <ul className="model-cache-list">
              {modelEntries.map((entry) => (
                <li key={entry.selector}>
                  <span className="model-cache-list__name">{entry.label}</span>
                  <span className="model-cache-list__reasoning">
                    {entry.reasoning ? `reasoning ${entry.reasoning}` : '—'}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="muted">没有可展示的历史候选；可刷新或手工输入模型。</p>
        )}
      </Panel>

      <CollapsibleSection title="高级配置">
        <dl className="advanced-settings__list">
          <div>
            <dt>配置文件</dt>
            <dd><code className="mono break-all">{agent.configPath}</code></dd>
          </div>
          <div>
            <dt>revision</dt>
            <dd><code className="mono break-all">{agent.revision ?? 'null'}</code></dd>
          </div>
          <div>
            <dt>上下文目录</dt>
            <dd><code className="mono break-all">{agent.contextsPath}</code></dd>
          </div>
        </dl>
      </CollapsibleSection>

      {patchEntries.length > 0 ? (
        <Panel
          title="保存前变更"
          actions={
            <Chip tone={dirty ? 'active' : 'neutral'}>
              {patchEntries.length} 个字段
            </Chip>
          }
        >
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
