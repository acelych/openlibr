import type {
  ChangeDirection,
  ChangeKind,
  LivenessStatus,
  NetworkStatus,
  ResourceKind,
  StageStatus,
} from '../api/types';

export type Tone =
  | 'positive'
  | 'active'
  | 'danger'
  | 'warn'
  | 'neutral'
  | 'info';

const runStatusLabels: Record<string, string> = {
  initializing: '初始化中',
  running: '运行中',
  finalizing: '收尾中',
  succeeded: '已成功',
  incomplete: '未完成',
  failed: '已失败',
  cancelled: '已取消',
};

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) {
    return '未知';
  }
  return runStatusLabels[status] ?? status;
}

export function runStatusTone(
  status: string | null | undefined,
): Tone {
  switch (status) {
    case 'succeeded':
      return 'positive';
    case 'running':
    case 'initializing':
      return 'active';
    case 'finalizing':
      return 'info';
    case 'incomplete':
    case 'cancelled':
      return 'warn';
    case 'failed':
      return 'danger';
    default:
      return 'neutral';
  }
}

export function isRunInFlight(runStatus: string | null | undefined): boolean {
  return (
    runStatus === 'running' ||
    runStatus === 'initializing' ||
    runStatus === 'finalizing'
  );
}

const processingStageLabels: Record<string, string> = {
  preparing_commit: '准备提交',
  committing_knowledge: '提交知识库',
  confirming_commit: '确认版本',
};

const closingStageShortLabels: Record<string, string> = {
  preparing_commit: '准备提交',
  committing_knowledge: '提交中',
  confirming_commit: '确认版本',
};

export function processingStageLabel(
  stage: string | null | undefined,
): string | null {
  if (!stage) {
    return null;
  }
  return processingStageLabels[stage] ?? null;
}

export function closingStageShortLabel(
  stage: string | null | undefined,
): string | null {
  if (!stage) {
    return null;
  }
  return closingStageShortLabels[stage] ?? null;
}

export function isClosingProcessingStage(
  stage: string | null | undefined,
): boolean {
  return Boolean(stage && stage in processingStageLabels);
}

const stageStatusLabels: Record<StageStatus, string> = {
  pending: '未到达',
  active: '当前活跃',
  completed: '已完成',
  stopped: '停止位置',
};

export function stageStatusLabel(status: StageStatus): string {
  return stageStatusLabels[status];
}

export function stageTone(status: StageStatus): Tone {
  switch (status) {
    case 'completed':
      return 'positive';
    case 'active':
      return 'active';
    case 'stopped':
      return 'danger';
    default:
      return 'neutral';
  }
}

const livenessLabels: Record<LivenessStatus, string> = {
  running: '运行中',
  stopped: '已停止',
  unknown: '未知',
};

export function livenessLabel(status: LivenessStatus): string {
  return livenessLabels[status];
}

export function livenessTone(status: LivenessStatus): Tone {
  switch (status) {
    case 'running':
      return 'active';
    case 'stopped':
      return 'neutral';
    default:
      return 'warn';
  }
}

const kindLabels: Record<ResourceKind, string> = {
  fact: '事实',
  derived: '派生',
  tag: '标签',
};

export function kindLabel(kind: ResourceKind): string {
  return kindLabels[kind];
}

export function kindTone(kind: ResourceKind): Tone {
  switch (kind) {
    case 'fact':
      return 'info';
    case 'derived':
      return 'active';
    case 'tag':
      return 'warn';
  }
}

const changeLabels: Record<ChangeDirection, string> = {
  added: '新增',
  updated: '更新',
  deleted: '删除',
};

export function changeLabel(change: ChangeDirection): string {
  return changeLabels[change];
}

export function changeTone(change: ChangeDirection): Tone {
  switch (change) {
    case 'added':
      return 'positive';
    case 'updated':
      return 'info';
    case 'deleted':
      return 'danger';
  }
}

export function changeKindLabel(kind: ChangeKind): string {
  return kindLabel(kind);
}

export function eventLevelTone(level: string | null | undefined): Tone {
  switch ((level ?? '').toLowerCase()) {
    case 'error':
    case 'critical':
      return 'danger';
    case 'warning':
    case 'warn':
      return 'warn';
    case 'debug':
      return 'neutral';
    default:
      return 'info';
  }
}

export function networkStatusLabel(status: NetworkStatus): string {
  switch (status) {
    case 'observed':
      return '已观测';
    case 'idle':
      return '空闲';
    case 'unavailable':
      return '无法观测';
  }
}

export function networkStatusTone(status: NetworkStatus): Tone {
  switch (status) {
    case 'observed':
      return 'active';
    case 'idle':
      return 'neutral';
    case 'unavailable':
      return 'warn';
  }
}

const actionLabels: Record<string, string> = {
  prepare_input: '整理输入',
  tag_fact: '判定事实标签',
  judge_current: '判断当前经验',
  reorganize_tags: '重组标签',
  edit_derived: '维护派生内容',
  tag_derived: '判定派生标签',
  tag_facts: '判定事实标签',
  edit_description: '维护事实描述',
  compose_answer: '撰写回答',
  assembling: '装配上下文',
  executing: '执行中',
  result_received: '已收到结果',
};

export function actionLabel(action: string | null | undefined): string {
  if (!action) {
    return '—';
  }
  return actionLabels[action] ?? action;
}

export function operationLabel(operation: string | null | undefined): string {
  if (!operation) {
    return '未知入口';
  }
  if (operation === 'ask') {
    return 'ask 问答';
  }
  if (operation === 'chat') {
    return 'chat 对话';
  }
  return operation;
}

export function isInlineOperation(operation: string | null | undefined): boolean {
  return operation === 'ask' || operation === 'chat';
}
