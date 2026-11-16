import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useEffect } from 'react';
import { AppShell } from './components/Layout';
import { MonitorProvider } from './hooks/useMonitor';
import { useHashRoute } from './hooks/useHashRoute';
import { AgentSettingsPage } from './pages/AgentSettingsPage';
import { ChangesPage } from './pages/ChangesPage';
import { GitPage } from './pages/GitPage';
import { KnowledgePage } from './pages/KnowledgePage';
import { NetworkPage } from './pages/NetworkPage';
import { OverviewPage } from './pages/OverviewPage';
import { SettingsPage } from './pages/SettingsPage';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function RoutedApp(): JSX.Element {
  const route = useHashRoute();
  const version = route.params.get('version');
  const view = route.params.get('view');

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [route.page, version]);

  let page: JSX.Element;
  switch (route.page) {
    case 'changes':
      page = <ChangesPage />;
      break;
    case 'knowledge':
      page = <KnowledgePage version={version} view={view} />;
      break;
    case 'git':
      page = <GitPage />;
      break;
    case 'network':
      page = <NetworkPage />;
      break;
    case 'agent':
      page = <AgentSettingsPage />;
      break;
    case 'settings':
      page = <SettingsPage />;
      break;
    case 'overview':
    default:
      page = <OverviewPage />;
      break;
  }

  return (
    <AppShell active={route.page}>
      {page}
    </AppShell>
  );
}

export function App(): JSX.Element {
  return (
    <QueryClientProvider client={queryClient}>
      <MonitorProvider>
        <RoutedApp />
      </MonitorProvider>
    </QueryClientProvider>
  );
}
