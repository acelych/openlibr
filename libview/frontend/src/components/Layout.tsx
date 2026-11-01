import {
  Activity,
  GitBranch,
  GitCompareArrows,
  LayoutDashboard,
  Network,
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
import {
  baseName,
  formatClock,
  formatDateTime,
  formatRelative,
} from '../lib/format';
import { livenessLabel, livenessTone } from '../lib/status';
import { Chip } from './Chip';
import { InlineNotice } from './States';

interface NavItem {
  key: PageKey;
  label: string;
  hint: string;
  href: string;
  icon: LucideIcon;
}

const navItems: NavItem[] = [
  {
    key: 'overview',
    label: '总览',
    hint: '活性与状态',
    href: '#/overview',
    icon: LayoutDashboard,
  },
  {
    key: 'changes',
    label: '修改',
    hint: '差异与基线',
    href: '#/changes',
    icon: GitCompareArrows,
  },
  {
    key: 'knowledge',
    label: '知识网络',
    hint: '标签与经验',
    href: '#/knowledge',
    icon: Network,
  },
  {
    key: 'git',
    label: 'Git 历史',
    hint: '提交与补丁',
    href: '#/git',
    icon: GitBranch,
  },
  {
    key: 'network',
    label: '网络与进程',
    hint: 'TCP 与网卡',
    href: '#/network',
    icon: Activity,
  },
  {
    key: 'settings',
    label: '设置与管理',
    hint: '配置与知识库',
    href: '#/settings',
    icon: Settings,
  },
];

const pageLabels: Record<PageKey, string> = {
  overview: '总览',
  changes: '修改',
  knowledge: '知识网络',
  git: 'Git 历史',
  network: '网络与进程',
  settings: '设置与管理',
};

function Brand(): JSX.Element {
  return (
    <a className="brand" href="#/overview" aria-label="LibView 总览">
      <span className="brand__mark" aria-hidden="true">
        LV
      </span>
      <span className="brand__text">
        <strong>LibView</strong>
        <small>OpenLibr 监控与管理</small>
      </span>
    </a>
  );
}

function Sidebar({ active }: { active: PageKey }): JSX.Element {
  const { overview } = useMonitor();
  const source = overview.data?.source;

  return (
    <aside className="sidebar">
      <Brand />
      <nav className="nav" aria-label="主导航">
        {navItems.map((item) => {
          const Icon = item.icon;
          const selected = item.key === active;
          return (
            <a
              key={item.key}
              href={item.href}
              className={`nav__item ${selected ? 'nav__item--active' : ''}`.trim()}
              aria-current={selected ? 'page' : undefined}
            >
              <Icon size={18} aria-hidden="true" />
              <span className="nav__text">
                <span className="nav__label">{item.label}</span>
                <span className="nav__hint">{item.hint}</span>
              </span>
            </a>
          );
        })}
      </nav>
      <div className="sidebar__foot">
        <div className="sidebar__source">
          <span className="sidebar__source-label">配置</span>
          <code className="mono" title={source?.config ?? undefined}>
            {source?.config ? baseName(source.config) : '尚未读取'}
          </code>
        </div>
        <div className="sidebar__source">
          <span className="sidebar__source-label">知识库</span>
          <code className="mono" title={source?.library ?? undefined}>
            {source?.library ? baseName(source.library) : '尚未读取'}
          </code>
        </div>
        <p className="sidebar__note">
          观测默认只读 · 设置页显式管理配置与知识库
        </p>
      </div>
    </aside>
  );
}

function Topbar({ active }: { active: PageKey }): JSX.Element {
  const {
    overview,
    paused,
    inFlight,
    sampleIntervalMs,
    togglePaused,
    refreshAll,
  } = useMonitor();
  const data = overview.data;
  const disconnected = overview.isError;
  const noData = !data;
  const liveness = data?.liveness;

  let sampleTone: 'positive' | 'active' | 'danger' | 'warn' | 'neutral' | 'info' =
    'neutral';
  let sampleText = '尚未采样';
  if (disconnected && noData) {
    sampleTone = 'danger';
    sampleText = '服务未连接';
  } else if (disconnected) {
    sampleTone = 'danger';
    sampleText = '采样中断 · 旧数据';
  } else if (noData && overview.isPending) {
    sampleTone = 'info';
    sampleText = '连接监控服务…';
  } else if (paused) {
    sampleTone = 'neutral';
    sampleText = '轮询已暂停';
  } else if (overview.isFetching) {
    sampleTone = 'active';
    sampleText = '采样中';
  } else if (data?.configuration === 'missing') {
    sampleTone = 'neutral';
    sampleText = '暂无数据';
  } else if (data) {
    sampleTone = data.consistent ? 'positive' : 'warn';
    sampleText = data.consistent
      ? inFlight
        ? '实时采样 · 2s'
        : '实时采样'
      : '过渡采样';
  }

  const sampledAt = data?.observedAt;
  const intervalText = sampleIntervalMs
    ? `${Math.round(sampleIntervalMs / 1000)}s 周期`
    : paused
      ? '暂停轮询'
      : '后台不轮询';

  return (
    <header className="topbar">
      <div className="topbar__left">
        <span className="topbar__section">{pageLabels[active]}</span>
        <span className="topbar__config mono" title={data?.source.config ?? undefined}>
          {data?.source.config ? baseName(data.source.config) : '未配置'}
        </span>
      </div>

      <div className="topbar__right">
        <div className="topbar__status" aria-live="polite">
          <Chip
            tone={data?.configuration === 'missing' ? 'neutral' : liveness ? livenessTone(liveness.status) : 'neutral'}
            dot
            pulse={!disconnected && liveness?.status === 'running'}
          >
            {data?.configuration === 'missing' ? '暂无 OpenLibr 数据' : (
              <>{disconnected ? '上次活性' : paused ? '最近活性' : '当前活性'} ·{' '}
                {liveness ? livenessLabel(liveness.status) : '未知'}</>
            )}
          </Chip>
          <Chip tone={sampleTone}>{sampleText}</Chip>
        </div>

        <div className="topbar__sample" title={formatDateTime(sampledAt)}>
          {sampledAt ? (
            <>
              <span className="mono">{formatClock(sampledAt)}</span>
              <span>{formatRelative(sampledAt)}</span>
            </>
          ) : (
            <span>尚无采样时间</span>
          )}
          <span className="topbar__interval">{intervalText}</span>
        </div>

        <div className="topbar__actions">
          <button
            type="button"
            className="button button--ghost button--icon"
            onClick={togglePaused}
            aria-pressed={paused}
            title={paused ? '继续自动轮询' : '暂停自动轮询'}
          >
            {paused ? <Play size={16} /> : <Pause size={16} />}
            <span className="button__label">{paused ? '继续' : '暂停'}</span>
          </button>
          <button
            type="button"
            className="button button--primary button--icon"
            onClick={() => void refreshAll()}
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
    </header>
  );
}

function StatusBanners(): JSX.Element {
  const { overview, paused, refreshAll } = useMonitor();
  const data = overview.data;
  const disconnected = overview.isError;

  return (
    <div className="banners">
      {disconnected ? (
        <div className="banner banner--danger" role="alert">
          <WifiOff size={18} aria-hidden="true" />
          <div className="banner__body">
            <strong>
              {data ? 'LibView 监控服务断连' : '无法连接 LibView 监控服务'}
            </strong>
            <span>
              {errorMessage(overview.error)}
              {data
                ? ` 页面保留 ${formatDateTime(data.observedAt)} 的旧快照，已标记为过期，不再视为实时。`
                : ' 请确认 LibView 后端已在 127.0.0.1:8765 启动。'}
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
          title="观测提示"
          icon={<Activity size={17} />}
        >
          <ul className="banner__list">
            {data.issues.map((issue, index) => (
              <li key={`${index}-${issue}`}>{issue}</li>
            ))}
          </ul>
        </InlineNotice>
      ) : null}

      {data && data.consistent === false && data.configuration !== 'invalid' ? (
        <InlineNotice tone="warn" title="采样过渡">
          数据来源在本次采样期间发生变化。界面显示最近确认快照，等待下一次采样。
        </InlineNotice>
      ) : null}

      {data?.configuration === 'missing' ? (
        <InlineNotice tone="neutral" title="暂无 OpenLibr 数据">
          当前没有 OpenLibr 配置或运行记录。配置出现后会自动开始观测，无需重启 LibView。
        </InlineNotice>
      ) : null}

      {paused ? (
        <InlineNotice tone="neutral" title="已暂停自动采样">
          当前显示暂停前的快照。可点击顶部“刷新”手动取数，或“继续”恢复轮询。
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
      <Sidebar active={active} />
      <div className="app-frame">
        <Topbar active={active} />
        <main className="app-content">
          <StatusBanners />
          {children}
        </main>
      </div>
    </div>
  );
}
