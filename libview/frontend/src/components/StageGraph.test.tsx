import { act, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { LivenessStatus, Run, Stage, StageStatus } from '../api/types';
import {
  MAP_STATES,
  StageGraph,
  getMapState,
  resolveStageLocation,
} from './StageGraph';

const stageDefinitions: Array<{
  id: string;
  label: string;
  actions: string[];
}> = [
  {
    id: 'initialize_experience',
    label: '初始化经验',
    actions: ['prepare_input', 'tag_fact'],
  },
  {
    id: 'question_experiences',
    label: '经验质疑',
    actions: ['judge_current'],
  },
  {
    id: 'reorganize_prior',
    label: '先验知识重组',
    actions: ['reorganize_tags', 'edit_derived'],
  },
  {
    id: 'retag_experiences',
    label: '经验再标签化',
    actions: ['tag_derived', 'tag_facts'],
  },
  {
    id: 'edit_facts',
    label: '事实描述维护',
    actions: ['edit_description'],
  },
];

function makeStages(statuses: Record<string, StageStatus> = {}): Stage[] {
  return stageDefinitions.map((definition) => ({
    ...definition,
    description: '',
    status: statuses[definition.id] ?? 'pending',
    enteredAt: null,
    endedAt: null,
  }));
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
    current: { itemId: 'exp-1' },
    progress: {},
    checkpointPresent: true,
    historical: false,
    ...overrides,
  };
}

function renderGraph({
  run = makeRun(),
  livenessStatus = 'running',
  stages = makeStages({ question_experiences: 'active' }),
  observationStatus = 'ready',
}: {
  run?: Run | null;
  livenessStatus?: LivenessStatus;
  stages?: Stage[];
  observationStatus?: 'ready' | 'loading' | 'unavailable';
} = {}) {
  return render(
    <StageGraph
      stages={stages}
      run={run}
      livenessStatus={livenessStatus}
      observationStatus={observationStatus}
    />,
  );
}

function mapNode(container: HTMLElement, id: string): SVGGElement {
  const node = container.querySelector<SVGGElement>(`[data-map-node="${id}"]`);
  if (!node) {
    throw new Error(`missing map node ${id}`);
  }
  return node;
}

interface Box {
  left: number;
  right: number;
  centerY: number;
  width: number;
}

function nodeBox(container: HTMLElement, id: string): Box {
  const shape = mapNode(container, id).querySelector('.stage-graph__shape');
  if (!shape) {
    throw new Error(`missing shape for ${id}`);
  }
  const x = Number(shape.getAttribute('x'));
  const y = Number(shape.getAttribute('y'));
  const width = Number(shape.getAttribute('width'));
  const height = Number(shape.getAttribute('height'));
  return {
    left: x,
    right: x + width,
    centerY: y + height / 2,
    width,
  };
}

function currentIds(container: HTMLElement): string[] {
  return Array.from(
    container.querySelectorAll<SVGGElement>(
      '[data-map-node][data-current="true"]',
    ),
  ).map((node) => node.getAttribute('data-map-node') ?? '');
}

class MockResizeObserver {
  static instances: MockResizeObserver[] = [];

  readonly targets: Element[] = [];
  readonly disconnect = vi.fn();
  readonly callback: ResizeObserverCallback;

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
    MockResizeObserver.instances.push(this);
  }

  observe(target: Element): void {
    this.targets.push(target);
  }

  unobserve(): void {}

  trigger(): void {
    this.callback([], this as unknown as ResizeObserver);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  MockResizeObserver.instances = [];
});

describe('passive continuous map', () => {
  it('renders no buttons, tab stops or selection affordances', () => {
    const { container } = renderGraph();
    expect(
      container.querySelectorAll(
        'button, [role="button"], [tabindex], [aria-pressed], [aria-selected]',
      ),
    ).toHaveLength(0);
    expect(container.querySelector('.stage-graph__cursor')).not.toBeNull();
    expect(container.querySelectorAll('.stage-graph__cursor')).toHaveLength(1);
  });

  it('keeps one fixed compact canvas with three aligned lanes and clear split/merge spines', () => {
    const { container, getByText } = renderGraph();
    const svg = container.querySelector<SVGSVGElement>('.stage-graph__svg');
    expect(svg).toHaveAttribute('viewBox', '0 0 1100 320');
    expect(container.querySelectorAll('[data-map-node]')).toHaveLength(9);
    expect(container.querySelectorAll('[data-map-edge]')).toHaveLength(14);
    for (const label of ['更新 / 整理', '检索', '会话']) {
      expect(getByText(label)).toBeInTheDocument();
    }

    for (const id of [
      'idle',
      'initialize_experience',
      'question_experiences',
      'reorganize_prior',
      'retag_experiences',
      'edit_facts',
      'answer_question',
      'chat',
      'run_end',
    ]) {
      expect(mapNode(container, id)).toBeInTheDocument();
    }

    expect(nodeBox(container, 'initialize_experience').centerY).toBe(
      nodeBox(container, 'edit_facts').centerY,
    );
    expect(nodeBox(container, 'answer_question').centerY).toBeGreaterThan(
      nodeBox(container, 'initialize_experience').centerY,
    );
    expect(nodeBox(container, 'chat').centerY).toBeGreaterThan(
      nodeBox(container, 'answer_question').centerY,
    );

    const splitSpine = container.querySelector(
      '[data-map-edge="split-spine"]',
    );
    expect(splitSpine?.getAttribute('d')).toBe('M144 72 V248');
    const mergeSpine = container.querySelector(
      '[data-map-edge="merge-spine"]',
    );
    expect(mergeSpine?.getAttribute('d')).toBe('M956 72 V248');
  });

  it('centres each lane title on the shared graph axis', () => {
    const { container, getByText } = renderGraph();
    const cases = [
      ['更新 / 整理', 40, 'reorganize_prior'],
      ['检索', 128, 'answer_question'],
      ['会话', 216, 'chat'],
    ] as const;

    for (const [label, y, nodeId] of cases) {
      const title = getByText(label);
      const box = nodeBox(container, nodeId);
      const axis = box.left + box.width / 2;
      expect(Number(title.getAttribute('x'))).toBe(550);
      expect(Number(title.getAttribute('x'))).toBe(axis);
      expect(title).toHaveAttribute('text-anchor', 'middle');
      expect(Number(title.getAttribute('y'))).toBe(y);
    }
  });

  it('lays out nodes on a symmetric grid around the canvas centre', () => {
    const { container, getByText } = renderGraph();
    const width = 1100;
    const centreX = width / 2;
    const centreY = 160;

    const idleBox = nodeBox(container, 'idle');
    expect(idleBox.width).toBe(84);
    expect(idleBox.left + idleBox.width / 2).toBe(64);
    const endBox = nodeBox(container, 'run_end');
    expect(endBox.width).toBe(84);
    expect(endBox.left + endBox.width / 2).toBe(1036);

    const stateCentres = [
      'initialize_experience',
      'question_experiences',
      'reorganize_prior',
      'retag_experiences',
      'edit_facts',
    ].map((id) => {
      const box = nodeBox(container, id);
      expect(box.width).toBe(128);
      return box.left + box.width / 2;
    });
    expect(stateCentres).toEqual([246, 398, 550, 702, 854]);
    for (let index = 1; index < stateCentres.length; index += 1) {
      expect(stateCentres[index] - stateCentres[index - 1]).toBe(152);
    }

    for (const id of ['answer_question', 'chat']) {
      const box = nodeBox(container, id);
      expect(box.width).toBe(128);
      expect(box.left + box.width / 2).toBe(centreX);
    }

    expect(nodeBox(container, 'initialize_experience').centerY).toBe(72);
    expect(nodeBox(container, 'answer_question').centerY).toBe(160);
    expect(nodeBox(container, 'chat').centerY).toBe(248);
    expect(nodeBox(container, 'idle').centerY).toBe(centreY);
    expect(nodeBox(container, 'run_end').centerY).toBe(centreY);

    const laneYs = ['更新 / 整理', '检索', '会话'].map((label) =>
      Number(getByText(label).getAttribute('y')),
    );
    expect(laneYs).toEqual([40, 128, 216]);
    for (let index = 1; index < laneYs.length; index += 1) {
      expect(laneYs[index] - laneYs[index - 1]).toBe(88);
    }

    const leftEdge = Math.min(
      ...Array.from(container.querySelectorAll<SVGRectElement>(
        '.stage-graph__shape',
      )).map((shape) => Number(shape.getAttribute('x'))),
    );
    const rightEdge = Math.max(
      ...Array.from(container.querySelectorAll<SVGRectElement>(
        '.stage-graph__shape',
      )).map(
        (shape) =>
          Number(shape.getAttribute('x')) +
          Number(shape.getAttribute('width')),
      ),
    );
    expect(leftEdge + rightEdge).toBe(width);
    expect((leftEdge + rightEdge) / 2).toBe(centreX);

    for (const [edgeId, x] of [
      ['split-spine', 144],
      ['merge-spine', 956],
    ] as const) {
      expect(
        container
          .querySelector(`[data-map-edge="${edgeId}"]`)
          ?.getAttribute('d'),
      ).toBe(`M${x} 72 V248`);
    }
    expect(centreX - 144).toBe(956 - centreX);
  });

  it('terminates every arrow on a real shape boundary with a consistent port', () => {
    const { container } = renderGraph();
    const edges = Array.from(
      container.querySelectorAll<SVGPathElement>('[data-map-edge]'),
    );

    for (const edge of edges) {
      const from = edge.getAttribute('data-edge-from') ?? '';
      const to = edge.getAttribute('data-edge-to') ?? '';
      const path = edge.getAttribute('d') ?? '';

      if (edge.getAttribute('data-arrow') === 'true') {
        const target = nodeBox(container, to);
        expect(path.endsWith(`H${target.left}`)).toBe(true);
        expect(path).toContain(` ${target.centerY} H${target.left}`);
      }

      if (from !== 'split' && from !== 'merge') {
        const source = nodeBox(container, from);
        expect(path.startsWith(`M${source.right} ${source.centerY}`)).toBe(
          true,
        );
      }
    }

    const arrowed = edges.filter(
      (edge) => edge.getAttribute('data-arrow') === 'true',
    );
    expect(arrowed).toHaveLength(8);
    expect(
      arrowed.map((edge) => edge.getAttribute('data-edge-to')),
    ).toEqual([
      'initialize_experience',
      'answer_question',
      'chat',
      'question_experiences',
      'reorganize_prior',
      'retag_experiences',
      'edit_facts',
      'run_end',
    ]);
  });

  it('shows only the actual location and no static action, guard or method copy', () => {
    const { container } = renderGraph({
      run: null,
      stages: [],
      observationStatus: 'ready',
    });
    const text = container.textContent ?? '';
    for (const forbidden of [
      '内部循环',
      '内部阶段',
      '判断 → 提交',
      '获取下一项',
      '初始化已完成且会话正常结束',
      '描述维护完成且会话正常结束',
      '不等于 Git',
      '状态数据缺失',
      '未到达',
      '未知位置',
      '入口位置',
      '判断当前经验',
      '整理输入',
      '撰写回答',
      '执行中',
    ]) {
      expect(text).not.toContain(forbidden);
    }
  });
});

describe('observed runtime location', () => {
  it('shows the idle start only when observation is ready and no run exists', () => {
    const { container } = renderGraph({
      run: null,
      livenessStatus: undefined,
      stages: [],
      observationStatus: 'ready',
    });
    expect(currentIds(container)).toEqual(['idle']);
    expect(mapNode(container, 'idle').textContent).toContain('未运行');
    expect(container.querySelectorAll('.stage-graph__cursor')).toHaveLength(1);
    expect(container.textContent).not.toContain('已完成');
    expect(container.textContent).not.toContain('收尾中');
  });

  it('does not claim idle while observation is loading or unavailable', () => {
    for (const observationStatus of ['loading', 'unavailable'] as const) {
      const { container, unmount } = renderGraph({
        run: null,
        livenessStatus: undefined,
        stages: [],
        observationStatus,
      });
      expect(currentIds(container)).toEqual([]);
      expect(mapNode(container, 'idle').textContent).toContain('开始');
      unmount();
    }
  });

  it('highlights only the actual update, ask or chat location', () => {
    const ask = renderGraph({
      run: makeRun({
        operation: 'ask',
        activity: 'answer_question',
        action: 'compose_answer',
      }),
      stages: [],
    });
    expect(currentIds(ask.container)).toEqual(['answer_question']);
    ask.unmount();

    const chat = renderGraph({
      run: makeRun({
        operation: 'chat',
        activity: 'chat',
        action: 'executing',
      }),
      stages: [],
    });
    expect(currentIds(chat.container)).toEqual(['chat']);
    chat.unmount();

    const update = renderGraph({
      run: makeRun({ activity: 'reorganize_prior' }),
      stages: [],
    });
    expect(currentIds(update.container)).toEqual(['reorganize_prior']);
  });

  it('keeps finalizing, succeeded and failed at their real boundaries', () => {
    const finalizing = renderGraph({
      run: makeRun({ status: 'finalizing', activity: 'edit_facts' }),
    });
    expect(currentIds(finalizing.container)).toEqual(['run_end']);
    expect(mapNode(finalizing.container, 'run_end').textContent).toContain(
      '收尾中',
    );
    expect(finalizing.container.textContent).not.toContain('已完成');
    finalizing.unmount();

    const succeeded = renderGraph({
      run: makeRun({ status: 'succeeded', activity: 'edit_facts' }),
    });
    expect(currentIds(succeeded.container)).toEqual(['run_end']);
    expect(mapNode(succeeded.container, 'run_end').textContent).toContain(
      '已完成',
    );
    succeeded.unmount();

    const failed = renderGraph({
      run: makeRun({ status: 'failed', reason: '磁盘空间不足' }),
    });
    expect(currentIds(failed.container)).toEqual(['question_experiences']);
    expect(currentIds(failed.container)).not.toContain('run_end');
    expect(failed.container.textContent).not.toContain('已完成');
  });

  it('shows the actual closing phase for the same finalizing DTO on first pass and retry', () => {
    const phases = [
      ['preparing_commit', '准备提交'],
      ['committing_knowledge', '提交中'],
      ['confirming_commit', '确认版本'],
    ] as const;

    for (const [phase, label] of phases) {
      const { container, unmount } = renderGraph({
        run: makeRun({
          status: 'finalizing',
          activity: 'edit_facts',
          action: 'edit_description',
          current: { itemId: null, processingStage: phase },
        }),
      });
      expect(currentIds(container)).toEqual(['run_end']);
      expect(mapNode(container, 'run_end').textContent).toContain(label);
      expect(container.textContent).not.toContain('已完成');
      unmount();
    }
  });

  it('keeps Git-phase terminal runs at the closing boundary with the real failure label', () => {
    const cases = [
      ['failed', 'preparing_commit', '准备失败'],
      ['failed', 'committing_knowledge', '提交失败'],
      ['failed', 'confirming_commit', '确认失败'],
      ['cancelled', 'committing_knowledge', '已取消'],
      ['incomplete', 'confirming_commit', '未完成'],
    ] as const;

    for (const [status, phase, label] of cases) {
      const { container, unmount } = renderGraph({
        run: makeRun({
          status,
          activity: 'edit_facts',
          action: 'edit_description',
          current: { itemId: null, processingStage: phase },
        }),
      });
      expect(currentIds(container)).toEqual(['run_end']);
      const boundary = mapNode(container, 'run_end');
      expect(boundary.textContent).toContain(label);
      expect(boundary).toHaveClass('stage-graph__node--stopped');
      expect(boundary).toHaveAttribute('data-live', 'false');
      expect(container.textContent).not.toContain('已完成');
      unmount();
    }
  });

  it('does not mark a reconstructed historical closing phase as live', () => {
    const { container } = renderGraph({
      run: makeRun({
        historical: true,
        status: 'failed',
        activity: 'edit_facts',
        action: 'edit_description',
        current: { itemId: null, processingStage: 'committing_knowledge' },
      }),
    });
    expect(currentIds(container)).toEqual(['run_end']);
    expect(mapNode(container, 'run_end').textContent).toContain('提交失败');
    expect(mapNode(container, 'run_end')).toHaveAttribute('data-live', 'false');
  });

  it('keeps a general business failure on its business node instead of the closing boundary', () => {
    const { container } = renderGraph({
      run: makeRun({
        status: 'failed',
        activity: 'edit_facts',
        action: 'edit_description',
        current: { itemId: 'exp-1', processingStage: 'agent_state_finished' },
      }),
    });
    expect(currentIds(container)).toEqual(['edit_facts']);
    expect(mapNode(container, 'run_end')).toHaveAttribute(
      'data-current',
      'false',
    );
    expect(mapNode(container, 'run_end').textContent).toContain('结束');
  });

  it('marks historical and stopped locations as not live without inventing progress', () => {
    const historical = renderGraph({
      run: makeRun({ historical: true, status: 'succeeded' }),
    });
    expect(mapNode(historical.container, 'run_end')).toHaveAttribute(
      'data-live',
      'false',
    );
    historical.unmount();

    const stopped = renderGraph({
      run: makeRun({ status: 'running' }),
      livenessStatus: 'stopped',
    });
    expect(
      mapNode(stopped.container, 'question_experiences'),
    ).toHaveAttribute('data-live', 'false');
  });
});

describe('runtime boundary mapping', () => {
  it('locates a live initializing run at the start', () => {
    const { container } = renderGraph({
      run: makeRun({
        status: 'initializing',
        activity: null,
        action: null,
      }),
      livenessStatus: 'running',
      stages: [],
    });
    expect(currentIds(container)).toEqual(['idle']);
    expect(mapNode(container, 'idle')).toHaveTextContent('启动中');
    expect(mapNode(container, 'idle')).toHaveAttribute('data-live', 'true');
    expect(container.textContent).not.toContain('未运行');
  });

  it('keeps stopped or unknown initialization at the start without live progress', () => {
    for (const livenessStatus of ['stopped', 'unknown'] as const) {
      const { container, unmount } = renderGraph({
        run: makeRun({
          status: 'initializing',
          activity: null,
          action: null,
        }),
        livenessStatus,
        stages: [],
      });
      expect(currentIds(container)).toEqual(['idle']);
      expect(mapNode(container, 'idle')).toHaveTextContent('启动位置');
      expect(mapNode(container, 'idle')).toHaveAttribute('data-live', 'false');
      unmount();
    }
  });

  it('keeps early terminal failures at the start with terminal labels and tone', () => {
    const cases = [
      ['failed', '启动失败'],
      ['cancelled', '启动取消'],
      ['incomplete', '启动未完成'],
    ] as const;
    for (const [status, label] of cases) {
      const { container, unmount } = renderGraph({
        run: makeRun({ status, activity: null, action: null }),
        livenessStatus: 'stopped',
        stages: [],
      });
      expect(currentIds(container)).toEqual(['idle']);
      const idle = mapNode(container, 'idle');
      expect(idle).toHaveTextContent(label);
      expect(idle).toHaveClass('stage-graph__node--stopped');
      expect(idle).toHaveAttribute('data-live', 'false');
      unmount();
    }
  });

  it('carries a null source through finalizing to the run end', () => {
    const ids = new Set(MAP_STATES.map((state) => state.id));
    expect(
      resolveStageLocation(
        makeRun({ status: 'finalizing', activity: null, action: null }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'run_end', label: '收尾中' });
    expect(
      resolveStageLocation(
        makeRun({ status: 'succeeded', activity: null, action: null }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'run_end', label: '已完成' });
  });

  it('does not guess a stage from operation or an unknown activity', () => {
    const ids = new Set(MAP_STATES.map((state) => state.id));
    expect(
      resolveStageLocation(
        makeRun({ operation: 'chat', activity: 'unknown_activity' }),
        'running',
        ids,
        'ready',
      ),
    ).toBeNull();
    expect(
      resolveStageLocation(
        makeRun({ operation: 'chat', status: 'running', activity: null }),
        'running',
        ids,
        'ready',
      ),
    ).toBeNull();
  });

  it('locates chat while assembling context', () => {
    const { container } = renderGraph({
      run: makeRun({
        operation: 'chat',
        activity: 'chat',
        action: 'assembling',
      }),
      stages: [],
    });
    expect(currentIds(container)).toEqual(['chat']);
  });
});

describe('viewport positioning', () => {
  it('moves to the actual location only when activity or viewport changes', () => {
    MockResizeObserver.instances = [];
    vi.stubGlobal('ResizeObserver', MockResizeObserver);
    const view = render(
      <StageGraph
        stages={[]}
        run={makeRun()}
        livenessStatus="running"
        observationStatus="ready"
      />,
    );
    const container = view.container.querySelector<HTMLDivElement>(
      '.stage-graph__scroll',
    );
    if (!container) {
      throw new Error('missing scroll container');
    }
    const scrollTo = vi.fn();
    Object.defineProperty(container, 'scrollWidth', {
      configurable: true,
      value: 960,
    });
    Object.defineProperty(container, 'clientWidth', {
      configurable: true,
      value: 390,
    });
    Object.defineProperty(container, 'scrollTo', {
      configurable: true,
      value: scrollTo,
    });

    const observer = MockResizeObserver.instances[0];
    expect(observer).toBeDefined();
    expect(observer.targets).toContain(container);
    act(() => observer.trigger());
    expect(scrollTo).toHaveBeenCalledTimes(1);
    const first = scrollTo.mock.calls[0][0] as ScrollToOptions;
    expect(first.behavior).toBe('auto');
    expect(first.left).toBeCloseTo((398 / 1100) * 960 - 195, 5);

    view.rerender(
      <StageGraph
        stages={[]}
        run={makeRun()}
        livenessStatus="running"
        observationStatus="ready"
      />,
    );
    expect(scrollTo).toHaveBeenCalledTimes(1);

    container.scrollLeft = 0;
    view.rerender(
      <StageGraph
        stages={[]}
        run={makeRun()}
        livenessStatus="running"
        observationStatus="ready"
      />,
    );
    expect(scrollTo).toHaveBeenCalledTimes(1);

    view.rerender(
      <StageGraph
        stages={[]}
        run={makeRun({ activity: 'edit_facts', action: 'edit_description' })}
        livenessStatus="running"
        observationStatus="ready"
      />,
    );
    expect(scrollTo).toHaveBeenCalledTimes(2);
    expect(
      (scrollTo.mock.calls[1][0] as ScrollToOptions).left,
    ).toBeCloseTo((854 / 1100) * 960 - 195, 5);

    Object.defineProperty(container, 'clientWidth', {
      configurable: true,
      value: 500,
    });
    act(() => observer.trigger());
    expect(scrollTo).toHaveBeenCalledTimes(3);

    view.unmount();
    expect(observer.disconnect).toHaveBeenCalledTimes(1);
  });
});

describe('map contracts', () => {
  it('exports all observable nodes plus runtime boundary nodes', () => {
    expect(MAP_STATES.map((state) => state.id)).toEqual([
      'idle',
      'initialize_experience',
      'question_experiences',
      'reorganize_prior',
      'retag_experiences',
      'edit_facts',
      'answer_question',
      'chat',
      'run_end',
    ]);
    expect(getMapState('answer_question')).toMatchObject({
      label: '回溯检索',
      actions: ['compose_answer'],
    });
    expect(getMapState('chat')).toMatchObject({
      label: '会话执行',
      actions: ['assembling', 'executing', 'result_received'],
    });
    expect(getMapState('missing')).toBeUndefined();
  });

  it('resolves idle, ask, chat, run_end and stopped source locations', () => {
    const ids = new Set(MAP_STATES.map((state) => state.id));

    expect(resolveStageLocation(null, 'running', ids, 'ready')).toMatchObject({
      stageId: 'idle',
      label: '未运行',
    });
    expect(
      resolveStageLocation(null, 'running', ids, 'loading'),
    ).toBeNull();
    expect(
      resolveStageLocation(
        makeRun({ operation: 'ask', activity: 'answer_question' }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'answer_question' });
    expect(
      resolveStageLocation(
        makeRun({ operation: 'chat', activity: 'chat' }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'chat' });
    expect(
      resolveStageLocation(
        makeRun({ status: 'finalizing', activity: 'edit_facts' }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'run_end', label: '收尾中' });
    expect(
      resolveStageLocation(
        makeRun({ status: 'succeeded', activity: 'edit_facts' }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'run_end', label: '已完成' });
    expect(
      resolveStageLocation(
        makeRun({ status: 'failed', activity: 'question_experiences' }),
        'running',
        ids,
        'ready',
      ),
    ).toMatchObject({ stageId: 'question_experiences', label: '停止位置' });
    expect(
      resolveStageLocation(
        makeRun({ activity: 'compose_answer' }),
        'running',
        ids,
        'ready',
      ),
    ).toBeNull();
  });
});
