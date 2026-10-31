import { useEffect, useRef } from 'react';
import { isExpiredSnapshotError } from '../api/client';

export function useExpiredSnapshotRetry(
  error: unknown,
  refreshOverview: () => void,
  sourceToken: string,
): void {
  const handledToken = useRef<string | null>(null);

  useEffect(() => {
    if (!isExpiredSnapshotError(error)) {
      handledToken.current = null;
      return;
    }
    if (handledToken.current === sourceToken) {
      return;
    }
    handledToken.current = sourceToken;
    void refreshOverview();
  }, [error, refreshOverview, sourceToken]);
}
