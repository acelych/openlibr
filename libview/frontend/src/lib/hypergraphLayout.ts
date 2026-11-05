import type { GraphLink, GraphNode, ResourceKind } from '../api/types';

export interface LayoutPoint {
  x: number;
  y: number;
}

export interface HyperedgeEntry {
  experienceId: string;
  tagId: string;
  relation: string;
  reason: string | null;
}

export interface ExperienceHyperedge {
  id: string;
  tagIds: string[];
  experienceIds: string[];
  entries: HyperedgeEntry[];
  count: number;
}

export interface TagProjectionEdge {
  source: string;
  target: string;
  weight: number;
}

export interface HypergraphLayoutOptions {
  width?: number;
  height?: number;
  spacing?: number;
}

export const DEFAULT_HYPERGRAPH_WIDTH = 960;
export const DEFAULT_HYPERGRAPH_HEIGHT = 640;
export const DEFAULT_HYPERGRAPH_SPACING = 220;

const TAG_HUE_START = 175;
const TAG_SATURATION = 36;
const TAG_LIGHTNESS = 42;

export function tagClusterColor(index: number, total: number): string {
  const count = Math.max(1, Math.floor(total));
  const hue = (TAG_HUE_START + (Math.max(0, index) * 360) / count) % 360;
  return `hsl(${hue.toFixed(1)} ${TAG_SATURATION}% ${TAG_LIGHTNESS}%)`;
}

export const TAG_HEIGHT = 44;
export const TAG_MIN_WIDTH = 100;
export const TAG_MAX_WIDTH = 230;

export interface TagNodeGeometry {
  width: number;
  height: number;
  radius: number;
}

export function tagNodeGeometry(title: string): TagNodeGeometry {
  const fontSize = 12.5;
  let units = 0;
  for (const char of title) {
    units += /[\u2e80-\u9fff\uff00-\uffef]/.test(char) ? 1 : 0.56;
  }
  const width = Math.round(
    Math.min(
      TAG_MAX_WIDTH,
      Math.max(TAG_MIN_WIDTH, units * fontSize + 36),
    ),
  );
  return {
    width,
    height: TAG_HEIGHT,
    radius: Math.hypot(width / 2, TAG_HEIGHT / 2),
  };
}

export type CircleSide = 'left' | 'right' | 'top' | 'bottom';

export interface CircleEndpoint {
  side: CircleSide;
  x: number;
  y: number;
}

export interface GraphViewport {
  x: number;
  y: number;
  zoom: number;
}

export function initialHypergraphViewport(
  positions: ReadonlyMap<string, LayoutPoint>,
  tagIds: readonly string[],
  tagWidths: readonly number[],
  paneWidth: number,
  paneHeight: number,
): GraphViewport {
  const anchors = tagIds
    .map((id) => positions.get(id))
    .filter((point): point is LayoutPoint => point !== undefined);
  const points = anchors.length > 0 ? anchors : [...positions.values()];
  if (points.length === 0 || paneWidth <= 0 || paneHeight <= 0) {
    return { x: paneWidth / 2, y: paneHeight / 2, zoom: 1 };
  }

  const widths = tagWidths.filter((width) => width > 0).sort((a, b) => a - b);
  let medianWidth = 140;
  if (widths.length > 0) {
    const middle = Math.floor(widths.length / 2);
    medianWidth =
      widths.length % 2 === 1
        ? widths[middle]
        : (widths[middle - 1] + widths[middle]) / 2;
  }

  const targetWidth = 96;
  const zoom = Math.min(1.1, Math.max(0.2, targetWidth / medianWidth));

  const tagIndex = new Map<string, number>();
  tagIds.forEach((id, index) => tagIndex.set(id, index));
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const [id, point] of positions) {
    const index = tagIndex.get(id);
    const halfWidth = index === undefined ? 13 : tagWidths[index] / 2;
    const halfHeight = index === undefined ? 13 : TAG_HEIGHT / 2;
    minX = Math.min(minX, point.x - halfWidth);
    minY = Math.min(minY, point.y - halfHeight);
    maxX = Math.max(maxX, point.x + halfWidth);
    maxY = Math.max(maxY, point.y + halfHeight);
  }

  let meanX = 0;
  let meanY = 0;
  for (const point of points) {
    meanX += point.x;
    meanY += point.y;
  }
  meanX /= points.length;
  meanY /= points.length;

  let centerX = (minX + maxX) / 2;
  let centerY = (minY + maxY) / 2;
  const fits =
    maxX - minX <= (paneWidth / zoom) * 0.92 &&
    maxY - minY <= (paneHeight / zoom) * 0.92;
  if (!fits) {
    let nearest = Number.POSITIVE_INFINITY;
    for (const point of points) {
      const distance = (point.x - meanX) ** 2 + (point.y - meanY) ** 2;
      if (distance < nearest) {
        nearest = distance;
        centerX = point.x;
        centerY = point.y;
      }
    }
  }

  return {
    x: paneWidth / 2 - centerX * zoom,
    y: paneHeight / 2 - centerY * zoom,
    zoom,
  };
}

export function shapeEndpoint(
  dx: number,
  dy: number,
  halfWidth: number,
  halfHeight: number,
): CircleEndpoint {
  const length = Math.hypot(dx, dy);
  if (!(length > 1e-9) || halfWidth <= 0 || halfHeight <= 0) {
    return { side: 'right', x: 100, y: 50 };
  }
  const ux = dx / length;
  const uy = dy / length;
  const scale = 1 / Math.hypot(ux / halfWidth, uy / halfHeight);
  const side: CircleSide =
    Math.abs(ux) >= Math.abs(uy)
      ? ux >= 0
        ? 'right'
        : 'left'
      : uy >= 0
        ? 'bottom'
        : 'top';
  return {
    side,
    x: 50 + ((scale * ux) / halfWidth) * 50,
    y: 50 + ((scale * uy) / halfHeight) * 50,
  };
}

const FA2_SEED = 7;

interface Fa2Config {
  scalingRatio: number;
  gravity: number;
  maxIter: number;
  jitterTolerance: number;
}

const FA2_CONFIGS: readonly Fa2Config[] = [
  { scalingRatio: 5.8655, gravity: 1.6326, maxIter: 745, jitterTolerance: 0.822 },
  { scalingRatio: 5.906, gravity: 1.601, maxIter: 740, jitterTolerance: 0.83 },
];

const SCORE_TARGETS = {
  cross: 8.008,
  local: 0.2,
  grid: 0.8,
  edge: 0.3,
};

const SCORE_WEIGHTS = {
  cross: { weight: 0.27, harshness: 1.5 },
  local: { weight: 0.07, harshness: 2 },
  grid: { weight: 0.07, harshness: 1.5 },
  edge: { weight: 0.09, harshness: 1.5 },
};

const MAX_EDGE_PAIR_SAMPLES = 8192;
const MAX_EDGE_PAIR_EXAMINATIONS = MAX_EDGE_PAIR_SAMPLES * 8;
const PACKING_BORDERS = [0.5, 1, 2, 3, 4] as const;
const PACKING_TOLERANCE = 0.01;
const SINGLE_TAG_OFFSET = 140;

function compareIds(left: string, right: string): number {
  if (left < right) {
    return -1;
  }
  if (left > right) {
    return 1;
  }
  return 0;
}

function isExperienceKind(kind: ResourceKind): boolean {
  return kind === 'fact' || kind === 'derived';
}

function hyperedgeId(tagIds: readonly string[]): string {
  return `hyperedge:${tagIds.map((tag) => `${tag.length}:${tag}`).join('')}`;
}

function compareEntries(left: HyperedgeEntry, right: HyperedgeEntry): number {
  return (
    compareIds(left.experienceId, right.experienceId) ||
    compareIds(left.tagId, right.tagId) ||
    compareIds(left.relation, right.relation) ||
    compareIds(left.reason ?? '', right.reason ?? '')
  );
}

export function buildExperienceHyperedges(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
): ExperienceHyperedge[] {
  const kindById = new Map<string, ResourceKind>();
  for (const node of nodes) {
    kindById.set(node.id, node.kind);
  }

  interface ExperienceRecord {
    tags: Set<string>;
    entries: Map<string, HyperedgeEntry>;
  }

  const records = new Map<string, ExperienceRecord>();

  for (const link of links) {
    const sourceKind = kindById.get(link.source);
    const targetKind = kindById.get(link.target);
    if (!sourceKind || !targetKind) {
      continue;
    }

    let experienceId: string;
    let tagId: string;
    if (isExperienceKind(sourceKind) && targetKind === 'tag') {
      experienceId = link.source;
      tagId = link.target;
    } else if (sourceKind === 'tag' && isExperienceKind(targetKind)) {
      experienceId = link.target;
      tagId = link.source;
    } else {
      continue;
    }

    let record = records.get(experienceId);
    if (!record) {
      record = { tags: new Set<string>(), entries: new Map<string, HyperedgeEntry>() };
      records.set(experienceId, record);
    }
    record.tags.add(tagId);

    const reason = link.reason ?? null;
    const entryKey = `${tagId}\u0000${link.relation}\u0000${reason ?? ''}`;
    if (!record.entries.has(entryKey)) {
      record.entries.set(entryKey, {
        experienceId,
        tagId,
        relation: link.relation,
        reason,
      });
    }
  }

  interface GroupRecord {
    tagIds: string[];
    experienceIds: Set<string>;
    entries: Map<string, HyperedgeEntry>;
  }

  const groups = new Map<string, GroupRecord>();
  const experienceIds = [...records.keys()].sort(compareIds);

  for (const experienceId of experienceIds) {
    const record = records.get(experienceId)!;
    if (record.tags.size === 0) {
      continue;
    }
    const tagIds = [...record.tags].sort(compareIds);
    const id = hyperedgeId(tagIds);
    let group = groups.get(id);
    if (!group) {
      group = {
        tagIds,
        experienceIds: new Set<string>(),
        entries: new Map<string, HyperedgeEntry>(),
      };
      groups.set(id, group);
    }
    group.experienceIds.add(experienceId);
    for (const [entryKey, entry] of record.entries) {
      const groupKey = `${experienceId}\u0000${entryKey}`;
      if (!group.entries.has(groupKey)) {
        group.entries.set(groupKey, entry);
      }
    }
  }

  const hyperedges: ExperienceHyperedge[] = [];
  for (const [id, group] of groups) {
    const ids = [...group.experienceIds].sort(compareIds);
    hyperedges.push({
      id,
      tagIds: group.tagIds,
      experienceIds: ids,
      entries: [...group.entries.values()].sort(compareEntries),
      count: ids.length,
    });
  }
  hyperedges.sort((left, right) => compareIds(left.id, right.id));
  return hyperedges;
}

export interface HypergraphWindow {
  tags: GraphNode[];
  hyperedges: ExperienceHyperedge[];
  hiddenNodeCount: number;
}

function compareHyperedgePriority(
  left: ExperienceHyperedge,
  right: ExperienceHyperedge,
): number {
  return (
    right.count - left.count ||
    left.tagIds.length - right.tagIds.length ||
    compareIds(left.id, right.id)
  );
}

export function selectHypergraphWindow(
  tags: readonly GraphNode[],
  hyperedges: readonly ExperienceHyperedge[],
  budget: number,
  focusId?: string | null,
): HypergraphWindow {
  const totalVisual = tags.length + hyperedges.length;
  const limit = Math.floor(budget);
  if (!(limit > 0)) {
    return { tags: [], hyperedges: [], hiddenNodeCount: totalVisual };
  }

  const tagById = new Map(tags.map((tag) => [tag.id, tag]));
  const referencedTagIds = new Set<string>();
  for (const hyperedge of hyperedges) {
    for (const tagId of hyperedge.tagIds) {
      referencedTagIds.add(tagId);
    }
  }
  const independentTags = tags
    .filter((tag) => !referencedTagIds.has(tag.id))
    .sort((left, right) => compareIds(left.id, right.id));

  const sorted = [...hyperedges].sort(compareHyperedgePriority);
  const priority: ExperienceHyperedge[] = [];
  const remaining: ExperienceHyperedge[] = [];
  for (const hyperedge of sorted) {
    const matches =
      Boolean(focusId) &&
      (hyperedge.experienceIds.includes(focusId!) ||
        hyperedge.tagIds.includes(focusId!));
    if (matches) {
      priority.push(hyperedge);
    } else {
      remaining.push(hyperedge);
    }
  }

  const selectedHyperedgeIds = new Set<string>();
  const selectedTagIds = new Set<string>();
  let used = 0;

  for (const hyperedge of [...priority, ...remaining]) {
    let newTags = 0;
    for (const tagId of hyperedge.tagIds) {
      if (!selectedTagIds.has(tagId)) {
        newTags += 1;
      }
    }
    const cost = newTags + 1;
    if (used + cost > limit) {
      continue;
    }
    selectedHyperedgeIds.add(hyperedge.id);
    for (const tagId of hyperedge.tagIds) {
      selectedTagIds.add(tagId);
    }
    used += cost;
  }

  const selectedTags: GraphNode[] = [];
  for (const tagId of [...selectedTagIds].sort(compareIds)) {
    const tag = tagById.get(tagId);
    if (tag) {
      selectedTags.push(tag);
    }
  }

  for (const tag of independentTags) {
    if (used >= limit) {
      break;
    }
    selectedTags.push(tag);
    used += 1;
  }
  selectedTags.sort((left, right) => compareIds(left.id, right.id));

  return {
    tags: selectedTags,
    hyperedges: hyperedges
      .filter((hyperedge) => selectedHyperedgeIds.has(hyperedge.id))
      .sort((left, right) => compareIds(left.id, right.id)),
    hiddenNodeCount: Math.max(0, totalVisual - used),
  };
}

export function buildTagProjection(
  hyperedges: readonly ExperienceHyperedge[],
): TagProjectionEdge[] {
  const totals = new Map<string, { source: string; target: string; total: number }>();

  for (const hyperedge of hyperedges) {
    const tags = hyperedge.tagIds;
    const tagCount = tags.length;
    if (tagCount < 2 || hyperedge.count <= 0) {
      continue;
    }
    const increment = hyperedge.count / (tagCount - 1);
    for (let left = 0; left < tagCount; left += 1) {
      for (let right = left + 1; right < tagCount; right += 1) {
        const key = `${tags[left]}\u0000${tags[right]}`;
        const current = totals.get(key);
        if (current) {
          current.total += increment;
        } else {
          totals.set(key, {
            source: tags[left],
            target: tags[right],
            total: increment,
          });
        }
      }
    }
  }

  const edges: TagProjectionEdge[] = [];
  for (const { source, target, total } of totals.values()) {
    edges.push({
      source,
      target,
      weight: Math.sqrt(Math.max(total, 1e-12)),
    });
  }
  edges.sort(
    (left, right) =>
      compareIds(left.source, right.source) ||
      compareIds(left.target, right.target),
  );
  return edges;
}

interface ProjectionGraph {
  ids: string[];
  index: Map<string, number>;
  edges: { a: number; b: number; weight: number }[];
  neighbors: number[][];
  degrees: number[];
}

function createGraph(
  tagIds: readonly string[],
  projection: readonly TagProjectionEdge[],
): ProjectionGraph {
  const ids = [...new Set(tagIds)].sort(compareIds);
  const index = new Map<string, number>();
  ids.forEach((id, position) => index.set(id, position));

  const neighborSets = ids.map(() => new Set<number>());
  const edges: { a: number; b: number; weight: number }[] = [];

  for (const edge of projection) {
    const a = index.get(edge.source);
    const b = index.get(edge.target);
    if (a === undefined || b === undefined || a === b) {
      continue;
    }
    neighborSets[a].add(b);
    neighborSets[b].add(a);
    edges.push({ a, b, weight: edge.weight });
  }
  edges.sort((left, right) => left.a - right.a || left.b - right.b);

  return {
    ids,
    index,
    edges,
    neighbors: neighborSets.map((set) => [...set].sort((a, b) => a - b)),
    degrees: neighborSets.map((set) => set.size),
  };
}

interface CommunityEntry {
  gain: number;
  a: number;
  b: number;
}

function compareCommunityEntries(
  left: CommunityEntry,
  right: CommunityEntry,
): number {
  return left.gain - right.gain || right.a - left.a || right.b - left.b;
}

class CommunityHeap {
  private items: CommunityEntry[] = [];

  get size(): number {
    return this.items.length;
  }

  push(entry: CommunityEntry): void {
    const items = this.items;
    items.push(entry);
    let index = items.length - 1;
    while (index > 0) {
      const parent = (index - 1) >> 1;
      if (compareCommunityEntries(items[parent], items[index]) >= 0) {
        break;
      }
      [items[parent], items[index]] = [items[index], items[parent]];
      index = parent;
    }
  }

  pop(): CommunityEntry | undefined {
    const items = this.items;
    if (items.length === 0) {
      return undefined;
    }
    const top = items[0];
    const last = items.pop()!;
    if (items.length > 0) {
      items[0] = last;
      let index = 0;
      for (;;) {
        const left = index * 2 + 1;
        const right = left + 1;
        let best = index;
        if (
          left < items.length &&
          compareCommunityEntries(items[left], items[best]) > 0
        ) {
          best = left;
        }
        if (
          right < items.length &&
          compareCommunityEntries(items[right], items[best]) > 0
        ) {
          best = right;
        }
        if (best === index) {
          break;
        }
        [items[best], items[index]] = [items[index], items[best]];
        index = best;
      }
    }
    return top;
  }
}

export function tagClusterIndexes(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
): Map<string, number> {
  const tagIds = nodes
    .filter((node) => node.kind === 'tag')
    .map((node) => node.id)
    .sort(compareIds);
  const projection = buildTagProjection(
    buildExperienceHyperedges(nodes, links),
  );
  const graph = createGraph(tagIds, projection);
  const result = new Map<string, number>();
  if (graph.ids.length === 0) {
    return result;
  }
  if (graph.ids.length === 1) {
    result.set(graph.ids[0], 0);
    return result;
  }

  const pairKey = (a: number, b: number): string =>
    a < b ? `${a}:${b}` : `${b}:${a}`;
  const weights = new Map<string, number>();
  const adjacency = new Map<number, Set<number>>();
  for (let index = 0; index < graph.ids.length; index += 1) {
    adjacency.set(index, new Set<number>());
  }
  const degree = new Array<number>(graph.ids.length).fill(0);
  let total = 0;
  for (const edge of graph.edges) {
    const key = pairKey(edge.a, edge.b);
    weights.set(key, (weights.get(key) ?? 0) + edge.weight);
    adjacency.get(edge.a)!.add(edge.b);
    adjacency.get(edge.b)!.add(edge.a);
    degree[edge.a] += edge.weight;
    degree[edge.b] += edge.weight;
    total += edge.weight;
  }
  if (total <= 1e-12) {
    graph.ids.forEach((id, index) => result.set(id, index));
    return result;
  }

  const m2 = 2 * total;
  const gainOf = (a: number, b: number): number => {
    const weight = weights.get(pairKey(a, b)) ?? 0;
    return (2 * weight) / m2 - (degree[a] * degree[b]) / (m2 * m2);
  };

  const alive = new Array<boolean>(graph.ids.length).fill(true);
  const members: number[][] = Array.from(
    { length: graph.ids.length },
    (_value, index) => [index],
  );
  const heap = new CommunityHeap();
  for (const edge of graph.edges) {
    if (edge.a === edge.b) {
      continue;
    }
    heap.push({
      gain: gainOf(edge.a, edge.b),
      a: Math.min(edge.a, edge.b),
      b: Math.max(edge.a, edge.b),
    });
  }

  while (heap.size > 0) {
    const entry = heap.pop()!;
    if (!alive[entry.a] || !alive[entry.b]) {
      continue;
    }
    const a = Math.min(entry.a, entry.b);
    const b = Math.max(entry.a, entry.b);
    const current = gainOf(a, b);
    if (current <= 1e-12) {
      continue;
    }
    if (Math.abs(current - entry.gain) > 1e-9) {
      heap.push({ gain: current, a, b });
      continue;
    }

    alive[b] = false;
    members[a] = members[a].concat(members[b]);
    members[b] = [];
    degree[a] += degree[b];
    degree[b] = 0;
    const targetNeighbors = adjacency.get(a)!;
    const sourceNeighbors = adjacency.get(b)!;
    for (const neighbor of [...sourceNeighbors]) {
      if (neighbor !== a) {
        weights.set(
          pairKey(neighbor, a),
          (weights.get(pairKey(neighbor, a)) ?? 0) +
            (weights.get(pairKey(neighbor, b)) ?? 0),
        );
        adjacency.get(neighbor)!.delete(b);
        adjacency.get(neighbor)!.add(a);
        targetNeighbors.add(neighbor);
      }
      weights.delete(pairKey(neighbor, b));
      sourceNeighbors.delete(neighbor);
    }
    targetNeighbors.delete(b);
    for (const neighbor of targetNeighbors) {
      if (!alive[neighbor]) {
        continue;
      }
      heap.push({
        gain: gainOf(Math.min(a, neighbor), Math.max(a, neighbor)),
        a: Math.min(a, neighbor),
        b: Math.max(a, neighbor),
      });
    }
  }

  const communities = members
    .filter((community) => community.length > 0)
    .sort((left, right) => {
      if (left.length !== right.length) {
        return right.length - left.length;
      }
      const leftMin = Math.min(...left);
      const rightMin = Math.min(...right);
      return leftMin - rightMin;
    });
  communities.forEach((community, index) => {
    for (const nodeIndex of community) {
      result.set(graph.ids[nodeIndex], index);
    }
  });
  return result;
}

function makeRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

interface EstimateState {
  speed: number;
  speedEfficiency: number;
}

function estimateFactor(
  nodeCount: number,
  swing: number,
  traction: number,
  state: EstimateState,
  jitterTolerance: number,
): EstimateState {
  const optimalJitter = 0.05 * Math.sqrt(nodeCount);
  const minimumJitter = Math.sqrt(optimalJitter);
  const minimumSpeedEfficiency = 0.05;

  const other = Math.min(10, (optimalJitter * traction) / (nodeCount * nodeCount));
  let jitter = jitterTolerance * Math.max(minimumJitter, other);

  let { speed, speedEfficiency } = state;

  if (swing / traction > 2) {
    if (speedEfficiency > minimumSpeedEfficiency) {
      speedEfficiency *= 0.5;
    }
    jitter = Math.max(jitter, jitterTolerance);
  }

  const targetSpeed =
    swing === 0 ? Number.POSITIVE_INFINITY : (jitter * speedEfficiency * traction) / swing;

  if (swing > jitter * traction) {
    if (speedEfficiency > minimumSpeedEfficiency) {
      speedEfficiency *= 0.7;
    }
  } else if (speed < 1000) {
    speedEfficiency *= 1.3;
  }

  speed += Math.min(targetSpeed - speed, 0.5 * speed);
  return { speed, speedEfficiency };
}

function forceAtlas2(
  graph: ProjectionGraph,
  config: Fa2Config,
  seed: number,
): LayoutPoint[] {
  const nodeCount = graph.ids.length;
  if (nodeCount === 0) {
    return [];
  }

  const random = makeRandom(seed);
  const xs = new Float64Array(nodeCount);
  const ys = new Float64Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) {
    xs[index] = random();
    ys[index] = random();
  }

  const mass = new Float64Array(nodeCount);
  for (let index = 0; index < nodeCount; index += 1) {
    mass[index] = Math.sqrt(graph.degrees[index] + 1);
  }

  const attractionX = new Float64Array(nodeCount);
  const attractionY = new Float64Array(nodeCount);
  const repulsionX = new Float64Array(nodeCount);
  const repulsionY = new Float64Array(nodeCount);
  const updateX = new Float64Array(nodeCount);
  const updateY = new Float64Array(nodeCount);

  let swing = 1;
  let traction = 1;
  let state: EstimateState = { speed: 1, speedEfficiency: 1 };

  for (let iteration = 0; iteration < config.maxIter; iteration += 1) {
    attractionX.fill(0);
    attractionY.fill(0);
    repulsionX.fill(0);
    repulsionY.fill(0);

    // Projection weights already contain the reference sqrt reduction
    // (weight = sqrt(accumulated sum)), so they are the FA2 edge weights
    // directly; applying sqrt here again would square-root twice.
    for (const edge of graph.edges) {
      const dx = xs[edge.a] - xs[edge.b];
      const dy = ys[edge.a] - ys[edge.b];
      const forceX = -dx * edge.weight;
      const forceY = -dy * edge.weight;
      attractionX[edge.a] += forceX;
      attractionY[edge.a] += forceY;
      attractionX[edge.b] -= forceX;
      attractionY[edge.b] -= forceY;
    }

    for (let left = 0; left < nodeCount; left += 1) {
      for (let right = left + 1; right < nodeCount; right += 1) {
        const dx = xs[left] - xs[right];
        const dy = ys[left] - ys[right];
        const distanceSquared = Math.max(dx * dx + dy * dy, 1e-24);
        const factor =
          ((mass[left] * mass[right]) / distanceSquared) * config.scalingRatio;
        const forceX = dx * factor;
        const forceY = dy * factor;
        repulsionX[left] += forceX;
        repulsionY[left] += forceY;
        repulsionX[right] -= forceX;
        repulsionY[right] -= forceY;
      }
    }

    let meanX = 0;
    let meanY = 0;
    for (let index = 0; index < nodeCount; index += 1) {
      meanX += xs[index];
      meanY += ys[index];
    }
    meanX /= nodeCount;
    meanY /= nodeCount;

    for (let index = 0; index < nodeCount; index += 1) {
      const gravityX = -config.gravity * mass[index] * (xs[index] - meanX);
      const gravityY = -config.gravity * mass[index] * (ys[index] - meanY);
      updateX[index] = attractionX[index] + repulsionX[index] + gravityX;
      updateY[index] = attractionY[index] + repulsionY[index] + gravityY;
    }

    for (let index = 0; index < nodeCount; index += 1) {
      swing +=
        mass[index] *
        Math.hypot(xs[index] - updateX[index], ys[index] - updateY[index]);
      traction +=
        0.5 *
        mass[index] *
        Math.hypot(xs[index] + updateX[index], ys[index] + updateY[index]);
    }

    state = estimateFactor(
      nodeCount,
      swing,
      traction,
      state,
      config.jitterTolerance,
    );

    let totalMovement = 0;
    for (let index = 0; index < nodeCount; index += 1) {
      const swinging = mass[index] * Math.hypot(updateX[index], updateY[index]);
      const factor = state.speed / (1 + Math.sqrt(state.speed * swinging));
      const movementX = updateX[index] * factor;
      const movementY = updateY[index] * factor;
      xs[index] += movementX;
      ys[index] += movementY;
      totalMovement += Math.abs(movementX) + Math.abs(movementY);
    }

    if (totalMovement < 1e-10) {
      break;
    }
  }

  return graph.ids.map((_, index) => ({ x: xs[index], y: ys[index] }));
}

interface EdgeContext {
  edges: { a: number; b: number }[];
  edgePairs: { left: number; right: number }[];
}

function buildEdgeContext(graph: ProjectionGraph): EdgeContext {
  const edges = graph.edges.map(({ a, b }) => ({ a, b }));
  const edgePairs: { left: number; right: number }[] = [];
  let examinations = 0;

  // Small graphs enumerate every disjoint pair. Large/dense projections stop
  // at a fixed sample and examination budget, so memory and scoring time stay
  // bounded. graph.edges is already sorted, making the prefix sample stable.
  scan: for (let left = 0; left < edges.length; left += 1) {
    for (let right = left + 1; right < edges.length; right += 1) {
      if (examinations >= MAX_EDGE_PAIR_EXAMINATIONS) {
        break scan;
      }
      examinations += 1;
      const first = edges[left];
      const second = edges[right];
      if (
        first.a !== second.a &&
        first.a !== second.b &&
        first.b !== second.a &&
        first.b !== second.b
      ) {
        edgePairs.push({ left, right });
        if (edgePairs.length >= MAX_EDGE_PAIR_SAMPLES) {
          break scan;
        }
      }
    }
  }
  return { edges, edgePairs };
}

function normalizePoints(points: readonly LayoutPoint[]): LayoutPoint[] {
  const count = points.length;
  if (count === 0) {
    return [];
  }
  let meanX = 0;
  let meanY = 0;
  for (const point of points) {
    meanX += point.x;
    meanY += point.y;
  }
  meanX /= count;
  meanY /= count;

  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const point of points) {
    const x = point.x - meanX;
    const y = point.y - meanY;
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  }
  const span = Math.max(maxX - minX, maxY - minY);
  const scale = span > 1e-12 ? 1 / span : 1;

  return points.map((point) => ({
    x: (point.x - meanX) * scale,
    y: (point.y - meanY) * scale,
  }));
}

function coefficientOfVariation(values: readonly number[]): number {
  if (values.length === 0) {
    return 0;
  }
  let mean = 0;
  for (const value of values) {
    mean += value;
  }
  mean /= values.length;
  if (mean <= 1e-12) {
    return 0;
  }
  let variance = 0;
  for (const value of values) {
    const delta = value - mean;
    variance += delta * delta;
  }
  variance /= values.length;
  return Math.sqrt(variance) / mean;
}

function nearestNeighborVariation(points: readonly LayoutPoint[]): number {
  if (points.length < 2) {
    return 0;
  }
  const nearest: number[] = [];
  for (let index = 0; index < points.length; index += 1) {
    let best = Number.POSITIVE_INFINITY;
    for (let other = 0; other < points.length; other += 1) {
      if (other === index) {
        continue;
      }
      best = Math.min(
        best,
        Math.hypot(points[index].x - points[other].x, points[index].y - points[other].y),
      );
    }
    nearest.push(best);
  }
  return coefficientOfVariation(nearest);
}

function edgeLengthVariation(
  points: readonly LayoutPoint[],
  context: EdgeContext,
): number {
  const lengths = context.edges.map(({ a, b }) =>
    Math.hypot(points[a].x - points[b].x, points[a].y - points[b].y),
  );
  return coefficientOfVariation(lengths);
}

function orientation(
  origin: LayoutPoint,
  first: LayoutPoint,
  second: LayoutPoint,
): number {
  return (
    (first.x - origin.x) * (second.y - origin.y) -
    (first.y - origin.y) * (second.x - origin.x)
  );
}

function crossingRate(
  points: readonly LayoutPoint[],
  context: EdgeContext,
): number {
  if (context.edges.length === 0) {
    return 0;
  }
  let crossings = 0;
  for (const pair of context.edgePairs) {
    const first = context.edges[pair.left];
    const second = context.edges[pair.right];
    const firstA = orientation(points[first.a], points[first.b], points[second.a]);
    const firstB = orientation(points[first.a], points[first.b], points[second.b]);
    const secondA = orientation(points[second.a], points[second.b], points[first.a]);
    const secondB = orientation(points[second.a], points[second.b], points[first.b]);
    if (firstA * firstB < -1e-11 && secondA * secondB < -1e-11) {
      crossings += 1;
    }
  }
  return crossings / Math.max(context.edges.length, 1);
}

function gridVariation(points: readonly LayoutPoint[]): number {
  const count = points.length;
  if (count === 0) {
    return 0;
  }
  const cellsPerSide = Math.max(2, Math.ceil(Math.sqrt(count)));
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const point of points) {
    minX = Math.min(minX, point.x);
    minY = Math.min(minY, point.y);
    maxX = Math.max(maxX, point.x);
    maxY = Math.max(maxY, point.y);
  }
  const span = Math.max(maxX - minX, maxY - minY, 1e-9);
  const counts = new Array<number>(cellsPerSide * cellsPerSide).fill(0);
  for (const point of points) {
    const column = Math.min(
      cellsPerSide - 1,
      Math.max(0, Math.floor(((point.x - minX) / span) * cellsPerSide)),
    );
    const row = Math.min(
      cellsPerSide - 1,
      Math.max(0, Math.floor(((point.y - minY) / span) * cellsPerSide)),
    );
    counts[row * cellsPerSide + column] += 1;
  }
  const mean = count / counts.length;
  if (mean <= 0) {
    return Number.POSITIVE_INFINITY;
  }
  let variance = 0;
  for (const value of counts) {
    const delta = value - mean;
    variance += delta * delta;
  }
  variance /= counts.length;
  return Math.sqrt(variance) / mean;
}

function intrinsicScore(
  raw: readonly LayoutPoint[],
  graph: ProjectionGraph,
  context: EdgeContext,
): number {
  if (graph.ids.length < 3) {
    return Number.NEGATIVE_INFINITY;
  }
  const points = normalizePoints(raw);

  const values = {
    cross: crossingRate(points, context),
    local: nearestNeighborVariation(points),
    grid: gridVariation(points),
    edge: edgeLengthVariation(points, context),
  };

  let penalty = 0;
  for (const key of Object.keys(values) as (keyof typeof values)[]) {
    const target = SCORE_TARGETS[key];
    const { weight, harshness } = SCORE_WEIGHTS[key];
    const excess = Math.max(0, values[key] / target - 1);
    penalty += weight * harshness * excess;
  }

  // The upstream reference also scores a greedy-modularity silhouette term.
  // Keeping that community detection in TS would add a large, order-sensitive
  // reduction, so this front-end score uses only crossings, nearest-neighbour
  // spacing, grid occupancy and edge-length variation. max_iter and the FA2
  // update rules below are unchanged from the reference.
  return -penalty;
}

function paramsLayout(graph: ProjectionGraph, seed: number): LayoutPoint[] {
  if (graph.ids.length < 3) {
    return forceAtlas2(graph, FA2_CONFIGS[0], seed);
  }
  const context = buildEdgeContext(graph);
  let best: LayoutPoint[] | null = null;
  let bestScore = Number.NEGATIVE_INFINITY;
  for (const config of FA2_CONFIGS) {
    const raw = forceAtlas2(graph, config, seed);
    const score = intrinsicScore(raw, graph, context);
    if (score > bestScore) {
      bestScore = score;
      best = raw;
    }
  }
  return best ?? forceAtlas2(graph, FA2_CONFIGS[0], seed);
}

function connectedComponents(graph: ProjectionGraph): number[][] {
  const visited = new Uint8Array(graph.ids.length);
  const components: number[][] = [];
  for (let start = 0; start < graph.ids.length; start += 1) {
    if (visited[start]) {
      continue;
    }
    const component: number[] = [];
    const queue = [start];
    visited[start] = 1;
    for (let head = 0; head < queue.length; head += 1) {
      const current = queue[head];
      component.push(current);
      for (const neighbor of graph.neighbors[current]) {
        if (!visited[neighbor]) {
          visited[neighbor] = 1;
          queue.push(neighbor);
        }
      }
    }
    component.sort((left, right) => left - right);
    components.push(component);
  }
  components.sort(
    (left, right) =>
      right.length - left.length ||
      compareIds(graph.ids[left[0]], graph.ids[right[0]]),
  );
  return components;
}

function median(values: readonly number[]): number {
  if (values.length === 0) {
    return 0;
  }
  const sorted = [...values].sort((left, right) => left - right);
  const middle = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) {
    return sorted[middle];
  }
  return (sorted[middle - 1] + sorted[middle]) / 2;
}

function nearestNeighborScale(points: readonly LayoutPoint[]): number {
  if (points.length < 2) {
    return 1;
  }
  const nearest: number[] = [];
  for (let index = 0; index < points.length; index += 1) {
    let best = Number.POSITIVE_INFINITY;
    for (let other = 0; other < points.length; other += 1) {
      if (other === index) {
        continue;
      }
      best = Math.min(
        best,
        Math.hypot(points[index].x - points[other].x, points[index].y - points[other].y),
      );
    }
    nearest.push(best);
  }
  const value = median(nearest);
  return value > 1e-12 ? value : 1;
}

interface Blob {
  ids: string[];
  points: LayoutPoint[];
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

function componentBlobs(
  graph: ProjectionGraph,
  projection: readonly TagProjectionEdge[],
  components: readonly number[][],
  seed: number,
): Blob[] {
  const blobs: Blob[] = [];
  for (const component of components) {
    const ids = component.map((index) => graph.ids[index]).sort(compareIds);
    const subGraph = createGraph(ids, projection);
    const raw = paramsLayout(subGraph, seed);
    const points = raw.map((point) => ({ ...point }));

    if (ids.length > 1) {
      const scale = nearestNeighborScale(points);
      for (const point of points) {
        point.x /= scale;
        point.y /= scale;
      }
    } else if (points.length === 1) {
      points[0] = { x: 0, y: 0 };
    }

    let minX = Number.POSITIVE_INFINITY;
    let minY = Number.POSITIVE_INFINITY;
    let maxX = Number.NEGATIVE_INFINITY;
    let maxY = Number.NEGATIVE_INFINITY;
    for (const point of points) {
      minX = Math.min(minX, point.x);
      minY = Math.min(minY, point.y);
      maxX = Math.max(maxX, point.x);
      maxY = Math.max(maxY, point.y);
    }
    blobs.push({ ids, points, minX, minY, maxX, maxY });
  }
  return blobs;
}

interface RowInfo {
  boxes: number[];
  maxHeight: number;
  width: number;
}

function findBestRow(
  rows: readonly RowInfo[],
  rowCount: number,
  pageRatio: number,
  rectangle: readonly [number, number],
): number {
  let totalWidth = 0;
  let totalHeight = 0;
  for (let index = 0; index < rowCount; index += 1) {
    totalWidth = Math.max(totalWidth, rows[index].width);
    totalHeight += rows[index].maxHeight;
  }

  let bestRow = -1;
  totalWidth = Math.max(totalWidth, rectangle[0]);
  totalHeight += rectangle[1];

  let bestArea = Math.max(
    pageRatio * totalHeight * totalHeight,
    (totalWidth * totalWidth) / pageRatio,
  );

  for (let index = 0; index < rowCount; index += 1) {
    const row = rows[index];
    const width = row.width + rectangle[0];
    const height = Math.max(row.maxHeight, rectangle[1]);
    const area = Math.max(
      pageRatio * height * height,
      (width * width) / pageRatio,
    );
    if (area < bestArea) {
      bestArea = area;
      bestRow = index;
    }
  }
  return bestRow;
}

function tileToRowsPacker(
  boxes: readonly (readonly [number, number])[],
  pageRatio: number,
): LayoutPoint[] {
  const count = boxes.length;
  if (count === 0) {
    return [];
  }

  const rows: RowInfo[] = [];
  let rowCount = 0;

  const order = Array.from({ length: count }, (_, index) => index).sort(
    (left, right) => boxes[right][1] - boxes[left][1] || left - right,
  );

  for (const sortedIndex of order) {
    const rectangle = boxes[sortedIndex];
    const bestRow = findBestRow(rows, rowCount, pageRatio, rectangle);
    if (bestRow < 0) {
      rows[rowCount] = {
        boxes: [sortedIndex],
        maxHeight: rectangle[1],
        width: rectangle[0],
      };
      rowCount += 1;
    } else {
      const row = rows[bestRow];
      row.boxes.push(sortedIndex);
      row.maxHeight = Math.max(row.maxHeight, rectangle[1]);
      row.width += rectangle[0];
    }
  }

  const offsets: LayoutPoint[] = Array.from({ length: count }, () => ({
    x: 0,
    y: 0,
  }));
  let y = 0;
  for (let index = 0; index < rowCount; index += 1) {
    const row = rows[index];
    let x = 0;
    for (const boxIndex of row.boxes) {
      offsets[boxIndex] = { x, y };
      x += boxes[boxIndex][0];
    }
    y += row.maxHeight;
  }
  return offsets;
}

function packBlobs(
  blobs: readonly Blob[],
  border: number,
): Map<string, LayoutPoint> {
  const boxes = blobs.map(
    (blob) =>
      [blob.maxX - blob.minX + border, blob.maxY - blob.minY + border] as const,
  );
  const offsets = tileToRowsPacker(boxes, 1);
  const positions = new Map<string, LayoutPoint>();
  blobs.forEach((blob, index) => {
    const offset = offsets[index];
    blob.ids.forEach((id, pointIndex) => {
      const point = blob.points[pointIndex];
      positions.set(id, {
        x: point.x - blob.minX + offset.x + border / 2,
        y: point.y - blob.minY + offset.y + border / 2,
      });
    });
  });
  return positions;
}

function layoutTagPositions(
  tagIds: readonly string[],
  projection: readonly TagProjectionEdge[],
  seed: number,
): Map<string, LayoutPoint> {
  const graph = createGraph(tagIds, projection);
  if (graph.ids.length === 0) {
    return new Map();
  }

  const baseline = paramsLayout(graph, seed);
  const toMap = (points: readonly LayoutPoint[]): Map<string, LayoutPoint> =>
    new Map(graph.ids.map((id, index) => [id, points[index]]));

  if (graph.ids.length < 3) {
    return toMap(baseline);
  }

  const context = buildEdgeContext(graph);
  const baselineScore = intrinsicScore(baseline, graph, context);
  const components = connectedComponents(graph);
  if (components.length <= 1) {
    return toMap(baseline);
  }

  const blobs = componentBlobs(graph, projection, components, seed);
  const candidates: { score: number; points: LayoutPoint[] }[] = [
    { score: baselineScore, points: baseline },
  ];

  for (const border of PACKING_BORDERS) {
    const packed = packBlobs(blobs, border);
    const points = graph.ids.map(
      (id) => packed.get(id) ?? { x: 0, y: 0 },
    );
    candidates.push({
      score: intrinsicScore(points, graph, context),
      points,
    });
  }

  const bestScore = Math.max(...candidates.map((candidate) => candidate.score));
  const chosen =
    candidates.find(
      (candidate) => candidate.score >= bestScore - PACKING_TOLERANCE,
    ) ?? candidates[0];

  return toMap(chosen.points);
}

function hashString(value: string): number {
  let hash = 2166136261 >>> 0;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function hashAngle(value: string): number {
  return (hashString(value) % 360) * (Math.PI / 180);
}

export function layoutHypergraph(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
  options: HypergraphLayoutOptions = {},
): Map<string, LayoutPoint> {
  const width = options.width ?? DEFAULT_HYPERGRAPH_WIDTH;
  const height = options.height ?? DEFAULT_HYPERGRAPH_HEIGHT;
  let largestRadius = 0;
  for (const node of nodes) {
    if (node.kind === 'tag') {
      largestRadius = Math.max(largestRadius, tagNodeGeometry(node.title).radius);
    }
  }
  const spacing =
    options.spacing ??
    Math.max(DEFAULT_HYPERGRAPH_SPACING, largestRadius * 2 + 60);

  const hyperedges = buildExperienceHyperedges(nodes, links);
  const projection = buildTagProjection(hyperedges);
  const tagIds = nodes
    .filter((node) => node.kind === 'tag')
    .map((node) => node.id)
    .sort(compareIds);

  const raw = layoutTagPositions(tagIds, projection, FA2_SEED);
  const ids = [...raw.keys()].sort(compareIds);
  const rawPoints = ids.map((id) => raw.get(id)!);
  const scale =
    rawPoints.length > 1 ? spacing / nearestNeighborScale(rawPoints) : 1;

  const scaled = rawPoints.map((point) => ({
    x: Number.isFinite(point.x) ? point.x * scale : 0,
    y: Number.isFinite(point.y) ? point.y * scale : 0,
  }));

  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const point of scaled) {
    minX = Math.min(minX, point.x);
    minY = Math.min(minY, point.y);
    maxX = Math.max(maxX, point.x);
    maxY = Math.max(maxY, point.y);
  }
  const offsetX = scaled.length > 0 ? width / 2 - (minX + maxX) / 2 : 0;
  const offsetY = scaled.length > 0 ? height / 2 - (minY + maxY) / 2 : 0;

  const layout = new Map<string, LayoutPoint>();
  ids.forEach((id, index) => {
    layout.set(id, {
      x: scaled[index].x + offsetX,
      y: scaled[index].y + offsetY,
    });
  });

  for (const hyperedge of hyperedges) {
    const members = hyperedge.tagIds
      .map((tagId) => layout.get(tagId))
      .filter((point): point is LayoutPoint => point !== undefined);
    if (members.length === 0) {
      continue;
    }

    let centerX = 0;
    let centerY = 0;
    for (const point of members) {
      centerX += point.x;
      centerY += point.y;
    }
    centerX /= members.length;
    centerY /= members.length;

    const angle = hashAngle(hyperedge.id);
    const point: LayoutPoint =
      hyperedge.tagIds.length === 1
        ? {
            x: centerX + Math.cos(angle) * SINGLE_TAG_OFFSET,
            y: centerY + Math.sin(angle) * SINGLE_TAG_OFFSET,
          }
        : { x: centerX, y: centerY };
    layout.set(hyperedge.id, point);
  }

  return layout;
}
