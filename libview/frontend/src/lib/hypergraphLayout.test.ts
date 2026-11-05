import { describe, expect, it } from 'vitest';
import type { GraphLink, GraphNode, ResourceKind } from '../api/types';
import {
  TAG_HEIGHT,
  TAG_MAX_WIDTH,
  TAG_MIN_WIDTH,
  buildExperienceHyperedges,
  buildTagProjection,
  initialHypergraphViewport,
  layoutHypergraph,
  selectHypergraphWindow,
  shapeEndpoint,
  tagClusterColor,
  tagClusterIndexes,
  tagNodeGeometry,
} from './hypergraphLayout';

function node(id: string, kind: ResourceKind): GraphNode {
  return { id, kind, title: id };
}

function link(
  source: string,
  target: string,
  relation = 'Association',
  reason: string | null = null,
): GraphLink {
  return { source, target, relation, reason };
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

function sortedLayout(
  layout: ReadonlyMap<string, { x: number; y: number }>,
): [string, { x: number; y: number }][] {
  return [...layout.entries()].sort((left, right) =>
    compareIds(left[0], right[0]),
  );
}

describe('shapeEndpoint', () => {
  it('places the endpoint on the ellipse boundary facing the peer', () => {
    const right = shapeEndpoint(10, 0, 70, 20);
    expect(right).toEqual({ side: 'right', x: 100, y: 50 });

    const top = shapeEndpoint(0, -10, 70, 20);
    expect(top.side).toBe('top');
    expect(top.x).toBeCloseTo(50, 9);
    expect(top.y).toBeCloseTo(0, 9);

    const diagonal = shapeEndpoint(1, 1, 70, 20);
    expect(diagonal.side).toBe('right');
    const dx = ((diagonal.x - 50) / 50) * 70;
    const dy = ((diagonal.y - 50) / 50) * 20;
    expect((dx / 70) ** 2 + (dy / 20) ** 2).toBeCloseTo(1, 9);
  });

  it('falls back to the right edge for a zero-length direction', () => {
    expect(shapeEndpoint(0, 0, 70, 20)).toEqual({
      side: 'right',
      x: 100,
      y: 50,
    });
  });
});

describe('tagNodeGeometry', () => {
  it('sizes the pill from the title and exposes its circumscribed radius', () => {
    const short = tagNodeGeometry('a');
    const long = tagNodeGeometry('processing time');
    const longest = tagNodeGeometry('一个相当长的标签名称用于测试外接圆');
    expect(short.width).toBe(TAG_MIN_WIDTH);
    expect(long.width).toBeGreaterThan(short.width);
    expect(longest.width).toBe(TAG_MAX_WIDTH);
    expect(long.height).toBe(TAG_HEIGHT);
    expect(long.radius).toBeCloseTo(
      Math.hypot(long.width / 2, long.height / 2),
      9,
    );
  });
});

describe('tagClusterIndexes', () => {
  it('groups densely connected tags and separates unrelated groups', () => {
    const nodes: GraphNode[] = [
      node('fact-a', 'fact'),
      node('fact-b', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
      node('tag-4', 'tag'),
      node('tag-5', 'tag'),
    ];
    const links: GraphLink[] = [
      link('fact-a', 'tag-1'),
      link('fact-a', 'tag-2'),
      link('fact-a', 'tag-3'),
      link('fact-b', 'tag-4'),
      link('fact-b', 'tag-5'),
    ];

    const clusters = tagClusterIndexes(nodes, links);
    const first = clusters.get('tag-1');
    expect(first).toBeDefined();
    expect(clusters.get('tag-2')).toBe(first);
    expect(clusters.get('tag-3')).toBe(first);
    const second = clusters.get('tag-4');
    expect(second).toBeDefined();
    expect(clusters.get('tag-5')).toBe(second);
    expect(second).not.toBe(first);

    const reversed = tagClusterIndexes(
      [...nodes].reverse(),
      [...links].reverse(),
    );
    const serialize = (entries: [string, number][]): string[] =>
      entries.map(([id, index]) => `${id}:${index}`).sort();
    expect(serialize([...reversed.entries()])).toEqual(
      serialize([...clusters.entries()]),
    );
  });

  it('gives each isolated tag its own cluster when the projection has no edges', () => {
    const nodes: GraphNode[] = [
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
    ];
    const clusters = tagClusterIndexes(nodes, []);
    expect(clusters.get('tag-1')).not.toBe(clusters.get('tag-2'));
  });
});

describe('initialHypergraphViewport', () => {
  it('centers the graph and scales labels relative to the pane width', () => {
    const positions = new Map([
      ['tag-1', { x: 0, y: 0 }],
      ['tag-2', { x: 100, y: 0 }],
      ['tag-3', { x: 0, y: 100 }],
    ]);
    const view = initialHypergraphViewport(
      positions,
      ['tag-1', 'tag-2', 'tag-3'],
      [100, 100, 100],
      1000,
      800,
    );
    expect(view.zoom).toBeCloseTo(0.96, 9);
    expect(view.x).toBeCloseTo(500 - 50 * 0.96, 9);
    expect(view.y).toBeCloseTo(400 - 50 * 0.96, 9);
  });

  it('centers on the nearest tag only when the whole graph cannot fit', () => {
    const positions = new Map([
      ['tag-1', { x: 0, y: 0 }],
      ['tag-2', { x: 5000, y: 0 }],
    ]);
    const view = initialHypergraphViewport(
      positions,
      ['tag-1', 'tag-2'],
      [100, 100],
      1000,
      800,
    );
    expect(view.zoom).toBeCloseTo(0.96, 9);
    expect(view.x).toBeCloseTo(500, 9);
    expect(view.y).toBeCloseTo(400, 9);
  });

  it('uses the median tag width and clamps the zoom range', () => {
    const positions = new Map([['tag-1', { x: 0, y: 0 }]]);
    const wide = initialHypergraphViewport(
      positions,
      ['tag-1'],
      [100, 100, 400],
      1000,
      800,
    );
    expect(wide.zoom).toBeCloseTo(0.96, 9);

    const hugePane = initialHypergraphViewport(
      positions,
      ['tag-1'],
      [50],
      2000,
      800,
    );
    expect(hugePane.zoom).toBeCloseTo(1.1, 9);

    const tinyPane = initialHypergraphViewport(
      positions,
      ['tag-1'],
      [400],
      400,
      300,
    );
    expect(tinyPane.zoom).toBeCloseTo(0.24, 9);
  });

  it('falls back to the pane center without positions', () => {
    expect(
      initialHypergraphViewport(new Map(), [], [], 800, 600),
    ).toEqual({ x: 400, y: 300, zoom: 1 });
  });
});

describe('tagClusterColor', () => {
  it('starts from the theme hue and segments the hue wheel by cluster count', () => {
    expect(tagClusterColor(0, 4)).toBe('hsl(175.0 36% 42%)');
    expect(tagClusterColor(1, 4)).toBe('hsl(265.0 36% 42%)');
    expect(tagClusterColor(2, 4)).toBe('hsl(355.0 36% 42%)');
    expect(tagClusterColor(3, 4)).toBe('hsl(85.0 36% 42%)');
  });

  it('keeps colors valid for any cluster count', () => {
    for (const total of [1, 3, 17, 400]) {
      const colors = new Set<string>();
      for (let index = 0; index < total; index += 1) {
        const color = tagClusterColor(index, total);
        expect(color).toMatch(/^hsl\(\d+\.\d 36% 42%\)$/);
        colors.add(color);
      }
      expect(colors.size).toBe(total);
    }
  });
});

describe('buildExperienceHyperedges', () => {
  it('merges experiences with the same tag set regardless of order, relation or reason', () => {
    const nodes: GraphNode[] = [
      node('fact-a', 'fact'),
      node('derived-b', 'derived'),
      node('fact-c', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
    ];
    const links: GraphLink[] = [
      link('fact-a', 'tag-1', 'Association', null),
      link('fact-a', 'tag-2', 'Dependency', '依赖一'),
      link('fact-a', 'tag-3', 'Association', null),
      link('tag-3', 'derived-b', 'Generalization', '泛化一'),
      link('derived-b', 'tag-1', 'Association', null),
      link('tag-2', 'derived-b', 'Association', '关联二'),
      link('fact-c', 'tag-1', 'Association', null),
      link('fact-c', 'tag-2', 'Association', null),
    ];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    expect(hyperedges).toHaveLength(2);

    const shared = hyperedges.find((hyperedge) => hyperedge.tagIds.length === 3);
    expect(shared).toBeDefined();
    expect(shared!.tagIds).toEqual(['tag-1', 'tag-2', 'tag-3']);
    expect(shared!.experienceIds).toEqual(['derived-b', 'fact-a']);
    expect(shared!.count).toBe(2);
    expect(shared!.entries).toHaveLength(6);
    expect(
      shared!.entries.some((entry) => entry.relation === 'Generalization'),
    ).toBe(true);
    expect(
      shared!.entries.some((entry) => entry.experienceId === 'derived-b'),
    ).toBe(true);

    const pair = hyperedges.find(
      (hyperedge) =>
        hyperedge.tagIds.length === 2 &&
        hyperedge.tagIds[0] === 'tag-1' &&
        hyperedge.tagIds[1] === 'tag-2',
    );
    expect(pair).toBeDefined();
    expect(pair!.experienceIds).toEqual(['fact-c']);
    expect(pair!.count).toBe(1);
  });

  it('does not create a hyperedge for experiences without tags', () => {
    const nodes: GraphNode[] = [
      node('fact-a', 'fact'),
      node('fact-b', 'fact'),
      node('tag-1', 'tag'),
    ];
    const links: GraphLink[] = [link('fact-a', 'tag-1')];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    expect(hyperedges).toHaveLength(1);
    expect(hyperedges[0].experienceIds).toEqual(['fact-a']);
  });
});

describe('buildTagProjection', () => {
  it('accumulates N/(k-1) per pair and takes the square root', () => {
    const nodes: GraphNode[] = [
      node('fact-1', 'fact'),
      node('fact-2', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
    ];
    const links: GraphLink[] = [
      link('fact-1', 'tag-1'),
      link('fact-1', 'tag-2'),
      link('fact-1', 'tag-3'),
      link('fact-2', 'tag-1'),
      link('fact-2', 'tag-2'),
      link('fact-2', 'tag-3'),
    ];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    const projection = buildTagProjection(hyperedges);
    expect(projection).toHaveLength(3);
    for (const edge of projection) {
      expect(edge.weight).toBeCloseTo(1, 12);
    }
  });

  it('sums shared pairs across groups before applying the square root', () => {
    const nodes: GraphNode[] = [
      node('fact-1', 'fact'),
      node('fact-2', 'fact'),
      node('fact-3', 'fact'),
      node('fact-4', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
    ];
    const links: GraphLink[] = [
      link('fact-1', 'tag-1'),
      link('fact-1', 'tag-2'),
      link('fact-1', 'tag-3'),
      link('fact-2', 'tag-1'),
      link('fact-2', 'tag-2'),
      link('fact-2', 'tag-3'),
      link('fact-3', 'tag-1'),
      link('fact-3', 'tag-2'),
      link('fact-4', 'tag-1'),
      link('fact-4', 'tag-2'),
    ];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    const projection = buildTagProjection(hyperedges);
    expect(projection).toHaveLength(3);

    const shared = projection.find(
      (edge) => edge.source === 'tag-1' && edge.target === 'tag-2',
    );
    expect(shared).toBeDefined();
    expect(shared!.weight).toBeCloseTo(Math.sqrt(3), 12);

    const firstPair = projection.find(
      (edge) => edge.source === 'tag-1' && edge.target === 'tag-3',
    );
    const secondPair = projection.find(
      (edge) => edge.source === 'tag-2' && edge.target === 'tag-3',
    );
    expect(firstPair!.weight).toBeCloseTo(1, 12);
    expect(secondPair!.weight).toBeCloseTo(1, 12);
  });

  it('creates no projection pair for single-tag hyperedges', () => {
    const nodes: GraphNode[] = [node('fact-1', 'fact'), node('tag-1', 'tag')];
    const links: GraphLink[] = [link('fact-1', 'tag-1')];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    expect(hyperedges).toHaveLength(1);
    expect(buildTagProjection(hyperedges)).toEqual([]);
  });
});

describe('selectHypergraphWindow', () => {
  function windowFixture(): {
    tags: GraphNode[];
    hyperedges: ReturnType<typeof buildExperienceHyperedges>;
  } {
    const tags = ['tag-1', 'tag-2', 'tag-3', 'tag-4'].map((id) =>
      node(id, 'tag'),
    );
    const nodes = [node('fact-1', 'fact'), node('fact-2', 'fact'), ...tags];
    const links = [
      link('fact-1', 'tag-1'),
      link('fact-1', 'tag-2'),
      link('fact-2', 'tag-3'),
      link('fact-2', 'tag-4'),
    ];
    return { tags, hyperedges: buildExperienceHyperedges(nodes, links) };
  }

  it('counts visual tags plus groups and never splits a hyperedge tag set', () => {
    const { tags, hyperedges } = windowFixture();
    const window = selectHypergraphWindow(tags, hyperedges, 3);

    expect(window.hyperedges).toHaveLength(1);
    expect(window.hyperedges[0].tagIds).toHaveLength(2);
    expect(window.tags).toHaveLength(2);
    expect(window.tags.map((tag) => tag.id)).toEqual(
      window.hyperedges[0].tagIds,
    );
    expect(window.hiddenNodeCount).toBe(3);
  });

  it('prioritizes the group containing the focused tag or experience', () => {
    const { tags, hyperedges } = windowFixture();
    const experienceFocus = selectHypergraphWindow(
      tags,
      hyperedges,
      3,
      'fact-2',
    );
    expect(experienceFocus.hyperedges).toHaveLength(1);
    expect(experienceFocus.hyperedges[0].experienceIds).toEqual(['fact-2']);

    const tagFocus = selectHypergraphWindow(tags, hyperedges, 3, 'tag-3');
    expect(tagFocus.hyperedges).toHaveLength(1);
    expect(tagFocus.hyperedges[0].tagIds).toContain('tag-3');
    expect(tagFocus.hyperedges[0].experienceIds).toEqual(['fact-2']);
  });

  it('fills the remaining budget with independent tags', () => {
    const nodes = [
      node('fact-1', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-isolated', 'tag'),
    ];
    const links = [link('fact-1', 'tag-1'), link('fact-1', 'tag-2')];
    const tags = nodes.filter((item) => item.kind === 'tag');
    const hyperedges = buildExperienceHyperedges(nodes, links);

    const window = selectHypergraphWindow(tags, hyperedges, 4);
    expect(window.hyperedges).toHaveLength(1);
    expect(window.tags.map((tag) => tag.id)).toEqual([
      'tag-1',
      'tag-2',
      'tag-isolated',
    ]);
    expect(window.hiddenNodeCount).toBe(0);

    const tight = selectHypergraphWindow(tags, hyperedges, 3);
    expect(tight.tags.map((tag) => tag.id)).toEqual(['tag-1', 'tag-2']);
    expect(tight.hiddenNodeCount).toBe(1);
  });

  it('skips a group that cannot fit intact and keeps scanning for smaller groups', () => {
    const tags = ['tag-1', 'tag-2', 'tag-3'].map((id) => node(id, 'tag'));
    const nodes = [
      node('fact-wide', 'fact'),
      node('fact-wide-2', 'fact'),
      node('fact-small', 'fact'),
      ...tags,
    ];
    const links = [
      link('fact-wide', 'tag-1'),
      link('fact-wide', 'tag-2'),
      link('fact-wide', 'tag-3'),
      link('fact-wide-2', 'tag-1'),
      link('fact-wide-2', 'tag-2'),
      link('fact-wide-2', 'tag-3'),
      link('fact-small', 'tag-1'),
    ];
    const hyperedges = buildExperienceHyperedges(nodes, links);
    const window = selectHypergraphWindow(tags, hyperedges, 3);

    expect(window.hyperedges).toHaveLength(1);
    expect(window.hyperedges[0].experienceIds).toEqual(['fact-small']);
    expect(window.tags.map((tag) => tag.id)).toEqual(['tag-1']);
    expect(window.hiddenNodeCount).toBe(3);
  });
});

describe('layoutHypergraph', () => {
  it('keeps single-tag hyperedges visible but does not project them', () => {
    const nodes: GraphNode[] = [
      node('fact-1', 'fact'),
      node('tag-1', 'tag'),
    ];
    const links: GraphLink[] = [link('fact-1', 'tag-1')];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    const layout = layoutHypergraph(nodes, links);
    const tagPoint = layout.get('tag-1');
    const hyperedgePoint = layout.get(hyperedges[0].id);

    expect(tagPoint).toBeDefined();
    expect(hyperedgePoint).toBeDefined();
    expect(buildTagProjection(hyperedges)).toEqual([]);
    expect(
      Math.hypot(hyperedgePoint!.x - tagPoint!.x, hyperedgePoint!.y - tagPoint!.y),
    ).toBeGreaterThanOrEqual(110);
  });

  it('is independent of input order and produces finite coordinates', () => {
    const nodes: GraphNode[] = [
      node('fact-1', 'fact'),
      node('derived-1', 'derived'),
      node('fact-2', 'fact'),
      node('fact-3', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
      node('tag-4', 'tag'),
      node('tag-5', 'tag'),
    ];
    const links: GraphLink[] = [
      link('fact-1', 'tag-1'),
      link('fact-1', 'tag-2'),
      link('derived-1', 'tag-2'),
      link('derived-1', 'tag-3'),
      link('fact-2', 'tag-4'),
      link('fact-3', 'tag-4'),
      link('fact-3', 'tag-5'),
      link('fact-3', 'tag-1'),
    ];

    const forwardHyperedges = buildExperienceHyperedges(nodes, links);
    const forwardProjection = buildTagProjection(forwardHyperedges);
    const forwardLayout = layoutHypergraph(nodes, links);

    const reversedNodes = [...nodes].reverse();
    const reversedLinks = [...links].reverse();
    const reversedHyperedges = buildExperienceHyperedges(
      reversedNodes,
      reversedLinks,
    );
    const reversedProjection = buildTagProjection(reversedHyperedges);
    const reversedLayout = layoutHypergraph(reversedNodes, reversedLinks);

    expect(reversedHyperedges).toEqual(forwardHyperedges);
    expect(reversedProjection).toEqual(forwardProjection);
    expect(sortedLayout(reversedLayout)).toEqual(sortedLayout(forwardLayout));

    for (const point of forwardLayout.values()) {
      expect(Number.isFinite(point.x)).toBe(true);
      expect(Number.isFinite(point.y)).toBe(true);
    }
  });

  it('lays out a wide hyperedge with bounded scoring memory', () => {
    const tagCount = 120;
    const tags = Array.from({ length: tagCount }, (_, index) => `tag-${index}`);
    const nodes: GraphNode[] = [
      node('fact-wide', 'fact'),
      ...tags.map((id) => node(id, 'tag')),
    ];
    const links: GraphLink[] = tags.map((id) => link('fact-wide', id));

    const hyperedges = buildExperienceHyperedges(nodes, links);
    expect(hyperedges).toHaveLength(1);
    expect(hyperedges[0].tagIds).toHaveLength(tagCount);

    const projection = buildTagProjection(hyperedges);
    expect(projection).toHaveLength(7140);

    const layout = layoutHypergraph(nodes, links);
    expect(layout.size).toBe(tagCount + 1);

    for (const id of tags) {
      const point = layout.get(id);
      expect(point).toBeDefined();
      expect(Number.isFinite(point!.x)).toBe(true);
      expect(Number.isFinite(point!.y)).toBe(true);
    }

    const hyperedgePoint = layout.get(hyperedges[0].id);
    expect(hyperedgePoint).toBeDefined();
    expect(Number.isFinite(hyperedgePoint!.x)).toBe(true);
    expect(Number.isFinite(hyperedgePoint!.y)).toBe(true);
  }, 30000);

  it('places a multi-tag hyperedge at the centroid of its member tags', () => {
    const nodes: GraphNode[] = [
      node('fact-1', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
      node('tag-isolated', 'tag'),
    ];
    const links: GraphLink[] = [
      link('fact-1', 'tag-1'),
      link('fact-1', 'tag-2'),
      link('fact-1', 'tag-3'),
    ];

    const hyperedges = buildExperienceHyperedges(nodes, links);
    expect(hyperedges).toHaveLength(1);
    const layout = layoutHypergraph(nodes, links);
    const memberPoints = hyperedges[0].tagIds.map((id) => layout.get(id)!);
    const centroidX =
      memberPoints.reduce((sum, point) => sum + point.x, 0) /
      memberPoints.length;
    const centroidY =
      memberPoints.reduce((sum, point) => sum + point.y, 0) /
      memberPoints.length;
    const hyperedgePoint = layout.get(hyperedges[0].id)!;

    expect(hyperedgePoint.x).toBeCloseTo(centroidX, 9);
    expect(hyperedgePoint.y).toBeCloseTo(centroidY, 9);
    expect(layout.has('tag-isolated')).toBe(true);
  });

  it('keeps shared multi-tag hyperedges on their centroids without proper spoke crossings', () => {
    const nodes: GraphNode[] = [
      node('fact-all-1', 'fact'),
      node('fact-all-2', 'fact'),
      node('fact-all-3', 'fact'),
      node('fact-left', 'fact'),
      node('fact-right', 'fact'),
      node('tag-1', 'tag'),
      node('tag-2', 'tag'),
      node('tag-3', 'tag'),
    ];
    const links: GraphLink[] = [
      ...['fact-all-1', 'fact-all-2', 'fact-all-3'].flatMap((experienceId) =>
        ['tag-1', 'tag-2', 'tag-3'].map((tagId) =>
          link(experienceId, tagId),
        ),
      ),
      link('fact-left', 'tag-1'),
      link('fact-left', 'tag-2'),
      link('fact-right', 'tag-2'),
      link('fact-right', 'tag-3'),
    ];
    const hyperedges = buildExperienceHyperedges(nodes, links);
    const layout = layoutHypergraph(nodes, links);

    expect(hyperedges).toHaveLength(3);
    for (const hyperedge of hyperedges) {
      const members = hyperedge.tagIds.map((tagId) => layout.get(tagId)!);
      const center = layout.get(hyperedge.id)!;
      expect(center.x).toBeCloseTo(
        members.reduce((sum, point) => sum + point.x, 0) / members.length,
        9,
      );
      expect(center.y).toBeCloseTo(
        members.reduce((sum, point) => sum + point.y, 0) / members.length,
        9,
      );
    }

    const segments = hyperedges.flatMap((hyperedge) =>
      hyperedge.tagIds.map((tagId) => ({
        start: layout.get(hyperedge.id)!,
        end: layout.get(tagId)!,
      })),
    );
    const orientation = (
      first: { x: number; y: number },
      second: { x: number; y: number },
      third: { x: number; y: number },
    ): number =>
      (second.x - first.x) * (third.y - first.y) -
      (second.y - first.y) * (third.x - first.x);
    const properlyCrosses = (
      left: (typeof segments)[number],
      right: (typeof segments)[number],
    ): boolean => {
      const first = orientation(left.start, left.end, right.start);
      const second = orientation(left.start, left.end, right.end);
      const third = orientation(right.start, right.end, left.start);
      const fourth = orientation(right.start, right.end, left.end);
      return first * second < -1e-9 && third * fourth < -1e-9;
    };

    for (let left = 0; left < segments.length; left += 1) {
      for (let right = left + 1; right < segments.length; right += 1) {
        expect(properlyCrosses(segments[left], segments[right])).toBe(false);
      }
    }
  });
});
