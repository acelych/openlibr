import { describe, expect, it } from 'vitest';
import type { GraphLink, GraphNode } from '../api/types';
import {
  DEFAULT_LAYOUT_HEIGHT,
  DEFAULT_LAYOUT_WIDTH,
  filterBipartiteLinks,
  knowledgeNodeDimensions,
  layoutKnowledgeGraph,
  selectKnowledgeGraphWindow,
} from './knowledgeLayout';

const nodes: GraphNode[] = [
  { id: 'fact-1', kind: 'fact', title: '事实一' },
  { id: 'fact-2', kind: 'fact', title: '事实二' },
  { id: 'fact-3', kind: 'fact', title: '事实三' },
  { id: 'fact-isolated', kind: 'fact', title: '孤立事实' },
  { id: 'derived-1', kind: 'derived', title: '派生一' },
  { id: 'derived-2', kind: 'derived', title: '派生二' },
  { id: 'tag-1', kind: 'tag', title: '标签一' },
  { id: 'tag-2', kind: 'tag', title: '标签二' },
  { id: 'tag-3', kind: 'tag', title: '标签三' },
  { id: 'tag-isolated', kind: 'tag', title: '孤立标签' },
];

const links: GraphLink[] = [
  { source: 'fact-1', target: 'tag-1', relation: 'Association', reason: '关联一' },
  { source: 'fact-1', target: 'tag-2', relation: 'Dependency', reason: '依赖一' },
  { source: 'derived-1', target: 'tag-1', relation: 'Association', reason: '关联二' },
  { source: 'fact-2', target: 'tag-1', relation: 'Association', reason: '关联三' },
  { source: 'fact-2', target: 'tag-3', relation: 'Association', reason: '关联四' },
  { source: 'derived-2', target: 'tag-3', relation: 'Generalization', reason: '泛化一' },
  { source: 'fact-3', target: 'tag-2', relation: 'Aggregation', reason: '聚合一' },
];

function distance(
  a: { x: number; y: number },
  b: { x: number; y: number },
): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function expectNoRectangleOverlap(
  graphNodes: readonly GraphNode[],
  positions: Map<string, { x: number; y: number }>,
): void {
  for (let index = 0; index < graphNodes.length; index += 1) {
    for (let other = index + 1; other < graphNodes.length; other += 1) {
      const a = graphNodes[index];
      const b = graphNodes[other];
      const aSize = knowledgeNodeDimensions(a.kind);
      const bSize = knowledgeNodeDimensions(b.kind);
      const aPoint = positions.get(a.id)!;
      const bPoint = positions.get(b.id)!;
      const separatedX = Math.abs(aPoint.x - bPoint.x) >= (aSize.width + bSize.width) / 2;
      const separatedY = Math.abs(aPoint.y - bPoint.y) >= (aSize.height + bSize.height) / 2;
      expect(
        separatedX || separatedY,
        `${a.id} overlaps ${b.id}`,
      ).toBe(true);
    }
  }
}

function connectedNodes(): GraphNode[] {
  const ids = new Set<string>();
  for (const link of links) {
    ids.add(link.source);
    ids.add(link.target);
  }
  return nodes.filter((node) => ids.has(node.id));
}

function compareIds(left: string, right: string): number {
  if (left < right) {
    return -1;
  }
  if (left > right) {
    return 1;
  }
  return 0;
}

function positionSignature(
  graphNodes: readonly GraphNode[],
  positions: Map<string, { x: number; y: number }>,
): string {
  return [...graphNodes]
    .map((node) => node.id)
    .sort(compareIds)
    .map((id) => {
      const point = positions.get(id)!;
      return `${id}:${point.x}:${point.y}`;
    })
    .join('|');
}

function firstRectangleOverlap(
  graphNodes: readonly GraphNode[],
  positions: Map<string, { x: number; y: number }>,
): string | null {
  for (let index = 0; index < graphNodes.length; index += 1) {
    for (let other = index + 1; other < graphNodes.length; other += 1) {
      const a = graphNodes[index];
      const b = graphNodes[other];
      const aSize = knowledgeNodeDimensions(a.kind);
      const bSize = knowledgeNodeDimensions(b.kind);
      const aPoint = positions.get(a.id)!;
      const bPoint = positions.get(b.id)!;
      const overlapsX =
        Math.abs(aPoint.x - bPoint.x) < (aSize.width + bSize.width) / 2;
      const overlapsY =
        Math.abs(aPoint.y - bPoint.y) < (aSize.height + bSize.height) / 2;
      if (overlapsX && overlapsY) {
        return `${a.id} overlaps ${b.id}`;
      }
    }
  }
  return null;
}

function boundsSize(
  graphNodes: readonly GraphNode[],
  positions: Map<string, { x: number; y: number }>,
): { width: number; height: number } {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of graphNodes) {
    const point = positions.get(node.id)!;
    const dimensions = knowledgeNodeDimensions(node.kind);
    minX = Math.min(minX, point.x - dimensions.width / 2);
    minY = Math.min(minY, point.y - dimensions.height / 2);
    maxX = Math.max(maxX, point.x + dimensions.width / 2);
    maxY = Math.max(maxY, point.y + dimensions.height / 2);
  }
  return { width: maxX - minX, height: maxY - minY };
}

function fullLinkKey(link: GraphLink): string {
  return `${link.source}\u0000${link.target}\u0000${link.relation}\u0000${
    link.reason ?? ''
  }`;
}

function windowSignature(
  window: ReturnType<typeof selectKnowledgeGraphWindow>,
): string {
  return `${window.nodes.map((node) => node.id).join(',')}|${window.links
    .map(fullLinkKey)
    .join(',')}|${window.hiddenNodeCount}`;
}

function buildLargeGraph(): {
  nodes: GraphNode[];
  links: GraphLink[];
} {
  const tagCount = 40;
  const experienceCount = 1160;
  const isolatedCount = 40;
  const largeNodes: GraphNode[] = [];
  const largeLinks: GraphLink[] = [];

  for (let index = 0; index < tagCount; index += 1) {
    largeNodes.push({
      id: `tag-${String(index).padStart(3, '0')}`,
      kind: 'tag',
      title: `标签 ${index}`,
    });
  }

  for (let index = 0; index < experienceCount; index += 1) {
    const id = `exp-${String(index).padStart(4, '0')}`;
    largeNodes.push({
      id,
      kind: index % 2 === 0 ? 'fact' : 'derived',
      title: `经验 ${index}`,
    });
    const groupOffset = (index % 2) * (tagCount / 2);
    const tagIndex =
      groupOffset + (index % (tagCount / 2));
    largeLinks.push({
      source: id,
      target: `tag-${String(tagIndex).padStart(3, '0')}`,
      relation: index % 3 === 0 ? 'Association' : 'Dependency',
      reason: `主关联 ${index}`,
    });
    if (index % 4 === 0) {
      const extraIndex =
        groupOffset + ((index * 7 + 1) % (tagCount / 2));
      largeLinks.push({
        source: id,
        target: `tag-${String(extraIndex).padStart(3, '0')}`,
        relation: 'Generalization',
        reason: `扩展关联 ${index}`,
      });
    }
  }

  for (let index = 0; index < isolatedCount; index += 1) {
    largeNodes.push({
      id: `isolated-${String(index).padStart(3, '0')}`,
      kind: index % 3 === 0 ? 'tag' : 'fact',
      title: `孤立 ${index}`,
    });
  }

  return { nodes: largeNodes, links: largeLinks };
}

describe('knowledge layout', () => {
  it('produces identical positions for identical input and input order', () => {
    const first = layoutKnowledgeGraph(nodes, links);
    const second = layoutKnowledgeGraph(nodes, links);

    for (const node of nodes) {
      expect(second.get(node.id)).toEqual(first.get(node.id));
    }

    const reordered = layoutKnowledgeGraph(
      [...nodes].reverse(),
      [...links].reverse(),
    );
    for (const node of nodes) {
      expect(reordered.get(node.id)).toEqual(first.get(node.id));
    }
  });

  it('builds a connected mixed network instead of two fixed title-sorted columns', () => {
    const positions = layoutKnowledgeGraph(nodes, links);
    const connected = connectedNodes();
    const facts = connected
      .filter((node) => node.kind === 'fact')
      .map((node) => positions.get(node.id)!);
    const tags = connected
      .filter((node) => node.kind === 'tag')
      .map((node) => positions.get(node.id)!);

    const distinctX = new Set(
      [...facts, ...tags].map((point) => Math.round(point.x)),
    );
    expect(distinctX.size).toBeGreaterThan(4);

    const factXs = facts.map((point) => point.x);
    const tagXs = tags.map((point) => point.x);
    expect(Math.min(...factXs)).toBeLessThan(Math.max(...tagXs));
    expect(Math.min(...tagXs)).toBeLessThan(Math.max(...factXs));

    const distinctPositions = new Set(
      connected.map((node) => {
        const point = positions.get(node.id)!;
        return `${point.x},${point.y}`;
      }),
    );
    expect(distinctPositions.size).toBe(connected.length);
  });

  it('keeps rendered node rectangles separated', () => {
    const positions = layoutKnowledgeGraph(nodes, links);
    expectNoRectangleOverlap(nodes, positions);
  });

  it('keeps existing positions when connected nodes are appended', () => {
    const base = layoutKnowledgeGraph(nodes, links);
    const appendedNode: GraphNode = {
      id: 'fact-4',
      kind: 'fact',
      title: '事实四',
    };
    const appendedLink: GraphLink = {
      source: 'fact-4',
      target: 'tag-2',
      relation: 'Association',
      reason: '新增关联',
    };

    const appended = layoutKnowledgeGraph(
      [...nodes, appendedNode],
      [...links, appendedLink],
      { previousPositions: base },
    );

    for (const node of nodes) {
      expect(appended.get(node.id)).toEqual(base.get(node.id));
    }
    expect(appended.get(appendedNode.id)).toBeDefined();
    expectNoRectangleOverlap([...nodes, appendedNode], appended);
  });

  it('centers the focused node and places its neighbors on one radial ring', () => {
    const positions = layoutKnowledgeGraph(nodes, links, { focusId: 'tag-1' });
    const center = positions.get('tag-1')!;
    expect(center.x).toBeCloseTo(DEFAULT_LAYOUT_WIDTH / 2);
    expect(center.y).toBeCloseTo(DEFAULT_LAYOUT_HEIGHT / 2);

    const neighborIds = ['fact-1', 'derived-1', 'fact-2'];
    const distances = neighborIds.map((id) =>
      distance(center, positions.get(id)!),
    );
    expect(distances[0]).toBeGreaterThan(0);
    for (const value of distances) {
      expect(value).toBeCloseTo(distances[0]);
    }
  });

  it('keeps placed radial focus nodes fixed when new neighbors are appended', () => {
    const baseNodes = nodes.filter((node) =>
      ['tag-1', 'fact-1', 'derived-1', 'fact-2'].includes(node.id),
    );
    const baseLinks = links.filter(
      (link) => link.source === 'tag-1' || link.target === 'tag-1',
    );
    const base = layoutKnowledgeGraph(baseNodes, baseLinks, {
      focusId: 'tag-1',
    });

    const appendedNode: GraphNode = {
      id: 'fact-4',
      kind: 'fact',
      title: '事实四',
    };
    const appendedLink: GraphLink = {
      source: 'fact-4',
      target: 'tag-1',
      relation: 'Association',
      reason: '新增关联',
    };
    const appended = layoutKnowledgeGraph(
      [...baseNodes, appendedNode],
      [...baseLinks, appendedLink],
      { focusId: 'tag-1', previousPositions: base },
    );

    for (const node of baseNodes) {
      expect(appended.get(node.id)).toEqual(base.get(node.id));
    }
    expect(appended.get(appendedNode.id)).toBeDefined();
    expectNoRectangleOverlap([...baseNodes, appendedNode], appended);
  });

  it('keeps distinct parallel edges when relation or reason differs', () => {
    const parallel: GraphLink[] = [
      { source: 'fact-1', target: 'tag-1', relation: 'Association', reason: '同关系不同理由' },
      { source: 'fact-1', target: 'tag-1', relation: 'Dependency', reason: '同理由不同关系' },
      { source: 'fact-1', target: 'tag-1', relation: 'Association', reason: '关联一' },
    ];
    expect(filterBipartiteLinks(nodes, parallel)).toHaveLength(3);
  });

  it('returns an empty graph window for non-positive budgets', () => {
    for (const budget of [0, -5]) {
      const window = selectKnowledgeGraphWindow(nodes, links, budget);
      expect(window.nodes).toEqual([]);
      expect(window.links).toEqual([]);
      expect(window.hiddenNodeCount).toBe(nodes.length);
    }
  });

  it('returns the full graph in stable order when budget is sufficient', () => {
    const window = selectKnowledgeGraphWindow(nodes, links, nodes.length);
    expect(window.hiddenNodeCount).toBe(0);
    expect(window.nodes.map((node) => node.id)).toEqual(
      nodes.map((node) => node.id).sort(compareIds),
    );
    expect(window.links.map(fullLinkKey)).toEqual(
      links.map(fullLinkKey).sort(compareIds),
    );

    const reordered = selectKnowledgeGraphWindow(
      [...nodes].reverse(),
      [...links].reverse(),
      nodes.length,
    );
    expect(windowSignature(reordered)).toBe(windowSignature(window));
  });

  it('selects by connected topology instead of slicing by id', () => {
    const topologyNodes: GraphNode[] = [
      { id: 'a-isolated', kind: 'fact', title: '孤立 A' },
      { id: 'b-isolated', kind: 'fact', title: '孤立 B' },
      { id: 'c-tag', kind: 'tag', title: '标签 C' },
      { id: 'd-fact', kind: 'fact', title: '事实 D' },
      { id: 'e-fact', kind: 'fact', title: '事实 E' },
      { id: 'f-tag', kind: 'tag', title: '标签 F' },
      { id: 'g-fact', kind: 'fact', title: '事实 G' },
    ];
    const topologyLinks: GraphLink[] = [
      { source: 'd-fact', target: 'c-tag', relation: 'Association', reason: null },
      { source: 'e-fact', target: 'c-tag', relation: 'Association', reason: null },
      { source: 'g-fact', target: 'f-tag', relation: 'Dependency', reason: null },
    ];

    const window = selectKnowledgeGraphWindow(
      topologyNodes,
      topologyLinks,
      3,
    );
    expect(window.nodes.map((node) => node.id)).toEqual([
      'c-tag',
      'd-fact',
      'e-fact',
    ]);
    expect(window.hiddenNodeCount).toBe(4);

    const prioritized = selectKnowledgeGraphWindow(
      topologyNodes,
      topologyLinks,
      2,
      'g-fact',
    );
    const prioritizedIds = prioritized.nodes.map((node) => node.id);
    expect(prioritizedIds).toContain('g-fact');
    expect(prioritizedIds).toContain('f-tag');
    expect(prioritizedIds).not.toContain('c-tag');
  });

  it('fills connected nodes before isolated ones and keeps edge endpoints complete', () => {
    const connectedCount = connectedNodes().length;
    const connectedWindow = selectKnowledgeGraphWindow(
      nodes,
      links,
      connectedCount,
    );
    expect(
      connectedWindow.nodes.some((node) => node.title.includes('孤立')),
    ).toBe(false);

    const withOneIsolated = selectKnowledgeGraphWindow(
      nodes,
      links,
      connectedCount + 1,
    );
    const isolatedIds = withOneIsolated.nodes
      .filter((node) => node.title.includes('孤立'))
      .map((node) => node.id);
    expect(isolatedIds).toEqual(['tag-isolated']);

    const window = selectKnowledgeGraphWindow(nodes, links, 4);
    const selectedIds = new Set(window.nodes.map((node) => node.id));
    for (const link of window.links) {
      expect(selectedIds.has(link.source)).toBe(true);
      expect(selectedIds.has(link.target)).toBe(true);
    }
    for (const link of links) {
      if (selectedIds.has(link.source) && selectedIds.has(link.target)) {
        expect(window.links.map(fullLinkKey)).toContain(fullLinkKey(link));
      }
    }
  });

  it('keeps graph window selection deterministic for shuffled input', () => {
    const first = selectKnowledgeGraphWindow(nodes, links, 5, 'fact-3');
    const reordered = selectKnowledgeGraphWindow(
      [...nodes].reverse(),
      [...links].reverse(),
      5,
      'fact-3',
    );
    expect(windowSignature(reordered)).toBe(windowSignature(first));
  });

  it('selects deterministic windows from more than a thousand nodes', () => {
    const large = buildLargeGraph();
    const budget = 400;
    const window = selectKnowledgeGraphWindow(
      large.nodes,
      large.links,
      budget,
      'exp-0050',
    );
    expect(window.nodes).toHaveLength(budget);
    expect(window.hiddenNodeCount).toBe(large.nodes.length - budget);
    expect(window.nodes.map((node) => node.id)).toContain('exp-0050');
    expect(window.nodes.some((node) => node.kind === 'tag')).toBe(true);
    expect(
      window.nodes.some((node) => node.id.startsWith('isolated-')),
    ).toBe(false);

    const selectedIds = new Set(window.nodes.map((node) => node.id));
    for (const link of window.links) {
      expect(selectedIds.has(link.source)).toBe(true);
      expect(selectedIds.has(link.target)).toBe(true);
    }

    const reordered = selectKnowledgeGraphWindow(
      [...large.nodes].reverse(),
      [...large.links].reverse(),
      budget,
      'exp-0050',
    );
    expect(windowSignature(reordered)).toBe(windowSignature(window));
  });

  it('normalizes and sorts bipartite edges by full key', () => {
    const mixed: GraphLink[] = [
      { source: 'tag-1', target: 'fact-1', relation: 'Association', reason: '同一条' },
      { source: 'fact-1', target: 'tag-1', relation: 'Association', reason: '同一条' },
      { source: 'tag-1', target: 'fact-1', relation: 'Dependency', reason: '同一条' },
    ];
    const filtered = filterBipartiteLinks(nodes, mixed);
    expect(filtered).toHaveLength(2);
    for (const link of filtered) {
      const sourceKind = nodes.find((node) => node.id === link.source)!.kind;
      const targetKind = nodes.find((node) => node.id === link.target)!.kind;
      expect(sourceKind === 'tag' ? targetKind !== 'tag' : targetKind === 'tag').toBe(true);
      expect(sourceKind).not.toBe('tag');
    }
    const keys = filtered.map(fullLinkKey);
    expect(keys).toEqual([...keys].sort(compareIds));
  });

  it('keeps a high-degree tag hub compact across multiple rings', () => {
    const hub: GraphNode = { id: 'hub-tag', kind: 'tag', title: '中心标签' };
    const hubNodes: GraphNode[] = [hub];
    const hubLinks: GraphLink[] = [];
    for (let index = 0; index < 820; index += 1) {
      const id = `hub-exp-${String(index).padStart(4, '0')}`;
      hubNodes.push({
        id,
        kind: index % 2 === 0 ? 'fact' : 'derived',
        title: `邻居 ${index}`,
      });
      hubLinks.push({
        source: id,
        target: hub.id,
        relation: 'Association',
        reason: `中心关联 ${index}`,
      });
    }

    const full = layoutKnowledgeGraph(hubNodes, hubLinks);
    const fullSize = boundsSize(hubNodes, full);
    expect(fullSize.width).toBeLessThan(15000);
    expect(fullSize.height).toBeLessThan(15000);
    expect(firstRectangleOverlap(hubNodes, full)).toBeNull();

    const focused = layoutKnowledgeGraph(hubNodes, hubLinks, {
      focusId: hub.id,
    });
    const focusedSize = boundsSize(hubNodes, focused);
    expect(focusedSize.width).toBeLessThan(15000);
    expect(focusedSize.height).toBeLessThan(15000);
    expect(firstRectangleOverlap(hubNodes, focused)).toBeNull();
  });

  it('packs batches of disconnected additions into a near-square grid', () => {
    const baseNodes: GraphNode[] = [
      { id: 'base-tag', kind: 'tag', title: '基础标签' },
      { id: 'base-fact', kind: 'fact', title: '基础事实' },
    ];
    const baseLinks: GraphLink[] = [
      {
        source: 'base-fact',
        target: 'base-tag',
        relation: 'Association',
        reason: null,
      },
    ];
    const base = layoutKnowledgeGraph(baseNodes, baseLinks);
    const appendedNodes: GraphNode[] = [];
    for (let index = 0; index < 1000; index += 1) {
      appendedNodes.push({
        id: `batch-${String(index).padStart(4, '0')}`,
        kind: index % 3 === 0 ? 'tag' : 'fact',
        title: `批量 ${index}`,
      });
    }

    const next = layoutKnowledgeGraph(
      [...baseNodes, ...appendedNodes],
      baseLinks,
      { previousPositions: base },
    );
    for (const node of baseNodes) {
      expect(next.get(node.id)).toEqual(base.get(node.id));
    }
    const batchSize = boundsSize(appendedNodes, next);
    expect(batchSize.width).toBeLessThan(8000);
    expect(batchSize.height).toBeLessThan(8000);
    const ratio =
      Math.max(batchSize.width, batchSize.height) /
      Math.min(batchSize.width, batchSize.height);
    expect(ratio).toBeLessThan(1.2);
    expect(
      firstRectangleOverlap([...baseNodes, ...appendedNodes], next),
    ).toBeNull();
  });

  it('packs multiple components deterministically without overlap', () => {
    const multiNodes: GraphNode[] = [];
    const multiLinks: GraphLink[] = [];
    for (let component = 0; component < 6; component += 1) {
      const tagId = `multi-tag-${component}`;
      multiNodes.push({
        id: tagId,
        kind: 'tag',
        title: `分量标签 ${component}`,
      });
      for (let member = 0; member < component + 2; member += 1) {
        const id = `multi-${component}-${member}`;
        multiNodes.push({
          id,
          kind: member % 2 === 0 ? 'fact' : 'derived',
          title: `分量 ${component} 成员 ${member}`,
        });
        multiLinks.push({
          source: id,
          target: tagId,
          relation: 'Association',
          reason: `${component}-${member}`,
        });
      }
    }
    for (let index = 0; index < 12; index += 1) {
      multiNodes.push({
        id: `multi-isolated-${String(index).padStart(2, '0')}`,
        kind: 'fact',
        title: `分量孤立 ${index}`,
      });
    }

    const first = layoutKnowledgeGraph(multiNodes, multiLinks);
    const reordered = layoutKnowledgeGraph(
      [...multiNodes].reverse(),
      [...multiLinks].reverse(),
    );
    expect(positionSignature(multiNodes, reordered)).toBe(
      positionSignature(multiNodes, first),
    );
    expect(firstRectangleOverlap(multiNodes, first)).toBeNull();
  });

  it('recenters the focus and preserves old relative positions when appending', () => {
    const baseNodes = nodes.filter((node) =>
      ['tag-1', 'fact-1', 'derived-1', 'fact-2'].includes(node.id),
    );
    const baseLinks = links.filter(
      (link) => link.source === 'tag-1' || link.target === 'tag-1',
    );
    const base = layoutKnowledgeGraph(baseNodes, baseLinks, {
      focusId: 'tag-1',
    });
    const shifted = new Map<string, { x: number; y: number }>();
    for (const [id, point] of base) {
      shifted.set(id, { x: point.x + 420, y: point.y - 260 });
    }

    const appendedNode: GraphNode = {
      id: 'fact-4',
      kind: 'fact',
      title: '事实四',
    };
    const appendedLink: GraphLink = {
      source: 'fact-4',
      target: 'tag-1',
      relation: 'Association',
      reason: '新增关联',
    };
    const next = layoutKnowledgeGraph(
      [...baseNodes, appendedNode],
      [...baseLinks, appendedLink],
      { focusId: 'tag-1', previousPositions: shifted },
    );

    const center = next.get('tag-1')!;
    expect(center.x).toBeCloseTo(DEFAULT_LAYOUT_WIDTH / 2);
    expect(center.y).toBeCloseTo(DEFAULT_LAYOUT_HEIGHT / 2);
    const previousCenter = shifted.get('tag-1')!;
    const offsetX = DEFAULT_LAYOUT_WIDTH / 2 - previousCenter.x;
    const offsetY = DEFAULT_LAYOUT_HEIGHT / 2 - previousCenter.y;
    for (const node of baseNodes) {
      const before = shifted.get(node.id)!;
      const after = next.get(node.id)!;
      expect(after.x).toBeCloseTo(before.x + offsetX);
      expect(after.y).toBeCloseTo(before.y + offsetY);
    }
    expect(
      firstRectangleOverlap([...baseNodes, appendedNode], next),
    ).toBeNull();
  });

  it('lays out more than a thousand nodes deterministically without overlap', () => {
    const large = buildLargeGraph();
    const first = layoutKnowledgeGraph(large.nodes, large.links);
    const reordered = layoutKnowledgeGraph(
      [...large.nodes].reverse(),
      [...large.links].reverse(),
    );

    expect(first.size).toBe(large.nodes.length);
    expect(positionSignature(large.nodes, first)).toBe(
      positionSignature(large.nodes, reordered),
    );
    for (const point of first.values()) {
      expect(Number.isFinite(point.x)).toBe(true);
      expect(Number.isFinite(point.y)).toBe(true);
    }
    expect(firstRectangleOverlap(large.nodes, first)).toBeNull();
  });

  it('keeps large graph positions stable when pages add nodes', () => {
    const large = buildLargeGraph();
    const base = layoutKnowledgeGraph(large.nodes, large.links);
    const appendedNodes: GraphNode[] = [];
    const appendedLinks: GraphLink[] = [];

    for (let index = 0; index < 30; index += 1) {
      const id = `appended-${String(index).padStart(3, '0')}`;
      appendedNodes.push({
        id,
        kind: index % 2 === 0 ? 'fact' : 'derived',
        title: `新增 ${index}`,
      });
      appendedLinks.push({
        source: id,
        target: `tag-${String(index % 40).padStart(3, '0')}`,
        relation: 'Association',
        reason: `新增关联 ${index}`,
      });
    }
    for (let index = 0; index < 10; index += 1) {
      appendedNodes.push({
        id: `added-isolated-${String(index).padStart(3, '0')}`,
        kind: index % 2 === 0 ? 'fact' : 'tag',
        title: `新增孤立 ${index}`,
      });
    }

    const next = layoutKnowledgeGraph(
      [...large.nodes, ...appendedNodes],
      [...large.links, ...appendedLinks],
      { previousPositions: base },
    );

    for (const node of large.nodes) {
      expect(next.get(node.id)).toEqual(base.get(node.id));
    }
    for (const point of next.values()) {
      expect(Number.isFinite(point.x)).toBe(true);
      expect(Number.isFinite(point.y)).toBe(true);
    }
    expect(
      firstRectangleOverlap([...large.nodes, ...appendedNodes], next),
    ).toBeNull();
  });

  it('filters and deduplicates links to experience-tag edges only', () => {
    const mixed: GraphLink[] = [
      ...links,
      { source: 'tag-1', target: 'fact-1', relation: 'Association', reason: '反向关联' },
      { source: 'fact-1', target: 'fact-2', relation: 'Association', reason: '经验到经验' },
      { source: 'tag-1', target: 'tag-2', relation: 'Association', reason: '标签到标签' },
      { source: 'missing', target: 'tag-1', relation: 'Association', reason: '缺失节点' },
      { source: 'fact-1', target: 'tag-1', relation: 'Association', reason: '关联一' },
    ];

    const filtered = filterBipartiteLinks(nodes, mixed);
    const kinds = new Map(nodes.map((node) => [node.id, node.kind]));
    for (const link of filtered) {
      const source = kinds.get(link.source);
      const target = kinds.get(link.target);
      expect(
        (source === 'tag' && target !== 'tag') ||
          (target === 'tag' && source !== 'tag'),
      ).toBe(true);
    }
    expect(
      filtered.filter(
        (link) =>
          link.source === 'fact-1' &&
          link.target === 'tag-1' &&
          link.reason === '关联一',
      ),
    ).toHaveLength(1);
  });
});
