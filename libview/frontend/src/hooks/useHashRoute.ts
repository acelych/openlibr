import { useEffect, useState } from 'react';
import { parseHash, type PageKey } from '../lib/routes';

export interface HashRoute {
  page: PageKey;
  params: URLSearchParams;
  hash: string;
}

function currentRoute(): HashRoute {
  const hash = window.location.hash;
  const parsed = parseHash(hash);
  return { page: parsed.page, params: parsed.params, hash };
}

export function useHashRoute(): HashRoute {
  const [route, setRoute] = useState<HashRoute>(currentRoute);

  useEffect(() => {
    const onChange = (): void => setRoute(currentRoute());
    window.addEventListener('hashchange', onChange);
    if (!window.location.hash) {
      window.location.hash = '#/overview';
    }
    return () => window.removeEventListener('hashchange', onChange);
  }, []);

  return route;
}
