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
  AdminJsonObject,
  AdminSettingsValues,
  JsonValue,
  LibraryMutation,
  SettingsView,
} from '../api/types';
import { Chip } from '../components/Chip';
import {
  BindingsEditor,
  isValidBindingTarget,
} from '../components/admin/BindingsEditor';
import { EnvironmentSection } from '../components/admin/EnvironmentSection';
import {
  CheckLine,
  CollapsibleSection,
  FieldError,
  FieldLabel,
  TextInput,
} from '../components/admin/FormControls';
import { InheritEnvironmentEditor } from '../components/admin/InheritEnvironmentEditor';
import { LibraryPanel } from '../components/admin/LibraryPanel';
import {
  OpenCodeSettings,
  type ExecutableMode,
  type ModelMode,
  type NativeConfigMode,
} from '../components/admin/OpenCodeSettings';
import { StaticChecksPanel } from '../components/admin/StaticChecksPanel';
import { StringListEditor } from '../components/admin/StringListEditor';
import { PageHeader, Panel } from '../components/Panel';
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

type SettingsTab = 'execution' | 'application';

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
const executionModeOptions = [
  { value: 'sandbox', label: '沙箱隔离' },
  { value: 'host', label: '宿主机（仅通用任务）' },
];
const workspaceAccessOptions = [
  { value: 'none', label: '不挂载工作区' },
  { value: 'read-only', label: '只读' },
  { value: 'read-write', label: '可读写' },
];
const applicationCheckNames = new Set([
  'path.library',
  'path.logs',
  'path.state',
]);

function asObject(value: JsonValue | undefined): AdminJsonObject {
  return isJsonObject(value) ? value : {};
}

function asString(value: JsonValue | undefined, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function asBoolean(value: JsonValue | undefined, fallback = false): boolean {
  return typeof value === 'boolean' ? value : fallback;
}

function isMissingPath(value: JsonValue | undefined): boolean {
  return (
    value === null ||
    value === undefined ||
    (typeof value === 'string' && value.trim() === '')
  );
}

function asStringArray(value: JsonValue | undefined): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

function asBindingArray(value: JsonValue | undefined): AdminJsonObject[] {
  return Array.isArray(value)
    ? value.filter((item): item is AdminJsonObject => isJsonObject(item))
    : [];
}

function listProblems(name: string, value: JsonValue | undefined): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  if (
    value.some((item) => typeof item !== 'string' || item.trim() === '')
  ) {
    return [`${name}不能包含空项。`];
  }
  return [];
}

function bindingProblems(value: JsonValue | undefined): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  const problems: string[] = [];
  value.forEach((item, index) => {
    const position = index + 1;
    if (!isJsonObject(item)) {
      problems.push(`路径绑定第 ${position} 项格式无效。`);
      return;
    }
    if (typeof item.source !== 'string' || item.source.trim() === '') {
      problems.push(`路径绑定第 ${position} 项需要填写源路径。`);
    }
    const target = item.target;
    if (target !== null && target !== undefined) {
      if (typeof target !== 'string' || target.trim() === '') {
        problems.push(`路径绑定第 ${position} 项目标路径不能为空。`);
      } else if (!isValidBindingTarget(target)) {
        problems.push(
          `路径绑定第 ${position} 项目标需为绝对路径或 ${'${HOME}'}/${'${WORKSPACE}'}/${'${RUN}'} 占位符，且不能包含 ..。`,
        );
      }
    }
    if (item.writable !== undefined && typeof item.writable !== 'boolean') {
      problems.push(`路径绑定第 ${position} 项访问模式无效。`);
    }
  });
  return problems;
}

function inheritEnvironmentProblems(
  value: JsonValue | undefined,
): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  const problems: string[] = [];
  value.forEach((item, index) => {
    const position = index + 1;
    if (typeof item !== 'string' || item.trim() === '') {
      problems.push(`继承的环境变量第 ${position} 项不能为空。`);
      return;
    }
    if (item.includes('=') || item.includes('\0')) {
      problems.push(
        `继承的环境变量第 ${position} 项不能包含 = 或 NUL。`,
      );
    }
  });
  return problems;
}

export function SettingsPage(): JSX.Element {
  const queryClient = useQueryClient();
  const { overview } = useMonitor();
  const [edits, setEdits] = useState<EditState | null>(null);
  const [modelModes, setModelModes] = useState<Record<string, ModelMode>>({});
  const [nativeConfigModes, setNativeConfigModes] = useState<
    Record<string, NativeConfigMode>
  >({});
  const [executableModes, setExecutableModes] = useState<
    Record<string, ExecutableMode>
  >({});
  const [tab, setTab] = useState<SettingsTab>('execution');
  const [formEpoch, setFormEpoch] = useState(0);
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
      setModelModes({});
      setNativeConfigModes({});
      setExecutableModes({});
      setResetConfirmation('');
      setFormEpoch((value) => value + 1);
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

  const configuredHarness = draft
    ? asString(getValue(draft, 'defaultHarness'))
    : '';
  const selectedHarness =
    configuredHarness || settings?.harnesses[0]?.name || '';
  const registeredHarness = Boolean(
    settings?.harnesses.some((item) => item.name === selectedHarness),
  );
  const unregisteredHarness =
    selectedHarness && !registeredHarness ? selectedHarness : null;

  const modelsQuery = useQuery({
    queryKey: queryKeys.adminModels(selectedHarness),
    queryFn: ({ signal }) => api.adminModels(selectedHarness, signal),
    enabled:
      Boolean(selectedHarness) &&
      Boolean(settings?.exists) &&
      !unregisteredHarness,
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

  const dirty = edits ? !jsonEqual(edits.draft, edits.baseline) : false;
  const patch = useMemo(
    () => (edits ? diffValues(edits.baseline, edits.draft) : {}),
    [edits],
  );
  const changes = useMemo(() => flattenDiff(patch), [patch]);

  const fieldsDisabled = !settings?.exists || managementPending;

  const harnessPath = selectedHarness
    ? `harnesses.${selectedHarness}`
    : 'harnesses';
  const harnessSettings = asObject(getValue(draft ?? {}, harnessPath));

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

  const rawNativeConfig = getValue(draft ?? {}, 'paths.opencodeConfig');
  const nativeConfigValue =
    typeof rawNativeConfig === 'string' ? rawNativeConfig : '';
  const nativeConfigMode =
    nativeConfigModes.opencode ??
    (rawNativeConfig === null || rawNativeConfig === undefined
      ? 'native'
      : 'file');

  const rawExecutable = asString(harnessSettings.executable, 'opencode');
  const executableMode =
    executableModes[selectedHarness] ??
    (rawExecutable !== 'opencode' ? 'custom' : 'default');

  const executionMode = asString(
    getValue(draft ?? {}, 'executionEnvironment.mode'),
    'sandbox',
  );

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
    problems.push(
      ...listProblems(
        '只读路径',
        getValue(draft, 'executionEnvironment.readOnlyPaths'),
      ),
      ...listProblems(
        '可写路径',
        getValue(draft, 'executionEnvironment.writablePaths'),
      ),
      ...listProblems(
        '运行时系统路径',
        getValue(draft, 'executionEnvironment.runtimePaths'),
      ),
      ...inheritEnvironmentProblems(
        getValue(draft, 'executionEnvironment.inheritEnvironment'),
      ),
      ...bindingProblems(getValue(draft, 'executionEnvironment.bindings')),
    );
    if (selectedHarness === 'opencode') {
      if (executableMode === 'custom' && rawExecutable.trim() === '') {
        problems.push('自定义 OpenCode 程序路径不能为空。');
      }
      if (nativeConfigMode === 'file' && nativeConfigValue.trim() === '') {
        problems.push('服务器配置文件路径不能为空。');
      }
      if (modelMode === 'custom' && !modelValue) {
        problems.push('手工模型 ID 不能为空。');
      }
    }
    return problems;
  }, [
    baseline,
    draft,
    executableMode,
    harnessSettings,
    modelMode,
    modelValue,
    nativeConfigMode,
    nativeConfigValue,
    rawExecutable,
    selectedHarness,
  ]);
  const hasFormErrors = formProblems.length > 0;

  const running = overview.data?.liveness.status === 'running';
  const blockedReason =
    settings?.blockedReason ??
    (settings && !settings.writable ? '当前配置不可写。' : null) ??
    (running ? 'OpenLibr 正在运行，配置与知识库管理写入已暂停。' : null) ??
    (settings?.library.checkpointPresent
      ? '知识库存在未处理 checkpoint，配置与知识库管理写入已暂停。'
      : null);
  const localEditBlockedReason = hasFormErrors
    ? '请先修正表单中的未完成或无效输入，再管理知识库。'
    : dirty
      ? '请先保存或放弃本地配置修改，再管理知识库。'
      : null;
  const libraryWritable = settings?.library.writable ?? settings?.writable ?? false;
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
          description="读取执行系统、应用配置与知识库状态。"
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
          description="读取执行系统、应用配置与知识库状态。"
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
          description="读取执行系统、应用配置与知识库状态。"
        />
        <Panel>
          <LoadingState label="正在整理可编辑配置…" />
        </Panel>
      </>
    );
  }

  const harnessDescription =
    settings.harnesses.find((item) => item.name === selectedHarness)
      ?.description ?? '';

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

  const setNativeConfigMode = (mode: NativeConfigMode): void => {
    setNativeConfigModes((current) => ({ ...current, opencode: mode }));
  };

  const setExecutableMode = (mode: ExecutableMode): void => {
    setExecutableModes((current) => ({
      ...current,
      [selectedHarness]: mode,
    }));
  };

  const environmentValues = asObject(draft.environment);
  const environmentBaseline = asObject(baseline.environment);
  const allChecks = checksQuery.data?.checks;
  const executionChecks = allChecks?.filter(
    (check) => !applicationCheckNames.has(check.name),
  );
  const applicationChecks = allChecks?.filter((check) =>
    applicationCheckNames.has(check.name),
  );

  return (
    <>
      <PageHeader
        eyebrow="Settings & lifecycle"
        title="设置与管理"
        description="编辑当前监控配置、检查执行环境并管理知识库生命周期。Agent 执行系统与 OpenLibr 应用分开配置；保存只更新显式改动的字段，运行中的工作流不会被在线切换。"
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
              title={blockedReason ?? undefined}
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
              {settings.writable ? '配置可写' : '配置不可写'}
            </Chip>
            <Chip tone={libraryWritable ? 'info' : 'warn'}>
              {libraryWritable ? '库操作可用' : '库操作不可用'}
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
            <span>执行 harness</span>
            <strong>{selectedHarness || '—'}</strong>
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

      <div className="settings-tabs" role="tablist" aria-label="设置所有权分区">
        <button
          type="button"
          role="tab"
          id="settings-tab-execution"
          aria-controls="settings-panel-execution"
          aria-selected={tab === 'execution'}
          className={`settings-tabs__item ${
            tab === 'execution' ? 'settings-tabs__item--active' : ''
          }`.trim()}
          onClick={() => setTab('execution')}
        >
          <span className="settings-tabs__title">Agent 执行系统</span>
          <span className="settings-tabs__hint">
            harness、执行环境与环境变量
          </span>
        </button>
        <button
          type="button"
          role="tab"
          id="settings-tab-application"
          aria-controls="settings-panel-application"
          aria-selected={tab === 'application'}
          className={`settings-tabs__item ${
            tab === 'application' ? 'settings-tabs__item--active' : ''
          }`.trim()}
          onClick={() => setTab('application')}
        >
          <span className="settings-tabs__title">OpenLibr 应用</span>
          <span className="settings-tabs__hint">
            日志、知识库与生命周期
          </span>
        </button>
      </div>

      <div
        role="tabpanel"
        id="settings-panel-execution"
        aria-labelledby="settings-tab-execution"
        hidden={tab !== 'execution'}
        key={`execution-panel-${formEpoch}`}
      >
        <>
          <Panel
            eyebrow="Agent execution system"
            title="Harness 与专属设置"
            actions={
              <Chip tone="neutral">
                {settings.harnesses.length} 个已注册 harness
              </Chip>
            }
          >
            <p className="muted">
              Harness 是通用执行系统的入口，决定运行任务时使用哪个 CLI。选项只来自服务端已注册能力；切换不会删除其他 harness
              的已保存设置。
            </p>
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
                <FieldLabel
                  htmlFor="admin-default-harness"
                  hint={harnessDescription || '来自服务端已注册的 harness'}
                >
                  执行 harness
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
                  {settings.harnesses.length === 0 && !unregisteredHarness ? (
                    <option value="">没有已注册 harness</option>
                  ) : null}
                  {unregisteredHarness ? (
                    <option value={unregisteredHarness} disabled>
                      {unregisteredHarness}（未注册，仅保留当前配置）
                    </option>
                  ) : null}
                  {settings.harnesses.map((item) => (
                    <option value={item.name} key={item.name}>
                      {item.name}
                    </option>
                  ))}
                </select>
                <p className="form-hint">
                  这是执行系统的第一项用户选择；具体设置由选中的 adapter 决定，不会把 OpenCode
                  字段套用到其他 harness。
                </p>
              </div>
            </div>

            {unregisteredHarness ? (
              <InlineNotice tone="warn" title="当前 harness 未注册">
                配置中的 <code className="mono">{unregisteredHarness}</code>{' '}
                不在服务端注册表内。LibView 不会把它显示为可执行选项，也不会用其他
                harness 的默认值覆盖它。
              </InlineNotice>
            ) : selectedHarness === 'opencode' ? (
              <OpenCodeSettings
                harnessPath={harnessPath}
                harnessSettings={harnessSettings}
                draft={draft}
                executionMode={executionMode}
                models={modelsQuery.data}
                modelsError={modelsQuery.error}
                modelsFetching={modelsQuery.isFetching && settings.exists}
                fieldsDisabled={fieldsDisabled}
                modelMode={modelMode}
                setModelMode={setModelMode}
                nativeConfigMode={nativeConfigMode}
                setNativeConfigMode={setNativeConfigMode}
                executableMode={executableMode}
                setExecutableMode={setExecutableMode}
                updateDraft={updateDraft}
              />
            ) : (
              <div className="harness-settings">
                <InlineNotice tone="neutral" title="该 harness 暂无专属设置表单">
                  <code className="mono">{selectedHarness || '当前候选'}</code>{' '}
                  已由服务端注册，但当前 LibView 没有实现它的专属配置表单。已保存的
                  harness 设置原样保留，本页不会套用 OpenCode 字段，也不会用默认值覆盖它。
                </InlineNotice>
              </div>
            )}
          </Panel>

          <Panel eyebrow="Execution environment" title="执行环境与访问策略">
            <p className="muted">
              这些是通用执行环境设置。通用 host 模式只适用于通用任务；OpenLibr
              知识工作流额外要求沙箱隔离。
            </p>
            <div className="admin-form-grid">
              <div className="form-field">
                <FieldLabel
                  htmlFor="admin-exec-mode"
                  hint="sandbox 使用隔离运行；host 仅用于通用任务"
                >
                  执行模式
                </FieldLabel>
                <select
                  id="admin-exec-mode"
                  className="select-input"
                  value={executionMode}
                  onChange={(event) =>
                    updateDraft('executionEnvironment.mode', event.target.value)
                  }
                  disabled={fieldsDisabled}
                >
                  {executionModeOptions.map((item) => (
                    <option value={item.value} key={item.value}>
                      {item.label}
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
                  {workspaceAccessOptions.map((item) => (
                    <option value={item.value} key={item.value}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="form-field">
                <FieldLabel
                  htmlFor="admin-exec-backend"
                  hint="沙箱模式使用的后端程序"
                >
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
                <CheckLine
                  id="admin-exec-network"
                  checked={asBoolean(
                    getValue(draft, 'executionEnvironment.network'),
                    true,
                  )}
                  onChange={(checked) =>
                    updateDraft('executionEnvironment.network', checked)
                  }
                  disabled={fieldsDisabled}
                >
                  允许沙箱网络访问
                </CheckLine>
                <CheckLine
                  id="admin-exec-persist"
                  checked={asBoolean(
                    getValue(draft, 'executionEnvironment.persistSessions'),
                    true,
                  )}
                  onChange={(checked) =>
                    updateDraft('executionEnvironment.persistSessions', checked)
                  }
                  disabled={fieldsDisabled}
                >
                  保留会话数据
                </CheckLine>
                <CheckLine
                  id="admin-exec-retain"
                  checked={asBoolean(
                    getValue(draft, 'executionEnvironment.retainOnFailure'),
                    false,
                  )}
                  onChange={(checked) =>
                    updateDraft('executionEnvironment.retainOnFailure', checked)
                  }
                  disabled={fieldsDisabled}
                >
                  失败时保留环境
                </CheckLine>
              </div>
            </div>

            {executionMode === 'host' ? (
              <InlineNotice tone="warn" title="host 模式仅适用于通用任务">
                OpenLibr 知识工作流需要沙箱隔离；选择 host 时请不要用它运行本应用的业务工作流。
              </InlineNotice>
            ) : null}

            <div className="admin-form-grid execution-paths">
              <InheritEnvironmentEditor
                values={asStringArray(
                  getValue(draft, 'executionEnvironment.inheritEnvironment'),
                )}
                onChange={(values) =>
                  updateDraft('executionEnvironment.inheritEnvironment', values)
                }
                disabled={fieldsDisabled}
              />
              <StringListEditor
                idPrefix="admin-exec-readonly"
                label="只读路径"
                hint="相对路径按配置文件目录解析；不存在的路径会在运行时失败。"
                itemLabel="只读路径"
                addLabel="新增只读路径"
                values={asStringArray(
                  getValue(draft, 'executionEnvironment.readOnlyPaths'),
                )}
                onChange={(values) =>
                  updateDraft('executionEnvironment.readOnlyPaths', values)
                }
                disabled={fieldsDisabled}
                placeholder="/绝对路径 或相对配置文件目录的路径"
                emptyMessage="没有额外只读路径。"
              />
              <StringListEditor
                idPrefix="admin-exec-writable"
                label="可写路径"
                hint="请确认路径确实需要写入权限。"
                itemLabel="可写路径"
                addLabel="新增可写路径"
                values={asStringArray(
                  getValue(draft, 'executionEnvironment.writablePaths'),
                )}
                onChange={(values) =>
                  updateDraft('executionEnvironment.writablePaths', values)
                }
                disabled={fieldsDisabled}
                placeholder="/绝对路径 或相对配置文件目录的路径"
                emptyMessage="没有额外可写路径。"
              />
              <CollapsibleSection
                title="高级：运行时系统路径"
                hint="默认折叠；保留现有系统路径"
              >
                <StringListEditor
                  idPrefix="admin-exec-runtime"
                  label="运行时系统路径"
                  hint="为沙箱提供库、证书和解析配置等系统路径。"
                  itemLabel="运行时系统路径"
                  addLabel="新增运行时系统路径"
                  values={asStringArray(
                    getValue(draft, 'executionEnvironment.runtimePaths'),
                  )}
                  onChange={(values) =>
                    updateDraft('executionEnvironment.runtimePaths', values)
                  }
                  disabled={fieldsDisabled}
                  placeholder="/usr 或 /etc/ssl/certs"
                  emptyMessage="没有运行时系统路径。"
                />
              </CollapsibleSection>
            </div>

            <div className="harness-settings">
              <div className="section-heading">
                <h3>路径绑定</h3>
                <span className="muted">结构化编辑，无需填写 JSON</span>
              </div>
              <BindingsEditor
                values={asBindingArray(
                  getValue(draft, 'executionEnvironment.bindings'),
                )}
                onChange={(values) =>
                  updateDraft('executionEnvironment.bindings', values)
                }
                disabled={fieldsDisabled}
              />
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

          <Panel eyebrow="Environment variables" title="环境变量">
            <EnvironmentSection
              values={environmentValues}
              baseline={environmentBaseline}
              selectedHarness={selectedHarness}
              disabled={fieldsDisabled}
              onChange={updateDraft}
              onDelete={deleteDraftValue}
            />
          </Panel>

          <StaticChecksPanel
            eyebrow="Static checks"
            title="静态环境检查"
            introTitle="这是静态检查，不是模型成功"
            intro="检查 Python、Git、harness、沙箱、原生配置与通用运行资源是否可见；不调用模型，也不根据 TCP 连接宣称模型可用。"
            loadingLabel="正在执行静态检查…"
            emptyMessage="服务端未返回运行环境检查结果。"
            checks={executionChecks}
            isPending={checksQuery.isPending && !checksQuery.data}
            isFetching={checksQuery.isFetching}
            error={checksQuery.error}
            onRefresh={() => void checksQuery.refetch()}
          />
        </>
      </div>

      <div
        role="tabpanel"
        id="settings-panel-application"
        aria-labelledby="settings-tab-application"
        hidden={tab !== 'application'}
      >
        <>
          <Panel eyebrow="OpenLibr application" title="应用设置">
            <p className="muted">
              日志、知识库路径和库生命周期只属于 OpenLibr 应用，不随 harness
              切换；这里不显示 harness 内部接线选项。
            </p>
            <div className="admin-form-grid">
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
                  <FieldError message="知识库路径不能为空。" />
                ) : null}
              </div>
            </div>
          </Panel>

          <StaticChecksPanel
            eyebrow="Application checks"
            title="应用资源检查"
            introTitle="应用资源可见性"
            intro="检查知识库、日志和运行状态（state）资源的路径与可写性；不调用模型，也不根据 TCP 连接宣称模型可用。"
            loadingLabel="正在执行应用资源检查…"
            emptyMessage="服务端未返回应用资源检查结果。"
            checks={applicationChecks}
            isPending={checksQuery.isPending && !checksQuery.data}
            isFetching={checksQuery.isFetching}
            error={checksQuery.error}
            onRefresh={() => void checksQuery.refetch()}
          />

          <LibraryPanel
            library={settings.library}
            revision={settings.revision}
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
        </>
      </div>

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
          仅提交下列用户改动字段；其他配置、已有环境变量、未显式替换的脱敏值以及底层
          harness 集成选项保持原样。
        </p>
        {patchEntries.length === 0 ? (
          <EmptyState
            title="没有未保存修改"
            message="编辑执行系统或应用设置后，这里会列出将提交的字段。"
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
        {hasFormErrors ? (
          <InlineNotice tone="danger" title="存在未完成的表单输入">
            请修正上方列出的问题后再保存；已输入的内容不会丢失。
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

      <p className="page-footnote">
        页面按所有权分区：Agent 执行系统包含 harness、执行环境与环境变量；OpenLibr
        应用包含日志、知识库及其生命周期。本页不启动、取消或恢复工作流，也不提供普通知识
        CRUD、认证或 provider 配置。保存与库管理通过显式写接口完成；成功后会刷新监控、图、运行和历史缓存。
      </p>
    </>
  );
}
