import { useState } from 'react';
import { FieldError, FieldLabel, TextInput } from './FormControls';

const candidates = [
  'PATH',
  'LANG',
  'LC_ALL',
  'LC_CTYPE',
  'TZ',
  'HOME',
  'TMPDIR',
  'TERM',
  'SHELL',
  'USER',
  'LOGNAME',
  'XDG_CONFIG_HOME',
  'XDG_DATA_HOME',
  'XDG_CACHE_HOME',
  'SSL_CERT_FILE',
  'SSL_CERT_DIR',
  'http_proxy',
  'https_proxy',
  'no_proxy',
];

export function InheritEnvironmentEditor({
  values,
  onChange,
  disabled,
}: {
  values: string[];
  onChange: (values: string[]) => void;
  disabled: boolean;
}): JSX.Element {
  const [candidate, setCandidate] = useState('');
  const [custom, setCustom] = useState('');
  const [error, setError] = useState<string | null>(null);

  const available = candidates.filter((name) => !values.includes(name));

  const add = (name: string): void => {
    const trimmed = name.trim();
    if (!trimmed) {
      setError('变量名不能为空。');
      return;
    }
    if (trimmed.includes('=') || trimmed.includes('\0')) {
      setError('变量名不能包含 = 或 NUL。');
      return;
    }
    if (values.includes(trimmed)) {
      setError('同名变量已在继承列表中。');
      return;
    }
    setError(null);
    onChange([...values, trimmed]);
  };

  return (
    <div className="form-field form-field--wide">
      <FieldLabel htmlFor="admin-inherit-candidate">继承的环境变量</FieldLabel>
      <p className="form-hint">
        只把需要的宿主机变量传入运行环境。可从常用变量中选择，也可明确添加自定义名称；原有条目不会因为这里未选中而被删除。
      </p>
      <div className="list-editor">
        {values.length === 0 ? (
          <p className="muted list-editor__empty">没有继承变量。</p>
        ) : (
          values.map((value, index) => (
            <div className="list-editor__row" key={`inherit-${index}`}>
              <TextInput
                id={`admin-inherit-${index}`}
                ariaLabel={`继承变量 ${index + 1}`}
                value={value}
                onChange={(next) =>
                  onChange(
                    values.map((item, itemIndex) =>
                      itemIndex === index ? next : item,
                    ),
                  )
                }
                disabled={disabled}
                placeholder="变量名"
                mono
              />
              <button
                type="button"
                className="button button--ghost button--small"
                onClick={() =>
                  onChange(
                    values.filter((_, itemIndex) => itemIndex !== index),
                  )
                }
                disabled={disabled}
                aria-label={`移除继承变量第 ${index + 1} 项`}
              >
                移除
              </button>
            </div>
          ))
        )}

        <div className="inherit-add">
          <label className="sr-only" htmlFor="admin-inherit-candidate">
            选择常用继承变量
          </label>
          <select
            id="admin-inherit-candidate"
            className="select-input"
            value={candidate}
            onChange={(event) => setCandidate(event.target.value)}
            disabled={disabled || available.length === 0}
          >
            <option value="">
              {available.length === 0 ? '常用变量均已添加' : '选择常用变量…'}
            </option>
            {available.map((name) => (
              <option value={name} key={name}>
                {name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => {
              if (candidate) {
                add(candidate);
                setCandidate('');
              }
            }}
            disabled={disabled || !candidate}
          >
            添加所选变量
          </button>
          <TextInput
            id="admin-inherit-custom"
            ariaLabel="自定义继承变量名"
            value={custom}
            onChange={(next) => {
              setCustom(next);
              setError(null);
            }}
            disabled={disabled}
            placeholder="自定义变量名"
            mono
          />
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => {
              add(custom);
              setCustom('');
            }}
            disabled={disabled || !custom.trim()}
          >
            添加自定义变量
          </button>
        </div>
        {error ? <FieldError message={error} /> : null}
      </div>
    </div>
  );
}
