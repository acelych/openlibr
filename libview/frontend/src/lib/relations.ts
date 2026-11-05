export const RELATION_KINDS = [
  'Dependency',
  'Association',
  'Aggregation',
  'Composition',
  'Generalization',
  'Realization',
] as const;

export type RelationKind = (typeof RELATION_KINDS)[number];

export type RelationMarkerKind =
  | 'open-arrow'
  | 'hollow-diamond'
  | 'filled-diamond'
  | 'hollow-triangle';

export type RelationLineStyle = 'solid' | 'dashed';

export type RelationColorVariant = 'normal' | 'active';

export interface RelationVisual {
  relation: RelationKind | null;
  label: string;
  dashed: boolean;
  lineStyle: RelationLineStyle;
  markerKind: RelationMarkerKind | null;
  markerId: string | null;
  activeMarkerId: string | null;
}

export const RELATION_MARKER_PREFIX = 'knowledge-edge-marker';

const relationLabels: Record<RelationKind, string> = {
  Dependency: '依赖',
  Association: '关联',
  Aggregation: '聚合',
  Composition: '组合',
  Generalization: '泛化',
  Realization: '实现',
};

const dashedRelations = new Set<RelationKind>(['Dependency', 'Realization']);

const relationMarkerKinds: Record<RelationKind, RelationMarkerKind | null> = {
  Dependency: 'open-arrow',
  Association: null,
  Aggregation: 'hollow-diamond',
  Composition: 'filled-diamond',
  Generalization: 'hollow-triangle',
  Realization: 'hollow-triangle',
};

function relationKindOf(
  relation: string | null | undefined,
): RelationKind | null {
  if (!relation) {
    return null;
  }
  return (RELATION_KINDS as readonly string[]).includes(relation)
    ? (relation as RelationKind)
    : null;
}

export function relationLabel(relation: string | null | undefined): string {
  const kind = relationKindOf(relation);
  if (kind) {
    return relationLabels[kind];
  }
  return relation || '关联';
}

export function relationIsDashed(
  relation: string | null | undefined,
): boolean {
  const kind = relationKindOf(relation);
  return Boolean(kind && dashedRelations.has(kind));
}

export function relationLineStyle(
  relation: string | null | undefined,
): RelationLineStyle {
  return relationIsDashed(relation) ? 'dashed' : 'solid';
}

export function relationMarkerKind(
  relation: string | null | undefined,
): RelationMarkerKind | null {
  const kind = relationKindOf(relation);
  return kind ? relationMarkerKinds[kind] : null;
}

export function relationMarkerId(
  relation: string | null | undefined,
  variant: RelationColorVariant = 'normal',
): string | null {
  const kind = relationKindOf(relation);
  if (!kind || !relationMarkerKinds[kind]) {
    return null;
  }
  return `${RELATION_MARKER_PREFIX}-${kind.toLowerCase()}-${variant}`;
}

export function relationVisual(
  relation: string | null | undefined,
): RelationVisual {
  const kind = relationKindOf(relation);
  const dashed = relationIsDashed(relation);
  return {
    relation: kind,
    label: relationLabel(relation),
    dashed,
    lineStyle: dashed ? 'dashed' : 'solid',
    markerKind: relationMarkerKind(relation),
    markerId: relationMarkerId(relation, 'normal'),
    activeMarkerId: relationMarkerId(relation, 'active'),
  };
}
