import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { CurrentObservation, Run } from '../api/types';
import { TimeTriple } from './OverviewPage';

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
    progress: {
      markedTagCount: 1,
      pendingFactCount: 2,
      checkedFactCount: 3,
      scopeIteration: 3,
    },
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

    expect(screen.getByText('1 分 5 秒')).toBeInTheDocument();
    expect(screen.getByText('55 秒')).toBeInTheDocument();
    expect(screen.getByText('45 秒')).toBeInTheDocument();
    expect(screen.getByTitle('运行中持续计时')).toBeInTheDocument();
  });

  it('omits the object duration when there is no current item id', () => {
    render(
      <TimeTriple
        run={makeRun({
          current: makeCurrent({
            itemId: null,
            elapsed: { state: 65, action: 55, item: 45 },
          }),
        })}
        livenessStatus="running"
        observedAt="2026-10-31T12:01:05.000Z"
      />,
    );

    expect(screen.getByText('状态')).toBeInTheDocument();
    expect(screen.getByText('阶段')).toBeInTheDocument();
    expect(screen.queryByText('对象')).toBeNull();
    expect(screen.getByText('1 分 5 秒')).toBeInTheDocument();
    expect(screen.getByText('55 秒')).toBeInTheDocument();
    expect(screen.queryByText('45 秒')).toBeNull();
  });

  it('freezes stopped, historical and unknown runs instead of using now minus their start', () => {
    const { rerender } = render(
      <TimeTriple
        run={makeRun({
          current: makeCurrent({ elapsed: { state: 61, action: 51, item: 41 } }),
        })}
        livenessStatus="stopped"
        observedAt="2026-10-31T14:00:00.000Z"
      />,
    );

    expect(screen.getByText('1 分 1 秒')).toBeInTheDocument();
    expect(screen.getByTitle('已停止，使用最后确认耗时')).toBeInTheDocument();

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
    expect(screen.getByTitle('历史运行，不继续计时')).toBeInTheDocument();

    rerender(
      <TimeTriple
        run={makeRun({
          current: makeCurrent({ elapsed: { state: 61, action: 51, item: 41 } }),
        })}
        livenessStatus="unknown"
        observedAt="2026-10-31T14:00:00.000Z"
      />,
    );
    expect(screen.getByTitle('活性未知，使用最后确认耗时')).toBeInTheDocument();
  });
});
