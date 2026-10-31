import { useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { api } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { Overview } from '../api/types';
import { isRunInFlight } from '../lib/status';
import { useDocumentVisible } from './useDocumentVisible';

export interface MonitorContextValue {
  overview: UseQueryResult<Overview, Error>;
  paused: boolean;
  visible: boolean;
  inFlight: boolean;
  sampleIntervalMs: number | null;
  setPaused: (paused: boolean) => void;
  togglePaused: () => void;
  refreshOverview: () => Promise<void>;
  refreshAll: () => Promise<void>;
}

const MonitorContext = createContext<MonitorContextValue | null>(null);

export function MonitorProvider({ children }: { children: ReactNode }): JSX.Element {
  const queryClient = useQueryClient();
  const visible = useDocumentVisible();
  const [paused, setPaused] = useState(false);

  const overview = useQuery<Overview, Error>({
    queryKey: queryKeys.overview,
    queryFn: ({ signal }) => api.overview(signal),
    refetchInterval: (query) => {
      if (paused || !visible) {
        return false;
      }
      const data = query.state.data;
      const active =
        isRunInFlight(data?.run?.status) || data?.liveness.status === 'running';
      return active ? 2000 : 8000;
    },
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: !paused && visible,
    staleTime: 1000,
    retry: 1,
    retryDelay: 1200,
  });

  const inFlight =
    isRunInFlight(overview.data?.run?.status) ||
    overview.data?.liveness.status === 'running';
  const sampleIntervalMs = paused || !visible ? null : inFlight ? 2000 : 8000;

  const refreshOverview = useCallback(async (): Promise<void> => {
    await queryClient.invalidateQueries({ queryKey: queryKeys.overview });
  }, [queryClient]);

  const refreshAll = useCallback(async (): Promise<void> => {
    await queryClient.invalidateQueries();
  }, [queryClient]);

  const togglePaused = useCallback(() => {
    setPaused((value) => !value);
  }, []);

  const value = useMemo<MonitorContextValue>(
    () => ({
      overview,
      paused,
      visible,
      inFlight,
      sampleIntervalMs,
      setPaused,
      togglePaused,
      refreshOverview,
      refreshAll,
    }),
    [
      overview,
      paused,
      visible,
      inFlight,
      sampleIntervalMs,
      togglePaused,
      refreshOverview,
      refreshAll,
    ],
  );

  return (
    <MonitorContext.Provider value={value}>{children}</MonitorContext.Provider>
  );
}

export function useMonitor(): MonitorContextValue {
  const value = useContext(MonitorContext);
  if (!value) {
    throw new Error('useMonitor 必须在 MonitorProvider 内使用');
  }
  return value;
}
