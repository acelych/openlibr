import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { queryKeys } from '../api/queryKeys';
import type {
  JsonValue,
  LivenessStatus,
  Run,
  RunsPage,
  Stage,
} from '../api/types';
import { Chip } from '../components/Chip';
import { PageHeader } from '../components/Panel';
import { Pagination } from '../components/Pagination';
import {
  getMapState,
  MAP_STATES,
  resolveStageLocation,
  StageGraph,
} from '../components/StageGraph';
import { ErrorState, InlineNotice } from '../components/States';
import { useMonitor } from '../hooks/useMonitor';
import { computeElapsed } from '../lib/elapsed';
import {
  formatClock,
  formatCount,
  formatDateTime,
  formatDuration,
  formatFieldValue,
  shortId,
} from '../lib/format';
import {
  actionLabel,
  isRunInFlight,
  operationLabel,
  processingStageLabel,
  runStatusLabel,
  runStatusTone,
} from '../lib/status';
import {
  buildWorkGroups,
  CLOSING_GROUP_ID,
  type WorkGroup,
} from './overviewEvents';
import './OverviewPage.css';

const runListLimit = 20;
const mapStateIds = new Set(MAP_STATES.map((state) => state.id));
const boundaryStates = new Set(['idle', 'run_end']);
const failureStatuses = new Set(['failed', 'cancelled', 'incomplete']);

interface QuestionProgress {
  checked: number | null;
  pending: number | null;
  marked: number | null;
  available: boolean;
}

function readCount(
  progress: { [key: string]: JsonValue },
  keys: string[],
): number | null {
  for (const key of keys) {
    const value = progress[key];
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value;
    }
  }
  return null;
}

export function questionProgress(progress: {
  [key: string]: JsonValue;
}): QuestionProgress {
  const checked = readCount(progress, ['checkedFactCount', 'checked', 'examined']);
  const pending = readCount(progress, ['pendingFactCount', 'pending']);
  const marked = readCount(progress, ['markedTagCount', 'markedCount', 'marked']);
  return {
    checked,
    pending,
    marked,
    available: checked !== null || pending !== null || marked !== null,
  };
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
  onlyKnown = false,
}: {
  run: Run;
  livenessStatus: LivenessStatus;
  observedAt: string | null | undefined;
  onlyKnown?: boolean;
}): JSX.Element | null {
  const durations = computeElapsed(run, livenessStatus, observedAt);
  const hasItem = Boolean(run.current?.itemId);
  const rows: {
    label: string;
    duration: number | null;
  }[] = [
    { label: '状态', duration: durations.state },
    { label: '阶段', duration: durations.action },
    ...(hasItem
      ? [{ label: '对象', duration: durations.item }]
      : []),
  ].filter((row) => !onlyKnown || row.duration !== null);
  if (rows.length === 0) {
    return null;
  }
  return (
    <dl
      className="overview-elapsed"
      title={timerStateText(run, livenessStatus)}
    >
      {rows.map((row) => (
        <div className="overview-elapsed__item" key={row.label}>
          <dt>{row.label}</dt>
          <dd className="mono">{formatDuration(row.duration)}</dd>
        </div>
      ))}
    </dl>
  );
}

function stateLabel(id: string | null, stages: Stage[]): string | null {
  if (!id) {
    return null;
  }
  return (
    getMapState(id)?.label ??
    stages.find((stage) => stage.id === id)?.label ??
    id
  );
}

function QueueCounts({
  progress,
}: {
  progress: QuestionProgress;
}): JSX.Element | null {
  const items = [
    { label: '已查', value: progress.checked },
    { label: '待查', value: progress.pending },
    { label: '已标记', value: progress.marked },
  ].filter((item) => item.value !== null);
  if (items.length === 0) {
    return null;
  }
  return (
    <div className="overview-counts">
      {items.map((item) => (
        <span key={item.label}>
          {item.label}{' '}
          <strong className="mono">{formatCount(item.value)}</strong>
        </span>
      ))}
    </div>
  );
}

function WorkRecords({
  groups,
  filter,
  onFilterChange,
}: {
  groups: WorkGroup[];
  filter: string;
  onFilterChange: (value: string) => void;
}): JSX.Element {
  const filterId =
    filter === 'all' || !groups.some((group) => group.id === filter)
      ? null
      : filter;
  const visible = filterId
    ? groups.filter((group) => group.id === filterId)
    : groups;
  return (
    <section className="overview-works" aria-label="各状态的工作">
      <div className="overview-works__head">
        <div className="overview-works__titles">
          <h2 className="panel__title">各状态的工作</h2>
          <span
            className="overview-works__scope"
            title="最多最近 200 条业务工作，不是完整归档"
          >
            最近工作
          </span>
        </div>
        <label className="select-control">
          <span>查看状态</span>
          <select
            aria-label="筛选各状态的工作"
            value={filterId ?? 'all'}
            onChange={(event) => onFilterChange(event.target.value)}
          >
            <option value="all">全部状态</option>
            {groups.map((group) => (
              <option key={group.id} value={group.id}>
                {group.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="overview-work-groups">
        {visible.map((group) => (
          <section
            className={`overview-work-group ${
              group.id === CLOSING_GROUP_ID
                ? 'overview-work-group--closing'
                : ''
            }`.trim()}
            key={group.id}
            aria-label={`${group.label}工作`}
          >
            <div className="overview-work-group__head">
              <h3 className="overview-work-group__title">{group.label}</h3>
              {group.completed ? (
                <Chip tone="positive">已完成</Chip>
              ) : null}
            </div>
            <ol className="overview-work-list">
              {group.entries.map((entry) => (
                <li className="overview-work-entry" key={entry.key}>
                  <span className="overview-work-entry__text">
                    {entry.text}
                  </span>
                  <time
                    className="overview-work-entry__time mono"
                    dateTime={entry.timestamp}
                    title={formatDateTime(entry.timestamp)}
                  >
                    {formatClock(entry.timestamp)}
                  </time>
                </li>
              ))}
            </ol>
          </section>
        ))}
      </div>
    </section>
  );
}

function RunHistory({
  data,
  isError,
  isFetching,
  error,
  currentRunId,
  selectedRunId,
  onSelect,
  onOffsetChange,
}: {
  data: RunsPage | undefined;
  isError: boolean;
  isFetching: boolean;
  error: Error | null;
  currentRunId: string | null;
  selectedRunId: string | null;
  onSelect: (runId: string) => void;
  onOffsetChange: (offset: number) => void;
}): JSX.Element {
  return (
    <section className="overview-history" aria-label="运行历史">
      <div className="overview-history__head">
        <h2 className="panel__title">运行历史</h2>
      </div>
      {isError ? (
        <InlineNotice tone="warn" title="运行列表刷新失败，保留上次结果">
          {error?.message ?? '未知错误'}
        </InlineNotice>
      ) : null}
      {data && data.items.length > 0 ? (
        <ol className="overview-run-list">
          {data.items.map((run) => {
            const isCurrent = run.runId === currentRunId;
            const viewing = isCurrent
              ? selectedRunId === null
              : selectedRunId === run.runId;
            return (
              <li
                className={`overview-run ${viewing ? 'overview-run--viewing' : ''}`.trim()}
                key={run.runId}
                data-run-id={run.runId}
              >
                <div className="overview-run__main">
                  <div className="overview-run__identity">
                    <strong>
                      {run.operation
                        ? operationLabel(run.operation)
                        : '未记录入口'}
                    </strong>
                    <code className="mono">{shortId(run.runId)}</code>
                    {isCurrent ? (
                      <Chip tone="active" dot>
                        当前
                      </Chip>
                    ) : (
                      <Chip tone="neutral">历史</Chip>
                    )}
                    {viewing ? <Chip tone="info">查看中</Chip> : null}
                  </div>
                  <div className="overview-run__meta">
                    <span>{formatDateTime(run.startedAt)}</span>
                    {run.endedAt ? (
                      <span>结束 {formatDateTime(run.endedAt)}</span>
                    ) : null}
                    {run.activity
                      ? stateLabel(run.activity, [])
                      : null}
                  </div>
                </div>
                <div className="overview-run__action">
                  <Chip tone={runStatusTone(run.status)}>
                    {runStatusLabel(run.status)}
                  </Chip>
                  <button
                    type="button"
                    className="button button--ghost button--small"
                    onClick={() => onSelect(run.runId)}
                  >
                    查看
                  </button>
                </div>
              </li>
            );
          })}
        </ol>
      ) : data ? (
        <p className="overview-note">还没有可查看的运行记录。</p>
      ) : (
        <p className="overview-note">正在读取运行列表…</p>
      )}
      {data ? (
        <Pagination
          offset={data.offset}
          limit={data.limit}
          total={data.total}
          onChange={onOffsetChange}
          disabled={isFetching}
        />
      ) : null}
    </section>
  );
}

export function OverviewPage(): JSX.Element {
  const { overview, paused, refreshAll } = useMonitor();
  const [tab, setTab] = useState<'scene' | 'history'>('scene');
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [recordFilter, setRecordFilter] = useState('all');
  const [runListOffset, setRunListOffset] = useState(0);

  const data = overview.data;
  const serviceLoading = !data && overview.isPending;
  const configurationInvalid = data?.configuration === 'invalid';
  const configurationError = configurationInvalid
    ? new Error(
        data?.issues.filter(Boolean).join('；') || 'OpenLibr 配置无效',
      )
    : null;
  const observationError = overview.isError
    ? overview.error
    : configurationError;
  const usingDetail = Boolean(
    selectedRunId && selectedRunId !== data?.run?.runId,
  );
  const runsQuery = useQuery({
    queryKey: queryKeys.runs(runListOffset, runListLimit),
    queryFn: ({ signal }) =>
      api.runs({ offset: runListOffset, limit: runListLimit }, signal),
    placeholderData: (previousData) => previousData,
    refetchOnWindowFocus: !paused,
    retry: 1,
  });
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
  const workGroups = buildWorkGroups(eventsForDisplay);

  const runStatus = runForDisplay?.status ?? null;
  const processingStage = runForDisplay?.current?.processingStage ?? null;
  const processingStageText = processingStageLabel(processingStage);
  const stale = overview.isError || data?.consistent === false;
  const conflictingObservation = Boolean(
    !usingDetail &&
      data &&
      !runForDisplay &&
      (data.liveness.status === 'running' ||
        data.liveness.lockHeld === true),
  );
  const unlocatedObservationIssue = Boolean(
    data && !runForDisplay && data.issues.length > 0,
  );
  const observationStatus: 'ready' | 'loading' | 'unavailable' =
    serviceLoading || detailPending
      ? 'loading'
      : observationError ||
          detailFailed ||
          !data ||
          data.configuration === 'invalid' ||
          data.consistent === false ||
          conflictingObservation ||
          unlocatedObservationIssue
        ? 'unavailable'
        : 'ready';
  const activeLive =
    !historicalView &&
    !paused &&
    !stale &&
    data?.liveness.status === 'running' &&
    isRunInFlight(runStatus);
  const displayLiveness: LivenessStatus = historicalView
    ? 'stopped'
    : data?.liveness.status === 'running' && !activeLive
      ? 'unknown'
      : (data?.liveness.status ?? 'unknown');

  const runIdentity = usingDetail
    ? selectedRunId
    : (data?.run?.runId ?? null);
  useEffect(() => {
    setRecordFilter('all');
  }, [runIdentity]);

  const stageLocation = resolveStageLocation(
    runForDisplay,
    displayLiveness,
    mapStateIds,
    observationStatus,
  );
  const boundary = stageLocation
    ? boundaryStates.has(stageLocation.stageId)
    : true;
  const currentStateId = boundary ? null : (stageLocation?.stageId ?? null);
  const currentStateLabel = stateLabel(currentStateId, stagesForDisplay);
  const locationLabel = stageLocation?.label ?? null;
  const workVisible = Boolean(runForDisplay && stageLocation && !boundary);
  const workAction = workVisible
    ? actionLabel(runForDisplay?.action)
    : null;
  const workItemId = workVisible ? (runForDisplay?.current?.itemId ?? null) : null;
  const questionCounts =
    runForDisplay?.activity === 'question_experiences' &&
    stageLocation?.stageId === 'question_experiences'
      ? questionProgress(runForDisplay.progress)
      : null;
  const reasonText =
    runForDisplay?.reason !== null && runForDisplay?.reason !== undefined
      ? formatFieldValue(runForDisplay.reason)
      : null;

  const noRunStatusText =
    observationStatus === 'loading'
      ? '正在读取运行状态'
      : observationStatus === 'unavailable'
        ? observationError
          ? '无法读取运行信息'
          : conflictingObservation
            ? '无法确认运行状态'
            : '无法读取运行信息'
        : '未运行';
  const noRunStatusTone: 'danger' | 'info' | 'warn' | 'neutral' =
    observationStatus === 'loading'
      ? 'info'
      : observationStatus === 'unavailable'
        ? observationError
          ? 'danger'
          : 'warn'
        : 'neutral';

  const currentRunId = data?.run?.runId ?? null;
  const runChoices = (runsQuery.data?.items ?? []).filter(
    (run) => run.runId !== currentRunId,
  );
  const selectedDetailRun = detailQuery.data?.run ?? null;
  if (
    selectedDetailRun &&
    selectedDetailRun.runId !== currentRunId &&
    !runChoices.some((run) => run.runId === selectedDetailRun.runId)
  ) {
    runChoices.unshift(selectedDetailRun);
  }
  const selectedChoiceMissing = Boolean(
    selectedRunId && !runChoices.some((run) => run.runId === selectedRunId),
  );
  const showRunSelector =
    runChoices.length > 0 || selectedChoiceMissing || currentRunId !== null;

  const returnToCurrent = (): void => {
    setSelectedRunId(null);
    setRecordFilter('all');
    setTab('scene');
  };

  const viewRun = (runId: string): void => {
    setSelectedRunId(runId === currentRunId ? null : runId);
    setRecordFilter('all');
    setTab('scene');
  };

  return (
    <div className="overview-page">
      <PageHeader
        title="运行现场"
        actions={
          <div className="segmented" role="tablist" aria-label="总览视图">
            <button
              type="button"
              role="tab"
              id="overview-tab-scene"
              aria-selected={tab === 'scene'}
              aria-controls="overview-panel-scene"
              className={`segmented__item ${tab === 'scene' ? 'segmented__item--active' : ''}`.trim()}
              onClick={() => setTab('scene')}
            >
              现场
            </button>
            <button
              type="button"
              role="tab"
              id="overview-tab-history"
              aria-selected={tab === 'history'}
              aria-controls="overview-panel-history"
              className={`segmented__item ${tab === 'history' ? 'segmented__item--active' : ''}`.trim()}
              onClick={() => setTab('history')}
            >
              运行历史
            </button>
          </div>
        }
      />

      {tab === 'scene' ? (
        <section
          id="overview-panel-scene"
          role="tabpanel"
          aria-labelledby="overview-tab-scene"
          className="overview-panel"
        >
          <div className="overview-runbar">
            <div className="overview-runbar__identity">
              {runForDisplay ? (
                <Chip
                  tone={runStatusTone(runStatus)}
                  dot
                  pulse={activeLive}
                >
                  {runStatusLabel(runStatus)}
                </Chip>
              ) : (
                <Chip tone={noRunStatusTone}>{noRunStatusText}</Chip>
              )}
              {historicalView ? <Chip tone="warn">历史运行</Chip> : null}
              {!historicalView && stale && runForDisplay ? (
                <Chip tone="warn">旧数据</Chip>
              ) : null}
              {processingStageText ? (
                <span
                  className="overview-runbar__phase"
                  data-processing-stage={processingStage ?? undefined}
                  title="处理阶段"
                >
                  {processingStageText}
                </span>
              ) : null}
              {runForDisplay?.operation ? (
                <span className="overview-runbar__operation">
                  {operationLabel(runForDisplay.operation)}
                </span>
              ) : null}
              {runForDisplay?.runId ? (
                <code className="overview-runbar__id mono">
                  {shortId(runForDisplay.runId, 14)}
                </code>
              ) : null}
              {runForDisplay?.updatedAt ? (
                <time
                  className="overview-runbar__time mono"
                  dateTime={runForDisplay.updatedAt}
                  title={formatDateTime(runForDisplay.updatedAt)}
                >
                  更新 {formatClock(runForDisplay.updatedAt)}
                </time>
              ) : null}
              {reasonText ? (
                <span
                  className={`overview-runbar__reason ${
                    failureStatuses.has(runStatus ?? '')
                      ? 'overview-runbar__reason--danger'
                      : ''
                  }`.trim()}
                  title={`停止原因：${reasonText}`}
                >
                  {reasonText}
                </span>
              ) : null}
            </div>

            <div className="overview-runbar__controls">
              {showRunSelector ? (
                <label className="select-control">
                  <span>查看运行</span>
                  <select
                    aria-label="查看运行"
                    value={selectedRunId ?? ''}
                    onChange={(event) => {
                      const value = event.target.value;
                      if (value === '') {
                        setSelectedRunId(null);
                        setRecordFilter('all');
                        setTab('scene');
                        return;
                      }
                      viewRun(value);
                    }}
                  >
                    <option value="">
                      {currentRunId ? '当前运行' : '当前现场'}
                    </option>
                    {runChoices.map((run) => (
                      <option key={run.runId} value={run.runId}>
                        {run.operation
                          ? `${operationLabel(run.operation)} · `
                          : ''}
                        {shortId(run.runId)} · {runStatusLabel(run.status)}
                        {run.historical ? ' · 历史' : ''}
                      </option>
                    ))}
                    {selectedChoiceMissing ? (
                      <option value={selectedRunId ?? ''}>
                        {shortId(selectedRunId)} · 已选择
                      </option>
                    ) : null}
                  </select>
                </label>
              ) : null}
              {usingDetail ? (
                <button
                  type="button"
                  className="button button--ghost button--small"
                  onClick={returnToCurrent}
                >
                  返回当前
                </button>
              ) : null}
            </div>
          </div>

          {observationError ? (
            <ErrorState
              title="无法读取监控数据"
              error={observationError}
              onRetry={() => void refreshAll()}
              compact
            />
          ) : null}
          {detailFailed && !observationError ? (
            <ErrorState
              title="无法读取运行信息"
              error={detailQuery.error}
              onRetry={() => void detailQuery.refetch()}
              compact
            />
          ) : null}

          <StageGraph
            stages={stagesForDisplay}
            run={runForDisplay}
            livenessStatus={displayLiveness}
            observationStatus={observationStatus}
          />

          {workVisible && runForDisplay ? (
            <section className="overview-work" aria-label="当前工作">
              <div className="overview-work__head">
                <h2 className="panel__title">当前工作</h2>
                {locationLabel ? (
                  <span className="overview-work__location">
                    {locationLabel}
                  </span>
                ) : null}
              </div>
              <div className="overview-work__body">
                <dl className="overview-work__facts">
                  <div>
                    <dt>状态</dt>
                    <dd>{currentStateLabel ?? '—'}</dd>
                  </div>
                  <div>
                    <dt>动作</dt>
                    <dd>{workAction ?? '—'}</dd>
                  </div>
                  {workItemId ? (
                    <div>
                      <dt>对象</dt>
                      <dd className="mono">{workItemId}</dd>
                    </div>
                  ) : null}
                </dl>
                <TimeTriple
                  run={runForDisplay}
                  livenessStatus={displayLiveness}
                  observedAt={data?.observedAt}
                  onlyKnown
                />
                {questionCounts?.available ? (
                  <QueueCounts progress={questionCounts} />
                ) : null}
              </div>
            </section>
          ) : null}

          {workGroups.length > 0 ? (
            <WorkRecords
              groups={workGroups}
              filter={recordFilter}
              onFilterChange={setRecordFilter}
            />
          ) : null}
        </section>
      ) : (
        <section
          id="overview-panel-history"
          role="tabpanel"
          aria-labelledby="overview-tab-history"
          className="overview-panel"
        >
          <RunHistory
            data={runsQuery.data}
            isError={runsQuery.isError}
            isFetching={runsQuery.isFetching}
            error={runsQuery.error}
            currentRunId={currentRunId}
            selectedRunId={selectedRunId}
            onSelect={viewRun}
            onOffsetChange={setRunListOffset}
          />
        </section>
      )}
    </div>
  );
}
