import { describe, expect, it } from 'vitest';
import type { GraphLink, GraphNode, ResourceKind } from '../api/types';
import {
  buildExperienceHyperedges,
  type LayoutPoint,
} from './hypergraphLayout';
import {
  buildKnowledgeGraphSnapshot,
  buildSpokes,
  type KnowledgeGraphSelection,
} from './knowledgeGraphModel';

function node(id: string, kind: ResourceKind): GraphNode {
  return { id, kind, title: id };
}

function link(source: string, target: string): GraphLink {
  return { source, target, relation: 'Association', reason: null };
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
});
