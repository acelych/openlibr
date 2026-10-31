import { ChevronDown } from 'lucide-react';
import type { Change, JsonValue, Resource } from '../api/types';
import {
  changeKindLabel,
  changeLabel,
  changeTone,
  kindLabel,
  kindTone,
} from '../lib/status';
import { Chip } from './Chip';
import { IdValue } from './IdValue';
import { FieldValue, fieldLabel } from './ResourceView';

function resourceField(
  resource: Resource | null,
  field: string,
): JsonValue | undefined {
  if (!resource) {
    return undefined;
  }
  return resource.fields[field];
}

function diffFields(change: Change): string[] {
  const fields = new Set<string>(change.fields);
  if ((change.before?.title ?? null) !== (change.after?.title ?? null)) {
    fields.add('title');
  }
  if (fields.size === 0) {
    for (const field of Object.keys(change.before?.fields ?? {})) {
      fields.add(field);
    }
    for (const field of Object.keys(change.after?.fields ?? {})) {
      fields.add(field);
    }
  }
  return [...fields];
}

function Absent({ side }: { side: 'before' | 'after' }): JSX.Element {
  return (
    <span className="diff__absent">
      {side === 'before' ? '变更前不存在' : '变更后不存在'}
    </span>
  );
}

export function ChangeCard({
  change,
  defaultOpen = false,
}: {
  change: Change;
  defaultOpen?: boolean;
}): JSX.Element {
  const fields = diffFields(change);
  const hasBefore = change.before !== null;
  const hasAfter = change.after !== null;

  return (
    <details className="change-card" open={defaultOpen}>
      <summary className="change-card__summary">
        <ChevronDown className="change-card__chevron" size={16} aria-hidden="true" />
        <span className="change-card__main">
          <span className="change-card__title">{change.title}</span>
          <span className="change-card__id mono">{change.id}</span>
        </span>
        <span className="change-card__chips">
          <Chip tone={kindTone(change.kind)}>{changeKindLabel(change.kind)}</Chip>
          <Chip tone={changeTone(change.change)}>{changeLabel(change.change)}</Chip>
        </span>
      </summary>

      <div className="change-card__body">
        <div className="change-card__meta">
          <span>
            对象身份 <code className="mono">{change.id}</code>
          </span>
          <span>
            字段{' '}
            {fields.length > 0 ? (
              fields.map((field) => (
                <code className="field-chip mono" key={field}>
                  {fieldLabel(field)}
                </code>
              ))
            ) : (
              <span className="muted">接口未列出</span>
            )}
          </span>
        </div>

        {!hasBefore && !hasAfter ? (
          <p className="muted">该变更没有可展示的前后资源。</p>
        ) : (
          <div className="diff" role="table" aria-label="字段前后值">
            <div className="diff__head" role="row">
              <span role="columnheader">字段</span>
              <span role="columnheader">
                {change.before ? (
                  <span className="diff__side">
                    变更前 · {kindLabel(change.before.kind)}
                    <IdValue value={change.before.id} short />
                  </span>
                ) : (
                  '变更前'
                )}
              </span>
              <span role="columnheader">
                {change.after ? (
                  <span className="diff__side">
                    变更后 · {kindLabel(change.after.kind)}
                    <IdValue value={change.after.id} short />
                  </span>
                ) : (
                  '变更后'
                )}
              </span>
            </div>

            {fields.length === 0 ? (
              <div className="diff__empty">
                接口没有给出字段差异；请以变更前／后资源整体为准。
              </div>
            ) : (
              fields.map((field) => {
                const beforeValue = resourceField(change.before, field);
                const afterValue = resourceField(change.after, field);
                return (
                  <div className="diff__row" role="row" key={field}>
                    <div className="diff__key" role="cell">
                      {fieldLabel(field)}
                    </div>
                    <div className="diff__cell" role="cell">
                      {hasBefore && beforeValue !== undefined ? (
                        <FieldValue field={field} value={beforeValue} />
                      ) : (
                        <Absent side="before" />
                      )}
                    </div>
                    <div className="diff__cell" role="cell">
                      {hasAfter && afterValue !== undefined ? (
                        <FieldValue field={field} value={afterValue} />
                      ) : (
                        <Absent side="after" />
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
    </details>
  );
}
