import type { GraphLink, GraphNode, ResourceKind } from '../api/types';

export interface LayoutPoint {
  x: number;
  y: number;
}

export interface KnowledgeLayoutOptions {
  focusId?: string | null;
  previousPositions?:
    | ReadonlyMap<string, LayoutPoint>
    | Readonly<Record<string, LayoutPoint>>
    | null;
  width?: number;
  height?: number;
  ticks?: number;
}

export const DEFAULT_LAYOUT_WIDTH = 960;
export const DEFAULT_LAYOUT_HEIGHT = 640;

export interface NodeDimensions {
  width: number;
  height: number;
  radius: number;
}

const nodeDimensions: Record<ResourceKind, { width: number; height: number }> = {
  fact: { width: 190, height: 64 },
  derived: { width: 190, height: 64 },
  tag: { width: 154, height: 40 },
};

const maxNodeWidth = Object.values(nodeDimensions).reduce(
  (width, dimensions) => Math.max(width, dimensions.width),
  0,
);
const maxNodeHeight = Object.values(nodeDimensions).reduce(
  (height, dimensions) => Math.max(height, dimensions.height),
  0,
);

const RING_GAP = 28;
const RING_SAFETY = 1.05;
const COMPONENT_GAP = 96;
const GRID_GAP = 32;
const GRID_STEP_X = maxNodeWidth + GRID_GAP;
const GRID_STEP_Y = maxNodeHeight + GRID_GAP;
const OUTSIDE_CELL = Math.max(maxNodeWidth, maxNodeHeight) + GRID_GAP;

export function knowledgeNodeDimensions(kind: ResourceKind): NodeDimensions {
  const dimensions = nodeDimensions[kind];
  return {
    ...dimensions,
    radius: Math.hypot(dimensions.width / 2, dimensions.height / 2),
  };
}

export function knowledgeNodeRadius(kind: ResourceKind): number {
  return knowledgeNodeDimensions(kind).radius;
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

function sortNodesById(nodes: readonly GraphNode[]): GraphNode[] {
  return [...nodes].sort((left, right) => compareIds(left.id, right.id));
}

function hashString(value: string): number {
  let hash = 2166136261 >>> 0;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function linkKey(link: GraphLink): string {
  return `${link.source}\u0000${link.target}\u0000${link.relation}\u0000${
    link.reason ?? ''
  }`;
}

function previousPoint(
  previous: KnowledgeLayoutOptions['previousPositions'],
  id: string,
): LayoutPoint | null {
  if (!previous) {
    return null;
  }
  if (previous instanceof Map) {
    return previous.get(id) ?? null;
  }
  return (previous as Readonly<Record<string, LayoutPoint>>)[id] ?? null;
}

function isExperience(kind: ResourceKind): boolean {
  return kind === 'fact' || kind === 'derived';
}

interface GraphIndex {
  adjacency: Map<string, string[]>;
  degrees: Map<string, number>;
  edges: GraphLink[];
}

function buildGraphIndex(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
): GraphIndex {
  const ids = new Set(nodes.map((node) => node.id));
  const seen = new Set<string>();
  const edges: GraphLink[] = [];
  for (const link of links) {
    if (
      !ids.has(link.source) ||
      !ids.has(link.target) ||
      link.source === link.target
    ) {
      continue;
    }
    const key = linkKey(link);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    edges.push(link);
  }
  edges.sort((left, right) => compareIds(linkKey(left), linkKey(right)));

  const adjacency = new Map<string, string[]>();
  for (const node of nodes) {
    adjacency.set(node.id, []);
  }
  for (const edge of edges) {
    adjacency.get(edge.source)!.push(edge.target);
    adjacency.get(edge.target)!.push(edge.source);
  }

  const degrees = new Map<string, number>();
  for (const [id, neighbors] of adjacency) {
    neighbors.sort(compareIds);
    let write = 0;
    for (let read = 0; read < neighbors.length; read += 1) {
      if (write === 0 || neighbors[write - 1] !== neighbors[read]) {
        neighbors[write] = neighbors[read];
        write += 1;
      }
    }
    neighbors.length = write;
    degrees.set(id, write);
  }

  return { adjacency, degrees, edges };
}

export function filterBipartiteLinks(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
): GraphLink[] {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const seen = new Set<string>();
  const filtered: GraphLink[] = [];
  for (const link of links) {
    const source = byId.get(link.source);
    const target = byId.get(link.target);
    if (!source || !target || source.id === target.id) {
      continue;
    }
    let experience: GraphNode;
    let tag: GraphNode;
    if (isExperience(source.kind) && target.kind === 'tag') {
      experience = source;
      tag = target;
    } else if (source.kind === 'tag' && isExperience(target.kind)) {
      experience = target;
      tag = source;
    } else {
      continue;
    }
    const normalized: GraphLink = {
      source: experience.id,
      target: tag.id,
      relation: link.relation,
      reason: link.reason,
    };
    const key = linkKey(normalized);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    filtered.push(normalized);
  }
  return sortLinksByKey(filtered);
}

function sortLinksByKey(links: readonly GraphLink[]): GraphLink[] {
  return [...links].sort((left, right) =>
    compareIds(linkKey(left), linkKey(right)),
  );
}

function compareNodePriority(
  left: GraphNode,
  right: GraphNode,
  degrees: ReadonlyMap<string, number>,
): number {
  const degreeDelta =
    (degrees.get(right.id) ?? 0) - (degrees.get(left.id) ?? 0);
  if (degreeDelta !== 0) {
    return degreeDelta;
  }
  const leftTag = left.kind === 'tag' ? 0 : 1;
  const rightTag = right.kind === 'tag' ? 0 : 1;
  if (leftTag !== rightTag) {
    return leftTag - rightTag;
  }
  return compareIds(left.id, right.id);
}

interface SelectionIndex {
  byId: Map<string, GraphNode>;
  adjacency: Map<string, string[]>;
  degrees: Map<string, number>;
  orderedNodes: GraphNode[];
}

function buildSelectionIndex(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
): SelectionIndex {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const neighborSets = new Map<string, Set<string>>();
  for (const node of nodes) {
    neighborSets.set(node.id, new Set());
  }
  for (const link of links) {
    if (
      !byId.has(link.source) ||
      !byId.has(link.target) ||
      link.source === link.target
    ) {
      continue;
    }
    neighborSets.get(link.source)!.add(link.target);
    neighborSets.get(link.target)!.add(link.source);
  }

  const degrees = new Map<string, number>();
  for (const [id, neighbors] of neighborSets) {
    degrees.set(id, neighbors.size);
  }

  const orderedNodes = [...nodes].sort((left, right) =>
    compareNodePriority(left, right, degrees),
  );
  const adjacency = new Map<string, string[]>();
  for (const node of nodes) {
    adjacency.set(node.id, []);
  }
  for (const node of orderedNodes) {
    for (const neighbor of neighborSets.get(node.id) ?? []) {
      adjacency.get(neighbor)!.push(node.id);
    }
  }

  return { byId, adjacency, degrees, orderedNodes };
}

export interface KnowledgeGraphWindow {
  nodes: GraphNode[];
  links: GraphLink[];
  hiddenNodeCount: number;
}

export function selectKnowledgeGraphWindow(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
  budget: number,
  priorityId?: string | null,
): KnowledgeGraphWindow {
  const limit = Math.floor(budget);
  if (!(limit > 0)) {
    return { nodes: [], links: [], hiddenNodeCount: nodes.length };
  }

  const nodeIds = new Set(nodes.map((node) => node.id));
  if (limit >= nodes.length) {
    return {
      nodes: sortNodesById(nodes),
      links: sortLinksByKey(
        links.filter(
          (link) =>
            nodeIds.has(link.source) && nodeIds.has(link.target),
        ),
      ),
      hiddenNodeCount: 0,
    };
  }

  const index = buildSelectionIndex(nodes, links);
  const selected = new Set<string>();
  const visited = new Set<string>();

  const expand = (startId: string): void => {
    const queue: string[] = [startId];
    visited.add(startId);
    selected.add(startId);
    for (let head = 0; head < queue.length; head += 1) {
      if (selected.size >= limit) {
        return;
      }
      const id = queue[head];
      for (const neighbor of index.adjacency.get(id) ?? []) {
        if (selected.size >= limit) {
          return;
        }
        if (visited.has(neighbor)) {
          continue;
        }
        visited.add(neighbor);
        selected.add(neighbor);
        queue.push(neighbor);
      }
    }
  };

  if (
    priorityId &&
    priorityId.length > 0 &&
    index.byId.has(priorityId) &&
    !visited.has(priorityId)
  ) {
    expand(priorityId);
  }

  if (selected.size < limit) {
    for (const node of index.orderedNodes) {
      if (selected.size >= limit) {
        break;
      }
      if ((index.degrees.get(node.id) ?? 0) === 0) {
        continue;
      }
      if (visited.has(node.id)) {
        continue;
      }
      expand(node.id);
    }
  }

  if (selected.size < limit) {
    for (const node of index.orderedNodes) {
      if (selected.size >= limit) {
        break;
      }
      if ((index.degrees.get(node.id) ?? 0) !== 0) {
        continue;
      }
      if (visited.has(node.id)) {
        continue;
      }
      visited.add(node.id);
      selected.add(node.id);
    }
  }

  const selectedIds = new Set(selected);
  return {
    nodes: sortNodesById(
      nodes.filter((node) => selectedIds.has(node.id)),
    ),
    links: sortLinksByKey(
      links.filter(
        (link) =>
          selectedIds.has(link.source) &&
          selectedIds.has(link.target),
      ),
    ),
    hiddenNodeCount: nodes.length - selected.size,
  };
}

interface Bounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

function boundsOf(
  nodes: readonly GraphNode[],
  positions: ReadonlyMap<string, LayoutPoint>,
): Bounds | null {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  let found = false;
  for (const node of nodes) {
    const point = positions.get(node.id);
    if (!point) {
      continue;
    }
    const dimensions = knowledgeNodeDimensions(node.kind);
    minX = Math.min(minX, point.x - dimensions.width / 2);
    minY = Math.min(minY, point.y - dimensions.height / 2);
    maxX = Math.max(maxX, point.x + dimensions.width / 2);
    maxY = Math.max(maxY, point.y + dimensions.height / 2);
    found = true;
  }
  return found ? { minX, minY, maxX, maxY } : null;
}

function maxNodeRadius(nodes: readonly GraphNode[]): number {
  let maximum = 0;
  for (const node of nodes) {
    maximum = Math.max(maximum, knowledgeNodeRadius(node.kind));
  }
  return maximum;
}

function ringPackingRadius(nodes: readonly GraphNode[], gap: number): number {
  if (nodes.length <= 1) {
    return 0;
  }
  const radii = nodes.map((node) => knowledgeNodeRadius(node.kind));
  const margins = new Array<number>(radii.length);
  let maxMargin = 0;
  let total = 0;
  for (let index = 0; index < radii.length; index += 1) {
    const margin =
      radii[index] + radii[(index + 1) % radii.length] + gap;
    margins[index] = margin;
    total += margin;
    maxMargin = Math.max(maxMargin, margin);
  }

  const angleSum = (radius: number): number => {
    let sum = 0;
    for (const margin of margins) {
      sum += 2 * Math.asin(Math.min(1, margin / (2 * radius)));
    }
    return sum;
  };

  let low = maxMargin / 2;
  let high = Math.max(low, total / (Math.PI * 2));
  while (angleSum(high) > Math.PI * 2) {
    high *= 2;
  }
  for (let step = 0; step < 48; step += 1) {
    const middle = (low + high) / 2;
    if (angleSum(middle) <= Math.PI * 2) {
      high = middle;
    } else {
      low = middle;
    }
  }
  return high * RING_SAFETY;
}

function ringCapacity(
  radius: number,
  maxRadius: number,
  gap: number,
): number {
  if (!(radius > 0)) {
    return 1;
  }
  const margin = (2 * maxRadius + gap) * 1.02;
  const ratio = margin / (2 * radius);
  if (ratio >= 1) {
    return 1;
  }
  return Math.max(1, Math.floor(Math.PI / Math.asin(ratio)));
}

function placeRing(
  nodes: readonly GraphNode[],
  positions: Map<string, LayoutPoint>,
  center: LayoutPoint,
  radius: number,
  angleOffset: number,
): number {
  if (nodes.length === 0) {
    return radius;
  }
  const effectiveRadius = Math.max(
    radius,
    ringPackingRadius(nodes, RING_GAP),
  );
  if (nodes.length === 1) {
    positions.set(nodes[0].id, {
      x: center.x + Math.cos(angleOffset) * effectiveRadius,
      y: center.y + Math.sin(angleOffset) * effectiveRadius,
    });
    return effectiveRadius;
  }

  const radii = nodes.map((node) => knowledgeNodeRadius(node.kind));
  const margins = new Array<number>(radii.length);
  for (let index = 0; index < radii.length; index += 1) {
    margins[index] =
      radii[index] + radii[(index + 1) % radii.length] + RING_GAP;
  }
  const deltas = margins.map((margin) =>
    2 * Math.asin(Math.min(1, margin / (2 * effectiveRadius))),
  );
  let used = 0;
  for (const delta of deltas) {
    used += delta;
  }
  const scale = used > Math.PI * 2 ? (Math.PI * 2) / used : 1;
  const extra =
    used < Math.PI * 2
      ? (Math.PI * 2 - used) / nodes.length
      : 0;

  let angle = angleOffset;
  for (let index = 0; index < nodes.length; index += 1) {
    positions.set(nodes[index].id, {
      x: center.x + Math.cos(angle) * effectiveRadius,
      y: center.y + Math.sin(angle) * effectiveRadius,
    });
    angle += deltas[index] * scale + extra;
  }
  return effectiveRadius;
}

interface RingGroupLayout {
  radius: number;
  maxRadius: number;
}

function layoutRingGroup(
  nodes: readonly GraphNode[],
  positions: Map<string, LayoutPoint>,
  center: LayoutPoint,
  innerRadius: number,
  angleOffset: number,
): RingGroupLayout {
  if (nodes.length === 0) {
    return { radius: 0, maxRadius: 0 };
  }
  const radii = nodes.map((node) => knowledgeNodeRadius(node.kind));
  const suffixMax = new Array<number>(nodes.length + 1).fill(0);
  for (let index = nodes.length - 1; index >= 0; index -= 1) {
    suffixMax[index] = Math.max(suffixMax[index + 1], radii[index]);
  }

  let index = 0;
  let previousRadius = 0;
  let previousMaxRadius = 0;
  let first = true;
  let result: RingGroupLayout = { radius: 0, maxRadius: 0 };

  while (index < nodes.length) {
    const remainingMaxRadius = suffixMax[index];
    const plannedRadius = first
      ? Math.max(innerRadius, 1)
      : previousRadius +
        previousMaxRadius +
        remainingMaxRadius +
        RING_GAP;
    let capacity = ringCapacity(
      plannedRadius,
      remainingMaxRadius,
      RING_GAP,
    );
    capacity = Math.min(capacity, nodes.length - index);
    if (capacity < 1) {
      capacity = 1;
    }

    const ringNodes = nodes.slice(index, index + capacity);
    let ringMaxRadius = 0;
    for (const node of ringNodes) {
      ringMaxRadius = Math.max(
        ringMaxRadius,
        knowledgeNodeRadius(node.kind),
      );
    }
    const radius = placeRing(
      ringNodes,
      positions,
      center,
      plannedRadius,
      angleOffset,
    );
    result = { radius, maxRadius: ringMaxRadius };
    previousRadius = radius;
    previousMaxRadius = ringMaxRadius;
    first = false;
    index += capacity;
  }

  return result;
}

function chooseRoot(
  component: readonly GraphNode[],
  degrees: ReadonlyMap<string, number>,
): GraphNode {
  const tags = component.filter((node) => node.kind === 'tag');
  const candidates = tags.length > 0 ? tags : component;
  return [...candidates].sort((left, right) => {
    const degreeDelta =
      (degrees.get(right.id) ?? 0) - (degrees.get(left.id) ?? 0);
    if (degreeDelta !== 0) {
      return degreeDelta;
    }
    return compareIds(left.id, right.id);
  })[0];
}

interface ComponentLayout {
  rootId: string;
  nodes: GraphNode[];
  positions: Map<string, LayoutPoint>;
  bounds: Bounds;
}

function layoutComponent(
  component: readonly GraphNode[],
  index: GraphIndex,
): ComponentLayout {
  const byId = new Map(component.map((node) => [node.id, node]));
  const root = chooseRoot(component, index.degrees);
  const levels: GraphNode[][] = [[root]];
  const levelOf = new Map<string, number>([[root.id, 0]]);
  const queue: string[] = [root.id];

  for (let head = 0; head < queue.length; head += 1) {
    const id = queue[head];
    const level = levelOf.get(id)!;
    for (const neighbor of index.adjacency.get(id) ?? []) {
      if (levelOf.has(neighbor)) {
        continue;
      }
      levelOf.set(neighbor, level + 1);
      if (!levels[level + 1]) {
        levels[level + 1] = [];
      }
      levels[level + 1].push(byId.get(neighbor)!);
      queue.push(neighbor);
    }
  }

  for (const level of levels) {
    level.sort((left, right) => compareIds(left.id, right.id));
  }

  const positions = new Map<string, LayoutPoint>();
  positions.set(root.id, { x: 0, y: 0 });
  const angleOffset = (hashString(root.id) % 360) * (Math.PI / 180);
  let previousRadius = 0;
  let previousMaxRadius = knowledgeNodeRadius(root.kind);

  for (let depth = 1; depth < levels.length; depth += 1) {
    const level = levels[depth];
    const levelMaxRadius = maxNodeRadius(level);
    const baseRadius =
      previousRadius + previousMaxRadius + levelMaxRadius + RING_GAP;
    const ringLayout = layoutRingGroup(
      level,
      positions,
      { x: 0, y: 0 },
      baseRadius,
      angleOffset,
    );
    previousRadius = ringLayout.radius;
    previousMaxRadius = ringLayout.maxRadius;
  }

  const bounds = boundsOf(component, positions)!;
  return {
    rootId: root.id,
    nodes: [...component],
    positions,
    bounds,
  };
}

function centerPositions(
  nodes: readonly GraphNode[],
  positions: Map<string, LayoutPoint>,
  width: number,
  height: number,
): void {
  const bounds = boundsOf(nodes, positions);
  if (!bounds) {
    return;
  }
  const offsetX = width / 2 - (bounds.minX + bounds.maxX) / 2;
  const offsetY = height / 2 - (bounds.minY + bounds.maxY) / 2;
  for (const point of positions.values()) {
    point.x += offsetX;
    point.y += offsetY;
  }
}

function seedPreviousPositions(
  nodes: readonly GraphNode[],
  previous: KnowledgeLayoutOptions['previousPositions'],
): Map<string, LayoutPoint> {
  const positions = new Map<string, LayoutPoint>();
  for (const node of nodes) {
    const point = previousPoint(previous, node.id);
    if (point) {
      positions.set(node.id, { x: point.x, y: point.y });
    }
  }
  return positions;
}

interface PlacementEntry {
  node: GraphNode;
  point: LayoutPoint;
}

interface PlacementIndex {
  add(node: GraphNode, point: LayoutPoint): void;
  overlaps(node: GraphNode, point: LayoutPoint): boolean;
}

function createPlacementIndex(
  nodes: readonly GraphNode[],
  positions: ReadonlyMap<string, LayoutPoint>,
): PlacementIndex {
  const cellSize = Math.max(maxNodeWidth, maxNodeHeight) + GRID_GAP;
  const buckets = new Map<string, PlacementEntry[]>();
  const bucketKey = (column: number, row: number): string =>
    `${column}:${row}`;

  const add = (node: GraphNode, point: LayoutPoint): void => {
    const key = bucketKey(
      Math.floor(point.x / cellSize),
      Math.floor(point.y / cellSize),
    );
    const bucket = buckets.get(key);
    if (bucket) {
      bucket.push({ node, point });
    } else {
      buckets.set(key, [{ node, point }]);
    }
  };

  for (const node of nodes) {
    const point = positions.get(node.id);
    if (point) {
      add(node, point);
    }
  }

  return {
    add,
    overlaps(node: GraphNode, point: LayoutPoint): boolean {
      const dimensions = knowledgeNodeDimensions(node.kind);
      const column = Math.floor(point.x / cellSize);
      const row = Math.floor(point.y / cellSize);
      for (let dx = -1; dx <= 1; dx += 1) {
        for (let dy = -1; dy <= 1; dy += 1) {
          const bucket = buckets.get(bucketKey(column + dx, row + dy));
          if (!bucket) {
            continue;
          }
          for (const entry of bucket) {
            const other = knowledgeNodeDimensions(entry.node.kind);
            if (
              Math.abs(point.x - entry.point.x) <
                (dimensions.width + other.width) / 2 &&
              Math.abs(point.y - entry.point.y) <
                (dimensions.height + other.height) / 2
            ) {
              return true;
            }
          }
        }
      }
      return false;
    },
  };
}

function spiralOffsetAt(step: number): { column: number; row: number } {
  if (step <= 0) {
    return { column: 0, row: 0 };
  }
  const index = step - 1;
  let ring = Math.floor((1 + Math.sqrt(1 + index)) / 2);
  while (index >= 4 * ring * (ring + 1)) {
    ring += 1;
  }
  while (index < 4 * ring * (ring - 1)) {
    ring -= 1;
  }

  let offset = index - 4 * ring * (ring - 1);
  if (offset < 2 * ring + 1) {
    return { column: offset - ring, row: -ring };
  }
  offset -= 2 * ring + 1;
  if (offset < 2 * ring) {
    return { column: ring, row: -ring + 1 + offset };
  }
  offset -= 2 * ring;
  if (offset < 2 * ring) {
    return { column: ring - 1 - offset, row: ring };
  }
  offset -= 2 * ring;
  return { column: -ring, row: ring - 1 - offset };
}

function spiralPoint(
  node: GraphNode,
  anchor: LayoutPoint,
  index: PlacementIndex,
  cursors: Map<string, number>,
): LayoutPoint {
  const baseColumn = Math.round(anchor.x / GRID_STEP_X);
  const baseRow = Math.round(anchor.y / GRID_STEP_Y);
  const key = `${baseColumn}:${baseRow}`;
  let step = cursors.get(key) ?? 0;

  for (;;) {
    const offset = spiralOffsetAt(step);
    step += 1;
    const point = {
      x: (baseColumn + offset.column) * GRID_STEP_X,
      y: (baseRow + offset.row) * GRID_STEP_Y,
    };
    if (!index.overlaps(node, point)) {
      cursors.set(key, step);
      return point;
    }
  }
}

function placedCentroid(
  id: string,
  index: GraphIndex,
  positions: ReadonlyMap<string, LayoutPoint>,
): LayoutPoint | null {
  let totalX = 0;
  let totalY = 0;
  let count = 0;
  for (const neighbor of index.adjacency.get(id) ?? []) {
    const point = positions.get(neighbor);
    if (!point) {
      continue;
    }
    totalX += point.x;
    totalY += point.y;
    count += 1;
  }
  return count > 0 ? { x: totalX / count, y: totalY / count } : null;
}

function placeNodeNear(
  node: GraphNode,
  anchor: LayoutPoint,
  positions: Map<string, LayoutPoint>,
  index: PlacementIndex,
  cursors: Map<string, number>,
): void {
  const point = spiralPoint(node, anchor, index, cursors);
  positions.set(node.id, point);
  index.add(node, point);
}

function placeOutsideBounds(
  nodes: readonly GraphNode[],
  allNodes: readonly GraphNode[],
  positions: Map<string, LayoutPoint>,
  index: PlacementIndex,
): void {
  if (nodes.length === 0) {
    return;
  }
  const bounds = boundsOf(allNodes, positions);
  const startX = bounds
    ? bounds.maxX + COMPONENT_GAP + maxNodeWidth / 2
    : 0;
  const startY = bounds ? bounds.minY + maxNodeHeight / 2 : 0;
  const columns = Math.max(1, Math.ceil(Math.sqrt(nodes.length)));

  nodes.forEach((node, position) => {
    const column = position % columns;
    const row = Math.floor(position / columns);
    const point = {
      x: startX + column * OUTSIDE_CELL,
      y: startY + row * OUTSIDE_CELL,
    };
    positions.set(node.id, point);
    index.add(node, point);
  });
}

function placeUnplacedNodes(
  nodeIds: readonly string[],
  nodeById: ReadonlyMap<string, GraphNode>,
  index: GraphIndex,
  positions: Map<string, LayoutPoint>,
  placement: PlacementIndex,
  cursors: Map<string, number>,
): void {
  if (nodeIds.length === 0) {
    return;
  }
  const unplaced = new Set(nodeIds);
  const queued = new Set<string>();
  let frontier: string[] = [];

  for (const id of nodeIds) {
    const neighbors = index.adjacency.get(id) ?? [];
    if (neighbors.some((neighbor) => positions.has(neighbor))) {
      frontier.push(id);
      queued.add(id);
    }
  }

  while (frontier.length > 0) {
    frontier.sort(compareIds);
    const next: string[] = [];
    for (const id of frontier) {
      if (positions.has(id)) {
        continue;
      }
      const node = nodeById.get(id);
      if (!node) {
        continue;
      }
      const anchor = placedCentroid(id, index, positions);
      if (anchor) {
        placeNodeNear(node, anchor, positions, placement, cursors);
      }
      for (const neighbor of index.adjacency.get(id) ?? []) {
        if (
          unplaced.has(neighbor) &&
          !positions.has(neighbor) &&
          !queued.has(neighbor)
        ) {
          queued.add(neighbor);
          next.push(neighbor);
        }
      }
    }
    frontier = next;
  }

  const remaining = [...nodeIds]
    .filter((id) => !positions.has(id))
    .sort(compareIds)
    .map((id) => nodeById.get(id))
    .filter((node): node is GraphNode => node !== undefined);
  placeOutsideBounds(remaining, [...nodeById.values()], positions, placement);
}

function layoutIncrementalNetwork(
  nodes: readonly GraphNode[],
  index: GraphIndex,
  options: KnowledgeLayoutOptions,
): Map<string, LayoutPoint> {
  const positions = seedPreviousPositions(nodes, options.previousPositions);
  const placement = createPlacementIndex(nodes, positions);
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const newIds = nodes
    .filter((node) => !positions.has(node.id))
    .map((node) => node.id);
  placeUnplacedNodes(
    newIds,
    nodeById,
    index,
    positions,
    placement,
    new Map<string, number>(),
  );
  return positions;
}

function layoutComponentNetwork(
  nodes: readonly GraphNode[],
  index: GraphIndex,
  width: number,
  height: number,
): Map<string, LayoutPoint> {
  const sorted = sortNodesById(nodes);
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const visited = new Set<string>();
  const componentNodes: GraphNode[][] = [];
  const isolated: GraphNode[] = [];

  for (const node of sorted) {
    if ((index.degrees.get(node.id) ?? 0) === 0) {
      isolated.push(node);
      continue;
    }
    if (visited.has(node.id)) {
      continue;
    }
    const component: GraphNode[] = [];
    const queue: string[] = [node.id];
    visited.add(node.id);
    for (let head = 0; head < queue.length; head += 1) {
      const id = queue[head];
      const current = byId.get(id);
      if (current) {
        component.push(current);
      }
      for (const neighbor of index.adjacency.get(id) ?? []) {
        if (visited.has(neighbor)) {
          continue;
        }
        visited.add(neighbor);
        queue.push(neighbor);
      }
    }
    componentNodes.push(component);
  }

  const layouts = componentNodes
    .map((component) => layoutComponent(component, index))
    .sort((left, right) => compareIds(left.rootId, right.rootId));
  const positions = new Map<string, LayoutPoint>();

  const widest = layouts.reduce(
    (value, layout) =>
      Math.max(value, layout.bounds.maxX - layout.bounds.minX),
    0,
  );
  const rowLimit = Math.max(width, widest);
  let cursorX = 0;
  let cursorY = 0;
  let rowHeight = 0;

  for (const layout of layouts) {
    const componentWidth = layout.bounds.maxX - layout.bounds.minX;
    const componentHeight = layout.bounds.maxY - layout.bounds.minY;
    if (cursorX > 0 && cursorX + componentWidth > rowLimit) {
      cursorX = 0;
      cursorY += rowHeight + COMPONENT_GAP;
      rowHeight = 0;
    }
    const offsetX = cursorX - layout.bounds.minX;
    const offsetY = cursorY - layout.bounds.minY;
    for (const node of layout.nodes) {
      const point = layout.positions.get(node.id)!;
      positions.set(node.id, {
        x: point.x + offsetX,
        y: point.y + offsetY,
      });
    }
    cursorX += componentWidth + COMPONENT_GAP;
    rowHeight = Math.max(rowHeight, componentHeight);
  }

  if (isolated.length > 0) {
    const packedBounds = boundsOf(nodes, positions);
    const cellWidth =
      isolated.reduce(
        (width, node) =>
          Math.max(width, knowledgeNodeDimensions(node.kind).width),
        0,
      ) + GRID_GAP;
    const cellHeight =
      isolated.reduce(
        (height, node) =>
          Math.max(height, knowledgeNodeDimensions(node.kind).height),
        0,
      ) + GRID_GAP;
    const columns = Math.max(1, Math.ceil(Math.sqrt(isolated.length)));
    const originX = packedBounds ? packedBounds.minX : 0;
    const originY = packedBounds
      ? packedBounds.maxY + COMPONENT_GAP + maxNodeHeight / 2
      : 0;
    isolated.forEach((node, position) => {
      const column = position % columns;
      const row = Math.floor(position / columns);
      positions.set(node.id, {
        x: originX + column * cellWidth,
        y: originY + row * cellHeight,
      });
    });
  }

  centerPositions(nodes, positions, width, height);
  return positions;
}

export function layoutFullNetwork(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
  options: KnowledgeLayoutOptions = {},
): Map<string, LayoutPoint> {
  const width = options.width ?? DEFAULT_LAYOUT_WIDTH;
  const height = options.height ?? DEFAULT_LAYOUT_HEIGHT;
  const index = buildGraphIndex(nodes, links);

  if (
    options.previousPositions &&
    nodes.some((node) =>
      previousPoint(options.previousPositions, node.id),
    )
  ) {
    return layoutIncrementalNetwork(nodes, index, options);
  }

  return layoutComponentNetwork(nodes, index, width, height);
}

interface NeighborInfo {
  node: GraphNode;
  relation: string;
  degree: number;
}

function focusNeighbors(
  focusId: string,
  nodes: readonly GraphNode[],
  index: GraphIndex,
): NeighborInfo[] {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const relations = new Map<string, string>();
  for (const edge of index.edges) {
    let other: string | null = null;
    if (edge.source === focusId) {
      other = edge.target;
    } else if (edge.target === focusId) {
      other = edge.source;
    }
    if (!other) {
      continue;
    }
    const current = relations.get(other);
    if (current === undefined || compareIds(edge.relation, current) < 0) {
      relations.set(other, edge.relation);
    }
  }

  const result: NeighborInfo[] = [];
  for (const [id, relation] of relations) {
    const node = byId.get(id);
    if (!node) {
      continue;
    }
    result.push({
      node,
      relation,
      degree: index.degrees.get(id) ?? 0,
    });
  }
  result.sort((left, right) => {
    const relationDelta = compareIds(left.relation, right.relation);
    if (relationDelta !== 0) {
      return relationDelta;
    }
    if (left.degree !== right.degree) {
      return right.degree - left.degree;
    }
    return compareIds(left.node.id, right.node.id);
  });
  return result;
}

export function layoutRadialFocus(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
  focusId: string,
  options: KnowledgeLayoutOptions = {},
): Map<string, LayoutPoint> {
  const width = options.width ?? DEFAULT_LAYOUT_WIDTH;
  const height = options.height ?? DEFAULT_LAYOUT_HEIGHT;
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const focus = byId.get(focusId);
  if (!focus) {
    return layoutFullNetwork(nodes, links, { ...options, focusId: null });
  }

  const index = buildGraphIndex(nodes, links);
  const neighborInfos = focusNeighbors(focusId, nodes, index);
  const neighborIds = new Set(
    neighborInfos.map((neighbor) => neighbor.node.id),
  );
  const others = sortNodesById(
    nodes.filter(
      (node) => node.id !== focusId && !neighborIds.has(node.id),
    ),
  );
  const angleOffset = (hashString(focusId) % 360) * (Math.PI / 180);

  if (
    options.previousPositions &&
    nodes.some((node) =>
      previousPoint(options.previousPositions, node.id),
    )
  ) {
    const positions = seedPreviousPositions(
      nodes,
      options.previousPositions,
    );
    const center: LayoutPoint = { x: width / 2, y: height / 2 };
    const previousFocus = positions.get(focusId);
    if (previousFocus) {
      const offsetX = center.x - previousFocus.x;
      const offsetY = center.y - previousFocus.y;
      if (offsetX !== 0 || offsetY !== 0) {
        for (const point of positions.values()) {
          point.x += offsetX;
          point.y += offsetY;
        }
      }
    }
    positions.set(focusId, { ...center });

    const placement = createPlacementIndex(nodes, positions);
    const cursors = new Map<string, number>();
    for (const neighbor of neighborInfos) {
      if (positions.has(neighbor.node.id)) {
        continue;
      }
      const anchor =
        placedCentroid(neighbor.node.id, index, positions) ?? center;
      placeNodeNear(
        neighbor.node,
        anchor,
        positions,
        placement,
        cursors,
      );
    }

    const remaining = others
      .filter((node) => !positions.has(node.id))
      .map((node) => node.id);
    placeUnplacedNodes(
      remaining,
      byId,
      index,
      positions,
      placement,
      cursors,
    );
    return positions;
  }

  const positions = new Map<string, LayoutPoint>();
  const center: LayoutPoint = { x: width / 2, y: height / 2 };
  positions.set(focusId, { ...center });

  const neighbors = neighborInfos.map((neighbor) => neighbor.node);
  const neighborMaxRadius =
    neighbors.length > 0
      ? maxNodeRadius(neighbors)
      : knowledgeNodeRadius(focus.kind);
  const neighborInnerRadius = Math.max(
    210,
    knowledgeNodeRadius(focus.kind) +
      neighborMaxRadius +
      RING_GAP,
  );
  const neighborLayout = layoutRingGroup(
    neighbors,
    positions,
    center,
    neighborInnerRadius,
    angleOffset,
  );

  if (others.length > 0) {
    const otherMaxRadius = maxNodeRadius(others);
    const innerRadius =
      neighbors.length > 0
        ? neighborLayout.radius +
          neighborLayout.maxRadius +
          otherMaxRadius +
          RING_GAP
        : knowledgeNodeRadius(focus.kind) +
          otherMaxRadius +
          RING_GAP;
    layoutRingGroup(
      others,
      positions,
      center,
      Math.max(210, innerRadius),
      angleOffset,
    );
  }

  return positions;
}

export function layoutKnowledgeGraph(
  nodes: readonly GraphNode[],
  links: readonly GraphLink[],
  options: KnowledgeLayoutOptions = {},
): Map<string, LayoutPoint> {
  if (options.focusId) {
    return layoutRadialFocus(nodes, links, options.focusId, options);
  }
  return layoutFullNetwork(nodes, links, options);
}
