import { render } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

const routeState = vi.hoisted(() => ({
  page: 'settings',
  version: null as string | null,
  view: null as string | null,
}));

const knowledgeState = vi.hoisted(() => ({
  props: null as { version: string | null; view: string | null } | null,
}));

vi.mock('./hooks/useHashRoute', () => ({
  useHashRoute: () => {
    const params = new URLSearchParams();
    if (routeState.version) {
      params.set('version', routeState.version);
    }
    if (routeState.view) {
      params.set('view', routeState.view);
    }
    return { page: routeState.page, params, hash: '' };
  },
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
  KnowledgePage: (props: { version: string | null; view: string | null }) => {
    knowledgeState.props = props;
    return <div>knowledge</div>;
  },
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
vi.mock('./pages/AgentSettingsPage', () => ({
  AgentSettingsPage: () => <div>agent settings</div>,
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

  it('passes the graph view and version route to knowledge browsing', () => {
    routeState.page = 'knowledge';
    routeState.version = 'v3';
    routeState.view = 'graph';
    vi.spyOn(window, 'scrollTo').mockImplementation(() => {});

    render(<App />);

    expect(knowledgeState.props).toEqual({ version: 'v3', view: 'graph' });
  });
});
