import { useMemo, useState } from 'react';
import { ShieldAlert } from 'lucide-react';
import type { AdminJsonObject, JsonValue } from '../../api/types';
import { getValue, isJsonObject, jsonEqual } from '../../lib/admin';
import { Chip } from '../Chip';
import { InlineNotice } from '../States';
import type { AdminPath } from '../../lib/admin';

function asObject(value: JsonValue | undefined): AdminJsonObject {
  return isJsonObject(value) ? value : {};
}

function fieldId(prefix: string, path: string): string {
  return `${prefix}-${path.replace(/[^a-zA-Z0-9_-]+/g, '-')}`;
}

export function EnvironmentSection({
  values,
  baseline,
  selectedHarness,
  disabled,
  onChange,
  onDelete,
}: {
  values: AdminJsonObject;
  baseline: AdminJsonObject;
  selectedHarness: string;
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
    const shown = ['common'];
    if (selectedHarness && selectedHarness !== 'common') {
      shown.push(selectedHarness);
    }
    return shown;
  }, [selectedHarness]);

  const otherScopes = useMemo(
    () => Object.keys(values).filter((scope) => !scopeNames.includes(scope)),
    [scopeNames, values],
  );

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

      <p className="form-hint">
        这里只编辑通用作用域和当前选中的 harness 作用域；切换 harness
        不会删除其他作用域的已有配置。
      </p>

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
                <h3>
                  {scope === 'common' ? '通用（common）' : `${scope} 专属`}
                </h3>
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

      {otherScopes.length > 0 ? (
        <details className="admin-details">
          <summary className="admin-details__summary">
            <span className="admin-details__title">其他作用域（保持原值）</span>
            <span className="admin-details__hint">
              {otherScopes.length} 个作用域不在此处编辑
            </span>
          </summary>
          <div className="admin-details__body">
            <p className="form-hint">
              本页只编辑通用和当前 harness 作用域；下列作用域的已有变量不会删除或被默认值覆盖。
            </p>
            <ul className="plain-list">
              {otherScopes.map((scope) => (
                <li key={scope}>
                  <code className="mono">{scope}</code>
                  <span className="muted">
                    {' '}
                    · {Object.keys(scopeObject(values, scope)).length} 个变量
                  </span>
                </li>
              ))}
            </ul>
          </div>
        </details>
      ) : null}
    </div>
  );
}
