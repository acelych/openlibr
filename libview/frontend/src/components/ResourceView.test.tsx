import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { Resource } from '../api/types';
import { ResourceView } from './ResourceView';

describe('ResourceView', () => {
  it('renders tag association relation and reason as text content', () => {
    const resource: Resource = {
      id: 'exp-22222222',
      kind: 'derived',
      title: '派生经验',
      fields: {
        conclusion: '先检查队列，再推进状态。',
        tagAsso: [
          {
            tag: 'tag-abcdef12',
            name: '工作流',
            relation: 'supports',
            reason: '<b>来自本轮质疑记录</b>',
          },
        ],
      },
    };

    const { container } = render(<ResourceView resource={resource} />);

    expect(screen.getByText('工作流')).toBeInTheDocument();
    expect(screen.getByText('supports')).toBeInTheDocument();
    expect(screen.getByText('<b>来自本轮质疑记录</b>')).toBeInTheDocument();
    expect(container.querySelector('b')).toBeNull();
  });

  it('renders factual results with statements and references', () => {
    const resource: Resource = {
      id: 'exp-33333333',
      kind: 'fact',
      title: '带依据的事实',
      fields: {
        results: [
          {
            statement: '队列清空后才推进状态。',
            references: [
              { source: 'note.txt', content: '当前队列为空。' },
            ],
          },
          {
            statement: '没有引用时明确标注。',
            references: [],
          },
        ],
      },
    };

    render(<ResourceView resource={resource} />);

    expect(screen.getByText('结果')).toBeInTheDocument();
    expect(screen.getByText('队列清空后才推进状态。')).toBeInTheDocument();
    expect(
      screen.getByText('source：note.txt · content：当前队列为空。'),
    ).toBeInTheDocument();
    expect(screen.getByText('没有引用时明确标注。')).toBeInTheDocument();
    expect(screen.getByText('（无引用）')).toBeInTheDocument();
  });

  it('renders tag members from fields.members', () => {
    const resource: Resource = {
      id: 'tag-44444444',
      kind: 'tag',
      title: '工作流',
      fields: {
        name: '工作流',
        members: ['exp-11111111', 'exp-22222222'],
      },
    };

    render(<ResourceView resource={resource} />);

    expect(screen.getByText('成员')).toBeInTheDocument();
    expect(screen.getByText('exp-11111111')).toBeInTheDocument();
    expect(screen.getByText('exp-22222222')).toBeInTheDocument();
  });

  it('renders tag relations with experience, Chinese relation and reason', () => {
    const resource: Resource = {
      id: 'tag-44444444',
      kind: 'tag',
      title: '工作流',
      fields: {
        name: '工作流',
        members: ['exp-11111111', 'exp-22222222'],
        relations: [
          {
            experience: 'exp-11111111',
            relation: 'Related',
            reason: '批量大小决定处理时间。',
          },
          {
            experience: 'exp-22222222',
            relation: 'Primary',
            reason: '同一轮观测中的关联经验。',
          },
        ],
      },
    };

    render(<ResourceView resource={resource} />);

    expect(screen.getByText('经验关联')).toBeInTheDocument();
    expect(screen.getAllByText('exp-11111111').length).toBeGreaterThan(0);
    expect(screen.getAllByText('exp-22222222').length).toBeGreaterThan(0);
    expect(screen.getByText('相关')).toBeInTheDocument();
    expect(screen.getByText('主要')).toBeInTheDocument();
    expect(screen.getByText('批量大小决定处理时间。')).toBeInTheDocument();
    expect(screen.getByText('同一轮观测中的关联经验。')).toBeInTheDocument();
  });
});
