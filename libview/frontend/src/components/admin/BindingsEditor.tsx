import type { AdminJsonObject, JsonValue } from '../../api/types';
import { FieldLabel, TextInput } from './FormControls';

type TargetMode = 'same' | 'home' | 'workspace' | 'run' | 'custom';

const targetModes: Array<{ value: TargetMode; label: string }> = [
  { value: 'same', label: '与源路径相同位置' },
  { value: 'home', label: 'HOME（沙箱主目录）' },
  { value: 'workspace', label: 'WORKSPACE（工作区）' },
  { value: 'run', label: 'RUN（本次运行目录）' },
  { value: 'custom', label: '自定义目标路径' },
];

const placeholderTargets: Partial<Record<TargetMode, string>> = {
  home: '${HOME}',
  workspace: '${WORKSPACE}',
  run: '${RUN}',
};

export function isValidBindingTarget(value: string): boolean {
  const target = value.trim();
  if (!target || target !== value || target.includes('\0')) {
    return false;
  }
  const substituted = target.replace(
    /\$\{(HOME|WORKSPACE|RUN)\}/g,
    '/placeholder',
  );
  if (substituted.includes('${') || !substituted.startsWith('/')) {
    return false;
  }
  return !substituted.split('/').some((part) => part === '..');
}

function targetMode(value: JsonValue | undefined): TargetMode {
  if (value === null || value === undefined) {
    return 'same';
  }
  if (value === '${HOME}') {
    return 'home';
  }
  if (value === '${WORKSPACE}') {
    return 'workspace';
  }
  if (value === '${RUN}') {
    return 'run';
  }
  return 'custom';
}

export function BindingsEditor({
  values,
  onChange,
  disabled,
}: {
  values: AdminJsonObject[];
  onChange: (values: AdminJsonObject[]) => void;
  disabled: boolean;
}): JSX.Element {
  const replace = (index: number, value: AdminJsonObject): void => {
    onChange(values.map((item, itemIndex) => (itemIndex === index ? value : item)));
  };

  const remove = (index: number): void => {
    onChange(values.filter((_, itemIndex) => itemIndex !== index));
  };

  const setTargetMode = (index: number, mode: TargetMode): void => {
    const binding = values[index];
    const next: AdminJsonObject = { ...binding };
    if (mode === 'same') {
      next.target = null;
    } else {
      next.target = placeholderTargets[mode] ?? '';
    }
    replace(index, next);
  };

  return (
    <div className="form-field form-field--wide">
      <FieldLabel htmlFor="admin-binding-source-0">路径绑定</FieldLabel>
      <p className="form-hint">
        每一行把一个源路径挂载到沙箱目标位置；留空目标表示与源路径相同位置。可写绑定仅在确实需要写入时选择。
      </p>
      <div className="binding-editor">
        {values.length === 0 ? (
          <p className="muted list-editor__empty">还没有路径绑定。</p>
        ) : (
          values.map((binding, index) => {
            const source =
              typeof binding.source === 'string' ? binding.source : '';
            const writable = binding.writable === true;
            const mode = targetMode(binding.target);
            const customTarget =
              mode === 'custom' && typeof binding.target === 'string'
                ? binding.target
                : '';
            return (
              <div className="binding-row" key={`binding-${index}`}>
                <div className="binding-row__field">
                  <label
                    className="binding-row__label"
                    htmlFor={`admin-binding-source-${index}`}
                  >
                    源路径
                  </label>
                  <TextInput
                    id={`admin-binding-source-${index}`}
                    value={source}
                    onChange={(value) =>
                      replace(index, { ...binding, source: value })
                    }
                    disabled={disabled}
                    placeholder="服务器上的源路径"
                    mono
                  />
                </div>
                <div className="binding-row__field">
                  <label
                    className="binding-row__label"
                    htmlFor={`admin-binding-target-mode-${index}`}
                  >
                    目标位置
                  </label>
                  <select
                    id={`admin-binding-target-mode-${index}`}
                    className="select-input"
                    value={mode}
                    onChange={(event) =>
                      setTargetMode(index, event.target.value as TargetMode)
                    }
                    disabled={disabled}
                  >
                    {targetModes.map((item) => (
                      <option value={item.value} key={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                  {mode === 'custom' ? (
                    <TextInput
                      id={`admin-binding-target-${index}`}
                      ariaLabel={`绑定 ${index + 1} 自定义目标路径`}
                      value={customTarget}
                      onChange={(value) =>
                        replace(index, { ...binding, target: value })
                      }
                      disabled={disabled}
                      placeholder="/绝对路径 或 ${HOME}/子目录"
                      mono
                    />
                  ) : null}
                </div>
                <div className="binding-row__field">
                  <label
                    className="binding-row__label"
                    htmlFor={`admin-binding-access-${index}`}
                  >
                    访问模式
                  </label>
                  <select
                    id={`admin-binding-access-${index}`}
                    className="select-input"
                    value={writable ? 'writable' : 'read-only'}
                    onChange={(event) =>
                      replace(index, {
                        ...binding,
                        writable: event.target.value === 'writable',
                      })
                    }
                    disabled={disabled}
                  >
                    <option value="read-only">只读</option>
                    <option value="writable">可写</option>
                  </select>
                </div>
                <button
                  type="button"
                  className="button button--ghost button--small binding-row__remove"
                  onClick={() => remove(index)}
                  disabled={disabled}
                  aria-label={`移除绑定 ${index + 1}`}
                >
                  移除
                </button>
              </div>
            );
          })
        )}
        <button
          type="button"
          className="button button--ghost button--small list-editor__add"
          onClick={() => onChange([...values, { source: '', writable: false }])}
          disabled={disabled}
        >
          新增路径绑定
        </button>
      </div>
    </div>
  );
}
