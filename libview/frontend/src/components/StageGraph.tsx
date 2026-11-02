import { useLayoutEffect, useRef, useState } from 'react';
import type { LivenessStatus, Run, Stage } from '../api/types';
import {
  closingStageShortLabel,
  isClosingProcessingStage,
} from '../lib/status';
import './StageGraph.css';

export type ObservationStatus = 'ready' | 'loading' | 'unavailable';

export interface MapStateDefinition {
  id: string;
  label: string;
  actions: readonly string[];
}

export const MAP_STATES: readonly MapStateDefinition[] = [
  { id: 'idle', label: '未运行', actions: [] },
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
  {
    id: 'answer_question',
    label: '回溯检索',
    actions: ['compose_answer'],
  },
  {
    id: 'chat',
    label: '会话执行',
    actions: ['assembling', 'executing', 'result_received'],
  },
  { id: 'run_end', label: '结束', actions: [] },
];

const MAP_STATE_BY_ID = new Map(MAP_STATES.map((state) => [state.id, state]));

export function getMapState(id: string): MapStateDefinition | undefined {
  return MAP_STATE_BY_ID.get(id);
}

export interface StageLocation {
  stageId: string;
  live: boolean;
  label: string;
}

const TERMINAL_RUN_STATUSES = new Set([
  'succeeded',
  'incomplete',
  'failed',
  'cancelled',
]);

const FAILURE_STATUSES = new Set(['failed', 'cancelled', 'incomplete']);

const START_FAILURE_LABELS: Record<string, string> = {
  failed: '启动失败',
  cancelled: '启动取消',
  incomplete: '启动未完成',
};

const CLOSING_FAILURE_LABELS: Record<string, string> = {
  preparing_commit: '准备失败',
  committing_knowledge: '提交失败',
  confirming_commit: '确认失败',
};

function closingFailureLabel(status: string, phase: string): string {
  if (status === 'cancelled') {
    return '已取消';
  }
  if (status === 'incomplete') {
    return '未完成';
  }
  return CLOSING_FAILURE_LABELS[phase] ?? '停止位置';
}

export function resolveStageLocation(
  run: Run | null | undefined,
  livenessStatus: LivenessStatus | undefined,
  stageIds?: ReadonlySet<string>,
  observationStatus?: ObservationStatus,
): StageLocation | null {
  if (!run) {
    return observationStatus === 'ready'
      ? { stageId: 'idle', live: false, label: '未运行' }
      : null;
  }
  const processingStage = run.current?.processingStage ?? null;
  const closingPhase = isClosingProcessingStage(processingStage);
  if (run.status === 'finalizing') {
    return {
      stageId: 'run_end',
      live: false,
      label:
        (closingPhase ? closingStageShortLabel(processingStage) : null) ??
        '收尾中',
    };
  }
  if (run.status === 'succeeded') {
    return { stageId: 'run_end', live: false, label: '已完成' };
  }
  if (
    run.status &&
    FAILURE_STATUSES.has(run.status) &&
    closingPhase &&
    processingStage
  ) {
    return {
      stageId: 'run_end',
      live: false,
      label: closingFailureLabel(run.status, processingStage),
    };
  }
  const activity = run.activity;
  const known =
    activity !== null &&
    (getMapState(activity) !== undefined || stageIds?.has(activity) === true);
  if (activity === null) {
    if (run.status === 'initializing') {
      const live = !run.historical && livenessStatus === 'running';
      return {
        stageId: 'idle',
        live,
        label: live ? '启动中' : '启动位置',
      };
    }
    if (run.status && FAILURE_STATUSES.has(run.status)) {
      return {
        stageId: 'idle',
        live: false,
        label: START_FAILURE_LABELS[run.status],
      };
    }
    return null;
  }
  if (!known || activity === 'idle' || activity === 'run_end') {
    return null;
  }
  if (run.historical) {
    return { stageId: activity, live: false, label: '历史停留位置' };
  }
  if (run.status && TERMINAL_RUN_STATUSES.has(run.status)) {
    return { stageId: activity, live: false, label: '停止位置' };
  }
  if (livenessStatus === 'unknown') {
    return { stageId: activity, live: false, label: '最后确认位置' };
  }
  if (livenessStatus === 'stopped') {
    return { stageId: activity, live: false, label: '停留位置' };
  }
  if (livenessStatus === 'running') {
    return { stageId: activity, live: true, label: '当前位置' };
  }
  return { stageId: activity, live: false, label: '最后确认位置' };
}

interface NodeBox {
  x: number;
  y: number;
  width: number;
  height: number;
  boundary?: boolean;
}

const GRAPH_WIDTH = 1100;
const GRAPH_HEIGHT = 320;
const SPLIT_X = 144;
const MERGE_X = 956;

const NODE_LAYOUT: Record<string, NodeBox> = {
  idle: { x: 64, y: 160, width: 84, height: 40, boundary: true },
  initialize_experience: { x: 246, y: 72, width: 128, height: 40 },
  question_experiences: { x: 398, y: 72, width: 128, height: 40 },
  reorganize_prior: { x: 550, y: 72, width: 128, height: 40 },
  retag_experiences: { x: 702, y: 72, width: 128, height: 40 },
  edit_facts: { x: 854, y: 72, width: 128, height: 40 },
  answer_question: { x: 550, y: 160, width: 128, height: 40 },
  chat: { x: 550, y: 248, width: 128, height: 40 },
  run_end: { x: 1036, y: 160, width: 84, height: 40, boundary: true },
};

interface EdgeLayout {
  id: string;
  from: string;
  to: string;
  path: string;
  kind: 'start' | 'split' | 'chain' | 'merge';
  arrow: boolean;
}

function left(box: NodeBox): number {
  return box.x - box.width / 2;
}

function right(box: NodeBox): number {
  return box.x + box.width / 2;
}

function edgeLayout(): EdgeLayout[] {
  const nodes = NODE_LAYOUT;
  return [
    {
      id: 'idle->split',
      from: 'idle',
      to: 'split',
      path: `M${right(nodes.idle)} ${nodes.idle.y} H${SPLIT_X}`,
      kind: 'start',
      arrow: false,
    },
    {
      id: 'split-spine',
      from: 'split',
      to: 'split',
      path: `M${SPLIT_X} ${nodes.initialize_experience.y} V${nodes.chat.y}`,
      kind: 'split',
      arrow: false,
    },
    {
      id: 'split->initialize_experience',
      from: 'split',
      to: 'initialize_experience',
      path: `M${SPLIT_X} ${nodes.initialize_experience.y} H${left(nodes.initialize_experience)}`,
      kind: 'split',
      arrow: true,
    },
    {
      id: 'split->answer_question',
      from: 'split',
      to: 'answer_question',
      path: `M${SPLIT_X} ${nodes.answer_question.y} H${left(nodes.answer_question)}`,
      kind: 'split',
      arrow: true,
    },
    {
      id: 'split->chat',
      from: 'split',
      to: 'chat',
      path: `M${SPLIT_X} ${nodes.chat.y} H${left(nodes.chat)}`,
      kind: 'split',
      arrow: true,
    },
    {
      id: 'initialize_experience->question_experiences',
      from: 'initialize_experience',
      to: 'question_experiences',
      path: `M${right(nodes.initialize_experience)} ${nodes.initialize_experience.y} H${left(nodes.question_experiences)}`,
      kind: 'chain',
      arrow: true,
    },
    {
      id: 'question_experiences->reorganize_prior',
      from: 'question_experiences',
      to: 'reorganize_prior',
      path: `M${right(nodes.question_experiences)} ${nodes.question_experiences.y} H${left(nodes.reorganize_prior)}`,
      kind: 'chain',
      arrow: true,
    },
    {
      id: 'reorganize_prior->retag_experiences',
      from: 'reorganize_prior',
      to: 'retag_experiences',
      path: `M${right(nodes.reorganize_prior)} ${nodes.reorganize_prior.y} H${left(nodes.retag_experiences)}`,
      kind: 'chain',
      arrow: true,
    },
    {
      id: 'retag_experiences->edit_facts',
      from: 'retag_experiences',
      to: 'edit_facts',
      path: `M${right(nodes.retag_experiences)} ${nodes.retag_experiences.y} H${left(nodes.edit_facts)}`,
      kind: 'chain',
      arrow: true,
    },
    {
      id: 'edit_facts->merge',
      from: 'edit_facts',
      to: 'merge',
      path: `M${right(nodes.edit_facts)} ${nodes.edit_facts.y} H${MERGE_X}`,
      kind: 'merge',
      arrow: false,
    },
    {
      id: 'answer_question->merge',
      from: 'answer_question',
      to: 'merge',
      path: `M${right(nodes.answer_question)} ${nodes.answer_question.y} H${MERGE_X}`,
      kind: 'merge',
      arrow: false,
    },
    {
      id: 'chat->merge',
      from: 'chat',
      to: 'merge',
      path: `M${right(nodes.chat)} ${nodes.chat.y} H${MERGE_X}`,
      kind: 'merge',
      arrow: false,
    },
    {
      id: 'merge-spine',
      from: 'merge',
      to: 'merge',
      path: `M${MERGE_X} ${nodes.edit_facts.y} V${nodes.chat.y}`,
      kind: 'merge',
      arrow: false,
    },
    {
      id: 'merge->run_end',
      from: 'merge',
      to: 'run_end',
      path: `M${MERGE_X} ${nodes.run_end.y} H${left(nodes.run_end)}`,
      kind: 'merge',
      arrow: true,
    },
  ];
}

function nodeLabel(
  definition: MapStateDefinition,
  idle: boolean,
  run: Run | null,
  location: StageLocation | null,
): string {
  if (definition.id === 'idle') {
    if (location?.stageId === 'idle') {
      return location.label;
    }
    return idle ? '未运行' : '开始';
  }
  if (definition.id === 'run_end') {
    if (location?.stageId === 'run_end') {
      return location.label;
    }
    if (run?.status === 'succeeded') {
      return '已完成';
    }
    return '结束';
  }
  return definition.label;
}

function locationTone(
  location: StageLocation | null,
  run: Run | null,
): string | null {
  if (!location) {
    return null;
  }
  if (run?.status && FAILURE_STATUSES.has(run.status)) {
    return 'stopped';
  }
  if (location.stageId === 'idle') {
    if (run?.status === 'initializing') {
      return location.live ? 'live' : 'frozen';
    }
    return 'idle';
  }
  if (location.stageId === 'run_end') {
    return run?.status === 'succeeded' ? 'success' : 'end';
  }
  return location.live ? 'live' : 'frozen';
}

function ArrowDefs(): JSX.Element {
  return (
    <defs>
      <marker
        id="stage-graph-arrow"
        viewBox="0 0 10 10"
        refX="9"
        refY="5"
        markerWidth="7"
        markerHeight="7"
        orient="auto"
      >
        <path className="stage-graph__arrow" d="M0 0L10 5L0 10Z" />
      </marker>
    </defs>
  );
}

function GraphNode({
  definition,
  box,
  label,
  current,
  tone,
  live,
}: {
  definition: MapStateDefinition;
  box: NodeBox;
  label: string;
  current: boolean;
  tone: string | null;
  live: boolean;
}): JSX.Element {
  const shapeLeft = left(box);
  const shapeTop = box.y - box.height / 2;
  const radius = box.boundary ? box.height / 2 : 6;
  return (
    <g
      className={[
        'stage-graph__node',
        tone ? `stage-graph__node--${tone}` : '',
        current ? 'stage-graph__node--current' : '',
      ]
        .filter(Boolean)
        .join(' ')}
      data-map-node={definition.id}
      data-current={current ? 'true' : 'false'}
      data-live={live ? 'true' : 'false'}
    >
      {current ? (
        <rect
          className="stage-graph__cursor"
          x={shapeLeft - 5}
          y={shapeTop - 5}
          width={box.width + 10}
          height={box.height + 10}
          rx={radius + 5}
        />
      ) : null}
      <rect
        className="stage-graph__shape"
        x={shapeLeft}
        y={shapeTop}
        width={box.width}
        height={box.height}
        rx={radius}
      />
      <text
        className="stage-graph__label"
        x={box.x}
        y={box.y + 1}
        textAnchor="middle"
        dominantBaseline="middle"
      >
        {label}
      </text>
    </g>
  );
}

const LANE_LABELS = [
  { label: '更新 / 整理', y: 40 },
  { label: '检索', y: 128 },
  { label: '会话', y: 216 },
] as const;

export function StageGraph({
  stages,
  run = null,
  livenessStatus,
  observationStatus,
}: {
  stages: Stage[];
  run?: Run | null;
  livenessStatus?: LivenessStatus;
  observationStatus?: ObservationStatus;
}): JSX.Element {
  const stageById = new Map(stages.map((stage) => [stage.id, stage]));
  const location = resolveStageLocation(
    run,
    livenessStatus,
    undefined,
    observationStatus,
  );
  const idle = observationStatus === 'ready' && run === null;
  const tone = locationTone(location, run);
  const targetId = location?.stageId ?? null;
  const edges = edgeLayout();
  const scrollRef = useRef<HTMLDivElement>(null);
  const lastTargetRef = useRef<string | null>(null);
  const lastViewportRef = useRef(0);
  const [viewportWidth, setViewportWidth] = useState(0);

  useLayoutEffect(() => {
    const container = scrollRef.current;
    if (!container) {
      return;
    }
    const measure = (): void => {
      const width = container.clientWidth;
      setViewportWidth((previous) => (previous === width ? previous : width));
    };
    measure();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure);
      return () => window.removeEventListener('resize', measure);
    }
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    const container = scrollRef.current;
    if (!container || viewportWidth <= 0) {
      return;
    }
    if (targetId === null) {
      lastTargetRef.current = null;
      lastViewportRef.current = viewportWidth;
      return;
    }
    if (
      lastTargetRef.current === targetId &&
      lastViewportRef.current === viewportWidth
    ) {
      return;
    }
    lastTargetRef.current = targetId;
    lastViewportRef.current = viewportWidth;
    const overflow = container.scrollWidth - container.clientWidth;
    const box = NODE_LAYOUT[targetId];
    if (overflow <= 1 || !box) {
      return;
    }
    const center = (box.x / GRAPH_WIDTH) * container.scrollWidth;
    const leftOffset = Math.max(
      0,
      Math.min(overflow, center - container.clientWidth / 2),
    );
    if (typeof container.scrollTo === 'function') {
      container.scrollTo({ left: leftOffset, behavior: 'auto' });
    }
  }, [targetId, viewportWidth]);

  return (
    <div className="stage-graph">
      <div className="stage-graph__scroll" ref={scrollRef}>
        <svg
          className="stage-graph__svg"
          viewBox={`0 0 ${GRAPH_WIDTH} ${GRAPH_HEIGHT}`}
          preserveAspectRatio="xMidYMid meet"
          role="group"
          aria-label="OpenLibr 运行状态图"
        >
          <ArrowDefs />
          {LANE_LABELS.map((lane) => (
            <text
              className="stage-graph__lane"
              key={lane.label}
              x={GRAPH_WIDTH / 2}
              y={lane.y}
              textAnchor="middle"
            >
              {lane.label}
            </text>
          ))}
          {edges.map((edge) => (
            <path
              key={edge.id}
              className={`stage-graph__edge stage-graph__edge--${edge.kind}`}
              d={edge.path}
              markerEnd={
                edge.arrow ? 'url(#stage-graph-arrow)' : undefined
              }
              data-map-edge={edge.id}
              data-edge-from={edge.from}
              data-edge-to={edge.to}
              data-edge-kind={edge.kind}
              data-arrow={edge.arrow ? 'true' : 'false'}
            />
          ))}
          {MAP_STATES.map((definition) => {
            const box = NODE_LAYOUT[definition.id];
            const current = location?.stageId === definition.id;
            const label =
              stageById.get(definition.id)?.label ??
              nodeLabel(definition, idle, run, location);
            return (
              <GraphNode
                key={definition.id}
                definition={definition}
                box={box}
                label={label}
                current={current}
                tone={current ? tone : null}
                live={current ? location?.live === true : false}
              />
            );
          })}
        </svg>
      </div>
    </div>
  );
}
