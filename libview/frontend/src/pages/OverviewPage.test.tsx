import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { CurrentObservation, Run } from '../api/types';
import { TimeTriple, progressLabel } from './OverviewPage';

function makeCurrent(
  overrides: Partial<CurrentObservation> = {},
): CurrentObservation {
  return {
    itemId: 'exp-1',
    invocationId: 'inv-1',
    processingStage: 'waiting_agent',
    runtimeStatus: 'running',
    stateEnteredAt: '2026-10-31T12:00:00.000Z',
    actionStartedAt: '2026-10-31T12:00:10.000Z',
    itemStartedAt: '2026-10-31T12:00:20.000Z',
    elapsed: { state: 60, action: 50, item: 40 },
    complete: false,
    ...overrides,
  };
}

function makeRun(overrides: Partial<Run> = {}): Run {
  return {
    runId: 'run-1',
    operation: 'add',
    status: 'running',
    activity: 'question_experiences',
    action: 'judge_current',
    startedAt: '2026-10-31T11:59:00.000Z',
    updatedAt: '2026-10-31T12:00:30.000Z',
    endedAt: null,
    reason: null,
    current: makeCurrent(),
    progress: {},
    checkpointPresent: true,
    historical: false,
    ...overrides,
  };
}

describe('TimeTriple', () => {
  it('renders the three real elapsed objects as independent running durations', () => {
    render(
      <TimeTriple
        run={makeRun()}
        livenessStatus="running"
        observedAt="2026-10-31T12:01:05.000Z"
      />,
    );

    expect(screen.getByText('已持续 1 分 5 秒')).toBeInTheDocument();
    expect(screen.getByText('已持续 55 秒')).toBeInTheDocument();
    expect(screen.getByText('已持续 45 秒')).toBeInTheDocument();
    expect(screen.getByText('运行中持续计时')).toBeInTheDocument();
  });

  it('freezes stopped, historical and unknown runs instead of using now minus their start', () => {
    const { rerender } = render(
      <TimeTriple
        run={makeRun({ current: makeCurrent({ elapsed: { state: 61, action: 51, item: 41 } }) })}
        livenessStatus="stopped"
        observedAt="2026-10-31T14:00:00.000Z"
      />,
    );

    expect(screen.getByText('已持续 1 分 1 秒')).toBeInTheDocument();
    expect(screen.getByText('已停止，使用最后确认耗时')).toBeInTheDocument();
    expect(screen.queryByText(/小时/)).toBeNull();

    rerender(
      <TimeTriple
        run={makeRun({
          historical: true,
          current: makeCurrent({ elapsed: { state: 61, action: 51, item: 41 } }),
        })}
        livenessStatus="running"
        observedAt="2026-10-31T14:00:00.000Z"
      />,
    );
    expect(screen.getByText('历史运行，不继续计时')).toBeInTheDocument();
    expect(screen.getByText('已持续 1 分 1 秒')).toBeInTheDocument();

    rerender(
      <TimeTriple
        run={makeRun({ current: makeCurrent({ elapsed: { state: 61, action: 51, item: 41 } }) })}
        livenessStatus="unknown"
        observedAt="2026-10-31T14:00:00.000Z"
      />,
    );
    expect(screen.getByText('活性未知，使用最后确认耗时')).toBeInTheDocument();
    expect(screen.getByText('已持续 1 分 1 秒')).toBeInTheDocument();
  });

  it('falls back to the last update when elapsed is missing, never to the current clock', () => {
    render(
      <TimeTriple
        run={makeRun({
          current: makeCurrent({ elapsed: null }),
        })}
        livenessStatus="stopped"
        observedAt="2026-10-31T14:00:00.000Z"
      />,
    );

    expect(screen.getByText('已持续 30 秒')).toBeInTheDocument();
    expect(screen.getByText('已持续 20 秒')).toBeInTheDocument();
    expect(screen.getByText('已持续 10 秒')).toBeInTheDocument();
    expect(screen.queryByText(/小时/)).toBeNull();
  });
});

describe('progress labels', () => {
  it('labels the real progress keys and counts consumed questions', () => {
    expect(progressLabel('markedTagCount')).toBe('已标记标签数');
    expect(progressLabel('pendingFactCount')).toBe('待查事实数');
    expect(progressLabel('checkedFactCount')).toBe('已查事实数');
    expect(progressLabel('scopeIteration')).toBe('已消费质疑数');
    expect(progressLabel('scopeIteration')).not.toContain('轮次');
  });
});
