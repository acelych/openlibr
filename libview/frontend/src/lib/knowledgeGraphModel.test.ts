import { describe, expect, it } from 'vitest';
import type { GraphLink, GraphNode, ResourceKind } from '../api/types';
import {
  buildExperienceHyperedges,
  type ExperienceHyperedge,
  type LayoutPoint,
} from './hypergraphLayout';
import {
  buildKnowledgeGraphSnapshot,
  buildSpokes,
  selectVisibleSpokes,
  spokeWidth,
  type KnowledgeGraphSelection,
} from './knowledgeGraphModel';

function node(id: string, kind: ResourceKind): GraphNode {
  return { id, kind, title: id };
}

function link(source: string, target: string): GraphLink {
  return { source, target, relation: 'Primary', reason: null };
}

const emptySelection: KnowledgeGraphSelection = {
  selectedId: null,
  highlightedTagIds: new Set<string>(),
  highlightedHyperedgeIds: new Set<string>(),
  highlightedSpokeIds: new Set<string>(),
};

function hyperedgeNodes(
  tagIds: readonly string[],
  expectedId: string,
): ReturnType<typeof buildKnowledgeGraphSnapshot>['nodes'] {
  const nodes = [
    node('fact-a', 'fact'),
    ...tagIds.map((tagId) => node(tagId, 'tag')),
  ];
  const links = tagIds.map((tagId) => link('fact-a', tagId));
  const hyperedges = buildExperienceHyperedges(nodes, [...links].reverse());
  const positions = new Map<string, LayoutPoint>([[expectedId, { x: 12, y: 34 }]]);
  const spokes = buildSpokes(hyperedges);

  expect(spokes.every((spoke) => spoke.hyperedgeId === expectedId)).toBe(true);

  const snapshot = buildKnowledgeGraphSnapshot(
    'layout-key',
    {
      positions,
      tags: tagIds.map((tagId) => ({ id: tagId, title: tagId })),
      hyperedges,
      clusterIndexes: new Map<string, number>(),
      clusterCount: 0,
    },
    spokes,
    emptySelection,
  );
  return snapshot.nodes;
}

describe('knowledge graph hyperedge lookup', () => {
  it('does not drop a hyperedge whose id uses code point counts', () => {
    const tagIds = ['tag-1', '\uE000', '\uFF21', '\u{1F600}', '\u{20000}'];
    const expectedId =
      'hyperedge:5:tag-11:\uE0001:\uFF211:\u{1F600}1:\u{20000}';

    const nodes = hyperedgeNodes(tagIds, expectedId);
    const hyperedgeNodesOnly = nodes.filter((nodeSpec) => nodeSpec.kind === 'hyperedge');

    expect(hyperedgeNodesOnly).toHaveLength(1);
    expect(hyperedgeNodesOnly[0]).toMatchObject({
      id: expectedId,
      x: 12,
      y: 34,
    });
  });

  it('does not drop a hyperedge whose tag ids contain length prefixes', () => {
    const tagIds = ['1:a', 'a1:b', 'a', 'tag:2'];
    const expectedId = 'hyperedge:3:1:a1:a4:a1:b5:tag:2';

    const nodes = hyperedgeNodes(tagIds, expectedId);
    const hyperedgeNodesOnly = nodes.filter((nodeSpec) => nodeSpec.kind === 'hyperedge');

    expect(hyperedgeNodesOnly).toHaveLength(1);
    expect(hyperedgeNodesOnly[0]).toMatchObject({
      id: expectedId,
      x: 12,
      y: 34,
    });
  });

  it('normalizes a reversed tag-to-experience link into an experience-to-tag edge', () => {
    const nodes = [node('fact-a', 'fact'), node('tag-1', 'tag')];
    const hyperedges = buildExperienceHyperedges(nodes, [
      {
        source: 'tag-1',
        target: 'fact-a',
        relation: 'Related',
        reason: '反向输入',
      },
    ]);
    const spokes = buildSpokes(hyperedges);
    const positions = new Map<string, LayoutPoint>([
      [hyperedges[0].id, { x: 0, y: 0 }],
      ['tag-1', { x: 10, y: 0 }],
    ]);

    const snapshot = buildKnowledgeGraphSnapshot(
      'layout-key',
      {
        positions,
        tags: [{ id: 'tag-1', title: 'tag-1' }],
        hyperedges,
        clusterIndexes: new Map<string, number>(),
        clusterCount: 1,
      },
      spokes,
      emptySelection,
    );

    expect(snapshot.edges).toHaveLength(1);
    expect(snapshot.edges[0]).toMatchObject({
      source: hyperedges[0].id,
      target: 'tag-1',
      relation: 'Related',
      dashed: true,
      composite: false,
    });
  });
});

describe('spoke styling', () => {
  const compositeHyperedge: ExperienceHyperedge = {
    id: 'hyperedge:2:tag-a3:tag-b',
    tagIds: ['tag-a', 'tag-b'],
    experienceIds: ['exp-1', 'exp-2'],
    entries: [
      { experienceId: 'exp-1', tagId: 'tag-a', relation: 'Primary', reason: null },
      { experienceId: 'exp-1', tagId: 'tag-b', relation: 'Related', reason: null },
      { experienceId: 'exp-2', tagId: 'tag-a', relation: 'Related', reason: null },
      { experienceId: 'exp-2', tagId: 'tag-b', relation: 'Primary', reason: null },
    ],
    count: 2,
  };

  it('drops specific relations on composite spokes and keeps them on single spokes', () => {
    const composite = buildSpokes([compositeHyperedge]);
    expect(composite).toHaveLength(2);
    expect(composite.every((spoke) => spoke.composite)).toBe(true);
    expect(composite.every((spoke) => spoke.relation === null)).toBe(true);

    const single = buildSpokes([
      {
        ...compositeHyperedge,
        id: 'single',
        experienceIds: ['exp-1'],
        entries: compositeHyperedge.entries.filter(
          (entry) => entry.experienceId === 'exp-1',
        ),
        count: 1,
      },
    ]);
    expect(single.every((spoke) => spoke.composite)).toBe(false);
    expect(single.map((spoke) => spoke.relation).sort()).toEqual([
      'Primary',
      'Related',
    ]);
  });

  it('scales composite spoke width and adds width when highlighted', () => {
    expect(spokeWidth(1, false, false)).toBe(1.3);
    expect(spokeWidth(2, false, true)).toBeCloseTo(3.1, 5);
    expect(spokeWidth(4, true, true)).toBeCloseTo(5.4, 5);
    expect(spokeWidth(100, false, true)).toBe(7);
  });

  it('keeps incident spokes when capping a dense hyperedge', () => {
    const first: ExperienceHyperedge = {
      id: 'hyperedge-first',
      tagIds: ['tag-1', 'tag-2', 'tag-3'],
      experienceIds: ['exp-1'],
      entries: ['tag-1', 'tag-2', 'tag-3'].map((tagId) => ({
        experienceId: 'exp-1',
        tagId,
        relation: 'Primary',
        reason: null,
      })),
      count: 1,
    };
    const second: ExperienceHyperedge = {
      id: 'hyperedge-second',
      tagIds: ['tag-4', 'tag-5', 'tag-6'],
      experienceIds: ['exp-2'],
      entries: ['tag-4', 'tag-5', 'tag-6'].map((tagId) => ({
        experienceId: 'exp-2',
        tagId,
        relation: 'Primary',
        reason: null,
      })),
      count: 1,
    };
    const spokes = buildSpokes([first, second]);

    const visible = selectVisibleSpokes(spokes, 3, 'hyperedge-second', second, null);

    expect(visible).toHaveLength(3);
    expect(visible.every((spoke) => spoke.hyperedgeId === 'hyperedge-second')).toBe(
      true,
    );
  });
});
