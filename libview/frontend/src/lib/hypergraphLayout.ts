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

function compareIds(left: string, right: string): number {
  const leftPoints = Array.from(left);
  const rightPoints = Array.from(right);
  const length = Math.min(leftPoints.length, rightPoints.length);
  for (let index = 0; index < length; index += 1) {
    const leftPoint = leftPoints[index].codePointAt(0) ?? 0;
    const rightPoint = rightPoints[index].codePointAt(0) ?? 0;
    if (leftPoint !== rightPoint) {
      return leftPoint - rightPoint;
    }
  }
  return leftPoints.length - rightPoints.length;
}

function isExperienceKind(kind: ResourceKind): boolean {
  return kind === 'fact' || kind === 'derived';
}

function codePointLength(value: string): number {
  return Array.from(value).length;
}

function hyperedgeId(tagIds: readonly string[]): string {
  return `hyperedge:${tagIds.map((tag) => `${codePointLength(tag)}:${tag}`).join('')}`;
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
  tags: readonly GraphNode[],
  hyperedges: readonly ExperienceHyperedge[],
): Map<string, number> {
  const tagIds = tags
    .filter((node) => node.kind === 'tag')
    .map((node) => node.id)
    .sort(compareIds);
  const projection = buildTagProjection(hyperedges);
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
