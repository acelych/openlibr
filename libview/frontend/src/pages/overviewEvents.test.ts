import { describe, expect, it } from 'vitest';
import type { EventItem } from '../api/types';
import {
  buildWorkGroups,
  CLOSING_GROUP_ID,
  WORK_SOURCE_LIMIT,
} from './overviewEvents';

function event(overrides: Partial<EventItem> = {}): EventItem {
  return {
    timestamp: '2026-10-31T12:00:00.000Z',
    event: 'state_changed',
    trigger: 'task_consumed',
    activity: 'question_experiences',
    action: 'judge_current',
    itemId: 'exp-1',
    invocationId: 'inv-1',
    level: 'INFO',
    message: 'Run state published',
    ...overrides,
  };
}

function work(
  message: string,
  overrides: Partial<EventItem> = {},
): EventItem {
  return event({
    event: 'workflow_work_completed',
    trigger: null,
    action: 'judge_current',
    message,
    ...overrides,
  });
}

function stateCompleted(
  activity: string,
  overrides: Partial<EventItem> = {},
): EventItem {
  return event({
    event: 'workflow_state_completed',
    trigger: null,
    activity,
    message: '本状态工作已完成',
    ...overrides,
  });
}

describe('work groups', () => {
  it('groups actual business summaries by state in workflow order', () => {
    const groups = buildWorkGroups([
      work('已检查 exp-2（第二条），未标记问题标签', {
        timestamp: '2026-10-31T12:00:03.000Z',
        itemId: 'exp-2',
      }),
      work('已整理 2 条事实', {
        timestamp: '2026-10-31T12:00:02.000Z',
        activity: 'initialize_experience',
        action: 'prepare_input',
        itemId: 'exp-1',
      }),
      work('已检查 exp-1（第一条），标记 1 个问题标签', {
        timestamp: '2026-10-31T12:00:01.000Z',
        itemId: 'exp-1',
      }),
    ]);

    expect(groups.map((group) => group.label)).toEqual([
      '初始化经验',
      '经验质疑',
    ]);
    expect(groups[0].entries.map((entry) => entry.text)).toEqual([
      '已整理 2 条事实',
    ]);
    expect(groups[1].entries.map((entry) => entry.text)).toEqual([
      '已检查 exp-1（第一条），标记 1 个问题标签',
      '已检查 exp-2（第二条），未标记问题标签',
    ]);
    expect(groups[1].entries[0].text).toContain('exp-1');
  });

  it('marks completion only from workflow_state_completed', () => {
    const groups = buildWorkGroups([
      stateCompleted('question_experiences'),
      work('已检查 exp-1，未标记问题标签'),
      event({
        event: 'state_changed',
        trigger: 'agent_state_finished',
        message: 'Agent stopped',
      }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].completed).toBe(true);

    const withoutCompletion = buildWorkGroups([
      work('已检查 exp-1，未标记问题标签'),
      event({
        event: 'workflow_state_completed',
        trigger: null,
        activity: 'edit_facts',
        message: '本状态工作已完成',
      }),
    ]);
    expect(withoutCompletion[0].completed).toBe(false);
  });

  it('hides technical and unknown events instead of exposing English raw messages', () => {
    const groups = buildWorkGroups([
      event({
        event: 'run_finished',
        trigger: null,
        message: 'Run state published',
      }),
      event({
        event: 'state_changed',
        trigger: 'agent_state_started',
        message: 'Starting business state Agent',
      }),
      event({
        event: 'diagnostic',
        trigger: 'custom_trigger',
        message: 'Actual diagnostic message',
      }),
      work('Run state published'),
    ]);

    expect(groups).toEqual([]);
  });

  it('orders same-millisecond work old-to-new in API reverse order without dropping entries', () => {
    const groups = buildWorkGroups([
      work('已检查 exp-b', {
        timestamp: '2026-10-31T12:00:00.000Z',
        itemId: 'exp-b',
      }),
      work('已检查 exp-a', {
        timestamp: '2026-10-31T12:00:00.000Z',
        itemId: 'exp-a',
      }),
    ]);

    expect(groups[0].entries).toHaveLength(2);
    expect(groups[0].entries.map((entry) => entry.text)).toEqual([
      '已检查 exp-a',
      '已检查 exp-b',
    ]);
  });

  it('groups the three real chat phases without restoring technical agent events', () => {
    const groups = buildWorkGroups([
      event({
        timestamp: '2026-10-31T12:00:03.000Z',
        activity: 'chat',
        action: 'invocation_finished',
        trigger: 'invocation_finished',
        message: '已收到执行结果',
      }),
      event({
        timestamp: '2026-10-31T12:00:02.000Z',
        activity: 'chat',
        action: 'executing',
        trigger: 'invocation_prepared',
        message: '开始执行会话',
      }),
      event({
        timestamp: '2026-10-31T12:00:01.000Z',
        activity: 'chat',
        action: 'assembling',
        trigger: 'request_received',
        message: '开始装配会话上下文',
      }),
      event({
        timestamp: '2026-10-31T12:00:04.000Z',
        activity: 'chat',
        trigger: 'agent_state_started',
        message: 'Starting business state Agent',
      }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].label).toBe('会话执行');
    expect(groups[0].completed).toBe(false);
    expect(groups[0].entries.map((entry) => entry.text)).toEqual([
      '开始装配会话上下文',
      '开始执行会话',
      '已收到执行结果',
    ]);
  });

  it('appends a normalized run result to its actual group without marking completion', () => {
    const groups = buildWorkGroups([
      work('已检查 exp-1，未标记问题标签', {
        timestamp: '2026-10-31T12:00:01.000Z',
        activity: 'question_experiences',
        action: 'judge_current',
        itemId: 'exp-1',
      }),
      event({
        timestamp: '2026-10-31T12:00:02.000Z',
        event: 'run_finished',
        trigger: null,
        activity: 'question_experiences',
        action: 'judge_current',
        message: '运行失败',
      }),
      event({
        timestamp: '2026-10-31T12:00:03.000Z',
        event: 'run_finished',
        trigger: null,
        activity: 'chat',
        message: '会话已完成',
      }),
      event({
        timestamp: '2026-10-31T12:00:04.000Z',
        event: 'run_finished',
        trigger: null,
        activity: 'chat',
        message: 'Run state published',
      }),
    ]);

    const question = groups.find((group) => group.id === 'question_experiences');
    expect(question?.entries.map((entry) => entry.text)).toEqual([
      '已检查 exp-1，未标记问题标签',
      '运行失败',
    ]);
    expect(question?.completed).toBe(false);

    const chat = groups.find((group) => group.id === 'chat');
    expect(chat?.entries.map((entry) => entry.text)).toEqual(['会话已完成']);
    expect(chat?.completed).toBe(false);
  });

  it('puts run results with closing phases or known closing failures into closing', () => {
    const withPhase = buildWorkGroups([
      event({
        timestamp: '2026-10-31T12:00:01.000Z',
        trigger: 'confirming_commit',
        activity: 'edit_facts',
        action: 'edit_description',
        message: 'Run state published',
      }),
      event({
        timestamp: '2026-10-31T12:00:02.000Z',
        event: 'run_finished',
        trigger: null,
        activity: 'edit_facts',
        message: '更新完成',
      }),
    ]);
    expect(
      withPhase.find((group) => group.id === CLOSING_GROUP_ID)?.entries.map(
        (entry) => entry.text,
      ),
    ).toEqual(['确认版本', '更新完成']);

    const knownFailure = buildWorkGroups([
      event({
        timestamp: '2026-10-31T12:00:02.000Z',
        event: 'run_finished',
        trigger: null,
        activity: 'edit_facts',
        message: '提交知识库失败',
      }),
    ]);
    expect(knownFailure).toHaveLength(1);
    expect(knownFailure[0].id).toBe(CLOSING_GROUP_ID);
    expect(knownFailure[0].entries.map((entry) => entry.text)).toEqual([
      '提交知识库失败',
    ]);
  });

  it('falls back to a conservative Chinese action summary for old consumed tasks', () => {
    const groups = buildWorkGroups([
      event({
        event: 'state_changed',
        trigger: 'task_consumed',
        activity: 'edit_facts',
        action: 'edit_description',
        itemId: 'exp-42',
        message: 'Run state published',
      }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].label).toBe('事实描述维护');
    expect(groups[0].entries).toHaveLength(1);
    expect(groups[0].entries[0].text).toBe('已提交事实描述');
    expect(groups[0].entries[0].text).not.toContain('exp-42');
    expect(groups[0].entries[0].text).not.toContain('标签');
  });

  it('does not use the fallback when the real business summary exists', () => {
    const groups = buildWorkGroups([
      work('已检查 exp-1（第一条），未标记问题标签', {
        timestamp: '2026-10-31T12:00:02.000Z',
      }),
      event({
        timestamp: '2026-10-31T12:00:01.000Z',
        trigger: 'task_consumed',
        action: 'judge_current',
        itemId: 'exp-1',
      }),
    ]);

    expect(groups[0].entries).toHaveLength(1);
    expect(groups[0].entries[0].text).toBe(
      '已检查 exp-1（第一条），未标记问题标签',
    );
  });

  it('groups the three closing phases separately, including known commit failure', () => {
    const groups = buildWorkGroups([
      event({
        timestamp: '2026-10-31T12:00:04.000Z',
        trigger: 'confirming_commit',
        activity: 'edit_facts',
        action: 'edit_description',
        message: 'Run state published',
      }),
      event({
        timestamp: '2026-10-31T12:00:03.000Z',
        trigger: 'committing_knowledge',
        activity: 'edit_facts',
        action: 'edit_description',
        message: 'Run state published',
      }),
      event({
        timestamp: '2026-10-31T12:00:02.000Z',
        trigger: 'preparing_commit',
        activity: 'edit_facts',
        action: 'edit_description',
        message: 'Run state published',
      }),
      work('已提交事实描述', {
        timestamp: '2026-10-31T12:00:01.000Z',
        activity: 'edit_facts',
        action: 'edit_description',
      }),
    ]);

    const closing = groups.find((group) => group.id === CLOSING_GROUP_ID);
    expect(closing?.label).toBe('收尾');
    expect(closing?.entries.map((entry) => entry.text)).toEqual([
      '准备提交',
      '提交知识库',
      '确认版本',
    ]);
    expect(
      groups.find((group) => group.id === 'edit_facts')?.entries.map(
        (entry) => entry.text,
      ),
    ).toEqual(['已提交事实描述']);
  });

  it('keeps only exact duplicates out and caps the source records', () => {
    const duplicate = work('已检查 exp-1，未标记问题标签');
    const events = [duplicate, { ...duplicate }];
    expect(buildWorkGroups(events)[0].entries).toHaveLength(1);

    const many = Array.from({ length: WORK_SOURCE_LIMIT + 5 }, (_, index) =>
      work(`已检查 exp-${index}`, {
        timestamp: new Date(
          Date.UTC(2026, 9, 31, 12, 0, 0, index),
        ).toISOString(),
        itemId: `exp-${index}`,
      }),
    );
    const capped = buildWorkGroups(many);
    expect(capped[0].entries).toHaveLength(WORK_SOURCE_LIMIT);
    expect(capped[0].entries[0].text).toBe('已检查 exp-5');
    expect(capped[0].entries.at(-1)?.text).toBe(
      `已检查 exp-${WORK_SOURCE_LIMIT + 4}`,
    );
  });
});
