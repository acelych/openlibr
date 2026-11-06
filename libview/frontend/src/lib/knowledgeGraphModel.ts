import {
  relationIsDashed,
  relationMarkerKind,
  relationVisual,
  type RelationMarkerKind,
} from './relations';
import {
  tagClusterColor,
  tagNodeGeometry,
  type ExperienceHyperedge,
  type LayoutPoint,
} from './hypergraphLayout';

export interface GraphTagSummary {
  id: string;
  title: string;
}

export interface KnowledgeGraphLayout {
  positions: ReadonlyMap<string, LayoutPoint>;
  tags: readonly GraphTagSummary[];
  hyperedges: readonly ExperienceHyperedge[];
  clusterIndexes: ReadonlyMap<string, number>;
  clusterCount: number;
}

export interface Spoke {
  id: string;
  hyperedgeId: string;
  tagId: string;
  relation: string | null;
  count: number;
  composite: boolean;
}

export function buildSpokes(
  hyperedges: readonly ExperienceHyperedge[],
): Spoke[] {
  const spokes: Spoke[] = [];
  for (const hyperedge of hyperedges) {
    const composite = hyperedge.count > 1;
    for (const tagId of hyperedge.tagIds) {
      const entries = hyperedge.entries.filter(
        (entry) => entry.tagId === tagId,
      );
      const relations = new Set(entries.map((entry) => entry.relation));
      const single = relations.size === 1 ? [...relations][0] : null;
      spokes.push({
        id: `spoke:${hyperedge.id}->${tagId}`,
        hyperedgeId: hyperedge.id,
        tagId,
        relation: composite ? null : single,
        count: hyperedge.count,
        composite,
      });
    }
  }
  spokes.sort((left, right) =>
    left.id < right.id ? -1 : left.id > right.id ? 1 : 0,
  );
  return spokes;
}

export function spokeWidth(
  count: number,
  highlighted: boolean,
  composite: boolean,
): number {
  const base = composite
    ? Math.min(7, 2 + 1.1 * Math.log2(Math.max(2, count)))
    : 1.3;
  return highlighted ? Math.min(7, base + 1.2) : base;
}

function isIncidentSpoke(
  spoke: Spoke,
  selectedHyperedge: ExperienceHyperedge | null,
  selectedTagId: string | null,
): boolean {
  return (
    (selectedHyperedge !== null &&
      spoke.hyperedgeId === selectedHyperedge.id) ||
    (selectedTagId !== null && spoke.tagId === selectedTagId)
  );
}

export function selectVisibleSpokes(
  spokes: readonly Spoke[],
  budget: number,
  selectedId: string | null,
  selectedHyperedge: ExperienceHyperedge | null,
  selectedTagId: string | null,
): Spoke[] {
  if (spokes.length <= budget) {
    return [...spokes];
  }
  if (!selectedId) {
    return spokes.slice(0, budget);
  }
  const incident: Spoke[] = [];
  const remaining: Spoke[] = [];
  for (const spoke of spokes) {
    if (isIncidentSpoke(spoke, selectedHyperedge, selectedTagId)) {
      incident.push(spoke);
    } else {
      remaining.push(spoke);
    }
  }
  return [...incident, ...remaining].slice(0, budget);
}

export interface KnowledgeGraphSelection {
  selectedId: string | null;
  highlightedTagIds: ReadonlySet<string>;
  highlightedHyperedgeIds: ReadonlySet<string>;
  highlightedSpokeIds: ReadonlySet<string>;
}

export interface KnowledgeGraphNodeSpec {
  id: string;
  kind: 'tag' | 'hyperedge';
  title: string;
  label: string;
  width: number;
  height: number;
  color: string;
  count: number;
  tagCount: number;
  x: number;
  y: number;
  opacity: number;
  selected: boolean;
  dimmed: boolean;
}

export interface KnowledgeGraphEdgeSpec {
  id: string;
  source: string;
  target: string;
  relation: string | null;
  label: string | null;
  dashed: boolean;
  marker: RelationMarkerKind | null;
  composite: boolean;
  count: number;
  width: number;
  opacity: number;
  highlighted: boolean;
  dimmed: boolean;
}

export interface KnowledgeGraphSnapshot {
  layoutKey: string;
  nodes: KnowledgeGraphNodeSpec[];
  edges: KnowledgeGraphEdgeSpec[];
}

const TAG_OPACITY = 1;
const EDGE_BASE_OPACITY = 0.72;
const DIMMED_OPACITY = 0.18;
const NODE_DIMMED_OPACITY = 0.42;
const HYPEREDGE_COLOR = '#8c8c8c';
const HYPEREDGE_SIZE = 26;

export function buildKnowledgeGraphSnapshot(
  layoutKey: string,
  layout: KnowledgeGraphLayout,
  spokes: readonly Spoke[],
  selection: KnowledgeGraphSelection,
): KnowledgeGraphSnapshot {
  const hasSelection = selection.selectedId !== null;
  const nodes: KnowledgeGraphNodeSpec[] = [];

  for (const tag of layout.tags) {
    const point = layout.positions.get(tag.id);
    if (!point) {
      continue;
    }
    const geometry = tagNodeGeometry(tag.title);
    const dimmed =
      hasSelection && !selection.highlightedTagIds.has(tag.id);
    nodes.push({
      id: tag.id,
      kind: 'tag',
      title: tag.title,
      label: tag.title,
      width: geometry.width,
      height: geometry.height,
      color: tagClusterColor(
        layout.clusterIndexes.get(tag.id) ?? 0,
        layout.clusterCount,
      ),
      count: 1,
      tagCount: 1,
      x: point.x,
      y: point.y,
      opacity: dimmed ? NODE_DIMMED_OPACITY : TAG_OPACITY,
      selected: tag.id === selection.selectedId,
      dimmed,
    });
  }

  for (const hyperedge of layout.hyperedges) {
    const point = layout.positions.get(hyperedge.id);
    if (!point) {
      continue;
    }
    const dimmed =
      hasSelection && !selection.highlightedHyperedgeIds.has(hyperedge.id);
    nodes.push({
      id: hyperedge.id,
      kind: 'hyperedge',
      title: `超边 · ${hyperedge.count} 个经验`,
      label: String(hyperedge.count),
      width: HYPEREDGE_SIZE,
      height: HYPEREDGE_SIZE,
      color: HYPEREDGE_COLOR,
      count: hyperedge.count,
      tagCount: hyperedge.tagIds.length,
      x: point.x,
      y: point.y,
      opacity: dimmed ? NODE_DIMMED_OPACITY : TAG_OPACITY,
      selected: hyperedge.id === selection.selectedId,
      dimmed,
    });
  }

  const edges: KnowledgeGraphEdgeSpec[] = [];
  for (const spoke of spokes) {
    const visual = spoke.composite ? null : relationVisual(spoke.relation);
    const highlighted = Boolean(
      hasSelection && selection.highlightedSpokeIds.has(spoke.id),
    );
    const dimmed = Boolean(hasSelection && !highlighted);
    edges.push({
      id: spoke.id,
      source: spoke.hyperedgeId,
      target: spoke.tagId,
      relation: spoke.relation,
      label: highlighted && visual ? visual.label : null,
      dashed: !spoke.composite && relationIsDashed(spoke.relation),
      marker: spoke.composite ? null : relationMarkerKind(spoke.relation),
      composite: spoke.composite,
      count: spoke.count,
      width: spokeWidth(spoke.count, highlighted, spoke.composite),
      opacity: hasSelection
        ? highlighted
          ? 1
          : DIMMED_OPACITY
        : EDGE_BASE_OPACITY,
      highlighted,
      dimmed,
    });
  }

  return { layoutKey, nodes, edges };
}
