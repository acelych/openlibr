import type { JsonValue, Resource } from '../api/types';
import { formatJsonish } from '../lib/format';
import { kindLabel, kindTone } from '../lib/status';
import { Chip } from './Chip';
import { IdValue } from './IdValue';

const fieldLabels: Record<string, string> = {
  title: '标题',
  name: '名称',
  cue: '提示 cue',
  conclusion: '结论',
  desc: '派生描述',
  environment: '环境',
  background: '背景',
  process: '过程',
  results: '结果',
  facts: '事实',
  members: '成员',
  relations: '经验关联',
  tagAsso: '标签关联',
  tagAssociations: '标签关联',
  relation: '关系',
  reason: '理由',
};

const fieldOrder = [
  'name',
  'title',
  'cue',
  'conclusion',
  'desc',
  'environment',
  'background',
  'process',
  'results',
  'facts',
  'members',
  'relations',
  'tagAsso',
  'tagAssociations',
];

export function fieldLabel(field: string): string {
  return fieldLabels[field] ?? field;
}

function isRecord(value: unknown): value is { [key: string]: JsonValue } {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isPrimitive(value: unknown): value is string | number | boolean | null {
  return (
    value === null ||
    typeof value === 'string' ||
    typeof value === 'number' ||
    typeof value === 'boolean'
  );
}

function isTagAssociationRow(
  value: unknown,
): value is { tag?: JsonValue; name?: JsonValue; relation?: JsonValue; reason?: JsonValue } {
  return isRecord(value);
}

const relationLabels: Record<string, string> = {
  Dependency: '依赖',
  Association: '关联',
};

function relationText(value: string): string {
  return relationLabels[value] ?? value;
}

function tagAssociationRows(
  value: JsonValue,
): { tag: string; name: string; relation: string; reason: string }[] | null {
  if (!Array.isArray(value) || !value.every(isTagAssociationRow)) {
    return null;
  }
  return value.map((row) => ({
    tag: typeof row.tag === 'string' ? row.tag : '—',
    name: typeof row.name === 'string' ? row.name : '—',
    relation: typeof row.relation === 'string' ? relationText(row.relation) : '—',
    reason:
      typeof row.reason === 'string'
        ? row.reason
        : row.reason === null || row.reason === undefined
          ? '—'
          : formatJsonish(row.reason),
  }));
}

interface TagRelationRow {
  experience: string;
  relation: string;
  reason: string;
}

function tagRelationRows(value: JsonValue): TagRelationRow[] | null {
  if (!Array.isArray(value) || !value.every(isRecord)) {
    return null;
  }
  const rows: TagRelationRow[] = [];
  for (const row of value) {
    if (typeof row.experience !== 'string') {
      return null;
    }
    rows.push({
      experience: row.experience,
      relation:
        typeof row.relation === 'string'
          ? relationText(row.relation)
          : '—',
      reason:
        typeof row.reason === 'string'
          ? row.reason
          : row.reason === null || row.reason === undefined
            ? '—'
            : formatJsonish(row.reason),
    });
  }
  return rows;
}

function scalarText(value: JsonValue): string {
  if (value === null) {
    return '—';
  }
  if (typeof value === 'string') {
    return value || '（空）';
  }
  return String(value);
}

interface ResultRow {
  statement: string;
  references: JsonValue[];
}

function resultRows(value: JsonValue): ResultRow[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const rows: ResultRow[] = [];
  for (const item of value) {
    if (!isRecord(item) || typeof item.statement !== 'string') {
      return null;
    }
    let references: JsonValue[] = [];
    if (Array.isArray(item.references)) {
      references = item.references;
    } else if (item.references !== null && item.references !== undefined) {
      references = [item.references];
    }
    rows.push({ statement: item.statement, references });
  }
  return rows;
}

function referenceText(reference: JsonValue): string {
  if (isRecord(reference)) {
    const entries = Object.entries(reference);
    if (entries.length === 0) {
      return '（空引用）';
    }
    return entries
      .map(([key, value]) => `${key}：${formatJsonish(value)}`)
      .join(' · ');
  }
  return formatJsonish(reference);
}

export function FieldValue({ field, value }: { field: string; value: JsonValue }): JSX.Element {
  if (field === 'results') {
    const rows = resultRows(value);
    if (rows) {
      if (rows.length === 0) {
        return <span className="muted">（无结果）</span>;
      }
      return (
        <div className="result-list">
          {rows.map((row, index) => (
            <div className="result" key={`${index}-${row.statement}`}>
              <p className="field-text result__statement">{row.statement}</p>
              {row.references.length > 0 ? (
                <ul className="field-list result__references">
                  {row.references.map((reference, referenceIndex) => (
                    <li key={`${index}-${referenceIndex}`}>
                      {referenceText(reference)}
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="muted">（无引用）</span>
              )}
            </div>
          ))}
        </div>
      );
    }
  }

  if (field === 'relations') {
    const rows = tagRelationRows(value);
    if (rows) {
      if (rows.length === 0) {
        return <span className="muted">（无经验关联）</span>;
      }
      return (
        <div className="tag-asso">
          <div className="tag-asso__head">
            <span>经验</span>
            <span>关系</span>
            <span>理由</span>
          </div>
          {rows.map((row, index) => (
            <div className="tag-asso__row" key={`${row.experience}-${row.relation}-${index}`}>
              <span>
                <code className="mono tag-asso__id">{row.experience}</code>
              </span>
              <span>{row.relation}</span>
              <span>{row.reason}</span>
            </div>
          ))}
        </div>
      );
    }
  }

  if (field === 'tagAsso' || field === 'tagAssociations') {
    const rows = tagAssociationRows(value);
    if (rows) {
      if (rows.length === 0) {
        return <span className="muted">（无标签关联）</span>;
      }
      return (
        <div className="tag-asso">
          <div className="tag-asso__head">
            <span>标签</span>
            <span>关系</span>
            <span>理由</span>
          </div>
          {rows.map((row, index) => (
            <div className="tag-asso__row" key={`${row.tag}-${row.relation}-${index}`}>
              <span>
                <strong>{row.name}</strong>
                <code className="mono tag-asso__id">{row.tag}</code>
              </span>
              <span>{row.relation}</span>
              <span>{row.reason}</span>
            </div>
          ))}
        </div>
      );
    }
  }

  if (Array.isArray(value)) {
    if (value.length === 0) {
      return <span className="muted">（空）</span>;
    }
    if (value.every(isPrimitive)) {
      return (
        <ul className="field-list">
          {value.map((item, index) => (
            <li key={`${index}-${scalarText(item)}`}>{scalarText(item)}</li>
          ))}
        </ul>
      );
    }
    return <pre className="code-block">{formatJsonish(value)}</pre>;
  }

  if (isRecord(value)) {
    return <pre className="code-block">{formatJsonish(value)}</pre>;
  }

  if (typeof value === 'boolean') {
    return <span className="mono">{value ? 'true' : 'false'}</span>;
  }
  if (typeof value === 'number') {
    return <span className="mono">{String(value)}</span>;
  }
  if (value === null) {
    return <span className="muted">—</span>;
  }
  return <p className="field-text">{value || '（空）'}</p>;
}

function orderedEntries(fields: { [key: string]: JsonValue }): [string, JsonValue][] {
  const entries = Object.entries(fields);
  return entries.sort(([a], [b]) => {
    const ai = fieldOrder.indexOf(a);
    const bi = fieldOrder.indexOf(b);
    if (ai === -1 && bi === -1) {
      return a.localeCompare(b);
    }
    if (ai === -1) {
      return 1;
    }
    if (bi === -1) {
      return -1;
    }
    return ai - bi;
  });
}

export function ResourceFields({
  fields,
  emptyText = '没有可展示的字段',
}: {
  fields: { [key: string]: JsonValue };
  emptyText?: string;
}): JSX.Element {
  const entries = orderedEntries(fields);
  if (entries.length === 0) {
    return <p className="muted">{emptyText}</p>;
  }
  return (
    <div className="field-grid">
      {entries.map(([field, value]) => (
        <div className="field" key={field}>
          <div className="field__name">{fieldLabel(field)}</div>
          <div className="field__value">
            <FieldValue field={field} value={value} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function ResourceView({
  resource,
  compact = false,
}: {
  resource: Resource;
  compact?: boolean;
}): JSX.Element {
  return (
    <article className={`resource-view ${compact ? 'resource-view--compact' : ''}`.trim()}>
      <header className="resource-view__head">
        <Chip tone={kindTone(resource.kind)}>{kindLabel(resource.kind)}</Chip>
        <div className="resource-view__identity">
          <h3 className="resource-view__title">{resource.title}</h3>
          <IdValue value={resource.id} />
        </div>
      </header>
      <ResourceFields fields={resource.fields} />
    </article>
  );
}
