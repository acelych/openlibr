import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  Cpu,
  Network,
  RefreshCw,
  Route,
  ShieldAlert,
} from 'lucide-react';
import { api } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type { ProcessInfo } from '../api/types';
import { Chip } from '../components/Chip';
import { PageHeader, Panel } from '../components/Panel';
import {
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
  UnavailableState,
} from '../components/States';
import { useMonitor } from '../hooks/useMonitor';
import {
  formatBytes,
  formatClock,
  formatDateTime,
  formatRate,
} from '../lib/format';
import {
  livenessLabel,
  livenessTone,
  networkStatusLabel,
  networkStatusTone,
} from '../lib/status';

interface ProcessRow {
  process: ProcessInfo;
  depth: number;
  orphan: boolean;
}

function flattenProcessTree(processes: ProcessInfo[]): ProcessRow[] {
  const byPid = new Map(processes.map((item) => [item.pid, item]));
  const children = new Map<number, ProcessInfo[]>();
  for (const item of processes) {
    if (item.parentPid === null || !byPid.has(item.parentPid)) {
      continue;
    }
    const list = children.get(item.parentPid) ?? [];
    list.push(item);
    children.set(item.parentPid, list);
  }
  for (const list of children.values()) {
    list.sort((a, b) => a.pid - b.pid);
  }

  const roots = processes
    .filter((item) => item.parentPid === null || !byPid.has(item.parentPid))
    .sort((a, b) => a.pid - b.pid);
  const rows: ProcessRow[] = [];
  const visited = new Set<number>();

  const walk = (item: ProcessInfo, depth: number): void => {
    if (visited.has(item.pid)) {
      return;
    }
    visited.add(item.pid);
    rows.push({
      process: item,
      depth,
      orphan: depth === 0 && item.parentPid !== null,
    });
    for (const child of children.get(item.pid) ?? []) {
      walk(child, depth + 1);
    }
  };

  for (const root of roots) {
    walk(root, 0);
  }
  for (const item of processes) {
    if (!visited.has(item.pid)) {
      walk(item, 0);
    }
  }
  return rows;
}

export function NetworkPage(): JSX.Element {
  const { overview, paused, visible, refreshAll } = useMonitor();
  const missing = overview.data?.configuration === 'missing';
  const networkQuery = useQuery({
    queryKey: queryKeys.network,
    queryFn: ({ signal }) => api.network(signal),
    refetchInterval: !paused && visible ? 5000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: !paused,
    retry: 1,
    enabled: !missing,
  });

  const data = networkQuery.data;
  const rows = data ? flattenProcessTree(data.processes) : [];

  if (missing) {
    return (
      <>
        <PageHeader eyebrow="Runtime network" title="网络与进程" description="等待 OpenLibr 配置与运行记录。" />
        <Panel><EmptyState title="暂无 OpenLibr 进程与连接" message="配置出现后自动开始观测。" /></Panel>
      </>
    );
  }

  return (
    <>
      <PageHeader
        eyebrow="Runtime network"
        title="网络与进程"
        description="只观测已确认的 OpenLibr 进程及其后代、TCP 连接和宿主机网卡计数。连接存在不代表模型 HTTP 成功。"
        actions={
          <button
            type="button"
            className="button button--ghost button--small"
            onClick={() => void networkQuery.refetch()}
          >
            <RefreshCw
              size={14}
              className={networkQuery.isFetching ? 'spin' : undefined}
            />
            刷新网络
          </button>
        }
      />

      {networkQuery.isPending && !data ? (
        <Panel>
          <LoadingState label="正在读取进程、连接与网卡计数…" />
        </Panel>
      ) : null}

      {networkQuery.isError && !data ? (
        <Panel>
          <ErrorState
            title="网络观测不可用"
            error={networkQuery.error}
            onRetry={() => void networkQuery.refetch()}
          />
        </Panel>
      ) : null}

      {data ? (
        <>
          <div className="network-hero">
            <div className="network-hero__identity">
              <div className="eyebrow">Observation</div>
              <div className="network-hero__status">
                <Chip
                  tone={networkStatusTone(data.status)}
                  dot
                  pulse={data.status === 'observed'}
                >
                  {networkStatusLabel(data.status)}
                </Chip>
                <Chip tone={livenessTone(data.liveness.status)}>
                  活性 · {livenessLabel(data.liveness.status)}
                </Chip>
                {data.liveness.lockHeld === true ? (
                  <Chip tone="info">状态锁被持有</Chip>
                ) : data.liveness.lockHeld === false ? (
                  <Chip tone="neutral">状态锁未持有</Chip>
                ) : (
                  <Chip tone="warn">锁状态未知</Chip>
                )}
              </div>
              <p className="network-hero__label">{data.label || '未提供观测标签'}</p>
            </div>
            <div className="network-hero__meta">
              <div>
                <span>采样时间</span>
                <strong className="mono">{formatClock(data.observedAt)}</strong>
              </div>
              <div>
                <span>完整时间</span>
                <strong className="mono">{formatDateTime(data.observedAt)}</strong>
              </div>
              <div>
                <span>活性依据</span>
                <strong>{data.liveness.evidence || '未提供'}</strong>
              </div>
            </div>
          </div>

          {networkQuery.isError ? (
            <InlineNotice tone="warn" title="刷新失败，显示上次网络观测">
              {networkQuery.error.message}
            </InlineNotice>
          ) : null}

          <InlineNotice tone="info" title="观测边界" icon={<ShieldAlert size={17} />}>
            <p>{data.note || '网卡流量是宿主机总计数，不是 OpenLibr 专属流量。'}</p>
            <p>
              网卡可用、TCP 已连接、模型 API 请求成功是三个不同事实。本页不展示模型
              HTTP 健康、延迟或吞吐，因为当前没有可靠请求级埋点。
            </p>
          </InlineNotice>

          {data.status === 'unavailable' ? (
            <UnavailableState
              title="当前无法观测运行时网络"
              message="权限不足、沙箱网络命名空间不可见或平台不支持时，不能把零连接当作健康。"
              issues={data.issues}
            />
          ) : null}

          {data.status !== 'unavailable' && data.issues.length > 0 ? (
            <InlineNotice tone="warn" title="观测提示">
              <ul className="banner__list">
                {data.issues.map((issue, index) => (
                  <li key={`${index}-${issue}`}>{issue}</li>
                ))}
              </ul>
            </InlineNotice>
          ) : null}

          <div className="network-metrics">
            <article className="metric-card">
              <div className="metric-card__eyebrow">
                <Cpu size={14} /> 进程
              </div>
              <div className="metric-card__value mono">{data.processes.length}</div>
              <div className="metric-card__hint">已确认 OpenLibr 进程及后代</div>
            </article>
            <article className="metric-card">
              <div className="metric-card__eyebrow">
                <Route size={14} /> TCP 连接
              </div>
              <div className="metric-card__value mono">{data.connections.length}</div>
              <div className="metric-card__hint">仅观测连接，不推断 provider 健康</div>
            </article>
            <article className="metric-card">
              <div className="metric-card__eyebrow">
                <Network size={14} /> 宿主机网卡
              </div>
              <div className="metric-card__value mono">{data.interfaces.length}</div>
              <div className="metric-card__hint">计数为宿主机总量，速率需两次采样</div>
            </article>
            <article className="metric-card">
              <div className="metric-card__eyebrow">
                <Activity size={14} /> 观测状态
              </div>
              <div className="metric-card__value">
                <Chip tone={networkStatusTone(data.status)}>
                  {networkStatusLabel(data.status)}
                </Chip>
              </div>
              <div className="metric-card__hint">未知或权限不足时明确标注</div>
            </article>
          </div>

          <Panel
            eyebrow="Process tree"
            title="进程树与父子关系"
            actions={<span className="muted">{rows.length} 个进程</span>}
          >
            {rows.length === 0 ? (
              <EmptyState
                title="未发现已确认的 OpenLibr 进程"
                message="当前没有可关联的进程。空闲或无权限均可能产生此结果；这不等于运行健康。"
              />
            ) : (
              <div className="table-wrap">
                <table className="data-table process-table">
                  <thead>
                    <tr>
                      <th>进程</th>
                      <th>PID</th>
                      <th>父 PID</th>
                      <th>状态</th>
                      <th>启动时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.process.pid}>
                        <td>
                          <span
                            className="process-name"
                            style={{ paddingLeft: `${row.depth * 20}px` }}
                          >
                            {row.depth > 0 ? (
                              <span className="process-branch" aria-hidden="true">
                                └
                              </span>
                            ) : null}
                            <strong>{row.process.name || '(未命名)'}</strong>
                            {row.orphan ? (
                              <Chip tone="warn">父进程不在观测范围</Chip>
                            ) : null}
                          </span>
                        </td>
                        <td className="mono">{row.process.pid}</td>
                        <td className="mono">
                          {row.process.parentPid ?? '—'}
                        </td>
                        <td>
                          <span className="mono">{row.process.status}</span>
                        </td>
                        <td className="mono">
                          <span title={formatDateTime(row.process.startedAt)}>
                            {formatDateTime(row.process.startedAt)}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <Panel
            eyebrow="TCP / TCP6"
            title="已观测连接"
            actions={
              <span className="muted">采样于 {formatClock(data.observedAt)}</span>
            }
          >
            {data.connections.length === 0 ? (
              <EmptyState
                title="没有已观测 TCP 连接"
                message="零连接不代表模型 HTTP 健康，也不代表网络正常；只表示本次观测没有关联连接。"
              />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>进程</th>
                      <th>PID</th>
                      <th>本地地址</th>
                      <th>远端地址</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.connections.map((connection, index) => (
                      <tr key={`${connection.pid}-${connection.local}-${connection.remote}-${index}`}>
                        <td>{connection.process || '—'}</td>
                        <td className="mono">{connection.pid}</td>
                        <td className="mono break-all">{connection.local}</td>
                        <td className="mono break-all">{connection.remote}</td>
                        <td>
                          <code className="mono">{connection.state}</code>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <Panel
            eyebrow="Host interfaces"
            title="宿主机网卡与采样速率"
            actions={<span className="muted">总量为宿主机计数，不是 OpenLibr 专属</span>}
          >
            {data.interfaces.length === 0 ? (
              <UnavailableState
                title="没有可展示的网卡计数"
                message="网卡不可见或平台不支持。不能把空列表当作网络健康。"
              />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>网卡</th>
                      <th>状态</th>
                      <th>RX 总量</th>
                      <th>TX 总量</th>
                      <th>RX 速率</th>
                      <th>TX 速率</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.interfaces.map((item) => (
                      <tr key={item.name}>
                        <td>
                          <strong className="mono">{item.name}</strong>
                        </td>
                        <td>
                          <span className="mono">{item.state}</span>
                        </td>
                        <td className="mono">{formatBytes(item.rxBytes)}</td>
                        <td className="mono">{formatBytes(item.txBytes)}</td>
                        <td className="mono">
                          {item.rxRate === null
                            ? '待采样'
                            : formatRate(item.rxRate)}
                        </td>
                        <td className="mono">
                          {item.txRate === null
                            ? '待采样'
                            : formatRate(item.txRate)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <p className="page-footnote">
            LibView 不读取凭据、不抓取请求 payload，也不会因为 TCP 存在而宣称模型
            API 正常。{paused ? ' 自动轮询已暂停，可手动刷新。' : ''}
          </p>
        </>
      ) : null}

      {!data && !networkQuery.isPending && !networkQuery.isError ? (
        <Panel>
          <EmptyState
            title="暂无网络观测"
            message="等待第一个采样样本；空数据不会被当作零连接或健康。"
          />
        </Panel>
      ) : null}

      {networkQuery.isError && !data ? (
        <p className="muted">
          <button
            type="button"
            className="link-button"
            onClick={() => void refreshAll()}
          >
            刷新总览与当前页面
          </button>
        </p>
      ) : null}
    </>
  );
}
