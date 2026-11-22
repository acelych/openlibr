import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  Save,
  Settings,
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
  AdminSettingsValues,
  JsonValue,
  LibraryMutation,
  SettingsView,
} from '../api/types';
import { Chip } from '../components/Chip';
import {
  CollapsibleSection,
  FieldLabel,
  TextInput,
} from '../components/admin/FormControls';
import { LibraryPanel } from '../components/admin/LibraryPanel';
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
  jsonEqual,
  setValue,
} from '../lib/admin';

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

function asString(value: JsonValue | undefined, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function isMissingPath(value: JsonValue | undefined): boolean {
  return (
    value === null ||
    value === undefined ||
    (typeof value === 'string' && value.trim() === '')
  );
}

const pathFields = [
  { key: 'library', label: '知识库路径', hint: '保存后监控来源切换到该知识库' },
  { key: 'workspace', label: '项目工作区', hint: '应用运行输入；留空由 Agent 分配临时工作区' },
  { key: 'alwaysOn', label: '常驻提示词文件', hint: '留空表示不使用文件' },
  { key: 'temporary', label: '临时目录', hint: '相对路径按配置文件目录解析' },
  { key: 'artifacts', label: '产物目录', hint: '相对路径按配置文件目录解析' },
  { key: 'logs', label: '日志目录', hint: '相对路径按配置文件目录解析' },
  { key: 'state', label: '状态文件', hint: '相对路径按配置文件目录解析' },
];

export function SettingsPage(): JSX.Element {
  const queryClient = useQueryClient();
  const [edits, setEdits] = useState<EditState | null>(null);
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

  const modelsQuery = useQuery({
    queryKey: queryKeys.adminModels,
    queryFn: ({ signal }) => api.adminModels(signal),
    refetchOnWindowFocus: false,
    retry: 1,
  });

  const agentQuery = useQuery({
    queryKey: queryKeys.adminAgent,
    queryFn: ({ signal }) => api.adminAgentSettings(signal),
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
      setResetConfirmation('');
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
        title: 'OpenLibr 配置已保存',
        body: '后续调用会读取新的业务配置。模型在实际运行环境中尚未验证，构造 Agent 时实时发现。恢复运行时请使用原请求和材料，并以重新加载的配置创建新的 invocation 重试。',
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

  const dirty = edits ? !jsonEqual(edits.draft, edits.baseline) : false;
  const patch = useMemo(
    () => (edits ? diffValues(edits.baseline, edits.draft) : {}),
    [edits],
  );
  const changes = useMemo(() => flattenDiff(patch), [patch]);

  const editableFields = settings?.editableFields ?? [];
  const fieldDisabled = (field: string): boolean =>
    !settings?.exists || !settings.writable || managementPending || !editableFields.includes(field);
  const forbiddenChanges = Object.keys(patch).filter((field) => !editableFields.includes(field));

  const rawHarness = draft ? getValue(draft, 'harness') : null;
  const harnessValue = typeof rawHarness === 'string' ? rawHarness : '';
  const harnessChoices = agentQuery.data?.products.map((product) => product.name) ?? [];
  const harnessOptions =
    harnessValue && !harnessChoices.includes(harnessValue)
      ? [harnessValue, ...harnessChoices]
      : harnessChoices;
  const rawModel = draft ? getValue(draft, 'model') : null;
  const modelValue = typeof rawModel === 'string' ? rawModel : '';
  const modelCache = modelsQuery.data;
  const cacheMatches = Boolean(
    !modelsQuery.isError && modelCache?.available && !modelCache.stale &&
    modelCache.sourceRevision != null && modelCache.harness === harnessValue,
  );
  const modelChoices = cacheMatches ? modelCache?.entries ?? [] : [];
  const modelsUnavailable = modelsQuery.isError;

  const formProblems = useMemo(() => {
    if (!draft) {
      return [];
    }
    const problems: string[] = [];
    const currentLibraryPath = getValue(draft, 'paths.library');
    if (
      !jsonEqual(currentLibraryPath, getValue(baseline ?? {}, 'paths.library')) &&
      isMissingPath(currentLibraryPath)
    ) {
      problems.push('知识库路径不能为空。');
    }
    return problems;
  }, [baseline, draft]);
  const hasFormErrors = formProblems.length > 0;

  const blockedReason =
    settings?.blockedReason ??
    (settings && !settings.writable ? '当前配置不可写。' : null);
  const localEditBlockedReason = hasFormErrors
    ? '请先修正表单中的未完成或无效输入，再管理知识库。'
    : dirty
      ? '请先保存或放弃本地配置修改，再管理知识库。'
      : null;
  const libraryWritable = settings?.library.writable ?? false;
  const libraryOwnBlockedReason =
    settings?.library.blockedReason ??
    (settings?.library.writable === false ? '当前知识库不可操作。' : null);
  const libraryBlockedReason =
    libraryOwnBlockedReason ?? blockedReason ?? localEditBlockedReason;
  const libraryPathMissing = isMissingPath(
    getValue(draft ?? {}, 'paths.library'),
  );
  const libraryPathProblem =
    libraryPathMissing &&
    !jsonEqual(
      getValue(draft ?? {}, 'paths.library'),
      getValue(baseline ?? {}, 'paths.library'),
    );
  const createBlockedReason =
    settings?.blockedReason ??
    (settings && !settings.writable ? '服务端报告当前配置不可写。' : null);

  const canSave = Boolean(
    settings?.exists &&
      edits?.revision &&
      dirty &&
      !blockedReason &&
      forbiddenChanges.length === 0 &&
      !(isApiError(saveMutation.error) && saveMutation.error.status === 409) &&
      !hasFormErrors &&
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
        title: '已重新读取 OpenLibr 配置',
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
          title="OpenLibr 配置"
          description="读取 OpenLibr 业务配置、默认模型与知识库状态。"
        />
        <Panel>
          <LoadingState label="正在读取 OpenLibr 配置与管理状态…" />
        </Panel>
      </>
    );
  }

  if (settingsQuery.isError && !settings) {
    return (
      <>
        <PageHeader
          title="OpenLibr 配置"
          description="读取 OpenLibr 业务配置、默认模型与知识库状态。"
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
          title="OpenLibr 配置"
          description="读取 OpenLibr 业务配置、默认模型与知识库状态。"
        />
        <Panel>
          <LoadingState label="正在整理可编辑配置…" />
        </Panel>
      </>
    );
  }

  const patchEntries = changes.map((entry) => ({
    ...entry,
    key: JSON.stringify(entry.segments),
    label: adminFieldLabel(entry.segments),
    before: getValue(baseline, entry.segments),
    sensitive: false,
  }));

  const saveConflict =
    isApiError(saveMutation.error) && saveMutation.error.status === 409;

  return (
    <>
      <PageHeader
        title="OpenLibr 配置"
        description="编辑 OpenLibr 业务配置、默认 model 选择与知识库生命周期。"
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
              title={blockedReason ?? undefined}
            >
              <Save size={15} />
              保存更改
            </button>
          </div>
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
              配置或运行状态可能在编辑期间发生变化。本地草稿仍保留；请刷新状态并核对后重试。
            </p>
          ) : null}
          {saveConflict ? (
            <button type="button" className="button button--ghost button--small"
              disabled={settingsQuery.isFetching} onClick={() => void settingsQuery.refetch().then((result) => {
                if (result.isSuccess) saveMutation.reset();
              })}>
              刷新状态并保留草稿
            </button>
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

      {settings.writable && (!editableFields.includes('paths') || !editableFields.includes('logging')) ? (
        <InlineNotice tone="warn" title="配置编辑受限">
          当前仅可编辑服务端允许的字段（{editableFields.join('、') || '无'}）；路径、日志等未开放字段及知识库操作受当前状态限制。最终保存以服务端锁内检查为准。
        </InlineNotice>
      ) : null}
      {forbiddenChanges.length > 0 ? (
        <InlineNotice tone="warn" title="草稿包含当前禁止修改的字段">
          <p>当前不能保存：{forbiddenChanges.join('、')}。草稿已保留；请移除这些修改，或等待限制解除后再保存。</p>
          <button type="button" className="button button--ghost button--small" onClick={() => {
            setEdits((previous) => {
              if (!previous) return previous;
              let next = previous.draft;
              for (const field of forbiddenChanges) {
                const value = getValue(previous.baseline, field);
                if (value !== undefined) next = setValue(next, field, cloneJson(value));
              }
              return { ...previous, draft: next };
            });
          }}>移除受限字段的修改</button>
        </InlineNotice>
      ) : null}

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
            配置尚不存在，创建后写入配置文件。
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

      <Panel eyebrow="Agent" title="Agent 执行">
        <div className="admin-form-grid admin-form-grid--dense">
          <div className="form-field">
            <FieldLabel
              htmlFor="admin-harness"
              hint="决定 OpenLibr 调用哪个 harness；列表来自 Agent 适配器。"
            >
              Harness
            </FieldLabel>
            <select
              id="admin-harness"
              className="select-input"
              value={harnessValue}
              onChange={(event) =>
                updateDraft('harness', event.target.value)
              }
              disabled={fieldDisabled('harness')}
            >
              {harnessOptions.length === 0 ? (
                <option value={harnessValue}>
                  {harnessValue || '没有可用 Harness'}
                </option>
              ) : null}
              {harnessOptions.map((name) => (
                <option value={name} key={name}>
                  {name}
                </option>
              ))}
            </select>
            {agentQuery.isError ? (
              <p className="form-hint">
                无法读取 Harness 列表：{errorMessage(agentQuery.error)}
              </p>
            ) : null}
          </div>

          <div className="form-field">
            <FieldLabel
              htmlFor="admin-default-model"
              hint="手工输入模型 selector，或选择历史候选；留空使用产品原生默认。Native 运行前仍需要模型。"
            >
              默认 model
            </FieldLabel>
            <input
              id="admin-default-model"
              className="text-input mono"
              value={modelValue}
              onChange={(event) =>
                updateDraft(
                  'model',
                  event.target.value === '' ? null : event.target.value,
                )
              }
              disabled={fieldDisabled('model')}
              placeholder="留空使用产品原生默认"
            />
            {modelChoices.length > 0 ? (
            <>
            <FieldLabel htmlFor="admin-model-candidate">历史发现候选</FieldLabel>
            <select id="admin-model-candidate" className="select-input" value=""
              disabled={fieldDisabled('model')}
              onChange={(event) => updateDraft('model', event.target.value)}>
              <option value="">选择历史候选</option>
              {modelChoices.map((model) => (
                <option value={model.selector} key={model.selector}>
                  {model.label}
                </option>
              ))}
            </select>
            </>
            ) : null}
            <p className="form-hint">
              历史候选来自管理环境的发现，实际运行环境和模型可用性尚未验证；构造 Agent 时实时发现。
            </p>
            <p className="form-hint">
              {cacheMatches
                ? `缓存 harness：${modelCache?.harness} · revision：${modelCache?.sourceRevision} · 发现时间：${modelCache?.discoveredAt ?? '未知'}`
                : modelCache?.harness && modelCache.harness !== harnessValue
                  ? '缓存来源与所选 Harness 不匹配；可手工输入，或保存后前往 Agent 配置刷新模型。'
                  : modelCache?.reason ?? '当前没有匹配的历史候选；可手工输入或前往 Agent 配置刷新模型。'}
            </p>
            {modelsUnavailable ? (
              <InlineNotice tone="warn" title="Agent 模型缓存不可用">
                <p>
                  {errorMessage(modelsQuery.error)}。仍可手工输入，或前往{' '}
                  <a href="#/agent">Agent 配置</a> 刷新模型缓存。
                </p>
              </InlineNotice>
            ) : null}
          </div>
        </div>

        <div className="settings-run-policy">
          <span className="settings-run-policy__label">运行策略</span>
          <div className="form-field form-field--inline">
            <FieldLabel htmlFor="admin-log-level">
              日志等级
            </FieldLabel>
            <select
              id="admin-log-level"
              className="select-input"
              value={asString(getValue(draft, 'logging.level'), 'INFO')}
              onChange={(event) =>
                updateDraft('logging.level', event.target.value)
              }
              disabled={fieldDisabled('logging')}
            >
              {logLevels.map((level) => (
                <option value={level} key={level}>
                  {level}
                </option>
              ))}
            </select>
          </div>
        </div>
      </Panel>

      <Panel eyebrow="Business paths" title="业务路径">
        <div className="admin-form-grid admin-form-grid--dense">
          {pathFields.map((field) => {
            const path = `paths.${field.key}`;
            return (
              <div className="form-field" key={field.key}>
                <FieldLabel htmlFor={`admin-path-${field.key}`} hint={field.hint}>
                  {field.label}
                </FieldLabel>
                <TextInput
                  id={`admin-path-${field.key}`}
                  value={asString(getValue(draft, path))}
                  onChange={(value) =>
                    updateDraft(path, value === '' ? null : value)
                  }
                  disabled={fieldDisabled('paths')}
                  placeholder="相对路径或绝对路径"
                  mono
                />
                {field.key === 'library' && libraryPathProblem ? (
                  <p className="form-error" role="alert">
                    知识库路径不能为空。
                  </p>
                ) : null}
              </div>
            );
          })}
        </div>
        {hasFormErrors ? (
          <InlineNotice tone="danger" title="表单还有未完成或无效输入">
            <ul className="plain-list">
              {formProblems.map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          </InlineNotice>
        ) : null}
      </Panel>

      <StaticChecksPanel
        eyebrow="Application checks"
        title="应用资源检查"
        introTitle="应用资源可见性"
        intro="检查 Python、Git 与 OpenLibr 配置、知识库、state、日志、临时和产物路径。"
        introAsText
        compact
        loadingLabel="正在执行应用资源检查…"
        emptyMessage="服务端未返回应用资源检查结果。"
        checks={checksQuery.data?.checks}
        isPending={checksQuery.isPending && !checksQuery.data}
        isFetching={checksQuery.isFetching}
        error={checksQuery.error}
        onRefresh={() => void checksQuery.refetch()}
      />

      <LibraryPanel
        library={settings.library}
        configExists={settings.exists}
        writable={libraryWritable}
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
            settings.library.path &&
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

      <CollapsibleSection title="高级配置" hint="配置文件与 revision">
        <dl className="advanced-settings__list">
          <div>
            <dt>配置文件</dt>
            <dd><code className="mono break-all">{settings.configPath}</code></dd>
          </div>
          <div>
            <dt>revision</dt>
            <dd><code className="mono break-all">{settings.revision ?? 'null'}</code></dd>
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
          <p className="muted">当前草稿包含以下变更；只有全部允许时才能提交。</p>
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
          {hasFormErrors ? (
            <InlineNotice tone="danger" title="存在未完成的表单输入">
              请修正上方列出的问题后再保存。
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
      ) : null}
    </>
  );
}
