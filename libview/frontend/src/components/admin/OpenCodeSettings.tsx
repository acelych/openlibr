import { errorMessage } from '../../api/client';
import type {
  AdminJsonObject,
  AdminModels,
  AdminSettingsValues,
  JsonValue,
} from '../../api/types';
import { getValue, type AdminPath } from '../../lib/admin';
import {
  CollapsibleSection,
  FieldLabel,
  TextInput,
} from './FormControls';

export type ModelMode = 'native' | 'list' | 'custom';
export type NativeConfigMode = 'native' | 'file';
export type ExecutableMode = 'default' | 'custom';

function asString(value: JsonValue | undefined, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function formatDiagnostic(value: JsonValue | undefined): string {
  if (value === undefined) {
    return '（未设置）';
  }
  if (typeof value === 'string') {
    return value;
  }
  return JSON.stringify(value, null, 2);
}

export function OpenCodeSettings({
  harnessPath,
  harnessSettings,
  draft,
  executionMode,
  models,
  modelsError,
  modelsFetching,
  fieldsDisabled,
  modelMode,
  setModelMode,
  nativeConfigMode,
  setNativeConfigMode,
  executableMode,
  setExecutableMode,
  updateDraft,
}: {
  harnessPath: string;
  harnessSettings: AdminJsonObject;
  draft: AdminSettingsValues;
  executionMode: string;
  models: AdminModels | undefined;
  modelsError: unknown;
  modelsFetching: boolean;
  fieldsDisabled: boolean;
  modelMode: ModelMode;
  setModelMode: (mode: ModelMode) => void;
  nativeConfigMode: NativeConfigMode;
  setNativeConfigMode: (mode: NativeConfigMode) => void;
  executableMode: ExecutableMode;
  setExecutableMode: (mode: ExecutableMode) => void;
  updateDraft: (path: AdminPath, value: JsonValue) => void;
}): JSX.Element {
  const rawModel = harnessSettings.model;
  const modelValue = typeof rawModel === 'string' ? rawModel : null;
  const availableModels =
    models?.available === true ? models.models : [];
  const modelSelectValue =
    modelMode === 'native'
      ? ''
      : modelMode === 'list'
        ? (modelValue ?? '')
        : '__custom__';

  const rawNativeConfig = getValue(draft, 'paths.opencodeConfig');
  const nativeConfigValue =
    typeof rawNativeConfig === 'string' ? rawNativeConfig : '';

  const rawExecutable = asString(harnessSettings.executable, 'opencode');

  const internalOverrides: Array<{ label: string; value: JsonValue }> = [];
  if (
    typeof harnessSettings.agent === 'string' &&
    harnessSettings.agent !== '' &&
    harnessSettings.agent !== 'openlibr'
  ) {
    internalOverrides.push({
      label: 'agent（OpenCode 原生替换模式目标）',
      value: harnessSettings.agent,
    });
  }
  if (
    typeof harnessSettings.promptMode === 'string' &&
    harnessSettings.promptMode !== 'append'
  ) {
    internalOverrides.push({
      label: 'promptMode（提示词交付方式／always-on 投递）',
      value: harnessSettings.promptMode,
    });
  }
  if (
    harnessSettings.permissions !== null &&
    harnessSettings.permissions !== undefined
  ) {
    internalOverrides.push({
      label: 'permissions（OpenCode 原生权限结构）',
      value: harnessSettings.permissions,
    });
  }

  return (
    <div className="harness-settings">
      <div className="section-heading">
        <h3>OpenCode 专属设置</h3>
        <span className="muted mono">{harnessPath}</span>
      </div>

      <div className="admin-form-grid">
        <div className="form-field">
          <FieldLabel
            htmlFor="admin-model-mode"
            hint="列表来自 harness 原生枚举；也可手工输入原生模型 ID"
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

          {models && !models.available ? (
            <p className="form-hint form-hint--warn">
              无法枚举模型：{models.reason ?? '未提供原因'}。仍可手工填写原生模型标识。
            </p>
          ) : null}
          {modelsError ? (
            <p className="form-hint form-hint--warn">
              模型列表读取失败，可继续手工输入。{errorMessage(modelsError)}
            </p>
          ) : null}
          {modelsFetching ? (
            <p className="form-hint">正在读取模型列表…</p>
          ) : null}
          {modelValue === null && executionMode === 'sandbox' ? (
            <p className="form-hint">
              沙箱下使用原生默认模型时，需要指定模型 ID，或显式提供可读的服务器配置文件；否则运行会缺少模型。
            </p>
          ) : null}
        </div>

        <div className="form-field">
          <FieldLabel
            htmlFor="admin-native-config-mode"
            hint="原生配置由 OpenCode 自己解析，LibView 不读取认证内容"
          >
            服务器配置文件
          </FieldLabel>
          <select
            id="admin-native-config-mode"
            className="select-input"
            value={nativeConfigMode}
            onChange={(event) => {
              const next = event.target.value as NativeConfigMode;
              setNativeConfigMode(next);
              if (next === 'native') {
                updateDraft('paths.opencodeConfig', null);
              }
            }}
            disabled={fieldsDisabled}
          >
            <option value="native">使用原生默认（不指定文件）</option>
            <option value="file">指定服务器配置文件</option>
          </select>
          {nativeConfigMode === 'file' ? (
            <div className="form-inline">
              <label className="sr-only" htmlFor="admin-opencode-config">
                服务器配置文件路径
              </label>
              <input
                id="admin-opencode-config"
                className="text-input mono"
                type="text"
                value={nativeConfigValue}
                onChange={(event) =>
                  updateDraft(
                    'paths.opencodeConfig',
                    event.target.value === '' ? null : event.target.value,
                  )
                }
                disabled={fieldsDisabled}
                placeholder="例如 /home/me/.config/opencode/opencode.json"
                autoComplete="off"
                spellCheck={false}
              />
            </div>
          ) : null}
          <p className="form-hint">
            相对路径按配置文件目录解析。留空或选择原生默认表示不指定服务器配置文件。
          </p>
        </div>
      </div>

      <CollapsibleSection
        title="高级连接设置"
        hint="只影响 OpenCode 程序定位，不切换 harness"
      >
        <div className="admin-form-grid">
          <div className="form-field">
            <FieldLabel
              htmlFor="admin-harness-executable-mode"
              hint="默认从 PATH 中查找 opencode 命令"
            >
              OpenCode 程序定位
            </FieldLabel>
            <select
              id="admin-harness-executable-mode"
              className="select-input"
              value={executableMode}
              onChange={(event) => {
                const next = event.target.value as ExecutableMode;
                setExecutableMode(next);
                if (next === 'default') {
                  updateDraft(`${harnessPath}.executable`, 'opencode');
                } else if (!rawExecutable || rawExecutable === 'opencode') {
                  updateDraft(`${harnessPath}.executable`, '');
                }
              }}
              disabled={fieldsDisabled}
            >
              <option value="default">使用 PATH 中的 opencode</option>
              <option value="custom">自定义 OpenCode 程序路径</option>
            </select>
            {executableMode === 'custom' ? (
              <TextInput
                id="admin-harness-executable"
                ariaLabel="自定义 OpenCode 程序路径"
                value={rawExecutable}
                onChange={(value) =>
                  updateDraft(`${harnessPath}.executable`, value)
                }
                disabled={fieldsDisabled}
                placeholder="/绝对路径/to/opencode"
                mono
              />
            ) : (
              <p className="form-hint">
                运行时会从 PATH 查找 <code className="mono">opencode</code>；
                当前保存值：<code className="mono">{rawExecutable || 'opencode'}</code>。
              </p>
            )}
            <p className="form-hint">
              自定义时请填写服务器上实际可执行的 OpenCode 程序路径；这只改变程序定位，不切换 harness。
              已有非默认程序路径会原样保留，保存其他字段不会把它重置为默认命令。
            </p>
          </div>
        </div>
      </CollapsibleSection>

      {internalOverrides.length > 0 ? (
        <CollapsibleSection
          title="底层 OpenCode 集成覆盖（只读）"
          hint="这些字段不在本页编辑，保存时会保留原值"
        >
          <p className="form-hint">
            agent、promptMode 和 permissions 属于底层原生集成选项，不是业务 Agent
            角色。这里只展示已有覆盖，便于诊断；不会在保存其他字段时改写。
          </p>
          <dl className="diagnostic-list">
            {internalOverrides.map((item) => (
              <div key={item.label}>
                <dt>{item.label}</dt>
                <dd>
                  <code className="mono break-all">
                    {formatDiagnostic(item.value)}
                  </code>
                </dd>
              </div>
            ))}
          </dl>
        </CollapsibleSection>
      ) : null}
    </div>
  );
}
