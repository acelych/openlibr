import { describe, expect, it } from 'vitest';
import {
  actionLabel,
  changeLabel,
  changeTone,
  closingStageShortLabel,
  isClosingProcessingStage,
  isInlineOperation,
  isRunInFlight,
  kindLabel,
  livenessTone,
  networkStatusLabel,
  operationLabel,
  processingStageLabel,
  runStatusLabel,
  runStatusTone,
  stageStatusLabel,
  stageTone,
} from './status';

describe('run and stage display state', () => {
  it('maps raw statuses to restrained display tones', () => {
    expect(runStatusTone('succeeded')).toBe('positive');
    expect(runStatusTone('failed')).toBe('danger');
    expect(runStatusTone('running')).toBe('active');
    expect(runStatusTone('finalizing')).toBe('info');
    expect(runStatusTone('unknown-value')).toBe('neutral');
    expect(runStatusLabel('incomplete')).toBe('未完成');
    expect(runStatusLabel('finalizing')).toBe('收尾中');
    expect(runStatusLabel('mystery')).toBe('mystery');
    expect(runStatusLabel(null)).toBe('未知');
  });

  it('translates the three real closing phases without inventing others', () => {
    expect(processingStageLabel('preparing_commit')).toBe('准备提交');
    expect(processingStageLabel('committing_knowledge')).toBe('提交知识库');
    expect(processingStageLabel('confirming_commit')).toBe('确认版本');
    expect(processingStageLabel('waiting_agent')).toBeNull();
    expect(processingStageLabel(null)).toBeNull();
    expect(closingStageShortLabel('committing_knowledge')).toBe('提交中');
    expect(closingStageShortLabel('waiting_agent')).toBeNull();
    expect(isClosingProcessingStage('confirming_commit')).toBe(true);
    expect(isClosingProcessingStage('waiting_agent')).toBe(false);
  });

  it('only considers known in-flight statuses active', () => {
    expect(isRunInFlight('running')).toBe(true);
    expect(isRunInFlight('initializing')).toBe(true);
    expect(isRunInFlight('finalizing')).toBe(true);
    expect(isRunInFlight('succeeded')).toBe(false);
    expect(isRunInFlight('failed')).toBe(false);
    expect(isRunInFlight(null)).toBe(false);
  });

  it('does not use completed styling for unknown stages', () => {
    expect(stageTone('completed')).toBe('positive');
    expect(stageTone('active')).toBe('active');
    expect(stageTone('stopped')).toBe('danger');
    expect(stageTone('pending')).toBe('neutral');
    expect(stageStatusLabel('stopped')).toBe('停止位置');
  });

  it('renders stage actions in Chinese while keeping the raw action available', () => {
    expect(actionLabel('prepare_input')).toBe('整理输入');
    expect(actionLabel('judge_current')).toBe('判断当前经验');
    expect(actionLabel('edit_description')).toBe('维护事实描述');
    expect(actionLabel('assembling')).toBe('装配上下文');
    expect(actionLabel('future_action')).toBe('future_action');
    expect(actionLabel(null)).toBe('—');
  });
});

describe('resource and network wording', () => {
  it('keeps knowledge kinds and changes distinct', () => {
    expect(kindLabel('fact')).toBe('事实');
    expect(kindLabel('derived')).toBe('派生');
    expect(kindLabel('tag')).toBe('标签');
    expect(changeLabel('added')).toBe('新增');
    expect(changeTone('deleted')).toBe('danger');
  });

  it('marks unknown liveness as warning, not stopped', () => {
    expect(livenessTone('running')).toBe('active');
    expect(livenessTone('stopped')).toBe('neutral');
    expect(livenessTone('unknown')).toBe('warn');
  });

  it('describes inline operations without inventing update states', () => {
    expect(isInlineOperation('ask')).toBe(true);
    expect(isInlineOperation('chat')).toBe(true);
    expect(isInlineOperation('add')).toBe(false);
    expect(operationLabel('ask')).toBe('ask 问答');
    expect(operationLabel(null)).toBe('未知入口');
  });

  it('labels unavailable network observation honestly', () => {
    expect(networkStatusLabel('observed')).toBe('已观测');
    expect(networkStatusLabel('idle')).toBe('空闲');
    expect(networkStatusLabel('unavailable')).toBe('无法观测');
  });
});
