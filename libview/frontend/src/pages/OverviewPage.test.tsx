import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import type {
  CurrentObservation,
  EventItem,
  Overview,
  Run,
  Stage,
  StageStatus,
} from '../api/types';
import { useMonitor } from '../hooks/useMonitor';
import { TimeTriple, OverviewPage } from './OverviewPage';

vi.mock('../hooks/useMonitor', () => ({ useMonitor: vi.fn() }));

const stageDefinitions = [
  { id: 'initialize_experience', label: '初始化经验', action: 'prepare_input' },
  { id: 'question_experiences', label: '经验质疑', action: 'judge_current' },
  { id: 'reorganize_prior', label: '先验知识重组', action: 'reorganize_tags' },
  { id: 'retag_experiences', label: '经验再标签化', action: 'tag_derived' },
  { id: 'edit_facts', label: '事实描述维护', action: 'edit_description' },
] as const;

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

function makeStages(
  activeId: string | null,
  statuses: Partial<Record<string, StageStatus>> = {},
): Stage[] {
  return stageDefinitions.map((definition) => ({
    id: definition.id,
    label: definition.label,
    description: '',
    actions: [definition.action],
    status:
      statuses[definition.id] ??
      (definition.id === activeId ? 'active' : 'pending'),
    enteredAt:
      definition.id === activeId || statuses[definition.id]
        ? '2026-10-31T12:00:00.000Z'
        : null,
    endedAt:
      statuses[definition.id] === 'completed' ||
      statuses[definition.id] === 'stopped'
        ? '2026-10-31T12:05:00.000Z'
        : null,
  }));
}

function makeOverview(overrides: Partial<Overview> = {}): Overview {
  return {
    observedAt: '2026-10-31T12:01:05.000Z',
    configuration: 'ready',
    snapshotId: 'snap-1',
    source: {
      config: '/tmp/openlibr/config.json',
      state: '/tmp/openlibr/state.json',
      library: '/tmp/openlibr/library',
      logs: '/tmp/openlibr/logs',
    },
    issues: [],
    consistent: true,
    liveness: {
      status: 'running',
      pid: 4321,
      evidence: 'lock held by pid 4321',
      lockHeld: true,
    },
    run: makeRun(),
    stages: makeStages('question_experiences'),
    events: [],
    counts: { facts: 12, derived: 4, tags: 7 },
    changes: { added: 2, updated: 1, deleted: 0 },
    git: {
      available: true,
      head: 'abcdef1234567890',
      branch: 'main',
      dirty: false,
      error: null,
    },
    ...overrides,
  };
}

function makeEvent(overrides: Partial<EventItem> = {}): EventItem {
  return {
    timestamp: '2026-10-31T12:00:01.000Z',
    event: 'state_changed',
    trigger: 'task_consumed',
    activity: 'question_experiences',
    action: 'judge_current',
    itemId: 'exp-q1',
    invocationId: 'inv-1',
    level: 'INFO',
    message: 'Run state published',
    ...overrides,
  };
}

function makeWork(
  message: string,
  overrides: Partial<EventItem> = {},
): EventItem {
  return makeEvent({
    event: 'workflow_work_completed',
    trigger: null,
    action: 'judge_current',
    message,
    ...overrides,
  });
}

function makeStateCompleted(
  activity: string,
  overrides: Partial<EventItem> = {},
): EventItem {
  return makeEvent({
    event: 'workflow_state_completed',
    trigger: null,
    activity,
    message: '本状态工作已完成',
    ...overrides,
  });
}

function mockMonitor(
  data: Overview | undefined,
  options: {
    isError?: boolean;
    isPending?: boolean;
    error?: Error | null;
  } = {},
): void {
  vi.mocked(useMonitor).mockReturnValue({
    overview: {
      data,
      isError: options.isError ?? false,
      isPending: options.isPending ?? false,
      isFetching: false,
      error: options.error ?? null,
    },
    paused: false,
    visible: true,
    inFlight: false,
    sampleIntervalMs: 2000,
    setPaused: vi.fn(),
    togglePaused: vi.fn(),
    refreshOverview: vi.fn(),
    refreshAll: vi.fn(),
  } as unknown as ReturnType<typeof useMonitor>);
}

function renderPage(): ReturnType<typeof render> & { rerenderPage: () => void } {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const element = (): JSX.Element => (
    <QueryClientProvider client={client}>
      <OverviewPage />
    </QueryClientProvider>
  );
  const view = render(element());
  return {
    ...view,
    rerenderPage: () => view.rerender(element()),
  };
}

function graph(): HTMLElement {
  return screen.getByRole('group', { name: 'OpenLibr 运行状态图' });
}

function currentNodeId(): string | null {
  return (
    graph()
      .querySelector('[data-map-node][data-current="true"]')
      ?.getAttribute('data-map-node') ?? null
  );
}

function recordRegion(): HTMLElement {
  return screen.getByRole('region', { name: '各状态的工作' });
}

function expectPassiveGraph(): void {
  expect(
    graph().querySelectorAll(
      'button, [role="button"], [tabindex], [aria-pressed], [aria-selected]',
    ),
  ).toHaveLength(0);
  expect(screen.queryByRole('complementary')).toBeNull();
  expect(screen.queryByText('当前观察')).toBeNull();
  expect(screen.queryByText('回到当前位置')).toBeNull();
}

beforeEach(() => {
  vi.spyOn(api, 'runs').mockResolvedValue({
    items: [],
    total: 0,
    offset: 0,
    limit: 20,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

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

describe('overview scene', () => {
  it('keeps a passive graph and the idle start without placeholder panels', async () => {
    mockMonitor(
      makeOverview({
        run: null,
        stages: [],
        events: [],
        liveness: {
          status: 'stopped',
          pid: null,
          evidence: 'no lock owner',
          lockHeld: false,
        },
      }),
    );
    renderPage();

    expect(currentNodeId()).toBe('idle');
    expect(screen.getAllByText('未运行').length).toBeGreaterThan(0);
    expect(
      screen.getByRole('heading', { level: 1, name: '运行现场' }),
    ).toBeVisible();
    expect(
      screen.queryByText('查看运行位置、当前工作与运行记录。'),
    ).toBeNull();
    expect(screen.queryByText(/日志投影/)).toBeNull();
    expectPassiveGraph();
    expect(screen.queryByRole('region', { name: '当前工作' })).toBeNull();
    expect(screen.queryByRole('region', { name: '各状态的工作' })).toBeNull();
    expect(screen.queryByLabelText('查看运行')).toBeNull();
    expect(screen.queryByText('当前没有运行任务')).toBeNull();
    expect(screen.queryByText('暂无当前运行')).toBeNull();
    expect(screen.queryByText('原始诊断')).toBeNull();
    expect(document.querySelector('.overview-diagnostics')).toBeNull();
    expect(document.querySelector('.timeline')).toBeNull();
    expect(screen.getByRole('tab', { name: '现场' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByRole('tab', { name: '运行历史' })).toHaveAttribute(
      'aria-selected',
      'false',
    );

    await waitFor(() => expect(api.runs).toHaveBeenCalled());
  });

  it('keeps the graph visible while loading and on failure without faking idle', () => {
    mockMonitor(undefined, { isPending: true });
    const loading = renderPage();
    expect(graph()).toBeVisible();
    expect(screen.getByText('正在读取运行状态')).toBeVisible();
    expect(currentNodeId()).toBeNull();
    expect(screen.queryByText('未运行')).toBeNull();
    loading.unmount();

    mockMonitor(undefined, {
      isError: true,
      error: new Error('连接失败'),
    });
    renderPage();
    expect(graph()).toBeVisible();
    expect(screen.getByText('无法读取监控数据')).toBeVisible();
    expect(screen.getByText('无法读取运行信息')).toBeVisible();
    expect(currentNodeId()).toBeNull();
    expect(screen.queryByText('未运行')).toBeNull();
  });

  it('does not fake idle for invalid configuration or unverifiable liveness', () => {
    mockMonitor(
      makeOverview({
        configuration: 'invalid',
        consistent: false,
        issues: ['配置无法解析'],
        run: null,
        stages: [],
        events: [],
      }),
    );
    const invalid = renderPage();
    expect(graph()).toBeVisible();
    expect(currentNodeId()).toBeNull();
    expect(screen.queryByText('未运行')).toBeNull();
    invalid.unmount();

    mockMonitor(
      makeOverview({
        run: null,
        stages: [],
        events: [],
        liveness: {
          status: 'running',
          pid: 4321,
          evidence: 'lock held by pid 4321',
          lockHeld: true,
        },
      }),
    );
    renderPage();
    expect(graph()).toBeVisible();
    expect(screen.getByText('无法确认运行状态')).toBeVisible();
    expect(currentNodeId()).toBeNull();
    expect(screen.queryByText('未运行')).toBeNull();
  });

  it('does not fake idle for a 200 response with state issues and no run', () => {
    mockMonitor(
      makeOverview({
        configuration: 'ready',
        consistent: true,
        issues: ['Run state checkpoint is invalid: damaged snapshot'],
        liveness: {
          status: 'unknown',
          pid: null,
          evidence: 'state checkpoint is invalid',
          lockHeld: false,
        },
        run: null,
        stages: [],
        events: [],
      }),
    );
    renderPage();

    expect(graph()).toBeVisible();
    expect(currentNodeId()).toBeNull();
    expect(screen.queryByText('未运行')).toBeNull();
    expect(screen.getByText('无法读取运行信息')).toBeVisible();
  });

  it('shows the current work as one full row and scopes question counts to the current question', () => {
    const events = [makeEvent()];
    mockMonitor(makeOverview({ events }));
    const { unmount } = renderPage();

    expect(currentNodeId()).toBe('question_experiences');
    expectPassiveGraph();
    const work = screen.getByRole('region', { name: '当前工作' });
    expect(within(work).getByText('经验质疑')).toBeVisible();
    expect(within(work).getByText('判断当前经验')).toBeVisible();
    expect(within(work).getByText('exp-1')).toBeVisible();
    expect(within(work).getByText('已查')).toBeVisible();
    expect(within(work).getByText('3')).toBeVisible();
    expect(within(work).getByText('待查')).toBeVisible();
    expect(within(work).getByText('2')).toBeVisible();
    unmount();

    mockMonitor(
      makeOverview({
        run: makeRun({
          operation: 'ask',
          activity: 'answer_question',
          action: 'compose_answer',
          progress: {
            checkedFactCount: 3,
            pendingFactCount: 2,
            markedTagCount: 1,
          },
        }),
        stages: [],
      }),
    );
    const ask = renderPage();
    expect(currentNodeId()).toBe('answer_question');
    const askWork = screen.getByRole('region', { name: '当前工作' });
    expect(within(askWork).getByText('回溯检索')).toBeVisible();
    expect(within(askWork).getByText('撰写回答')).toBeVisible();
    expect(within(askWork).queryByText('已查')).toBeNull();
    expect(within(askWork).queryByText('待查')).toBeNull();
    ask.unmount();

    mockMonitor(
      makeOverview({
        run: makeRun({
          operation: 'chat',
          activity: 'chat',
          action: 'executing',
          current: makeCurrent({ itemId: null }),
          progress: {},
        }),
        stages: [],
      }),
    );
    renderPage();
    const chatWork = screen.getByRole('region', { name: '当前工作' });
    expect(within(chatWork).getByText('会话执行')).toBeVisible();
    expect(within(chatWork).getByText('执行中')).toBeVisible();
    const chatFacts = chatWork.querySelector<HTMLElement>(
      '.overview-work__facts',
    )!;
    expect(within(chatFacts).queryByText('对象')).toBeNull();
    expect(within(chatWork).queryByText('已查')).toBeNull();
  });

  it('shows all state work by default and filters explicitly without repeating technical fields', () => {
    const events = [
      makeWork('已检查 exp-q2（第二条），未标记问题标签', {
        timestamp: '2026-10-31T12:00:02.000Z',
        itemId: 'exp-q2',
      }),
      makeWork('已检查 exp-q1（第一条），标记 1 个问题标签', {
        timestamp: '2026-10-31T12:00:01.000Z',
        itemId: 'exp-q1',
      }),
      makeWork('已提交 exp-other 的事实描述', {
        timestamp: '2026-10-31T12:00:03.000Z',
        activity: 'edit_facts',
        action: 'edit_description',
        itemId: 'exp-other',
      }),
      makeStateCompleted('question_experiences'),
      makeStateCompleted('edit_facts'),
      makeEvent({
        event: 'state_changed',
        trigger: 'agent_state_finished',
        message: 'Starting business state Agent',
      }),
      makeEvent({
        event: 'run_finished',
        trigger: null,
        message: 'Run state published',
      }),
    ];
    mockMonitor(makeOverview({ events }));
    renderPage();

    const records = recordRegion();
    const filter = within(records).getByLabelText('筛选各状态的工作');
    expect(filter).toHaveValue('all');
    expect(within(records).getByText('最近工作')).toBeVisible();
    expect(
      within(records).getByRole('region', { name: '经验质疑工作' }),
    ).toBeVisible();
    expect(
      within(records).getByRole('region', { name: '事实描述维护工作' }),
    ).toBeVisible();
    expect(
      within(
        within(records).getByRole('region', { name: '经验质疑工作' }),
      ).getByText('已完成'),
    ).toBeVisible();
    expect(within(records).getAllByRole('listitem')).toHaveLength(3);
    expect(within(records).getByText(/exp-q2/)).toBeVisible();
    expect(within(records).getByText(/exp-other/)).toBeVisible();
    expect(within(records).queryByText('Run state published')).toBeNull();
    expect(
      within(records).queryByText('Starting business state Agent'),
    ).toBeNull();

    fireEvent.change(filter, { target: { value: 'question_experiences' } });
    expect(filter).toHaveValue('question_experiences');
    expect(within(records).getAllByRole('listitem')).toHaveLength(2);
    expect(within(records).getByText(/exp-q2/)).toBeVisible();
    expect(within(records).queryByText(/exp-other/)).toBeNull();

    fireEvent.change(filter, { target: { value: 'edit_facts' } });
    expect(within(records).getAllByRole('listitem')).toHaveLength(1);
    expect(within(records).getByText(/exp-other/)).toBeVisible();
    expect(within(records).queryByText(/exp-q2/)).toBeNull();
  });

  it('shows failed, finalizing and succeeded result states honestly', () => {
    mockMonitor(
      makeOverview({
        run: makeRun({ status: 'failed', reason: '磁盘空间不足' }),
      }),
    );
    const failed = renderPage();
    expect(currentNodeId()).toBe('question_experiences');
    expect(screen.getByTitle('停止原因：磁盘空间不足')).toBeVisible();
    failed.unmount();

    mockMonitor(
      makeOverview({
        run: makeRun({
          status: 'finalizing',
          activity: 'edit_facts',
          action: 'edit_description',
          current: makeCurrent({ itemId: null }),
        }),
        stages: makeStages('edit_facts'),
      }),
    );
    const finalizing = renderPage();
    expect(currentNodeId()).toBe('run_end');
    expect(
      graph().querySelector('[data-map-node="run_end"]')?.textContent,
    ).toContain('收尾中');
    expect(screen.queryByText('已完成')).toBeNull();
    finalizing.unmount();

    mockMonitor(
      makeOverview({
        run: makeRun({
          status: 'succeeded',
          activity: 'edit_facts',
          action: 'edit_description',
          current: makeCurrent({ itemId: null }),
        }),
        stages: makeStages('edit_facts'),
      }),
    );
    renderPage();
    expect(currentNodeId()).toBe('run_end');
    expect(
      graph().querySelector('[data-map-node="run_end"]')?.textContent,
    ).toContain('已完成');
  });

  it('shows the actual closing phase in the run status row while the work row is hidden', () => {
    mockMonitor(
      makeOverview({
        run: makeRun({
          status: 'finalizing',
          activity: 'edit_facts',
          action: 'edit_description',
          current: makeCurrent({
            itemId: null,
            processingStage: 'committing_knowledge',
          }),
        }),
        stages: makeStages('edit_facts'),
      }),
    );
    renderPage();

    const runbar = document.querySelector<HTMLElement>(
      '.overview-runbar__identity',
    );
    expect(runbar).not.toBeNull();
    const phase = within(runbar!).getByText('提交知识库');
    expect(phase).toHaveAttribute(
      'data-processing-stage',
      'committing_knowledge',
    );
    expect(currentNodeId()).toBe('run_end');
    expect(
      graph().querySelector('[data-map-node="run_end"]')?.textContent,
    ).toContain('提交中');
    expect(screen.queryByRole('region', { name: '当前工作' })).toBeNull();
    expect(screen.queryByText('已完成')).toBeNull();
  });

  it('keeps completed work visible when a boundary has no current state', () => {
    const events = [
      makeWork('已提交事实描述', {
        activity: 'edit_facts',
        action: 'edit_description',
        itemId: 'exp-q1',
      }),
      makeStateCompleted('edit_facts'),
    ];
    mockMonitor(
      makeOverview({
        run: makeRun({
          status: 'succeeded',
          activity: 'edit_facts',
          action: 'edit_description',
          current: makeCurrent({ itemId: null }),
        }),
        stages: makeStages('edit_facts'),
        events,
      }),
    );
    const succeeded = renderPage();

    expect(currentNodeId()).toBe('run_end');
    const records = recordRegion();
    expect(within(records).getByLabelText('筛选各状态的工作')).toHaveValue(
      'all',
    );
    expect(within(records).getByText('已提交事实描述')).toBeVisible();
    expect(
      within(records).getByRole('region', { name: '事实描述维护工作' }),
    ).toBeVisible();
    expect(within(records).getByText('已完成')).toBeVisible();
    succeeded.unmount();

    mockMonitor(
      makeOverview({
        run: makeRun({
          status: 'finalizing',
          activity: 'edit_facts',
          action: 'edit_description',
          current: makeCurrent({ itemId: null }),
        }),
        stages: makeStages('edit_facts'),
        events,
      }),
    );
    renderPage();
    expect(currentNodeId()).toBe('run_end');
    expect(within(recordRegion()).getByText('已提交事实描述')).toBeVisible();
  });

  it('groups a known commit failure under closing without exposing run_finished', () => {
    const events = [
      makeWork('已提交事实描述', {
        activity: 'edit_facts',
        action: 'edit_description',
      }),
      makeEvent({
        timestamp: '2026-10-31T12:00:02.000Z',
        trigger: 'committing_knowledge',
        activity: 'edit_facts',
        action: 'edit_description',
        message: 'Run state published',
      }),
      makeEvent({
        timestamp: '2026-10-31T12:00:03.000Z',
        event: 'run_finished',
        trigger: null,
        activity: 'edit_facts',
        action: 'edit_description',
        message: '提交知识库失败',
      }),
    ];
    mockMonitor(
      makeOverview({
        run: makeRun({
          status: 'failed',
          activity: 'edit_facts',
          action: 'edit_description',
          reason: '提交失败',
          current: makeCurrent({
            itemId: null,
            processingStage: 'committing_knowledge',
          }),
        }),
        stages: makeStages('edit_facts'),
        events,
      }),
    );
    renderPage();

    const records = recordRegion();
    const closing = within(records).getByRole('region', { name: '收尾工作' });
    expect(within(closing).getByText('提交知识库')).toBeVisible();
    const entries = within(closing).getAllByRole('listitem');
    expect(entries).toHaveLength(2);
    expect(entries[1]).toHaveTextContent('提交知识库失败');
    expect(within(records).queryByText('Run state published')).toBeNull();
    expect(screen.getByText('已失败')).toBeVisible();
    expect(screen.getByTitle('停止原因：提交失败')).toBeVisible();
  });

  it('does not show an empty work block when the run has no business records', () => {
    mockMonitor(
      makeOverview({
        run: makeRun(),
        events: [],
      }),
    );
    renderPage();

    expect(screen.queryByRole('region', { name: '各状态的工作' })).toBeNull();
    expect(screen.queryByText('暂无运行记录。')).toBeNull();
  });
});

describe('run history view', () => {
  const currentRun = makeRun({
    runId: 'run-current',
    activity: 'question_experiences',
  });
  const historicalRun = makeRun({
    runId: 'run-history',
    status: 'succeeded',
    activity: 'edit_facts',
    action: 'edit_description',
    historical: true,
    endedAt: '2026-10-31T12:05:00.000Z',
    current: makeCurrent({
      itemId: 'exp-history',
      elapsed: { state: 61, action: 51, item: 41 },
    }),
  });

  function mockHistory(
    currentEvents: EventItem[] = [],
    historicalEvents: EventItem[] = [],
  ): void {
    mockMonitor(
      makeOverview({
        run: currentRun,
        stages: makeStages('question_experiences'),
        events: currentEvents,
      }),
    );
    vi.mocked(api.runs).mockResolvedValue({
      items: [currentRun, historicalRun],
      total: 2,
      offset: 0,
      limit: 20,
    });
    vi.spyOn(api, 'run').mockResolvedValue({
      run: historicalRun,
      stages: makeStages(null, {
        initialize_experience: 'completed',
        question_experiences: 'completed',
        reorganize_prior: 'completed',
        retag_experiences: 'completed',
        edit_facts: 'completed',
      }),
      events: historicalEvents,
      issues: [],
    });
  }

  it('opens a history scene only from the explicit list and returns to current', async () => {
    mockHistory();
    renderPage();

    expect(currentNodeId()).toBe('question_experiences');
    expect(screen.queryByText('历史运行')).toBeNull();

    fireEvent.click(screen.getByRole('tab', { name: '运行历史' }));
    expect(screen.queryByRole('group', { name: 'OpenLibr 运行状态图' })).toBeNull();

    await waitFor(() =>
      expect(
        document.querySelector('[data-run-id="run-history"]'),
      ).not.toBeNull(),
    );
    const row = document.querySelector<HTMLElement>(
      '[data-run-id="run-history"]',
    )!;
    fireEvent.click(within(row).getByRole('button', { name: '查看' }));

    await waitFor(() => expect(currentNodeId()).toBe('run_end'));
    expect(screen.getByText('历史运行')).toBeVisible();
    expect(
      screen.getByRole('button', { name: '返回当前' }),
    ).toBeVisible();
    expect(screen.getAllByText('run-history').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: '返回当前' }));
    await waitFor(() => expect(currentNodeId()).toBe('question_experiences'));
    expect(screen.queryByText('历史运行')).toBeNull();
  });

  it('selects a run explicitly and keeps the current scene unchanged by tab browsing', async () => {
    mockHistory();
    renderPage();

    expect(currentNodeId()).toBe('question_experiences');
    fireEvent.click(screen.getByRole('tab', { name: '运行历史' }));
    fireEvent.click(screen.getByRole('tab', { name: '现场' }));
    expect(currentNodeId()).toBe('question_experiences');
    expect(screen.queryByText('历史运行')).toBeNull();

    const select = screen.getByLabelText('查看运行');
    await waitFor(() =>
      expect(
        select.querySelector('option[value="run-history"]'),
      ).not.toBeNull(),
    );
    fireEvent.change(select, { target: { value: 'run-history' } });

    await waitFor(() => expect(currentNodeId()).toBe('run_end'));
    expect(screen.getByText('历史运行')).toBeVisible();
    expect(api.run).toHaveBeenCalledWith('run-history', expect.anything());

    fireEvent.change(select, { target: { value: '' } });
    await waitFor(() => expect(currentNodeId()).toBe('question_experiences'));
    expect(screen.queryByText('历史运行')).toBeNull();
  });

  it('does not fake idle when selected history detail fails to load', async () => {
    mockHistory();
    vi.mocked(api.run).mockRejectedValue(new Error('历史读取失败'));
    renderPage();

    fireEvent.click(screen.getByRole('tab', { name: '运行历史' }));
    await waitFor(() =>
      expect(
        document.querySelector('[data-run-id="run-history"]'),
      ).not.toBeNull(),
    );
    const row = document.querySelector<HTMLElement>(
      '[data-run-id="run-history"]',
    )!;
    fireEvent.click(within(row).getByRole('button', { name: '查看' }));

    await waitFor(
      () =>
        expect(
          screen.getAllByText('无法读取运行信息').length,
        ).toBeGreaterThan(0),
      { timeout: 4000 },
    );
    expect(graph()).toBeVisible();
    expect(currentNodeId()).toBeNull();
    expect(screen.queryByText('未运行')).toBeNull();
    expect(screen.getByText('历史运行')).toBeVisible();
  });

  it('resets the explicit work filter to all when switching runs', async () => {
    mockHistory(
      [
        makeWork('已检查 exp-current，未标记问题标签', {
          activity: 'question_experiences',
        }),
        makeWork('已提交事实描述', {
          activity: 'edit_facts',
          action: 'edit_description',
        }),
      ],
      [
        makeWork('已整理历史输入', {
          activity: 'initialize_experience',
          action: 'prepare_input',
        }),
      ],
    );
    renderPage();

    const currentFilter = within(recordRegion()).getByLabelText(
      '筛选各状态的工作',
    );
    expect(currentFilter).toHaveValue('all');
    fireEvent.change(currentFilter, { target: { value: 'edit_facts' } });
    expect(
      within(recordRegion()).getByLabelText('筛选各状态的工作'),
    ).toHaveValue('edit_facts');

    const select = screen.getByLabelText('查看运行');
    await waitFor(() =>
      expect(
        select.querySelector('option[value="run-history"]'),
      ).not.toBeNull(),
    );
    fireEvent.change(select, { target: { value: 'run-history' } });

    await waitFor(() => expect(screen.getByText('历史运行')).toBeVisible());
    await waitFor(() =>
      expect(
        within(recordRegion()).getByText('已整理历史输入'),
      ).toBeVisible(),
    );
    expect(
      within(recordRegion()).getByLabelText('筛选各状态的工作'),
    ).toHaveValue('all');
  });

  it('never renders the removed raw diagnostics, raw progress or event timeline', () => {
    mockMonitor(makeOverview({ events: [makeWork('已检查 exp-1，未标记问题标签')] }));
    const { container } = renderPage();

    expect(screen.queryByText('原始诊断')).toBeNull();
    expect(screen.queryByText('原始进度字段')).toBeNull();
    expect(container.querySelector('.overview-diagnostics')).toBeNull();
    expect(container.querySelector('.overview-progress-grid')).toBeNull();
    expect(container.querySelector('.timeline')).toBeNull();
  });
});
