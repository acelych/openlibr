const dateTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

const clockFormatter = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

export function formatDateTime(
  value: string | null | undefined,
  fallback = '—',
): string {
  if (!value) {
    return fallback;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return fallback;
  }
  return dateTimeFormatter.format(date);
}

export function formatClock(
  value: string | null | undefined,
  fallback = '—',
): string {
  if (!value) {
    return fallback;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return fallback;
  }
  return clockFormatter.format(date);
}

export function formatRelative(
  value: string | null | undefined,
  now = Date.now(),
  fallback = '—',
): string {
  if (!value) {
    return fallback;
  }
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) {
    return fallback;
  }
  const seconds = Math.max(0, Math.round((now - time) / 1000));
  if (seconds < 5) {
    return '刚刚';
  }
  if (seconds < 60) {
    return `${seconds} 秒前`;
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `${minutes} 分钟前`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours} 小时前`;
  }
  const days = Math.floor(hours / 24);
  return `${days} 天前`;
}

export function formatDuration(
  seconds: number | null | undefined,
  fallback = '—',
): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return fallback;
  }
  if (seconds < 0) {
    return fallback;
  }
  if (seconds < 1) {
    return `${Math.round(seconds * 1000)} 毫秒`;
  }
  if (seconds < 60) {
    return `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`;
  }
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  const restSeconds = total % 60;
  if (minutes < 60) {
    return `${minutes} 分 ${restSeconds} 秒`;
  }
  const hours = Math.floor(minutes / 60);
  const restMinutes = minutes % 60;
  return `${hours} 小时 ${restMinutes} 分`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) {
    return '—';
  }
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = Math.abs(bytes);
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const sign = bytes < 0 ? '-' : '';
  const decimals = value >= 100 || unit === 0 ? 0 : 1;
  return `${sign}${value.toFixed(decimals)} ${units[unit]}`;
}

export function formatRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || !Number.isFinite(rate)) {
    return '—';
  }
  return `${formatBytes(rate)}/s`;
}

export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return '—';
  }
  return new Intl.NumberFormat('zh-CN').format(value);
}

export function shortId(value: string | null | undefined, length = 10): string {
  if (!value) {
    return '—';
  }
  if (value.length <= length) {
    return value;
  }
  return `${value.slice(0, length)}…`;
}

export function formatJsonish(value: unknown): string {
  if (value === null || value === undefined) {
    return '—';
  }
  if (typeof value === 'string') {
    return value;
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function formatFieldValue(value: unknown): string {
  if (value === null || value === undefined) {
    return '—';
  }
  if (typeof value === 'string') {
    return value;
  }
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return '（空）';
    }
    return value.map((item) => formatFieldValue(item)).join('\n');
  }
  return formatJsonish(value);
}

export function baseName(path: string | null | undefined): string {
  if (!path) {
    return '—';
  }
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length > 0 ? parts[parts.length - 1] : path;
}
