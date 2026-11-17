import { afterEach, describe, expect, it, vi } from 'vitest';
import type cytoscape from 'cytoscape';
import {
  animateKnowledgeGraphViewport,
  applyKnowledgeGraphSnapshot,
  createKnowledgeGraphCore,
  finishKnowledgeGraphAnimations,
  readKnowledgeGraphViewport,
} from './cytoscapeAdapter';
import type {
  KnowledgeGraphEdgeSpec,
  KnowledgeGraphNodeSpec,
  KnowledgeGraphSnapshot,
} from './knowledgeGraphModel';

function node(
  id: string,
  x: number,
  y: number,
  overrides: Partial<KnowledgeGraphNodeSpec> = {},
): KnowledgeGraphNodeSpec {
  return {
    id,
    kind: 'tag',
    title: id,
    label: id,
    width: 100,
    height: 44,
    color: '#123456',
    count: 1,
    tagCount: 1,
    x,
    y,
    opacity: 1,
    selected: false,
    dimmed: false,
    ...overrides,
  };
}

function edge(
  id: string,
  source: string,
  target: string,
  overrides: Partial<KnowledgeGraphEdgeSpec> = {},
): KnowledgeGraphEdgeSpec {
  return {
    id,
    source,
    target,
    relation: 'Primary',
    label: null,
    dashed: false,
    composite: false,
    count: 1,
    width: 1.3,
    opacity: 0.72,
    highlighted: false,
    dimmed: false,
    ...overrides,
  };
}

function snapshot(
  nodes: KnowledgeGraphNodeSpec[],
  edges: KnowledgeGraphEdgeSpec[] = [],
  layoutKey = 'layout:test',
): KnowledgeGraphSnapshot {
  return { layoutKey, nodes, edges };
}

function createCore(): cytoscape.Core {
  return createKnowledgeGraphCore(null);
}

let cores: cytoscape.Core[] = [];

function trackedCore(): cytoscape.Core {
  const core = createCore();
  cores.push(core);
  return core;
}

afterEach(() => {
  vi.useRealTimers();
  for (const core of cores) {
    core.destroy();
  }
  cores = [];
});

describe('cytoscape knowledge graph adapter', () => {
  it('leaves wheel zooming to the graph container', () => {
    const core = trackedCore();
    expect(core.userZoomingEnabled()).toBe(false);
  });

  it('applies an instant snapshot with fixed positions and dim opacity', () => {
    const core = trackedCore();
    applyKnowledgeGraphSnapshot(
      core,
      snapshot(
        [
          node('a', 10, 20),
          node('b', 30, 40, { opacity: 0.42, dimmed: true }),
        ],
        [edge('ab', 'a', 'b', { opacity: 0.18, dimmed: true })],
      ),
      { duration: 600, instant: true },
    );

    const a = core.getElementById('a');
    const b = core.getElementById('b');
    const ab = core.getElementById('ab');
    expect(a.nonempty()).toBe(true);
    expect(b.nonempty()).toBe(true);
    expect(ab.nonempty()).toBe(true);
    expect(a.position()).toEqual({ x: 10, y: 20 });
    expect(Number(b.style('opacity'))).toBeCloseTo(0.42, 5);
    expect(Number(ab.style('opacity'))).toBeCloseTo(0.18, 5);
    expect(ab.style('target-arrow-shape')).toBe('none');
  });

  it('normalizes cluster HSL colors for Cytoscape', () => {
    const core = trackedCore();
    applyKnowledgeGraphSnapshot(
      core,
      snapshot([
        node('a', 10, 20, { color: 'hsl(175.0 36% 42%)' }),
      ]),
      { duration: 0, instant: true },
    );

    expect(String(core.getElementById('a').style('background-color'))).not.toBe(
      '#999',
    );
  });

  it('animates a refresh viewport with the Cytoscape camera', async () => {
    vi.useFakeTimers();
    const core = trackedCore();
    core.viewport({ zoom: 0.7, pan: { x: -300, y: -180 } });

    animateKnowledgeGraphViewport(
      core,
      { x: 120, y: 80, zoom: 1.1 },
      120,
    );
    await vi.advanceTimersByTimeAsync(180);

    expect(readKnowledgeGraphViewport(core)).toEqual({
      x: 120,
      y: 80,
      zoom: 1.1,
    });
  });

  it('keeps exiting nodes until their native fade completes while entering nodes fade in', async () => {
    vi.useFakeTimers();
    const core = trackedCore();
    applyKnowledgeGraphSnapshot(
      core,
      snapshot([node('old', 0, 0)], [edge('e-old', 'old', 'old')]),
      { duration: 0, instant: true },
    );

    applyKnowledgeGraphSnapshot(
      core,
      snapshot([node('fresh', 120, 0)], [edge('e-fresh', 'fresh', 'fresh')]),
      { duration: 250, instant: false },
    );

    const oldNode = core.getElementById('old');
    const freshNode = core.getElementById('fresh');
    expect(oldNode.nonempty()).toBe(true);
    expect(freshNode.nonempty()).toBe(true);
    expect(Number(freshNode.style('opacity'))).toBeLessThan(1);

    await vi.advanceTimersByTimeAsync(350);

    expect(core.getElementById('old').nonempty()).toBe(false);
    expect(core.getElementById('e-old').nonempty()).toBe(false);
    expect(core.getElementById('fresh').nonempty()).toBe(true);
    expect(core.getElementById('fresh').position()).toEqual({ x: 120, y: 0 });
    expect(Number(core.getElementById('fresh').style('opacity'))).toBeCloseTo(
      1,
      5,
    );
  });

  it('retargets from the current visual frame and never lets old exit callbacks remove new state', async () => {
    vi.useFakeTimers();
    const core = trackedCore();
    applyKnowledgeGraphSnapshot(
      core,
      snapshot(
        [node('a', 0, 0), node('b', 0, 100)],
        [edge('ab', 'a', 'b')],
      ),
      { duration: 0, instant: true },
    );

    applyKnowledgeGraphSnapshot(
      core,
      snapshot([node('a', 200, 0)], []),
      { duration: 500, instant: false },
    );
    await vi.advanceTimersByTimeAsync(140);
    const mid = core.getElementById('a').position().x;
    expect(mid).toBeGreaterThan(0);
    expect(mid).toBeLessThan(200);

    applyKnowledgeGraphSnapshot(
      core,
      snapshot(
        [node('a', 0, 0), node('b', 0, 100)],
        [edge('ab', 'a', 'b')],
      ),
      { duration: 300, instant: false },
    );

    const retargetStart = core.getElementById('a').position().x;
    expect(Math.abs(retargetStart - mid)).toBeLessThan(2);

    await vi.advanceTimersByTimeAsync(450);

    expect(core.getElementById('a').position()).toEqual({ x: 0, y: 0 });
    expect(core.getElementById('b').nonempty()).toBe(true);
    expect(core.getElementById('ab').nonempty()).toBe(true);
  });

  it('lands the final state atomically when finishing during an animation', async () => {
    vi.useFakeTimers();
    const core = trackedCore();
    applyKnowledgeGraphSnapshot(
      core,
      snapshot([node('a', 0, 0), node('old', 0, 50)]),
      { duration: 0, instant: true },
    );

    applyKnowledgeGraphSnapshot(
      core,
      snapshot(
        [node('a', 250, 0), node('fresh', 250, 50)],
        [edge('af', 'a', 'fresh')],
      ),
      { duration: 500, instant: false },
    );
    await vi.advanceTimersByTimeAsync(100);
    finishKnowledgeGraphAnimations(core);

    expect(core.getElementById('old').nonempty()).toBe(false);
    expect(core.getElementById('a').position()).toEqual({ x: 250, y: 0 });
    expect(core.getElementById('fresh').nonempty()).toBe(true);
    expect(Number(core.getElementById('fresh').style('opacity'))).toBeCloseTo(
      1,
      5,
    );
    expect(core.getElementById('af').nonempty()).toBe(true);
  });
});
