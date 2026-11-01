import type { ReactNode } from 'react';
import { FieldLabel, TextInput } from './FormControls';

export function StringListEditor({
  idPrefix,
  label,
  hint,
  itemLabel,
  addLabel,
  values,
  onChange,
  disabled,
  placeholder,
  emptyMessage,
}: {
  idPrefix: string;
  label: string;
  hint?: ReactNode;
  itemLabel: string;
  addLabel: string;
  values: string[];
  onChange: (values: string[]) => void;
  disabled: boolean;
  placeholder?: string;
  emptyMessage: string;
}): JSX.Element {
  const update = (index: number, value: string): void => {
    const next = [...values];
    next[index] = value;
    onChange(next);
  };

  const remove = (index: number): void => {
    onChange(values.filter((_, itemIndex) => itemIndex !== index));
  };

  return (
    <div className="form-field form-field--wide">
      <FieldLabel htmlFor={`${idPrefix}-0`}>{label}</FieldLabel>
      {hint ? <p className="form-hint">{hint}</p> : null}
      <div className="list-editor">
        {values.length === 0 ? (
          <p className="muted list-editor__empty">{emptyMessage}</p>
        ) : (
          values.map((value, index) => (
            <div className="list-editor__row" key={`${idPrefix}-${index}`}>
              <TextInput
                id={`${idPrefix}-${index}`}
                ariaLabel={`${itemLabel} ${index + 1}`}
                value={value}
                onChange={(next) => update(index, next)}
                disabled={disabled}
                placeholder={placeholder}
                mono
              />
              <button
                type="button"
                className="button button--ghost button--small"
                onClick={() => remove(index)}
                disabled={disabled}
                aria-label={`移除${itemLabel}第 ${index + 1} 项`}
              >
                移除
              </button>
            </div>
          ))
        )}
        <button
          type="button"
          className="button button--ghost button--small list-editor__add"
          onClick={() => onChange([...values, ''])}
          disabled={disabled}
        >
          {addLabel}
        </button>
      </div>
    </div>
  );
}
