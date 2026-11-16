import {
  Activity,
  Library,
  Pause,
  Play,
  RefreshCw,
  Settings,
  WifiOff,
  type LucideIcon,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { errorMessage } from '../api/client';
import { useMonitor } from '../hooks/useMonitor';
import type { PageKey } from '../lib/routes';
import { formatDateTime, formatRelative } from '../lib/format';
import { livenessLabel, livenessTone } from '../lib/status';
import { Chip } from './Chip';
import { InlineNotice } from './States';
import './Layout.css';

interface NavItem {
  key: PageKey;
  label: string;
}

interface NavGroup {
  key: 'run' | 'knowledge' | 'settings';
  label: string;
  href: string;
  icon: LucideIcon;
  pages: PageKey[];
  items: NavItem[];
}

const navGroups: NavGroup[] = [
  {
    key: 'run',
    label: '运行',
    href: '#/overview',
    icon: Activity,
    pages: ['overview', 'network'],
    items: [
      { key: 'overview', label: '运行现场' },
      { key: 'network', label: '进程与连接' },
    ],
  },
  {
    key: 'knowledge',
    label: '知识库',
    href: '#/knowledge',
    icon: Library,
    pages: ['knowledge', 'changes', 'git'],
    items: [
      { key: 'knowledge', label: '资源浏览' },
      { key: 'changes', label: '修改' },
      { key: 'git', label: '版本历史' },
    ],
  },
  {
    key: 'settings',
    label: '设置',
    href: '#/agent',
    icon: Settings,
    pages: ['agent', 'settings'],
    items: [
      { key: 'agent', label: 'Agent 配置' },
      { key: 'settings', label: 'OpenLibr 配置' },
    ],
  },
];

function groupFor(active: PageKey): NavGroup {
  return navGroups.find((group) => group.pages.includes(active)) ?? navGroups[0];
}

function Brand(): JSX.Element {
  return (
    <a className="brand" href="#/overview" aria-label="LibView 运行现场">
      <span className="brand__mark" aria-hidden="true">
        LV
      </span>
      <span className="brand__text">
        <strong>LibView</strong>
        <small>OpenLibr 监控台</small>
      </span>
    </a>
  );
}

function PrimaryNav({ active }: { active: PageKey }): JSX.Element {
  const current = groupFor(active);
  return (
    <nav className="topnav" aria-label="主导航">
      {navGroups.map((group) => {
        const Icon = group.icon;
        const selected = group === current;
        return (
          <a
            key={group.key}
            href={group.href}
            className={`topnav__link ${selected ? 'topnav__link--active' : ''}`.trim()}
            aria-current={selected ? 'page' : undefined}
          >
            <Icon size={15} aria-hidden="true" />
            <span>{group.label}</span>
          </a>
        );
      })}
    </nav>
  );
}

function SubNav({
  group,
  active,
}: {
  group: NavGroup;
  active: PageKey;
}): JSX.Element | null {
  if (group.items.length === 0) {
    return null;
  }
  return (
    <div className="topbar__secondary">
      <nav className="subnav" aria-label={`${group.label}子导航`}>
        {group.items.map((item) => {
          const selected = item.key === active;
          return (
            <a
              key={item.key}
              href={`#/${item.key}`}
              className={`subnav__link ${selected ? 'subnav__link--active' : ''}`.trim()}
              aria-current={selected ? 'page' : undefined}
            >
              {item.label}
            </a>
          );
        })}
      </nav>
    </div>
  );
}

function Topbar({ active }: { active: PageKey }): JSX.Element {
  const { overview, paused, togglePaused, refreshAll } = useMonitor();
  const data = overview.data;
  const disconnected = overview.isError;
  const noData = !data;
  const missing = data?.configuration === 'missing';
  const invalid = data?.configuration === 'invalid';
  const liveness = data?.liveness;
  const sampledAt = data?.observedAt;
  const currentGroup = groupFor(active);

  const observationHealthy =
    Boolean(data) &&
    !disconnected &&
    !invalid &&
    Boolean(data?.consistent) &&
    data?.issues.length === 0;
  const livenessIdleSafe =
    liveness?.status === 'stopped' ||
    (liveness?.status === 'unknown' && liveness?.lockHeld !== true);
  const readyIdle =
    observationHealthy &&
    data?.configuration === 'ready' &&
    data?.run === null &&
    livenessIdleSafe;
  const missingIdle = observationHealthy && missing;

  let statusTone: 'positive' | 'active' | 'danger' | 'warn' | 'neutral' | 'info' =
    'neutral';
  let statusText: string | null = null;

  if (noData) {
    if (disconnected) {
      statusText = '服务未连接';
      statusTone = 'danger';
    } else if (overview.isPending) {
      statusText = '连接监控服务…';
      statusTone = 'info';
    }
  } else if (disconnected) {
    statusText = liveness
      ? `上次活性 · ${livenessLabel(liveness.status)}`
      : '服务未连接';
    statusTone = 'danger';
  } else if (invalid) {
    statusText = '配置无效';
    statusTone = 'danger';
  } else if (missingIdle) {
    statusText = null;
  } else if (readyIdle) {
    statusText = '未运行';
    statusTone = 'neutral';
  } else if (liveness) {
    const prefix = paused ? '最近' : '当前';
    statusText = `${prefix}活性 · ${livenessLabel(liveness.status)}`;
    statusTone = paused ? 'neutral' : livenessTone(liveness.status);
  }

  let sampleText = '尚未采样';
  let sampleTone = 'neutral';
  if (disconnected && noData) {
    sampleText = '未连接';
    sampleTone = 'danger';
  } else if (disconnected) {
    sampleText = `旧快照 · ${formatRelative(sampledAt)}`;
    sampleTone = 'danger';
  } else if (noData && overview.isPending) {
    sampleText = '连接中…';
  } else if (paused) {
    sampleText = `已暂停 · ${formatRelative(sampledAt)}`;
  } else if (overview.isFetching) {
    sampleText = '采样中';
    sampleTone = 'active';
  } else if (missing) {
    sampleText = data?.consistent ? '已连接' : '过渡采样';
    sampleTone = data?.consistent ? 'positive' : 'warn';
  } else if (data) {
    sampleText = data.consistent ? '实时' : '过渡采样';
    sampleTone = data.consistent ? 'positive' : 'warn';
  }

  const showConnectionDot = Boolean(data) && !disconnected && !invalid;

  return (
    <header className="topbar">
      <div className="topbar__primary">
        <Brand />
        <PrimaryNav active={active} />

        <div className="topbar__chrome">
          <div className="chrome-status" aria-live="polite">
            {showConnectionDot ? (
              <span
                className="chrome-connection"
                role="img"
                aria-label="监控服务已连接"
                title="监控服务已连接"
              />
            ) : null}
            {statusText ? (
              <Chip
                tone={statusTone}
                dot
                pulse={!disconnected && !paused && liveness?.status === 'running'}
              >
                {statusText}
              </Chip>
            ) : null}
            {sampleText ? (
              <span
                className={`chrome-status__sample chrome-status__sample--${sampleTone}`}
                title={sampledAt ? formatDateTime(sampledAt) : undefined}
              >
                {sampleText}
              </span>
            ) : null}
          </div>

          <div className="topbar__actions">
            <button
              type="button"
              className="button button--ghost button--icon"
              onClick={togglePaused}
              aria-pressed={paused}
              aria-label={paused ? '继续自动轮询' : '暂停自动轮询'}
              title={paused ? '继续自动轮询' : '暂停自动轮询'}
            >
              {paused ? <Play size={16} /> : <Pause size={16} />}
              <span className="button__label">{paused ? '继续' : '暂停'}</span>
            </button>
            <button
              type="button"
              className="button button--primary button--icon"
              onClick={() => void refreshAll()}
              aria-label="刷新监控数据"
              title="立即刷新当前页面与总览"
            >
              <RefreshCw
                size={16}
                className={overview.isFetching ? 'spin' : undefined}
              />
              <span className="button__label">刷新</span>
            </button>
          </div>
        </div>
      </div>

      <SubNav group={currentGroup} active={active} />
    </header>
  );
}

function StatusBanners(): JSX.Element {
  const { overview, refreshAll } = useMonitor();
  const data = overview.data;
  const disconnected = overview.isError;

  if (!disconnected && (!data || data.issues.length === 0)) {
    return <></>;
  }

  return (
    <div className="banners">
      {disconnected ? (
        <div className="banner banner--danger" role="alert">
          <WifiOff size={18} aria-hidden="true" />
          <div className="banner__body">
            <strong>
              {data ? '监控服务断连 · 旧快照' : '无法连接监控服务'}
            </strong>
            <span>
              {errorMessage(overview.error)}
              {data ? null : ' 请确认 LibView 后端已启动。'}
            </span>
          </div>
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void refreshAll()}
          >
            重新连接
          </button>
        </div>
      ) : null}

      {data && data.issues.length > 0 ? (
        <InlineNotice
          tone="warn"
          title="观测问题"
          icon={<Activity size={17} />}
        >
          <ul className="banner__list">
            {data.issues.map((issue, index) => (
              <li key={`${index}-${issue}`}>{issue}</li>
            ))}
          </ul>
        </InlineNotice>
      ) : null}
    </div>
  );
}

export function AppShell({
  active,
  children,
}: {
  active: PageKey;
  children: ReactNode;
}): JSX.Element {
  return (
    <div className="app-shell">
      <div className="app-frame">
        <Topbar active={active} />
        <main className="app-content" data-workspace={active}>
          <StatusBanners />
          {children}
        </main>
      </div>
    </div>
  );
}
