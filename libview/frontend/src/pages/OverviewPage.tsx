import { useQuery } from '@tanstack/react-query';
import {
  ArrowLeft,
  CheckCircle2,
  History,
  ListChecks,
  RefreshCw,
  Timer,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type {
  JsonValue,
  LivenessStatus,
  Run,
  Stage,
} from '../api/types';
import { Chip } from '../components/Chip';
import { EventTimeline } from '../components/EventTimeline';
import { IdValue } from '../components/IdValue';
import { PageHeader, Panel } from '../components/Panel';
import { Pagination } from '../components/Pagination';
import { StageGraph } from '../components/StageGraph';
import {
  EmptyState,
  ErrorState,
  InlineNotice,
  LoadingState,
} from '../components/States';
import { computeElapsed } from '../lib/elapsed';
import { useMonitor } from '../hooks/useMonitor';
import {
  formatClock,
  formatDateTime,
  formatDuration,
  formatFieldValue,
  shortId,
} from '../lib/format';
import {
  actionLabel,
  isInlineOperation,
  isRunInFlight,
  livenessLabel,
  operationLabel,
  runStatusLabel,
  runStatusTone,
  stageStatusLabel,
  stageTone,
} from '../lib/status';

const runListLimit = 8;

const progressLabels: Record<string, string> = {
  examined: '已查',
  checked: '已查',
  processed: '已处理',
  pending: '待查',
  marked: '已标记',
  markedCount: '标记数',
  markedTagCount: '已标记标签数',
  pendingFactCount: '待查事实数',
  checkedFactCount: '已查事实数',
  scopeIteration: '已消费质疑数',
  total: '总数',
  done: '完成',
  remaining: '剩余',
  queue: '队列',
  queued: '入队',
  current: '当前',
  batch: '批次',
  items: '条目',
  facts: '事实',
  derived: '派生',
  tags: '标签',
};

export function progressLabel(key: string): string {
  return progressLabels[key] ?? key.replaceAll('_', ' ');
}

function compactValue(value: JsonValue): string {
  if (value === null) {
    return '—';
  }
  if (typeof value === 'string') {
    return value || '（空）';
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return '（空）';
    }
    return value.map((item) => compactValue(item)).join(' / ');
  }
  return formatFieldValue(value);
}

function ProgressGrid({
  progress,
}: {
  progress: { [key: string]: JsonValue };
}): JSX.Element {
  const entries = Object.entries(progress);
  if (entries.length === 0) {
    return <p className="muted">该运行未发布进度字段。</p>;
  }
  return (
    <div className="progress-grid">
      {entries.map(([key, value]) => (
        <div className="progress-grid__item" key={key}>
          <span>{progressLabel(key)}</span>
          <strong className="mono">{compactValue(value)}</strong>
        </div>
      ))}
    </div>
  );
}

function timerStateText(run: Run, livenessStatus: LivenessStatus): string {
  if (run.historical) {
    return '历史运行，不继续计时';
  }
  if (livenessStatus === 'stopped') {
    return '已停止，使用最后确认耗时';
  }
  if (livenessStatus === 'unknown') {
    return '活性未知，使用最后确认耗时';
  }
  if (isRunInFlight(run.status)) {
    return '运行中持续计时';
  }
  return '已结束，使用最后确认耗时';
}

export function TimeTriple({
  run,
  livenessStatus,
  observedAt,
}: {
  run: Run;
  livenessStatus: LivenessStatus;
  observedAt: string | null | undefined;
}): JSX.Element {
  const current = run.current;
  const durations = computeElapsed(run, livenessStatus, observedAt);
  const rows: {
    label: string;
    value: string | null | undefined;
    duration: number | null;
  }[] = [
    { label: '状态进入', value: current?.stateEnteredAt, duration: durations.state },
    { label: 'action 开始', value: current?.actionStartedAt, duration: durations.action },
    { label: '对象开始', value: current?.itemStartedAt, duration: durations.item },
  ];
  return (
    <div className="time-list">
      {rows.map((row) => (
        <div className="time-list__row" key={row.label}>
          <span className="time-list__label">{row.label}</span>
          <span className="time-list__value mono" title={formatDateTime(row.value)}>
            {formatClock(row.value)}
          </span>
          <span className="time-list__relative">
            {row.duration === null
              ? '耗时未知'
              : `已持续 ${formatDuration(row.duration)}`}
          </span>
        </div>
      ))}
      <div className="time-list__row">
        <span className="time-list__label">计时</span>
        <span className="time-list__value">{timerStateText(run, livenessStatus)}</span>
        <span className="time-list__relative">
          {current?.complete === true
            ? 'current 已完成'
            : current?.complete === false
              ? 'current 未完成'
              : '完成状态未知'}
        </span>
      </div>
    </div>
  );
}

function RunObservation({
  run,
  livenessStatus,
  observedAt,
}: {
  run: Run | null;
  livenessStatus: LivenessStatus;
  observedAt: string | null | undefined;
}): JSX.Element {
  if (!run) {
    return (
      <EmptyState
        title="暂无当前运行"
        message="state.json 可能已清理，或 OpenLibr 尚未启动新一轮工作。当前活性以顶部判定为准。"
      />
    );
  }

  const current = run.current;
  return (
    <div className="run-observation">
      <div className="run-observation__hero">
        <div>
          <div className="eyebrow">记录的执行状态</div>
          <div className="run-observation__status">
            <Chip tone={runStatusTone(run.status)} dot pulse={
              livenessStatus === 'running' && !run.historical && isRunInFlight(run.status)
            }>
              {runStatusLabel(run.status)}
            </Chip>
            {run.checkpointPresent ? (
              <Chip tone="info">checkpoint 保留</Chip>
            ) : null}
          </div>
        </div>
        <div className="run-observation__operation">
          <span>{operationLabel(run.operation)}</span>
          <IdValue value={run.runId} short />
        </div>
      </div>

      <div className="meta-grid">
        <div className="meta-cell">
          <span>activity</span>
          <strong className="mono">{run.activity ?? '—'}</strong>
        </div>
        <div className="meta-cell">
          <span>action</span>
          <strong className="mono">{run.action ?? '—'}</strong>
        </div>
        <div className="meta-cell">
          <span>处理阶段</span>
          <strong className="mono">{current?.processingStage ?? '—'}</strong>
        </div>
        <div className="meta-cell">
          <span>runtime</span>
          <strong className="mono">{current?.runtimeStatus ?? '—'}</strong>
        </div>
      </div>

      <div className="id-block">
        <IdValue label="itemId" value={current?.itemId ?? null} />
        <IdValue label="invocationId" value={current?.invocationId ?? null} />
      </div>

      <TimeTriple
        run={run}
        livenessStatus={livenessStatus}
        observedAt={observedAt}
      />

      <div className="run-observation__sub">
        <span>开始 {formatDateTime(run.startedAt)}</span>
        <span>更新 {formatDateTime(run.updatedAt)}</span>
        <span>结束 {formatDateTime(run.endedAt)}</span>
      </div>

      <div className="run-observation__section">
        <div className="section-label">
          <ListChecks size={15} />
          进度
        </div>
        <ProgressGrid progress={run.progress} />
      </div>
    </div>
  );
}

function InvocationCard({
  run,
  livenessStatus,
  observedAt,
}: {
  run: Run | null;
  livenessStatus: LivenessStatus;
  observedAt: string | null | undefined;
}): JSX.Element {
  if (!run) {
    return (
      <EmptyState
        title="没有可展示的调用"
        message="当前没有运行记录，无法展示 ask / chat 调用信息。"
      />
    );
  }
  const inline = isInlineOperation(run.operation);
  const durations = computeElapsed(run, livenessStatus, observedAt);
  return (
    <div className="invocation-card">
      <div className="invocation-card__head">
        <Chip tone={runStatusTone(run.status)}>{runStatusLabel(run.status)}</Chip>
        <Chip tone="info">{operationLabel(run.operation)}</Chip>
      </div>
      <p className="invocation-card__copy">
        {inline
          ? '该入口不经过五状态工作流，因此没有阶段节点。下面展示运行与调用观测，不伪造知识更新阶段。'
          : '后端没有返回五状态阶段，也未提供可靠 operation。这里只展示已发布的运行观测，不推断具体入口。'}
      </p>
      <div className="meta-grid">
        <div className="meta-cell">
          <span>activity</span>
          <strong className="mono">{run.activity ?? '—'}</strong>
        </div>
        <div className="meta-cell">
          <span>action</span>
          <strong className="mono">{run.action ?? '—'}</strong>
        </div>
        <div className="meta-cell">
          <span>startedAt</span>
          <strong className="mono">{formatDateTime(run.startedAt)}</strong>
        </div>
        <div className="meta-cell">
          <span>endedAt</span>
          <strong className="mono">{formatDateTime(run.endedAt)}</strong>
        </div>
      </div>
      <div className="id-block">
        <IdValue label="itemId" value={run.current?.itemId ?? null} />
        <IdValue label="invocationId" value={run.current?.invocationId ?? null} />
      </div>
      <div className="run-observation__section">
        <div className="section-label">
          <Timer size={15} />
          进度与 elapsed
        </div>
        <ProgressGrid progress={run.progress} />
        <div className="progress-grid">
          <div className="progress-grid__item">
            <span>状态耗时</span>
            <strong className="mono">{formatDuration(durations.state)}</strong>
          </div>
          <div className="progress-grid__item">
            <span>action 耗时</span>
            <strong className="mono">{formatDuration(durations.action)}</strong>
          </div>
          <div className="progress-grid__item">
            <span>对象耗时</span>
            <strong className="mono">{formatDuration(durations.item)}</strong>
          </div>
        </div>
        <p className="muted">{timerStateText(run, livenessStatus)}</p>
      </div>
    </div>
  );
}

function StageDetail({
  stage,
  run,
  events,
}: {
  stage: Stage | null;
  run: Run | null;
  events: import('../api/types').EventItem[];
}): JSX.Element {
  if (!stage) {
    return (
      <EmptyState
        title="选择一个状态节点"
        message="点击左侧状态图节点，查看该阶段的 action、时间和已消费任务事件。"
      />
    );
  }

  const matchedEvents = events.filter(
    (event) =>
      event.activity === stage.id ||
      (event.action !== null && stage.actions.includes(event.action)),
  );

  return (
    <div className="stage-detail">
      <div className="stage-detail__head">
        <div>
          <div className="eyebrow">阶段 {stage.id}</div>
          <h3>{stage.label}</h3>
        </div>
        <Chip tone={stageTone(stage.status)} dot pulse={stage.status === 'active'}>
          {stageStatusLabel(stage.status)}
        </Chip>
      </div>
      <p className="stage-detail__description">{stage.description || '无阶段说明。'}</p>

      <div className="stage-detail__actions">
        <span className="section-label">actions</span>
        <div className="chip-row">
          {stage.actions.length > 0 ? (
            stage.actions.map((action) => (
              <code className="field-chip mono" key={action} title={action}>
                {actionLabel(action)}
              </code>
            ))
          ) : (
            <span className="muted">未提供 action</span>
          )}
        </div>
      </div>

      <div className="time-list">
        <div className="time-list__row">
          <span className="time-list__label">进入</span>
          <span className="time-list__value mono">{formatClock(stage.enteredAt)}</span>
          <span className="time-list__relative">{formatDateTime(stage.enteredAt)}</span>
        </div>
        <div className="time-list__row">
          <span className="time-list__label">结束</span>
          <span className="time-list__value mono">{formatClock(stage.endedAt)}</span>
          <span className="time-list__relative">{formatDateTime(stage.endedAt)}</span>
        </div>
      </div>

      {stage.status === 'active' && run?.current ? (
        <div className="stage-detail__current">
          <span className="section-label">当前对象</span>
          <div className="id-block">
            <IdValue label="itemId" value={run.current.itemId ?? null} />
            <IdValue
              label="invocationId"
              value={run.current.invocationId ?? null}
            />
          </div>
        </div>
      ) : null}

      <div className="stage-detail__events">
        <div className="section-label">
          已消费任务事件 · {matchedEvents.length}
        </div>
        {matchedEvents.length > 0 ? (
          <EventTimeline
            events={matchedEvents.slice(0, 6)}
            emptyTitle="暂无阶段事件"
            emptyMessage="日志中没有与该阶段匹配的事件。"
          />
        ) : (
          <p className="muted">日志中没有与该阶段 activity／action 匹配的事件。</p>
        )}
      </div>
    </div>
  );
}

function RunHistory({
  currentRunId,
  selectedRunId,
  onSelect,
}: {
  currentRunId: string | null;
  selectedRunId: string | null;
  onSelect: (runId: string | null) => void;
}): JSX.Element {
  const { paused, visible, inFlight } = useMonitor();
  const [offset, setOffset] = useState(0);
  const runsQuery = useQuery({
    queryKey: queryKeys.runs(offset, runListLimit),
    queryFn: ({ signal }) => api.runs({ offset, limit: runListLimit }, signal),
    refetchInterval:
      !paused && visible && inFlight && offset === 0 ? 5000 : false,
    refetchOnWindowFocus: !paused,
    retry: 1,
  });

  const data = runsQuery.data;

  return (
    <Panel
      title="最近运行"
      eyebrow="GET /api/runs"
      actions={
        <button
          type="button"
          className="button button--ghost button--small"
          onClick={() => void runsQuery.refetch()}
        >
          <RefreshCw size={14} className={runsQuery.isFetching ? 'spin' : undefined} />
          刷新列表
        </button>
      }
    >
      {runsQuery.isPending && !data ? (
        <LoadingState label="正在读取运行列表…" compact />
      ) : null}
      {runsQuery.isError && !data ? (
        <ErrorState
          title="运行列表不可用"
          error={runsQuery.error}
          onRetry={() => void runsQuery.refetch()}
          compact
        />
      ) : null}
      {data ? (
        <>
          {runsQuery.isError ? (
            <InlineNotice tone="warn" title="运行列表刷新失败，保留上次结果">
              {String(runsQuery.error?.message ?? '未知错误')}
            </InlineNotice>
          ) : null}
          {data.items.length === 0 ? (
            <EmptyState
              title="没有运行记录"
              message="日志目录尚无可用运行。历史资料缺失时不会推测 operation 或结果。"
            />
          ) : (
            <div className="run-list">
              {data.items.map((run) => {
                const isCurrent = run.runId === currentRunId;
                const selected = selectedRunId
                  ? run.runId === selectedRunId
                  : isCurrent;
                return (
                  <button
                    type="button"
                    key={run.runId}
                    className={`run-list__item ${selected ? 'run-list__item--selected' : ''}`.trim()}
                    onClick={() => onSelect(isCurrent ? null : run.runId)}
                    aria-pressed={selected}
                  >
                    <span className="run-list__main">
                      <span className="run-list__title">
                        {operationLabel(run.operation)}
                        {isCurrent ? <Chip tone="active" dot>当前</Chip> : null}
                        {run.historical ? <Chip tone="neutral">历史</Chip> : null}
                      </span>
                      <span className="run-list__meta">
                        <code className="mono">{shortId(run.runId)}</code>
                        <span>{formatDateTime(run.startedAt)}</span>
                      </span>
                    </span>
                    <Chip tone={runStatusTone(run.status)}>
                      {runStatusLabel(run.status)}
                    </Chip>
                  </button>
                );
              })}
            </div>
          )}
          <Pagination
            offset={data.offset}
            limit={data.limit}
            total={data.total}
            onChange={setOffset}
            disabled={runsQuery.isFetching}
          />
        </>
      ) : null}
    </Panel>
  );
}

export function OverviewPage(): JSX.Element {
  const {
    overview,
    paused,
    refreshAll,
    sampleIntervalMs,
  } = useMonitor();
  const [selectedStageId, setSelectedStageId] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const data = overview.data;
  const usingDetail = Boolean(
    selectedRunId && selectedRunId !== data?.run?.runId,
  );
  const detailQuery = useQuery({
    queryKey: queryKeys.run(selectedRunId ?? 'none'),
    queryFn: ({ signal }) => api.run(selectedRunId ?? '', signal),
    enabled: usingDetail,
    refetchOnWindowFocus: !paused,
    retry: 1,
  });

  const displayRun = usingDetail
    ? (detailQuery.data?.run ?? null)
    : (data?.run ?? null);
  const displayStages = usingDetail
    ? (detailQuery.data?.stages ?? [])
    : (data?.stages ?? []);
  const displayEvents = usingDetail
    ? (detailQuery.data?.events ?? [])
    : (data?.events ?? []);
  const historicalView = usingDetail || displayRun?.historical === true;
  const detailPending = usingDetail && detailQuery.isPending;
  const detailFailed = usingDetail && detailQuery.isError && !detailQuery.data;
  const runForDisplay = detailPending || detailFailed ? null : displayRun;
  const stagesForDisplay = detailPending || detailFailed ? [] : displayStages;
  const eventsForDisplay = detailPending || detailFailed ? [] : displayEvents;

  useEffect(() => {
    if (stagesForDisplay.length === 0) {
      setSelectedStageId(null);
      return;
    }
    if (!stagesForDisplay.some((stage) => stage.id === selectedStageId)) {
      const active = stagesForDisplay.find((stage) => stage.status === 'active');
      setSelectedStageId(active?.id ?? stagesForDisplay[0]?.id ?? null);
    }
  }, [stagesForDisplay, selectedStageId]);

  if (!data && overview.isPending) {
    return (
      <>
        <PageHeader
          eyebrow="Live overview"
          title="总览"
          description="正在建立与 LibView 监控服务的连接。"
        />
        <Panel>
          <LoadingState label="正在读取 OpenLibr 状态、知识计数与活性证据…" />
        </Panel>
      </>
    );
  }

  if (!data && overview.isError) {
    return (
      <>
        <PageHeader
          eyebrow="Live overview"
          title="总览"
          description="LibView 监控服务当前不可达。"
        />
        <Panel>
          <ErrorState
            title="无法读取总览"
            error={overview.error}
            onRetry={() => void refreshAll()}
          />
        </Panel>
      </>
    );
  }

  if (!data) {
    return (
      <Panel>
        <EmptyState title="暂无观测数据" message="等待监控服务返回第一个样本。" />
      </Panel>
    );
  }

  const selectedStage =
    stagesForDisplay.find((stage) => stage.id === selectedStageId) ?? null;
  const runStatus = runForDisplay?.status ?? null;

  const refreshDisplay = (): void => {
    if (usingDetail) {
      void detailQuery.refetch();
    } else {
      void refreshAll();
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Live overview"
        title="运行总览"
        description={
          <>
            当前活性 <strong>{livenessLabel(data.liveness.status)}</strong>
            {data.liveness.pid ? (
              <>
                {' '}
                · pid <code className="mono">{data.liveness.pid}</code>
              </>
            ) : null}
            {' '}
            · {data.liveness.evidence}
            {sampleIntervalMs ? ` · 采样周期 ${sampleIntervalMs / 1000}s` : ' · 轮询暂停'}
            {paused ? '（暂停中）' : ''}
          </>
        }
        actions={
          <div className="header-controls">
            {historicalView ? (
              <Chip tone="warn" dot>
                历史运行 · 不覆盖顶部当前活性
              </Chip>
            ) : null}
            <label className="select-control">
              <span>查看运行</span>
              <select
                value={selectedRunId ?? ''}
                onChange={(event) => {
                  const value = event.target.value;
                  setSelectedRunId(value === '' ? null : value);
                }}
              >
                <option value="">当前活动运行</option>
                {detailQuery.data && usingDetail ? (
                  <option value={detailQuery.data.run.runId}>
                    {shortId(detailQuery.data.run.runId)} ·{' '}
                    {runStatusLabel(detailQuery.data.run.status)}
                  </option>
                ) : null}
              </select>
            </label>
            <button
              type="button"
              className="button button--ghost button--small"
              onClick={refreshDisplay}
            >
              <RefreshCw
                size={14}
                className={
                  usingDetail ? (detailQuery.isFetching ? 'spin' : undefined) : undefined
                }
              />
              刷新{usingDetail ? '此运行' : '总览'}
            </button>
            {usingDetail ? (
              <button
                type="button"
                className="button button--ghost button--small"
                onClick={() => setSelectedRunId(null)}
              >
                <ArrowLeft size={14} />
                返回当前
              </button>
            ) : null}
          </div>
        }
      />

      {runForDisplay?.reason ? (
        <InlineNotice
          tone={runStatus === 'failed' ? 'danger' : 'warn'}
          title="运行结束原因"
        >
          {formatFieldValue(runForDisplay.reason)}
        </InlineNotice>
      ) : null}

      {detailQuery.isError ? (
        <InlineNotice tone="danger" title="运行详情加载失败">
          {detailQuery.error.message}
        </InlineNotice>
      ) : null}

      <div className="metric-grid">
        <article className="metric-card">
          <div className="metric-card__eyebrow">
            <span>运行</span>
            {historicalView ? <Chip tone="warn">历史</Chip> : null}
          </div>
          <div className="metric-card__value">
            <Chip
              tone={runStatusTone(runStatus)}
              dot
              pulse={!historicalView && data.liveness.status === 'running' && isRunInFlight(runStatus)}
            >
              {runStatusLabel(runStatus)}
            </Chip>
          </div>
          <div className="metric-card__detail">
            <span>{operationLabel(runForDisplay?.operation)}</span>
            <code className="mono">{shortId(runForDisplay?.runId)}</code>
          </div>
          <div className="metric-card__hint">
            action · <code className="mono">{runForDisplay?.action ?? '—'}</code>
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-card__eyebrow">知识快照</div>
          {data.counts ? (
            <div className="metric-triple">
              <div>
                <strong className="mono">{data.counts.facts}</strong>
                <span>事实</span>
              </div>
              <div>
                <strong className="mono">{data.counts.derived}</strong>
                <span>派生</span>
              </div>
              <div>
                <strong className="mono">{data.counts.tags}</strong>
                <span>标签</span>
              </div>
            </div>
          ) : (
            <div className="metric-card__value muted">—</div>
          )}
          <div className="metric-card__hint">
            {data.counts ? '来自同一解析快照' : '当前没有可用知识快照'}
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-card__eyebrow">当前变更计数</div>
          {data.changes ? (
            <div className="metric-triple metric-triple--changes">
              <div>
                <strong className="mono">{data.changes.added}</strong>
                <span>新增</span>
              </div>
              <div>
                <strong className="mono">{data.changes.updated}</strong>
                <span>更新</span>
              </div>
              <div>
                <strong className="mono">{data.changes.deleted}</strong>
                <span>删除</span>
              </div>
            </div>
          ) : (
            <div className="metric-card__value muted">—</div>
          )}
          <div className="metric-card__hint">
            {data.changes ? '完整差异请前往“修改”页' : '无本轮基线，不伪装为全部新增'}
          </div>
        </article>

        <article className="metric-card">
          <div className="metric-card__eyebrow">知识库 Git</div>
          <div className="metric-card__value metric-card__value--git">
            {data.git.available ? (
              <>
                <code className="mono">{shortId(data.git.head, 12)}</code>
                {data.git.dirty === true ? (
                  <Chip tone="warn">工作区有改动</Chip>
                ) : data.git.dirty === false ? (
                  <Chip tone="positive">工作区干净</Chip>
                ) : (
                  <Chip tone="neutral">dirty 未知</Chip>
                )}
              </>
            ) : (
              <Chip tone={data.git.error ? 'warn' : 'neutral'}>
                {data.git.error ? 'Git 不可用' : '暂无 Git 历史'}
              </Chip>
            )}
          </div>
          <div className="metric-card__hint">
            {data.git.available ? (
              <>
                分支 <code className="mono">{data.git.branch ?? '—'}</code>
              </>
            ) : (
              data.git.error ?? '知识库没有可读取的 Git 历史'
            )}
          </div>
        </article>
      </div>

      <div className="overview-grid">
        <Panel
          className="stage-panel"
          eyebrow="Workflow state machine"
          title="业务状态图"
          actions={
            <div className="legend">
              <Chip tone="positive">已完成</Chip>
              <Chip tone="active" dot pulse>
                当前活跃
              </Chip>
              <Chip tone="danger">停止位置</Chip>
              <Chip tone="neutral">未到达</Chip>
            </div>
          }
        >
          {detailPending ? (
            <LoadingState label="正在读取所选运行的阶段与事件…" />
          ) : detailFailed ? (
            <ErrorState
              title="所选运行详情加载失败"
              error={detailQuery.error}
              onRetry={() => void detailQuery.refetch()}
            />
          ) : stagesForDisplay.length === 0 ? (
            <InvocationCard
              run={runForDisplay}
              livenessStatus={data.liveness.status}
              observedAt={data.observedAt}
            />
          ) : (
            <>
              <StageGraph
                stages={stagesForDisplay}
                selectedId={selectedStageId}
                onSelect={setSelectedStageId}
              />
              <div className="stage-graph__hint">
                <CheckCircle2 size={14} />
                节点完成状态来自已发布日志证据，不按顺序猜测。
              </div>
            </>
          )}
        </Panel>

        <div className="overview-side">
          <Panel
            title={historicalView ? '历史运行观测' : '当前运行观测'}
            eyebrow={historicalView ? 'Selected run' : 'Current run'}
            actions={
              historicalView ? <Chip tone="warn">历史</Chip> : null
            }
          >
            {detailPending ? (
              <LoadingState label="读取运行详情…" compact />
            ) : detailFailed ? (
              <ErrorState
                title="运行详情不可用"
                error={detailQuery.error}
                onRetry={() => void detailQuery.refetch()}
                compact
              />
            ) : (
              <RunObservation
                run={runForDisplay}
                livenessStatus={data.liveness.status}
                observedAt={data.observedAt}
              />
            )}
          </Panel>

          <Panel
            title="阶段详情"
            eyebrow="Selected stage"
            actions={<History size={15} aria-hidden="true" />}
          >
            <StageDetail
              stage={selectedStage}
              run={runForDisplay}
              events={eventsForDisplay}
            />
          </Panel>
        </div>
      </div>

      <Panel
        className="timeline-panel"
        eyebrow={historicalView ? 'Historical events' : 'Live events'}
        title={historicalView ? '历史运行事件' : '实时事件'}
        actions={
          <span className="muted mono">
            {eventsForDisplay.length} 条 · 最近优先
          </span>
        }
      >
        {detailPending ? (
          <LoadingState label="读取事件…" compact />
        ) : (
          <EventTimeline
            events={eventsForDisplay}
            emptyTitle="暂无运行事件"
            emptyMessage="当前快照没有可展示的事件记录。"
          />
        )}
      </Panel>

      <RunHistory
        currentRunId={data.run?.runId ?? null}
        selectedRunId={selectedRunId}
        onSelect={setSelectedRunId}
      />
    </>
  );
}
