import type { EventItem } from '../api/types';
import { getMapState, MAP_STATES } from '../components/StageGraph';
import { processingStageLabel } from '../lib/status';

export const WORK_SOURCE_LIMIT = 200;
export const CLOSING_GROUP_ID = 'closing';

const CLOSING_TRIGGERS = new Set([
  'preparing_commit',
  'committing_knowledge',
  'confirming_commit',
]);

const CHAT_TRIGGERS: Record<string, string> = {
  request_received: '开始装配会话上下文',
  invocation_prepared: '开始执行会话',
  invocation_finished: '已收到执行结果',
};

const fallbackActionSummaries: Record<string, string> = {
  prepare_input: '已整理输入事实',
  tag_fact: '已提交事实标签',
  judge_current: '已提交当前经验判断',
  reorganize_tags: '已提交标签重组',
  edit_derived: '已提交派生内容维护',
  tag_derived: '已提交派生标签',
  tag_facts: '已提交事实新标签',
  edit_description: '已提交事实描述',
  compose_answer: '已提交回答',
};

const technicalMessages = new Set([
  'Run state published',
  'Starting business state Agent',
]);

const runFinishedMessages = new Set([
  '更新完成',
  '回答已完成',
  '会话已完成',
  '准备提交失败',
  '提交知识库失败',
  '确认版本失败',
  '运行失败',
  '已取消',
  '未完成',
]);

const closingFailureMessages = new Set([
  '准备提交失败',
  '提交知识库失败',
  '确认版本失败',
]);

export interface WorkEntry {
  key: string;
  timestamp: string;
  text: string;
  kind: 'work' | 'closing';
}

export interface WorkGroup {
  id: string;
  label: string;
  completed: boolean;
  entries: WorkEntry[];
}

type ClassifiedEvent =
  | {
      kind: 'work';
      activity: string;
      action: string | null;
      itemId: string | null;
      timestamp: string;
      text: string;
      key: string;
      fallback: boolean;
    }
  | {
      kind: 'completed';
      activity: string;
      action: string | null;
      itemId: string | null;
      timestamp: string;
      text: '';
      key: string;
    }
  | {
      kind: 'closing';
      activity: null;
      action: null;
      itemId: null;
      timestamp: string;
      text: string;
      key: string;
    }
  | {
      kind: 'terminal';
      activity: string | null;
      action: null;
      itemId: null;
      timestamp: string;
      text: string;
      key: string;
    };

function eventKey(event: EventItem): string {
  return [
    event.timestamp,
    event.event,
    event.trigger ?? '',
    event.activity ?? '',
    event.action ?? '',
    event.itemId ?? '',
    event.invocationId ?? '',
    event.level,
    event.message,
  ].join('\u0000');
}

function workIdentity(
  activity: string | null,
  action: string | null,
  itemId: string | null,
): string {
  return [activity ?? '', action ?? '', itemId ?? ''].join('\u0000');
}

function fallbackSummary(action: string | null): string | null {
  if (!action) {
    return null;
  }
  return fallbackActionSummaries[action] ?? null;
}

function workSummary(event: EventItem): string | null {
  if (event.event !== 'workflow_work_completed') {
    return null;
  }
  const message = event.message.trim();
  if (!message || technicalMessages.has(message)) {
    return null;
  }
  return message;
}

function classify(event: EventItem): ClassifiedEvent | null {
  const timestamp = event.timestamp;
  const key = eventKey(event);
  if (event.trigger && CLOSING_TRIGGERS.has(event.trigger)) {
    return {
      kind: 'closing',
      activity: null,
      action: null,
      itemId: null,
      timestamp,
      text: processingStageLabel(event.trigger) ?? '收尾',
      key,
    };
  }
  if (event.event === 'workflow_state_completed') {
    if (!event.activity) {
      return null;
    }
    return {
      kind: 'completed',
      activity: event.activity,
      action: event.action,
      itemId: event.itemId,
      timestamp,
      text: '',
      key,
    };
  }
  if (event.activity === 'chat' && event.trigger) {
    const chatText = CHAT_TRIGGERS[event.trigger];
    if (chatText) {
      return {
        kind: 'work',
        activity: 'chat',
        action: event.action,
        itemId: event.itemId,
        timestamp,
        text: chatText,
        key,
        fallback: false,
      };
    }
  }
  const summary = workSummary(event);
  if (summary !== null) {
    if (!event.activity) {
      return null;
    }
    return {
      kind: 'work',
      activity: event.activity,
      action: event.action,
      itemId: event.itemId,
      timestamp,
      text: summary,
      key,
      fallback: false,
    };
  }
  if (event.trigger === 'task_consumed') {
    if (!event.activity) {
      return null;
    }
    const text = fallbackSummary(event.action);
    if (!text) {
      return null;
    }
    return {
      kind: 'work',
      activity: event.activity,
      action: event.action,
      itemId: event.itemId,
      timestamp,
      text,
      key,
      fallback: true,
    };
  }
  if (event.event === 'run_finished') {
    const message = event.message.trim();
    if (!runFinishedMessages.has(message)) {
      return null;
    }
    return {
      kind: 'terminal',
      activity: event.activity,
      action: null,
      itemId: null,
      timestamp,
      text: message,
      key,
    };
  }
  return null;
}

function orderedByTime(
  records: ClassifiedEvent[],
  limit: number,
): ClassifiedEvent[] {
  return records
    .map((record, index) => ({ record, index }))
    .sort((left, right) => {
      const byTime = right.record.timestamp.localeCompare(left.record.timestamp);
      return byTime !== 0 ? byTime : left.index - right.index;
    })
    .slice(0, limit)
    .reverse()
    .map((item) => item.record);
}

function terminalTarget(
  record: Extract<ClassifiedEvent, { kind: 'terminal' }>,
  closingPresent: boolean,
): string | null {
  if (closingPresent || closingFailureMessages.has(record.text)) {
    return CLOSING_GROUP_ID;
  }
  if (record.activity === 'chat' || record.text === '会话已完成') {
    return 'chat';
  }
  if (record.activity) {
    const state = getMapState(record.activity);
    if (state && state.id !== 'idle' && state.id !== 'run_end') {
      return state.id;
    }
  }
  return null;
}

function toEntry(
  record: ClassifiedEvent,
  kind: WorkEntry['kind'],
): WorkEntry {
  return {
    key: record.key,
    timestamp: record.timestamp,
    text: record.text,
    kind,
  };
}

export function buildWorkGroups(
  events: EventItem[],
  limit = WORK_SOURCE_LIMIT,
): WorkGroup[] {
  const seen = new Set<string>();
  const classified: ClassifiedEvent[] = [];
  for (const event of events) {
    const key = eventKey(event);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    const record = classify(event);
    if (record !== null) {
      classified.push(record);
    }
  }

  const closingPresent = classified.some((record) => record.kind === 'closing');
  const summarized = new Set(
    classified
      .filter((record) => record.kind === 'work' && !record.fallback)
      .map((record) => workIdentity(record.activity, record.action, record.itemId)),
  );
  const records = orderedByTime(
    classified.filter(
      (record) =>
        record.kind !== 'work' ||
        !record.fallback ||
        !summarized.has(
          workIdentity(record.activity, record.action, record.itemId),
        ),
    ),
    limit,
  );

  const groups = new Map<string, WorkGroup>();
  const completion = new Map<string, boolean>();
  const closingEntries: WorkEntry[] = [];
  const closingResults: WorkEntry[] = [];
  const terminalByGroup = new Map<string, WorkEntry[]>();

  for (const record of records) {
    if (record.kind === 'completed') {
      completion.set(record.activity, true);
      continue;
    }
    if (record.kind === 'closing') {
      closingEntries.push(toEntry(record, 'closing'));
      continue;
    }
    if (record.kind === 'terminal') {
      const target = terminalTarget(record, closingPresent);
      if (target === null) {
        continue;
      }
      if (target === CLOSING_GROUP_ID) {
        closingResults.push(toEntry(record, 'closing'));
        continue;
      }
      const existing = terminalByGroup.get(target) ?? [];
      existing.push(toEntry(record, 'work'));
      terminalByGroup.set(target, existing);
      continue;
    }
    const state = getMapState(record.activity);
    if (!state || state.id === 'idle' || state.id === 'run_end') {
      continue;
    }
    const group = groups.get(state.id) ?? {
      id: state.id,
      label: state.label,
      completed: false,
      entries: [],
    };
    group.entries.push(toEntry(record, 'work'));
    groups.set(state.id, group);
  }

  if (!groups.has('chat') && terminalByGroup.has('chat')) {
    const state = getMapState('chat');
    if (state) {
      groups.set('chat', {
        id: state.id,
        label: state.label,
        completed: false,
        entries: [],
      });
    }
  }

  for (const group of groups.values()) {
    group.completed = completion.get(group.id) === true;
  }

  const ordered: WorkGroup[] = [];
  for (const state of MAP_STATES) {
    if (state.id === 'idle' || state.id === 'run_end') {
      continue;
    }
    const group = groups.get(state.id);
    if (!group) {
      continue;
    }
    const results = terminalByGroup.get(group.id);
    if (results) {
      group.entries.push(...results);
    }
    ordered.push(group);
  }

  if (closingEntries.length > 0 || closingResults.length > 0) {
    ordered.push({
      id: CLOSING_GROUP_ID,
      label: '收尾',
      completed: false,
      entries: [...closingEntries, ...closingResults],
    });
  }

  return ordered;
}
