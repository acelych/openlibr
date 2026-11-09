export const RELATION_KINDS = ['Primary', 'Related'] as const;

export type RelationKind = (typeof RELATION_KINDS)[number];

export interface RelationVisual {
  relation: RelationKind | null;
  label: string;
  dashed: boolean;
}

const relationLabels: Record<RelationKind, string> = {
  Primary: '主要',
  Related: '相关',
};

const dashedRelations = new Set<RelationKind>(['Related']);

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
  return relation || '';
}

export function relationIsDashed(
  relation: string | null | undefined,
): boolean {
  const kind = relationKindOf(relation);
  return Boolean(kind && dashedRelations.has(kind));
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
  };
}
