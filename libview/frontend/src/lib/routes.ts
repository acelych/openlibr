export type PageKey =
  | 'overview'
  | 'changes'
  | 'knowledge'
  | 'git'
  | 'network'
  | 'agent'
  | 'settings';

export const DEFAULT_PAGE: PageKey = 'overview';

const knownPages: readonly PageKey[] = [
  'overview',
  'changes',
  'knowledge',
  'git',
  'network',
  'agent',
  'settings',
];

export function isPageKey(value: string): value is PageKey {
  return (knownPages as readonly string[]).includes(value);
}

export function pageHref(
  page: PageKey,
  params?: Record<string, string | null | undefined>,
): string {
  const search = new URLSearchParams();
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== null && value !== undefined && value !== '') {
        search.set(key, value);
      }
    }
  }
  const suffix = search.toString();
  return `#/${page}${suffix ? `?${suffix}` : ''}`;
}

export function navigate(
  page: PageKey,
  params?: Record<string, string | null | undefined>,
): void {
  const target = pageHref(page, params);
  if (window.location.hash !== target) {
    window.location.hash = target;
  }
}

export function parseHash(hash: string): {
  page: PageKey;
  params: URLSearchParams;
} {
  const raw = hash.startsWith('#') ? hash.slice(1) : hash;
  const queryIndex = raw.indexOf('?');
  const pathPart = queryIndex >= 0 ? raw.slice(0, queryIndex) : raw;
  const queryPart = queryIndex >= 0 ? raw.slice(queryIndex + 1) : '';
  const name = pathPart.replace(/^\/+/, '').replace(/\/+$/, '');
  return {
    page: isPageKey(name) ? name : DEFAULT_PAGE,
    params: new URLSearchParams(queryPart),
  };
}
