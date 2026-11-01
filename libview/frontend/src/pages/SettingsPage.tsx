import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  RefreshCw,
  Save,
  Settings,
  ShieldAlert,
  Terminal,
  Trash2,
} from 'lucide-react';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type ReactNode,
} from 'react';
import { api, errorMessage, isApiError } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type {
  AdminCheck,
  AdminCheckStatus,
  AdminJsonObject,
  AdminLibrary,
  AdminSettingsValues,
  JsonValue,
  LibraryMutation,
  SettingsView,
} from '../api/types';
import { Chip } from '../components/Chip';
import { PageHeader, Panel, Stat } from '../components/Panel';
import {
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
} from '../components/States';
import { useMonitor } from '../hooks/useMonitor';
import {
  adminFieldLabel,
  type AdminPath,
  cloneJson,
  deleteValue,
  diffValues,
  flattenDiff,
  formatAdminValue,
  getValue,
  isEnvironmentField,
  isJsonObject,
  jsonEqual,
  setValue,
} from '../lib/admin';
import { formatCount } from '../lib/format';

type ModelMode = 'native' | 'list' | 'custom';
type JsonExpectation = 'string-array' | 'bindings' | 'any';

interface EditState {
  draft: AdminSettingsValues;
  baseline: AdminSettingsValues;
  revision: string | null;
  externalRevision: string | null;
}

interface Flash {
  tone: 'positive' | 'info' | 'warn';
  title: string;
  body: ReactNode;
}

const logLevels = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'];
const executionModes = ['sandbox', 'host'];
const workspaceAccessModes = ['none', 'read-only', 'read-write'];
const promptModes = ['append', 'replace'];

const checkStatusLabels: Record<AdminCheckStatus, string> = {
  ready: '正常',
  missing: '缺失',
  unsupported: '不支持',
  unavailable: '不可用',
};

function checkTone(status: AdminCheckStatus): 'positive' | 'danger' | 'warn' {
  if (status === 'ready') {
    return 'positive';
  }
  if (status === 'missing') {
    return 'danger';
  }
  return 'warn';
}

function asObject(value: JsonValue | undefined): AdminJsonObject {
  return isJsonObject(value) ? value : {};
}

function asString(value: JsonValue | undefined, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function asBoolean(value: JsonValue | undefined, fallback = false): boolean {
  return typeof value === 'boolean' ? value : fallback;
}

function fieldId(prefix: string, path: string): string {
  return `${prefix}-${path.replace(/[^a-zA-Z0-9_-]+/g, '-')}`;
}

function FieldLabel({
  htmlFor,
  children,
  hint,
}: {
  htmlFor: string;
  children: ReactNode;
  hint?: ReactNode;
}): JSX.Element {
  return (
    <label className="form-label" htmlFor={htmlFor}>
      <span className="form-label__text">{children}</span>
      {hint ? <span className="form-label__hint">{hint}</span> : null}
    </label>
  );
}

function TextInput({
  id,
  value,
  onChange,
  disabled,
  placeholder,
  mono = false,
  autoComplete,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  placeholder?: string;
  mono?: boolean;
  autoComplete?: string;
}): JSX.Element {
  return (
    <input
      id={id}
      className={`text-input ${mono ? 'mono' : ''}`.trim()}
      type="text"
      value={value}
      onChange={(event: ChangeEvent<HTMLInputElement>) =>
        onChange(event.target.value)
      }
      disabled={disabled}
      placeholder={placeholder}
      autoComplete={autoComplete ?? 'off'}
      spellCheck={false}
    />
  );
}

function JsonEditor({
  id,
  label,
  path,
  value,
  expectation,
  hint,
  disabled,
  onChange,
  onError,
}: {
  id: string;
  label: string;
  path: string;
  value: JsonValue;
  expectation: JsonExpectation;
  hint?: ReactNode;
  disabled: boolean;
  onChange: (path: AdminPath, value: JsonValue) => void;
  onError: (path: string, message: string | null) => void;
}): JSX.Element {
  const [text, setText] = useState(() => JSON.stringify(value ?? null, null, 2));
  const [error, setError] = useState<string | null>(null);
  const edited = useRef(false);

  useEffect(() => {
    if (!edited.current) {
      setText(JSON.stringify(value ?? null, null, 2));
    }
  }, [value]);

  useEffect(() => {
    return () => onError(path, null);
  }, [onError, path]);

  const validate = (parsed: JsonValue): string | null => {
    if (expectation === 'string-array') {
      if (!Array.isArray(parsed)) {
        return '必须是 JSON 数组。';
      }
      if (!parsed.every((item) => typeof item === 'string')) {
        return '数组中的每一项都必须是字符串。';
      }
      return null;
    }
    if (expectation === 'bindings') {
      if (!Array.isArray(parsed)) {
        return '必须是 JSON 数组。';
      }
      for (const [index, item] of parsed.entries()) {
        if (item === null || typeof item !== 'object' || Array.isArray(item)) {
          return `第 ${index + 1} 项必须是对象。`;
        }
        const record = item as { [key: string]: JsonValue };
        if (typeof record.source !== 'string' || record.source === '') {
          return `第 ${index + 1} 项需要非空 source。`;
        }
        if (
          record.target !== undefined &&
          record.target !== null &&
          typeof record.target !== 'string'
        ) {
          return `第 ${index + 1} 项的 target 必须是字符串或 null。`;
        }
        if (
          record.writable !== undefined &&
          typeof record.writable !== 'boolean'
        ) {
          return `第 ${index + 1} 项的 writable 必须是布尔值。`;
        }
      }
      return null;
    }
    return null;
  };

  const handleChange = (next: string): void => {
    edited.current = true;
    setText(next);
    let parsed: JsonValue;
    try {
      parsed = JSON.parse(next) as JsonValue;
    } catch {
      const message = 'JSON 格式无效。';
      setError(message);
      onError(path, message);
      return;
    }
    const problem = validate(parsed);
    if (problem) {
      setError(problem);
      onError(path, problem);
      return;
    }
    setError(null);
    onError(path, null);
    onChange(path, parsed);
  };

  return (
    <div className="form-field form-field--wide">
      <FieldLabel htmlFor={id} hint={hint}>
        {label}
      </FieldLabel>
      <textarea
        id={id}
        className="json-input mono"
        value={text}
        onChange={(event) => handleChange(event.target.value)}
        disabled={disabled}
        spellCheck={false}
        aria-invalid={Boolean(error)}
      />
      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function EnvironmentSection({
  values,
  baseline,
  disabled,
  onChange,
  onDelete,
}: {
  values: AdminJsonObject;
  baseline: AdminJsonObject;
  disabled: boolean;
  onChange: (path: AdminPath, value: JsonValue) => void;
  onDelete: (path: AdminPath) => void;
}): JSX.Element {
  type AddForm = { name: string; value: string; error: string | null };
  const [addForms, setAddForms] = useState<Map<string, AddForm>>(
    () => new Map(),
  );
  const [replacing, setReplacing] = useState<Set<string>>(() => new Set());

  const scopeNames = useMemo(() => {
    const known = ['common', 'opencode'];
    const extra = Object.keys(values).filter((scope) => !known.includes(scope));
    return [...known, ...extra];
  }, [values]);

  const scopeObject = (
    source: AdminJsonObject,
    scope: string,
  ): AdminJsonObject => asObject(getValue(source, [scope]));

  const updateAddForm = (
    scope: string,
    field: 'name' | 'value',
    value: string,
  ): void => {
    setAddForms((current) => {
      const next = new Map(current);
      const previous = current.get(scope) ?? {
        name: '',
        value: '',
        error: null,
      };
      next.set(
        scope,
        field === 'name'
          ? { ...previous, name: value, error: null }
          : { ...previous, value, error: null },
      );
      return next;
    });
  };

  const setFormError = (scope: string, error: string): void => {
    setAddForms((current) => {
      const next = new Map(current);
      const previous = current.get(scope) ?? {
        name: '',
        value: '',
        error: null,
      };
      next.set(scope, { ...previous, error });
      return next;
    });
  };

  const addVariable = (scope: string): void => {
    const form = addForms.get(scope) ?? { name: '', value: '', error: null };
    const name = form.name;
    const existing = scopeObject(values, scope);
    if (!name) {
      setFormError(scope, '变量名不能为空。');
      return;
    }
    if (name.includes('=') || name.includes('\0')) {
      setFormError(scope, '变量名不能包含 = 或 NUL。');
      return;
    }
    if (Object.prototype.hasOwnProperty.call(existing, name)) {
      setFormError(scope, '同名变量已存在，请直接修改原值。');
      return;
    }
    onChange(['environment', scope, name], form.value);
    setAddForms((current) => {
      const next = new Map(current);
      next.set(scope, { name: '', value: '', error: null });
      return next;
    });
  };

  const setReplacingValue = (key: string, value: boolean): void => {
    setReplacing((current) => {
      const next = new Set(current);
      if (value) {
        next.add(key);
      } else {
        next.delete(key);
      }
      return next;
    });
  };

  return (
    <div className="env-scopes">
      <InlineNotice tone="info" title="敏感值保护" icon={<ShieldAlert size={17} />}>
        已脱敏变量在未显式替换时不会进入保存补丁，空白占位不会覆盖原秘密值。可把变量值显式设为空字符串；不支持删除变量时不会显示删除动作。
      </InlineNotice>

      {scopeNames.map((scope, scopeIndex) => {
        const scopeValues = scopeObject(values, scope);
        const entries = Object.entries(scopeValues);
        const addForm = addForms.get(scope) ?? {
          name: '',
          value: '',
          error: null,
        };
        return (
          <section className="env-scope" key={scope}>
            <div className="env-scope__head">
              <div>
                <h3>{scope}</h3>
                <p>environment.{scope}</p>
              </div>
              <Chip tone="neutral">{entries.length} 个变量</Chip>
            </div>

            {entries.length === 0 ? (
              <p className="muted env-scope__empty">该作用域还没有配置变量。</p>
            ) : (
              <div className="env-list">
                {entries.map(([name, draftValue], index) => {
                  const segments = ['environment', scope, name] as const;
                  const rowKey = JSON.stringify([scope, name]);
                  const baselineValue = getValue(baseline, [scope, name]);
                  const redacted =
                    baselineValue === null || draftValue === null;
                  const changed = !jsonEqual(draftValue, baselineValue);
                  const isNew = !Object.prototype.hasOwnProperty.call(
                    scopeObject(baseline, scope),
                    name,
                  );
                  const replacingValue = replacing.has(rowKey);
                  const inputId = `${fieldId('env', `${scopeIndex}-${index}`)}-${index}`;
                  const valueText =
                    typeof draftValue === 'string' ? draftValue : '';

                  return (
                    <div className="env-row" key={rowKey}>
                      <div className="env-row__name">
                        <code className="mono">{name}</code>
                        {redacted ? <Chip tone="warn">已脱敏</Chip> : null}
                        {isNew ? <Chip tone="info">新增</Chip> : null}
                        {changed ? <Chip tone="positive">已修改</Chip> : null}
                      </div>

                      <div className="env-row__value">
                        {redacted && !replacingValue ? (
                          <span className="env-redacted mono">
                            已配置，保存时保留原值
                          </span>
                        ) : (
                          <>
                            <label className="sr-only" htmlFor={inputId}>
                              {scope} 变量 {name} 的值
                            </label>
                            <input
                              id={inputId}
                              className="text-input mono"
                              type="text"
                              value={valueText}
                              onChange={(event) =>
                                onChange(segments, event.target.value)
                              }
                              disabled={disabled}
                              placeholder={
                                redacted
                                  ? '输入替换值；留空会显式设为空字符串'
                                  : '变量值，可为空字符串'
                              }
                              autoComplete="off"
                              spellCheck={false}
                            />
                          </>
                        )}
                      </div>

                      <div className="env-row__actions">
                        {redacted ? (
                          replacingValue ? (
                            <>
                              <button
                                type="button"
                                className="button button--ghost button--small"
                                disabled={disabled}
                                onClick={() => onChange(segments, '')}
                              >
                                设为空字符串
                              </button>
                              <button
                                type="button"
                                className="button button--ghost button--small"
                                disabled={disabled}
                                onClick={() => {
                                  onChange(segments, baselineValue ?? null);
                                  setReplacingValue(rowKey, false);
                                }}
                              >
                                取消替换
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="button button--ghost button--small"
                              disabled={disabled}
                              onClick={() => setReplacingValue(rowKey, true)}
                            >
                              替换此变量
                            </button>
                          )
                        ) : null}
                        {isNew ? (
                          <button
                            type="button"
                            className="button button--ghost button--small"
                            disabled={disabled}
                            onClick={() => onDelete(segments)}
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
                <label className="sr-only" htmlFor={`env-add-name-${scopeIndex}`}>
                  {scope} 新变量名
                </label>
                <input
                  id={`env-add-name-${scopeIndex}`}
                  className="text-input mono"
                  type="text"
                  value={addForm.name}
                  onChange={(event) =>
                    updateAddForm(scope, 'name', event.target.value)
                  }
                  disabled={disabled}
                  placeholder="变量名"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
              <div>
                <label className="sr-only" htmlFor={`env-add-value-${scopeIndex}`}>
                  {scope} 新变量值
                </label>
                <input
                  id={`env-add-value-${scopeIndex}`}
                  className="text-input mono"
                  type="text"
                  value={addForm.value}
                  onChange={(event) =>
                    updateAddForm(scope, 'value', event.target.value)
                  }
                  disabled={disabled}
                  placeholder="值，可为空字符串"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
              <button
                type="button"
                className="button button--ghost button--small"
                disabled={disabled}
                onClick={() => addVariable(scope)}
              >
                添加变量
              </button>
            </div>
            {addForm.error ? (
              <p className="form-error" role="alert">
                {addForm.error}
              </p>
            ) : null}
          </section>
        );
      })}
    </div>
  );
}

export function SettingsPage(): JSX.Element {
  const queryClient = useQueryClient();
  const { overview } = useMonitor();
  const [edits, setEdits] = useState<EditState | null>(null);
  const [jsonErrors, setJsonErrors] = useState<Record<string, string>>({});
  const [modelModes, setModelModes] = useState<Record<string, ModelMode>>({});
  const [formVersion, setFormVersion] = useState(0);
  const [flash, setFlash] = useState<Flash | null>(null);
  const [resetConfirmation, setResetConfirmation] = useState('');

  const settingsQuery = useQuery({
    queryKey: queryKeys.adminSettings,
    queryFn: ({ signal }) => api.adminSettings(signal),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  const checksQuery = useQuery({
    queryKey: queryKeys.adminChecks,
    queryFn: ({ signal }) => api.adminChecks(signal),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  const settings = settingsQuery.data;

  const applyView = useCallback(
    (view: SettingsView): void => {
      const values = cloneJson(view.values);
      queryClient.setQueryData(queryKeys.adminSettings, view);
      setEdits({
        draft: values,
        baseline: cloneJson(values),
        revision: view.revision,
        externalRevision: null,
      });
      setJsonErrors({});
      setModelModes({});
      setResetConfirmation('');
      setFormVersion((value) => value + 1);
    },
    [queryClient],
  );

  useEffect(() => {
    if (!settings) {
      return;
    }
    setEdits((previous) => {
      const incoming = cloneJson(settings.values);
      if (!previous) {
        return {
          draft: incoming,
          baseline: incoming,
          revision: settings.revision,
          externalRevision: null,
        };
      }
      const dirty = !jsonEqual(previous.draft, previous.baseline);
      if (!dirty) {
        return {
          draft: incoming,
          baseline: incoming,
          revision: settings.revision,
          externalRevision: null,
        };
      }
      if (previous.revision === settings.revision) {
        return previous;
      }
      return { ...previous, externalRevision: settings.revision };
    });
  }, [settings]);

  const draft = edits?.draft;
  const baseline = edits?.baseline;

  const defaultHarness = draft
    ? asString(getValue(draft, 'defaultHarness'))
    : '';
  const selectedHarness =
    defaultHarness || settings?.harnesses[0]?.name || '';

  const modelsQuery = useQuery({
    queryKey: queryKeys.adminModels(selectedHarness),
    queryFn: ({ signal }) => api.adminModels(selectedHarness, signal),
    enabled: Boolean(selectedHarness) && Boolean(settings?.exists),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  const refreshObservedQueries = useCallback((): void => {
    void queryClient.invalidateQueries({
      predicate: (query) => query.queryKey[0] !== 'adminSettings',
    });
  }, [queryClient]);

  const saveMutation = useMutation({
    mutationFn: ({
      revision,
      patch,
    }: {
      revision: string;
      patch: AdminSettingsValues;
    }) => api.adminSaveSettings(revision, patch),
    retry: false,
    onSuccess: (view) => {
      applyView(view);
      refreshObservedQueries();
      setFlash({
        tone: 'positive',
        title: '配置已保存',
        body: '后续调用会读取新配置；当前运行中的 Agent 不会被在线切换。相关监控、图、运行和历史缓存已刷新。',
      });
    },
  });

  const createMutation = useMutation({
    mutationFn: () => api.adminCreateConfig(),
    retry: false,
    onSuccess: (view) => {
      applyView(view);
      refreshObservedQueries();
      setFlash({
        tone: 'positive',
        title: '默认配置已创建',
        body: '尚未创建任何知识库；可在本页继续编辑或初始化空库。',
      });
    },
  });

  const applyLibraryResult = useCallback(
    (result: LibraryMutation): void => {
      applyView(result.settings);
      refreshObservedQueries();
      setFlash({
        tone: 'positive',
        title: result.status === 'reset' ? '知识库已重置' : '知识库已初始化',
        body: (
          <>
            目标路径 <code className="mono">{result.path}</code>。监控来源与知识查询已刷新。
          </>
        ),
      });
    },
    [applyView, refreshObservedQueries],
  );

  const initMutation = useMutation({
    mutationFn: (revision: string) => api.adminInitializeLibrary(revision),
    retry: false,
    onSuccess: applyLibraryResult,
  });

  const resetMutation = useMutation({
    mutationFn: ({
      revision,
      confirmation,
    }: {
      revision: string;
      confirmation: string;
    }) => api.adminResetLibrary(revision, confirmation),
    retry: false,
    onSuccess: applyLibraryResult,
  });

  const managementPending =
    saveMutation.isPending ||
    createMutation.isPending ||
    initMutation.isPending ||
    resetMutation.isPending;

  const updateDraft = useCallback((path: AdminPath, value: JsonValue): void => {
    setFlash(null);
    setEdits((previous) =>
      previous
        ? { ...previous, draft: setValue(previous.draft, path, value) }
        : previous,
    );
  }, []);

  const deleteDraftValue = useCallback((path: AdminPath): void => {
    setFlash(null);
    setEdits((previous) =>
      previous
        ? { ...previous, draft: deleteValue(previous.draft, path) }
        : previous,
    );
  }, []);

  const handleJsonError = useCallback(
    (path: string, message: string | null): void => {
      setJsonErrors((current) => {
        const next = { ...current };
        if (message) {
          next[path] = message;
        } else {
          delete next[path];
        }
        return next;
      });
    },
    [],
  );

  const dirty = edits ? !jsonEqual(edits.draft, edits.baseline) : false;
  const patch = useMemo(
    () => (edits ? diffValues(edits.baseline, edits.draft) : {}),
    [edits],
  );
  const changes = useMemo(() => flattenDiff(patch), [patch]);
  const hasJsonErrors = Object.keys(jsonErrors).length > 0;
  const libraryPathProblem =
    draft && asString(getValue(draft, 'paths.library')).trim() === ''
      ? '知识库路径不能为空。'
      : null;

  const running = overview.data?.liveness.status === 'running';
  const blockedReason =
    settings?.blockedReason ??
    (settings && !settings.writable ? '当前配置不可写。' : null) ??
    (running ? 'OpenLibr 正在运行，配置与知识库管理写入已暂停。' : null) ??
    (settings?.library.checkpointPresent
      ? '知识库存在未处理 checkpoint，配置与知识库管理写入已暂停。'
      : null);
  const libraryBlockedReason =
    blockedReason ??
    (dirty || hasJsonErrors
      ? '请先修正 JSON 错误，或保存／重新读取本地配置修改，再管理知识库。'
      : null);
  const createBlockedReason =
    settings?.blockedReason ??
    (settings && !settings.writable ? '服务端报告当前配置不可写。' : null);

  const canSave = Boolean(
    settings?.exists &&
      edits?.revision &&
      dirty &&
      !blockedReason &&
      !hasJsonErrors &&
      !libraryPathProblem &&
      !managementPending,
  );

  const reloadSettings = async (): Promise<void> => {
    saveMutation.reset();
    createMutation.reset();
    initMutation.reset();
    resetMutation.reset();
    const result = await settingsQuery.refetch();
    if (result.data) {
      const wasDirty = dirty;
      applyView(result.data);
      setFlash({
        tone: 'info',
        title: '已重新读取配置',
        body: wasDirty
          ? '本地未保存修改已丢弃，当前显示服务端最新配置。'
          : '当前显示服务端最新配置。',
      });
    }
  };

  const saveSettings = (): void => {
    if (!edits?.revision || !canSave) {
      return;
    }
    saveMutation.mutate({ revision: edits.revision, patch });
  };

  const initializeLibrary = (): void => {
    if (!settings?.revision || !settings.exists) {
      return;
    }
    initMutation.mutate(settings.revision);
  };

  const resetLibrary = (): void => {
    if (
      !settings?.revision ||
      !settings.library.path ||
      resetConfirmation !== settings.library.path
    ) {
      return;
    }
    resetMutation.mutate({
      revision: settings.revision,
      confirmation: resetConfirmation,
    });
  };

  if (settingsQuery.isPending && !settings) {
    return (
      <>
        <PageHeader
          eyebrow="Settings & lifecycle"
          title="设置与管理"
          description="读取配置、执行环境与知识库状态。"
        />
        <Panel>
          <LoadingState label="正在读取配置与管理状态…" />
        </Panel>
      </>
    );
  }

  if (settingsQuery.isError && !settings) {
    return (
      <>
        <PageHeader
          eyebrow="Settings & lifecycle"
          title="设置与管理"
          description="读取配置、执行环境与知识库状态。"
        />
        <Panel>
          <ErrorState
            title="无法读取设置"
            error={settingsQuery.error}
            onRetry={() => void settingsQuery.refetch()}
          />
        </Panel>
      </>
    );
  }

  if (!settings || !edits || !draft || !baseline) {
    return (
      <>
        <PageHeader
          eyebrow="Settings & lifecycle"
          title="设置与管理"
          description="读取配置、执行环境与知识库状态。"
        />
        <Panel>
          <LoadingState label="正在整理可编辑配置…" />
        </Panel>
      </>
    );
  }

  const fieldsDisabled = !settings.exists || managementPending;
  const harnessOptions =
    settings.harnesses.length > 0
      ? settings.harnesses
      : selectedHarness
        ? [{ name: selectedHarness, description: '' }]
        : [];
  const harnessPath = selectedHarness
    ? `harnesses.${selectedHarness}`
    : 'harnesses';
  const harnessSettings = asObject(getValue(draft, harnessPath));
  const rawModel = harnessSettings.model;
  const modelValue = typeof rawModel === 'string' ? rawModel : null;
  const availableModels =
    modelsQuery.data?.available === true ? modelsQuery.data.models : [];
  const derivedModelMode: ModelMode = !modelValue
    ? 'native'
    : availableModels.includes(modelValue)
      ? 'list'
      : 'custom';
  const modelMode = modelModes[selectedHarness] ?? derivedModelMode;
  const modelSelectValue =
    modelMode === 'native'
      ? ''
      : modelMode === 'list'
        ? (modelValue ?? '')
        : '__custom__';
  const harnessDescription =
    harnessOptions.find((item) => item.name === selectedHarness)?.description ??
    '';

  const patchEntries = changes.map((entry) => ({
    ...entry,
    key: JSON.stringify(entry.segments),
    label: adminFieldLabel(entry.segments),
    before: getValue(baseline, entry.segments),
    sensitive: isEnvironmentField(entry.segments),
  }));

  const saveConflict =
    isApiError(saveMutation.error) && saveMutation.error.status === 409;

  const setModelMode = (mode: ModelMode): void => {
    setModelModes((current) => ({ ...current, [selectedHarness]: mode }));
  };

  return (
    <>
      <PageHeader
        eyebrow="Settings & lifecycle"
        title="设置与管理"
        description="编辑当前监控配置、检查执行环境并管理知识库生命周期。保存只更新显式改动的字段；运行中的工作流不会被在线切换。"
        actions={
          <>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => void reloadSettings()}
              disabled={settingsQuery.isFetching || managementPending}
            >
              <RefreshCw
                size={15}
                className={settingsQuery.isFetching ? 'spin' : undefined}
              />
              {dirty ? '放弃修改并重读' : '重新读取'}
            </button>
            <button
              type="button"
              className="button button--primary"
              onClick={saveSettings}
              disabled={!canSave}
              title={
                hasJsonErrors
                  ? '请先修正 JSON 编辑器中的错误'
                  : blockedReason ?? undefined
              }
            >
              <Save size={15} />
              保存更改
            </button>
          </>
        }
      />

      {settingsQuery.isError ? (
        <InlineNotice tone="warn" title="刷新失败，保留上次设置">
          {errorMessage(settingsQuery.error)}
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
              配置可能在编辑期间被外部修改。本地编辑仍保留；请重新读取并核对后再次编辑，
              不要直接覆盖外部版本。
            </p>
          ) : null}
        </InlineNotice>
      ) : null}

      {edits.externalRevision ? (
        <InlineNotice
          tone="warn"
          title="检测到外部配置变化"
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
            disabled={settingsQuery.isFetching || managementPending}
          >
            重新读取并丢弃本地修改
          </button>
        </InlineNotice>
      ) : null}

      {blockedReason ? (
        <InlineNotice
          tone="warn"
          title="写入已阻止"
          icon={<ShieldAlert size={17} />}
        >
          {blockedReason}
        </InlineNotice>
      ) : null}

      <Panel
        eyebrow="Configuration"
        title="当前配置"
        actions={
          <>
            <Chip tone={settings.exists ? 'positive' : 'warn'}>
              {settings.exists ? '配置已存在' : '尚未创建配置'}
            </Chip>
            <Chip tone={settings.writable ? 'info' : 'neutral'}>
              {settings.writable ? '可写' : '不可写'}
            </Chip>
            {dirty ? <Chip tone="active">有未保存修改</Chip> : null}
          </>
        }
      >
        <div className="admin-status-grid">
          <div>
            <span>配置文件</span>
            <code className="mono break-all">{settings.configPath}</code>
          </div>
          <div>
            <span>revision</span>
            <code className="mono break-all">{settings.revision ?? 'null'}</code>
          </div>
          <div>
            <span>默认 harness</span>
            <strong>{defaultHarness || '—'}</strong>
          </div>
          <div>
            <span>知识库</span>
            <code className="mono break-all">
              {settings.library.path ?? '未配置'}
            </code>
          </div>
        </div>
        {settings.blockedReason ? (
          <p className="form-hint">服务端阻止原因：{settings.blockedReason}</p>
        ) : null}
      </Panel>

      {!settings.exists ? (
        <Panel
          eyebrow="Create"
          title="创建默认配置"
          actions={
            <button
              type="button"
              className="button button--primary"
              onClick={() => createMutation.mutate()}
              disabled={
                createMutation.isPending || Boolean(createBlockedReason)
              }
              title={createBlockedReason ?? undefined}
            >
              <Settings size={15} />
              创建默认配置
            </button>
          }
        >
          <p className="muted">
            配置尚不存在。GET 设置接口不会创建文件；下方展示默认值，仅供查看。显式创建后才会写入
            <code className="mono"> {settings.configPath}</code>。
          </p>
          {createBlockedReason ? (
            <p className="form-hint form-hint--warn">
              当前不可创建：{createBlockedReason}
            </p>
          ) : null}
          {createMutation.error ? (
            <InlineNotice tone="danger" title="创建配置失败">
              {errorMessage(createMutation.error)}
            </InlineNotice>
          ) : null}
        </Panel>
      ) : null}

      <Panel
        eyebrow="Harness & paths"
        title="基础配置"
        actions={<Chip tone="neutral">{settings.harnesses.length} 个已注册 harness</Chip>}
      >
        {fieldsDisabled ? (
          <InlineNotice
            tone="neutral"
            title={settings.exists ? '管理操作进行中' : '等待创建配置'}
          >
            {settings.exists
              ? '当前管理写入尚未完成，表单暂时禁用；完成或失败后可继续编辑。'
              : '创建默认配置后可编辑这些字段。'}
          </InlineNotice>
        ) : null}

        <div className="admin-form-grid">
          <div className="form-field">
            <FieldLabel htmlFor="admin-default-harness" hint={harnessDescription}>
              默认 harness
            </FieldLabel>
            <select
              id="admin-default-harness"
              className="select-input"
              value={selectedHarness}
              onChange={(event) => {
                updateDraft('defaultHarness', event.target.value);
              }}
              disabled={fieldsDisabled}
            >
              {harnessOptions.map((item) => (
                <option value={item.name} key={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
            <p className="form-hint">
              选项来自已实现并注册的 harness；不会把配置中任意名称展示为可运行能力。
            </p>
          </div>

          <div className="form-field">
            <FieldLabel
              htmlFor="admin-log-level"
              hint="后续调用读取；不改变已运行进程的环境"
            >
              日志等级
            </FieldLabel>
            <select
              id="admin-log-level"
              className="select-input"
              value={asString(getValue(draft, 'logging.level'), 'INFO')}
              onChange={(event) =>
                updateDraft('logging.level', event.target.value)
              }
              disabled={fieldsDisabled}
            >
              {logLevels.map((level) => (
                <option value={level} key={level}>
                  {level}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <FieldLabel
              htmlFor="admin-library-path"
              hint="保存后监控来源切换到该知识库"
            >
              知识库路径
            </FieldLabel>
            <TextInput
              id="admin-library-path"
              value={asString(getValue(draft, 'paths.library'))}
              onChange={(value) =>
                updateDraft('paths.library', value === '' ? null : value)
              }
              disabled={fieldsDisabled}
              placeholder="library 或绝对路径"
              mono
            />
            {libraryPathProblem ? (
              <p className="form-error" role="alert">
                {libraryPathProblem}
              </p>
            ) : null}
          </div>

          <div className="form-field">
            <FieldLabel
              htmlFor="admin-opencode-config"
              hint="相对路径按配置文件目录解析；留空为 null"
            >
              OpenCode 原生配置路径
            </FieldLabel>
            <TextInput
              id="admin-opencode-config"
              value={asString(getValue(draft, 'paths.opencodeConfig'))}
              onChange={(value) =>
                updateDraft(
                  'paths.opencodeConfig',
                  value === '' ? null : value,
                )
              }
              disabled={fieldsDisabled}
              placeholder="例如 /home/me/.config/opencode/opencode.json"
              mono
            />
          </div>
        </div>

        <div className="harness-settings">
          <div className="section-heading">
            <h3>harness 设置 · {selectedHarness || '未选择'}</h3>
            <span className="muted mono">{harnessPath}</span>
          </div>

          <div className="admin-form-grid">
            <div className="form-field">
              <FieldLabel
                htmlFor="admin-model-mode"
                hint="列表来自 harness 原生枚举；也可手工输入"
              >
                模型
              </FieldLabel>
              <select
                id="admin-model-mode"
                className="select-input"
                value={modelSelectValue}
                onChange={(event) => {
                  const next = event.target.value;
                  if (next === '') {
                    setModelMode('native');
                    updateDraft(`${harnessPath}.model`, null);
                    return;
                  }
                  if (next === '__custom__') {
                    setModelMode('custom');
                    return;
                  }
                  setModelMode('list');
                  updateDraft(`${harnessPath}.model`, next);
                }}
                disabled={fieldsDisabled}
              >
                <option value="">使用原生默认模型（null）</option>
                {availableModels.map((model) => (
                  <option value={model} key={model}>
                    {model}
                  </option>
                ))}
                <option value="__custom__">手工输入模型 ID</option>
              </select>

              {modelMode === 'custom' ? (
                <div className="form-inline">
                  <label className="sr-only" htmlFor="admin-model-custom">
                    手工模型 ID
                  </label>
                  <input
                    id="admin-model-custom"
                    className="text-input mono"
                    type="text"
                    value={modelValue ?? ''}
                    onChange={(event) =>
                      updateDraft(
                        `${harnessPath}.model`,
                        event.target.value === '' ? null : event.target.value,
                      )
                    }
                    disabled={fieldsDisabled}
                    placeholder="原生模型 ID；留空表示 null"
                    autoComplete="off"
                    spellCheck={false}
                  />
                </div>
              ) : null}

              {modelsQuery.data && !modelsQuery.data.available ? (
                <p className="form-hint form-hint--warn">
                  无法枚举模型：{modelsQuery.data.reason ?? '未提供原因'}。仍可手工填写原生模型标识。
                </p>
              ) : null}
              {modelsQuery.isError ? (
                <p className="form-hint form-hint--warn">
                  模型列表读取失败，可继续手工输入。{errorMessage(modelsQuery.error)}
                </p>
              ) : null}
              {modelsQuery.isFetching && settings.exists ? (
                <p className="form-hint">正在读取模型列表…</p>
              ) : null}
              {modelValue === null ? (
                <p className="form-hint">
                  原生默认模型使用 null。当前 OpenCode 沙箱在 model 为空时仍需显式原生配置文件和授权投影。
                </p>
              ) : null}
            </div>

            <div className="form-field">
              <FieldLabel htmlFor="admin-harness-executable" hint="后续调用使用">
                executable
              </FieldLabel>
              <TextInput
                id="admin-harness-executable"
                value={asString(harnessSettings.executable)}
                onChange={(value) =>
                  updateDraft(`${harnessPath}.executable`, value)
                }
                disabled={fieldsDisabled}
                mono
              />
            </div>

            <div className="form-field">
              <FieldLabel htmlFor="admin-harness-agent">agent</FieldLabel>
              <TextInput
                id="admin-harness-agent"
                value={asString(harnessSettings.agent)}
                onChange={(value) =>
                  updateDraft(`${harnessPath}.agent`, value)
                }
                disabled={fieldsDisabled}
                mono
              />
            </div>

            <div className="form-field">
              <FieldLabel htmlFor="admin-harness-prompt-mode">
                promptMode
              </FieldLabel>
              <select
                id="admin-harness-prompt-mode"
                className="select-input"
                value={asString(harnessSettings.promptMode, 'append')}
                onChange={(event) =>
                  updateDraft(`${harnessPath}.promptMode`, event.target.value)
                }
                disabled={fieldsDisabled}
              >
                {promptModes.map((mode) => (
                  <option value={mode} key={mode}>
                    {mode}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <JsonEditor
            key={`${harnessPath}.permissions-${formVersion}`}
            id={fieldId('admin-permissions', harnessPath)}
            label="permissions（JSON，可为 null）"
            path={`${harnessPath}.permissions`}
            value={harnessSettings.permissions ?? null}
            expectation="any"
            hint="保留原生 harness 权限结构；Save 时按原结构整体提交。"
            disabled={fieldsDisabled}
            onChange={updateDraft}
            onError={handleJsonError}
          />
        </div>
      </Panel>

      <Panel eyebrow="Execution environment" title="执行环境与访问策略">
        <div className="admin-form-grid">
          <div className="form-field">
            <FieldLabel htmlFor="admin-exec-mode" hint="sandbox 使用 bwrap 隔离">
              执行模式
            </FieldLabel>
            <select
              id="admin-exec-mode"
              className="select-input"
              value={asString(
                getValue(draft, 'executionEnvironment.mode'),
                'sandbox',
              )}
              onChange={(event) =>
                updateDraft('executionEnvironment.mode', event.target.value)
              }
              disabled={fieldsDisabled}
            >
              {executionModes.map((mode) => (
                <option value={mode} key={mode}>
                  {mode}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <FieldLabel htmlFor="admin-exec-workspace">
              工作区访问权限
            </FieldLabel>
            <select
              id="admin-exec-workspace"
              className="select-input"
              value={asString(
                getValue(draft, 'executionEnvironment.workspaceAccess'),
                'read-only',
              )}
              onChange={(event) =>
                updateDraft(
                  'executionEnvironment.workspaceAccess',
                  event.target.value,
                )
              }
              disabled={fieldsDisabled}
            >
              {workspaceAccessModes.map((mode) => (
                <option value={mode} key={mode}>
                  {mode}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <FieldLabel htmlFor="admin-exec-backend">
              沙箱后端程序
            </FieldLabel>
            <TextInput
              id="admin-exec-backend"
              value={asString(
                getValue(draft, 'executionEnvironment.backendExecutable'),
                'bwrap',
              )}
              onChange={(value) =>
                updateDraft(
                  'executionEnvironment.backendExecutable',
                  value,
                )
              }
              disabled={fieldsDisabled}
              mono
            />
          </div>

          <div className="form-field form-field--checks">
            <span className="form-label__text">执行开关</span>
            <label className="check-line" htmlFor="admin-exec-network">
              <input
                id="admin-exec-network"
                type="checkbox"
                checked={asBoolean(
                  getValue(draft, 'executionEnvironment.network'),
                  true,
                )}
                onChange={(event) =>
                  updateDraft(
                    'executionEnvironment.network',
                    event.target.checked,
                  )
                }
                disabled={fieldsDisabled}
              />
              <span>允许沙箱网络</span>
            </label>
            <label className="check-line" htmlFor="admin-exec-persist">
              <input
                id="admin-exec-persist"
                type="checkbox"
                checked={asBoolean(
                  getValue(draft, 'executionEnvironment.persistSessions'),
                  true,
                )}
                onChange={(event) =>
                  updateDraft(
                    'executionEnvironment.persistSessions',
                    event.target.checked,
                  )
                }
                disabled={fieldsDisabled}
              />
              <span>保留会话数据</span>
            </label>
            <label className="check-line" htmlFor="admin-exec-retain">
              <input
                id="admin-exec-retain"
                type="checkbox"
                checked={asBoolean(
                  getValue(draft, 'executionEnvironment.retainOnFailure'),
                  false,
                )}
                onChange={(event) =>
                  updateDraft(
                    'executionEnvironment.retainOnFailure',
                    event.target.checked,
                  )
                }
                disabled={fieldsDisabled}
              />
              <span>失败时保留环境</span>
            </label>
          </div>
        </div>

        <div className="admin-form-grid admin-form-grid--json">
          <JsonEditor
            key={`inherit-${formVersion}`}
            id="admin-exec-inherit"
            label="继承的环境变量（JSON 字符串数组）"
            path="executionEnvironment.inheritEnvironment"
            value={
              Array.isArray(
                getValue(draft, 'executionEnvironment.inheritEnvironment'),
              )
                ? (getValue(
                    draft,
                    'executionEnvironment.inheritEnvironment',
                  ) as JsonValue)
                : []
            }
            expectation="string-array"
            hint="例如 PATH、LANG；按整个数组替换，原有值会在此预填。"
            disabled={fieldsDisabled}
            onChange={updateDraft}
            onError={handleJsonError}
          />

          <JsonEditor
            key={`runtime-${formVersion}`}
            id="admin-exec-runtime"
            label="运行时系统路径（JSON 字符串数组）"
            path="executionEnvironment.runtimePaths"
            value={
              Array.isArray(
                getValue(draft, 'executionEnvironment.runtimePaths'),
              )
                ? (getValue(
                    draft,
                    'executionEnvironment.runtimePaths',
                  ) as JsonValue)
                : []
            }
            expectation="string-array"
            hint="复用原数组；保存时整体替换。"
            disabled={fieldsDisabled}
            onChange={updateDraft}
            onError={handleJsonError}
          />

          <JsonEditor
            key={`readonly-${formVersion}`}
            id="admin-exec-readonly"
            label="只读路径（JSON 字符串数组）"
            path="executionEnvironment.readOnlyPaths"
            value={
              Array.isArray(
                getValue(draft, 'executionEnvironment.readOnlyPaths'),
              )
                ? (getValue(
                    draft,
                    'executionEnvironment.readOnlyPaths',
                  ) as JsonValue)
                : []
            }
            expectation="string-array"
            hint="相对路径按配置文件目录解析；不存在会在运行时失败。"
            disabled={fieldsDisabled}
            onChange={updateDraft}
            onError={handleJsonError}
          />

          <JsonEditor
            key={`writable-${formVersion}`}
            id="admin-exec-writable"
            label="可写路径（JSON 字符串数组）"
            path="executionEnvironment.writablePaths"
            value={
              Array.isArray(
                getValue(draft, 'executionEnvironment.writablePaths'),
              )
                ? (getValue(
                    draft,
                    'executionEnvironment.writablePaths',
                  ) as JsonValue)
                : []
            }
            expectation="string-array"
            hint="按整个数组替换；请确认路径确实需要写入权限。"
            disabled={fieldsDisabled}
            onChange={updateDraft}
            onError={handleJsonError}
          />

          <JsonEditor
            key={`bindings-${formVersion}`}
            id="admin-exec-bindings"
            label="路径绑定 bindings（JSON 数组）"
            path="executionEnvironment.bindings"
            value={
              Array.isArray(
                getValue(draft, 'executionEnvironment.bindings'),
              )
                ? (getValue(
                    draft,
                    'executionEnvironment.bindings',
                  ) as JsonValue)
                : []
            }
            expectation="bindings"
            hint="每项为 {source, target?, writable?}；source 必填，target 可选，writable 为布尔值。"
            disabled={fieldsDisabled}
            onChange={updateDraft}
            onError={handleJsonError}
          />
        </div>
      </Panel>

      <Panel eyebrow="Environment variables" title="环境变量">
        <EnvironmentSection
          key={`env-${formVersion}`}
          values={asObject(draft.environment)}
          baseline={asObject(baseline.environment)}
          disabled={fieldsDisabled}
          onChange={updateDraft}
          onDelete={deleteDraftValue}
        />
      </Panel>

      <Panel
        eyebrow="Pending changes"
        title="保存前变更"
        actions={
          <Chip tone={dirty ? 'active' : 'neutral'}>
            {patchEntries.length} 个字段
          </Chip>
        }
      >
        <p className="muted">
          仅提交下列用户改动字段；其他配置、已有环境变量和未显式替换的脱敏值保持原样。
        </p>
        {patchEntries.length === 0 ? (
          <EmptyState
            title="没有未保存修改"
            message="编辑基础配置、执行环境或环境变量后，这里会列出将提交的字段。"
          />
        ) : (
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
                      {entry.sensitive
                        ? entry.value === ''
                          ? '（空字符串）'
                          : '（环境变量值已隐藏）'
                        : formatAdminValue(entry.value)}
                    </code>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
        {hasJsonErrors ? (
          <InlineNotice tone="danger" title="存在 JSON 编辑错误">
            请修正错误后再保存；无效 JSON 不会写入草稿或提交补丁。
          </InlineNotice>
        ) : null}
        <div className="panel-actions-row">
          <button
            type="button"
            className="button button--ghost"
            onClick={() => void reloadSettings()}
            disabled={settingsQuery.isFetching || managementPending}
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
            {saveMutation.isPending ? '保存中…' : '保存更改'}
          </button>
        </div>
      </Panel>

      <Panel
        eyebrow="Static checks"
        title="静态环境检查"
        actions={
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void checksQuery.refetch()}
            disabled={checksQuery.isFetching}
          >
            <RefreshCw
              size={14}
              className={checksQuery.isFetching ? 'spin' : undefined}
            />
            重新检查
          </button>
        }
      >
        <InlineNotice tone="info" title="这是静态检查，不是模型成功" icon={<Terminal size={17} />}>
          检查 Python、Git、harness、沙箱与资源是否可见；不调用模型，也不根据 TCP
          连接宣称模型可用。
        </InlineNotice>

        {checksQuery.isPending && !checksQuery.data ? (
          <LoadingState label="正在执行静态检查…" compact />
        ) : null}
        {checksQuery.isError && !checksQuery.data ? (
          <ErrorState
            title="静态检查不可用"
            error={checksQuery.error}
            onRetry={() => void checksQuery.refetch()}
            compact
          />
        ) : null}
        {checksQuery.data ? (
          checksQuery.data.checks.length === 0 ? (
            <EmptyState title="没有检查项" message="服务端未返回静态检查结果。" />
          ) : (
            <div className="check-list">
              {checksQuery.data.checks.map((check) => (
                <CheckRow check={check} key={check.name} />
              ))}
            </div>
          )
        ) : null}
        {checksQuery.isError && checksQuery.data ? (
          <InlineNotice tone="warn" title="刷新失败，保留上次检查结果">
            {errorMessage(checksQuery.error)}
          </InlineNotice>
        ) : null}
      </Panel>

      <LibraryPanel
        library={settings.library}
        revision={settings.revision}
        configExists={settings.exists}
        blockedReason={libraryBlockedReason}
        resetConfirmation={resetConfirmation}
        setResetConfirmation={setResetConfirmation}
        initPending={initMutation.isPending}
        resetPending={resetMutation.isPending}
        mutationPending={managementPending}
        initError={initMutation.error}
        resetError={resetMutation.error}
        canInitialize={Boolean(
          settings.exists &&
            settings.revision &&
            !settings.library.exists &&
            !libraryBlockedReason &&
            !managementPending,
        )}
        canReset={Boolean(
          settings.exists &&
            settings.revision &&
            settings.library.exists &&
            settings.library.path &&
            resetConfirmation === settings.library.path &&
            !libraryBlockedReason &&
            !managementPending,
        )}
        onInitialize={initializeLibrary}
        onReset={resetLibrary}
      />

      <p className="page-footnote">
        本页不启动、取消或恢复工作流，也不提供普通知识 CRUD、认证或 provider
        配置。保存与库管理通过显式写接口完成；成功后会刷新监控、图、运行和历史缓存。
      </p>
    </>
  );
}

function CheckRow({ check }: { check: AdminCheck }): JSX.Element {
  return (
    <div className="check-row">
      <div className="check-row__name">
        <strong>{check.name}</strong>
        <Chip tone={checkTone(check.status)}>
          {checkStatusLabels[check.status]}
        </Chip>
      </div>
      <p>{check.detail || '未提供说明。'}</p>
    </div>
  );
}

function LibraryPanel({
  library,
  revision,
  configExists,
  blockedReason,
  resetConfirmation,
  setResetConfirmation,
  initPending,
  resetPending,
  mutationPending,
  initError,
  resetError,
  canInitialize,
  canReset,
  onInitialize,
  onReset,
}: {
  library: AdminLibrary;
  revision: string | null;
  configExists: boolean;
  blockedReason: string | null;
  resetConfirmation: string;
  setResetConfirmation: (value: string) => void;
  initPending: boolean;
  resetPending: boolean;
  mutationPending: boolean;
  initError: unknown;
  resetError: unknown;
  canInitialize: boolean;
  canReset: boolean;
  onInitialize: () => void;
  onReset: () => void;
}): JSX.Element {
  const counts = library.counts;

  return (
    <Panel
      eyebrow="Knowledge library"
      title="知识库管理"
      actions={
        <>
          <Chip tone={library.exists ? 'positive' : 'warn'}>
            {library.exists ? '库已存在' : '空库尚未初始化'}
          </Chip>
          <Chip tone={library.git ? 'info' : 'neutral'}>
            {library.git ? '有 Git 历史' : '无 Git 历史'}
          </Chip>
          {library.checkpointPresent ? (
            <Chip tone="warn">存在 checkpoint</Chip>
          ) : null}
        </>
      }
    >
      <div className="admin-status-grid">
        <div>
          <span>实际路径</span>
          <code className="mono break-all">
            {library.path ?? '尚未配置路径'}
          </code>
        </div>
        <div>
          <span>配置 revision</span>
          <code className="mono break-all">{revision ?? 'null'}</code>
        </div>
      </div>

      {!library.exists ? (
        <div className="library-action">
          <div>
            <h3>初始化空库</h3>
            <p className="muted">
              只在库尚不存在时创建符合既有存储约定的空库；不启动 Agent、不覆盖已有
              JSONL，也不创建空 Git 提交。
            </p>
          </div>
          <button
            type="button"
            className="button button--primary"
            onClick={onInitialize}
            disabled={!canInitialize}
          >
            <Database size={15} />
            {initPending ? '初始化中…' : '初始化空库'}
          </button>
        </div>
      ) : (
        <>
          <div className="library-counts">
            <Stat
              label="事实"
              value={counts ? formatCount(counts.facts) : '—'}
              mono
            />
            <Stat
              label="派生"
              value={counts ? formatCount(counts.derived) : '—'}
              mono
            />
            <Stat
              label="标签"
              value={counts ? formatCount(counts.tags) : '—'}
              mono
            />
            <Stat
              label="Git"
              value={library.git ? '已初始化' : '未初始化'}
            />
          </div>
          <p className="form-hint">
            初始化只创建缺失空库，不会覆盖已存在的知识库。
          </p>
        </>
      )}

      {!configExists ? (
        <p className="form-hint">需要先创建配置，才能初始化知识库。</p>
      ) : null}
      {blockedReason ? (
        <InlineNotice tone="warn" title="知识库写入已阻止">
          {blockedReason}
        </InlineNotice>
      ) : null}
      {initError ? (
        <InlineNotice tone="danger" title="初始化失败">
          {errorMessage(initError)}
        </InlineNotice>
      ) : null}

      {library.exists && library.path ? (
        <div className="danger-zone">
          <div className="danger-zone__head">
            <span className="danger-zone__icon">
              <AlertTriangle size={19} />
            </span>
            <div>
              <h3>危险重置：删除旧知识库并重新初始化</h3>
              <p>
                将删除目标知识库中的三份 JSONL 和库自身的 Git 历史，然后在原位置建立新的空库。
                不归档旧库；配置、认证、日志、会话和 checkpoint 不随此操作删除。
              </p>
            </div>
          </div>

          <div className="danger-zone__target">
            <span>目标完整路径</span>
            <code className="mono break-all">{library.path}</code>
          </div>

          <div className="danger-zone__confirm">
            <label htmlFor="admin-reset-confirmation">
              输入上述完整路径以确认删除并重新初始化
            </label>
            <input
              id="admin-reset-confirmation"
              className="text-input mono"
              type="text"
              value={resetConfirmation}
              onChange={(event) =>
                setResetConfirmation(event.target.value)
              }
              placeholder={library.path}
              autoComplete="off"
              spellCheck={false}
              disabled={mutationPending}
            />
            <button
              type="button"
              className="button button--danger"
              onClick={onReset}
              disabled={!canReset}
            >
              <Trash2 size={15} />
              {resetPending ? '重置中…' : '删除并重新初始化知识库'}
            </button>
          </div>

          <p className="form-hint">
            必须逐字输入上方完整路径。此操作删除 Git 历史且不做归档，不能撤销。
            {blockedReason ? ' 当前有阻止条件，按钮保持禁用。' : ''}
          </p>

          {resetError ? (
            <InlineNotice tone="danger" title="重置失败，未自动重试">
              <p>{errorMessage(resetError)}</p>
              <p>
                如服务端返回运行锁、checkpoint 或外部改写冲突，请先刷新并核对现场；页面不会自动
                retry 危险操作。
              </p>
            </InlineNotice>
          ) : null}
        </div>
      ) : null}
    </Panel>
  );
}
