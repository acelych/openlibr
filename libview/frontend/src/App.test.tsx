import { render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

const routeState = vi.hoisted(() => ({
  page: 'settings',
  version: null as string | null,
}));

vi.mock('./hooks/useHashRoute', () => ({
  useHashRoute: () => ({
    page: routeState.page,
    params: new URLSearchParams(
      routeState.version ? `version=${routeState.version}` : '',
    ),
    hash: '',
  }),
}));

vi.mock('./hooks/useMonitor', () => ({
  MonitorProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useMonitor: () => ({
    overview: {
      data: undefined,
      isError: false,
      isPending: true,
      isFetching: false,
      error: null,
    },
    paused: false,
    visible: true,
    inFlight: false,
    sampleIntervalMs: null,
    togglePaused: () => {},
    setPaused: () => {},
    refreshAll: async () => {},
    refreshOverview: async () => {},
  }),
}));

vi.mock('./pages/OverviewPage', () => ({
  OverviewPage: () => <div>overview</div>,
}));
vi.mock('./pages/NetworkPage', () => ({
  NetworkPage: () => <div>network</div>,
}));
vi.mock('./pages/KnowledgePage', () => ({
  KnowledgePage: () => <div>knowledge</div>,
}));
vi.mock('./pages/ChangesPage', () => ({
  ChangesPage: () => <div>changes</div>,
}));
vi.mock('./pages/GitPage', () => ({
  GitPage: () => <div>git</div>,
}));
vi.mock('./pages/SettingsPage', () => ({
  SettingsPage: () => <div>settings</div>,
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe('route scrolling', () => {
  it('scrolls to the top when the route or version changes, not on unrelated rerenders', () => {
    routeState.page = 'settings';
    routeState.version = null;
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    const { rerender } = render(<App />);
    expect(scrollTo).toHaveBeenCalledTimes(1);

    scrollTo.mockClear();
    rerender(<App />);
    expect(scrollTo).not.toHaveBeenCalled();

    routeState.page = 'overview';
    rerender(<App />);
    expect(scrollTo).toHaveBeenCalledTimes(1);

    scrollTo.mockClear();
    routeState.page = 'knowledge';
    routeState.version = 'v2';
    rerender(<App />);
    expect(scrollTo).toHaveBeenCalledTimes(1);
  });
});
