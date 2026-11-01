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
  defaultHarness: '执行 harness',
  'paths.library': '知识库路径',
  'paths.opencodeConfig': '服务器配置文件',
  'logging.level': '日志等级',
  'executionEnvironment.mode': '执行模式',
  'executionEnvironment.backendExecutable': '沙箱后端程序',
  'executionEnvironment.workspaceAccess': '工作区访问权限',
  'executionEnvironment.inheritEnvironment': '继承的环境变量',
  'executionEnvironment.readOnlyPaths': '只读路径',
  'executionEnvironment.writablePaths': '可写路径',
  'executionEnvironment.runtimePaths': '运行时系统路径',
  'executionEnvironment.bindings': '路径绑定',
  'executionEnvironment.network': '允许沙箱网络访问',
  'executionEnvironment.persistSessions': '保留会话数据',
  'executionEnvironment.retainOnFailure': '失败时保留环境',
};

const harnessFieldLabels: Record<string, string> = {
  model: '模型',
  executable: 'OpenCode 程序定位',
  agent: '底层 agent',
  promptMode: '底层 promptMode',
  permissions: '底层 permissions',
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
  return pathSegments(path)[0] === 'environment';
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
    return `环境变量 ${segments[1] ?? ''} · ${segments.slice(2).join('.')}`;
  }
  if (segments[0] === 'harnesses') {
    const field = segments.slice(2).join('.');
    const label = harnessFieldLabels[field] ?? field;
    return `harness ${segments[1] ?? ''} · ${label}`;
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
