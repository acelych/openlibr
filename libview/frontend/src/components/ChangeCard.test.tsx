import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { Change, Resource } from '../api/types';
import { ChangeCard } from './ChangeCard';

const afterResource: Resource = {
  id: 'exp-11111111',
  kind: 'fact',
  title: '事实甲',
  fields: {
    title: '事实甲',
    cue: '运行后的提示',
    facts: ['alpha', 'beta'],
  },
};

const beforeResource: Resource = {
  id: 'exp-11111111',
  kind: 'fact',
  title: '事实甲',
  fields: {
    title: '事实甲',
    cue: '运行前的提示',
    facts: ['alpha'],
  },
};

describe('ChangeCard', () => {
  it('shows added objects without inventing a before resource', () => {
    const change: Change = {
      id: 'exp-11111111',
      kind: 'fact',
      change: 'added',
      title: '事实甲',
      fields: ['cue'],
      before: null,
      after: afterResource,
    };

    render(<ChangeCard change={change} defaultOpen />);

    expect(screen.getByText('新增')).toBeInTheDocument();
    expect(screen.getAllByText('事实甲').length).toBeGreaterThan(0);
    expect(screen.getByText('运行后的提示')).toBeInTheDocument();
    expect(screen.getAllByText('变更前不存在').length).toBeGreaterThan(0);
  });

  it('renders field-level before and after values for updates', () => {
    const change: Change = {
      id: 'exp-11111111',
      kind: 'fact',
      change: 'updated',
      title: '事实甲',
      fields: ['cue', 'facts'],
      before: beforeResource,
      after: afterResource,
    };

    render(<ChangeCard change={change} defaultOpen />);

    expect(screen.getByText('更新')).toBeInTheDocument();
    expect(screen.getByText('运行前的提示')).toBeInTheDocument();
    expect(screen.getByText('运行后的提示')).toBeInTheDocument();
    expect(screen.getAllByText('alpha').length).toBeGreaterThan(0);
    expect(screen.getByText('beta')).toBeInTheDocument();
  });

  it('shows a reason-only tag change through the relations field', () => {
    const before: Resource = {
      id: 'tag-55555555',
      kind: 'tag',
      title: '工作流',
      fields: {
        name: '工作流',
        members: ['exp-11111111'],
        relations: [
          {
            experience: 'exp-11111111',
            relation: 'Related',
            reason: '旧理由',
          },
        ],
      },
    };
    const after: Resource = {
      ...before,
      fields: {
        ...before.fields,
        relations: [
          {
            experience: 'exp-11111111',
            relation: 'Related',
            reason: '新理由',
          },
        ],
      },
    };
    const change: Change = {
      id: 'tag-55555555',
      kind: 'tag',
      change: 'updated',
      title: '工作流',
      fields: ['relations'],
      before,
      after,
    };

    render(<ChangeCard change={change} defaultOpen />);

    expect(screen.getAllByText('经验关联').length).toBeGreaterThan(0);
    expect(screen.getByText('旧理由')).toBeInTheDocument();
    expect(screen.getByText('新理由')).toBeInTheDocument();
    expect(screen.getAllByText('相关').length).toBe(2);
  });
});
