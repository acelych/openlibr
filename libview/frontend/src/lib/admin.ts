import type {
  AdminJsonObject,
  AdminSettingsValues,
  JsonValue,
} from '../api/types';

export type AdminPath = string | readonly string[];

export interface AdminDiffEntry {
  path: string;
  segments: string[];
  value: JsonValue;
}

const fieldLabels: Record<string, string> = {
  model: '默认 model',
  'paths.library': '知识库路径',
  'paths.workDirectory': '工作目录',
  'paths.alwaysOn': '常驻提示词文件',
  'paths.temporary': '临时目录',
  'paths.artifacts': '产物目录',
  'paths.logs': '日志目录',
  'paths.state': '状态文件',
  'paths.workspace': 'Agent 工作区',
  'logging.level': '日志等级',
  'harness.impl': 'Harness 实现',
  'harness.executable': '可执行程序',
  'harness.config_file': '原生配置文件',
  'harness.provider.provider': 'Provider ID',
  'harness.provider.base_url': 'Provider Base URL',
  'harness.provider.api_key_env': 'Provider API key 环境变量',
  'harness.options': 'Harness options',
  'exec.mode': '执行模式',
  'exec.backend_executable': '沙箱后端程序',
  'exec.workspace_access': '工作区访问权限',
  'exec.network': '允许沙箱网络访问',
  'exec.persist_sessions': '保留会话数据',
  'exec.retain_on_failure': '失败时保留环境',
};

function pathSegments(path: AdminPath): readonly string[] {
  return typeof path === 'string' ? path.split('.') : path;
}

function hasOwn(value: object, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(value, key);
}

function ownValue(
  value: AdminJsonObject,
  key: string,
): JsonValue | undefined {
  return hasOwn(value, key) ? value[key] : undefined;
}

function safeSet(
  target: AdminJsonObject,
  key: string,
  value: JsonValue,
): void {
  Object.defineProperty(target, key, {
    value,
    enumerable: true,
    configurable: true,
    writable: true,
  });
}

function newObject(): AdminJsonObject {
  return Object.create(null) as AdminJsonObject;
}

export function cloneJson<T extends JsonValue>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export function isJsonObject(
  value: JsonValue | undefined,
): value is AdminJsonObject {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function jsonEqual(
  left: JsonValue | undefined,
  right: JsonValue | undefined,
): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

export function getValue(
  root: AdminSettingsValues,
  path: AdminPath,
): JsonValue | undefined {
  let cursor: JsonValue = root;
  for (const segment of pathSegments(path)) {
    if (!isJsonObject(cursor) || !hasOwn(cursor, segment)) {
      return undefined;
    }
    cursor = cursor[segment];
    if (cursor === undefined) {
      return undefined;
    }
  }
  return cursor;
}

export function setValue(
  root: AdminSettingsValues,
  path: AdminPath,
  value: JsonValue,
): AdminSettingsValues {
  const segments = pathSegments(path);
  const next = cloneJson(root);
  let cursor: AdminJsonObject = next;
  for (const segment of segments.slice(0, -1)) {
    const existing = ownValue(cursor, segment);
    let child: AdminJsonObject;
    if (isJsonObject(existing)) {
      child = existing;
    } else {
      child = newObject();
      safeSet(cursor, segment, child);
    }
    cursor = child;
  }
  safeSet(cursor, segments[segments.length - 1], cloneJson(value));
  return next;
}

export function deleteValue(
  root: AdminSettingsValues,
  path: AdminPath,
): AdminSettingsValues {
  const segments = pathSegments(path);
  const next = cloneJson(root);
  let cursor: AdminJsonObject = next;
  for (const segment of segments.slice(0, -1)) {
    const existing = ownValue(cursor, segment);
    if (!isJsonObject(existing)) {
      return next;
    }
    cursor = existing;
  }
  const last = segments[segments.length - 1];
  if (hasOwn(cursor, last)) {
    delete cursor[last];
  }
  return next;
}

function diffObject(
  base: AdminJsonObject,
  next: AdminJsonObject,
): AdminJsonObject {
  const result = newObject();
  for (const [key, nextValue] of Object.entries(next)) {
    const baseValue = ownValue(base, key);
    if (jsonEqual(baseValue, nextValue)) {
      continue;
    }
    if (isJsonObject(baseValue) && isJsonObject(nextValue)) {
      const nested = diffObject(baseValue, nextValue);
      if (Object.keys(nested).length > 0) {
        safeSet(result, key, nested);
      }
      continue;
    }
    safeSet(result, key, cloneJson(nextValue));
  }
  return result;
}

export function diffValues(
  base: AdminSettingsValues,
  next: AdminSettingsValues,
): AdminSettingsValues {
  return diffObject(base, next);
}

export function flattenDiff(
  diff: AdminSettingsValues,
  prefix: AdminPath = [],
): AdminDiffEntry[] {
  const prefixSegments = pathSegments(prefix);
  const entries: AdminDiffEntry[] = [];
  for (const [key, value] of Object.entries(diff)) {
    const segments = [...prefixSegments, key];
    const path = segments.join('.');
    if (isJsonObject(value) && Object.keys(value).length > 0) {
      entries.push(...flattenDiff(value, segments));
    } else {
      entries.push({ path, segments, value });
    }
  }
  return entries;
}

export function isEnvironmentField(path: AdminPath): boolean {
  const segments = pathSegments(path);
  return segments[0] === 'environment'
    || (segments[0] === 'harness' && segments[1] === 'environment');
}

export function isRedactedField(
  path: string,
  redactedFields: string[],
): boolean {
  return redactedFields.includes(path);
}

export function adminFieldLabel(path: AdminPath): string {
  const segments = pathSegments(path);
  const key = segments.join('.');
  if (fieldLabels[key]) {
    return fieldLabels[key];
  }
  if (segments[0] === 'environment') {
    return `环境变量 ${segments.slice(1).join('.')}`;
  }
  if (segments[0] === 'harness' && segments[1] === 'environment') {
    return `Harness 环境变量 ${segments.slice(2).join('.')}`;
  }
  return key;
}

export function formatAdminValue(value: JsonValue | undefined): string {
  if (value === undefined) {
    return '（未设置）';
  }
  if (value === null) {
    return 'null';
  }
  if (typeof value === 'string') {
    return value === '' ? '（空字符串）' : value;
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  if (Array.isArray(value) && value.length === 0) {
    return '（空数组）';
  }
  if (isJsonObject(value) && Object.keys(value).length === 0) {
    return '（空对象）';
  }
  return JSON.stringify(value);
}
