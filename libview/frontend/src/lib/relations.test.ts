import { describe, expect, it } from 'vitest';
import {
  RELATION_KINDS,
  RELATION_MARKER_PREFIX,
  relationIsDashed,
  relationLabel,
  relationLineStyle,
  relationMarkerId,
  relationMarkerKind,
  relationVisual,
  type RelationKind,
  type RelationMarkerKind,
} from './relations';

interface RelationCase {
  relation: RelationKind;
  label: string;
  dashed: boolean;
  markerKind: RelationMarkerKind | null;
}

const cases: RelationCase[] = [
  {
    relation: 'Dependency',
    label: '依赖',
    dashed: true,
    markerKind: 'open-arrow',
  },
  {
    relation: 'Association',
    label: '关联',
    dashed: false,
    markerKind: null,
  },
  {
    relation: 'Aggregation',
    label: '聚合',
    dashed: false,
    markerKind: 'hollow-diamond',
  },
  {
    relation: 'Composition',
    label: '组合',
    dashed: false,
    markerKind: 'filled-diamond',
  },
  {
    relation: 'Generalization',
    label: '泛化',
    dashed: false,
    markerKind: 'hollow-triangle',
  },
  {
    relation: 'Realization',
    label: '实现',
    dashed: true,
    markerKind: 'hollow-triangle',
  },
];

describe('relation visual mapping', () => {
  it.each(cases)(
    'maps $relation to $label, $markerKind and dashed=$dashed',
    ({ relation, label, dashed, markerKind }) => {
      expect(relationLabel(relation)).toBe(label);
      expect(relationIsDashed(relation)).toBe(dashed);
      expect(relationLineStyle(relation)).toBe(dashed ? 'dashed' : 'solid');
      expect(relationMarkerKind(relation)).toBe(markerKind);

      const normalId =
        markerKind === null
          ? null
          : `${RELATION_MARKER_PREFIX}-${relation.toLowerCase()}-normal`;
      const activeId =
        markerKind === null
          ? null
          : `${RELATION_MARKER_PREFIX}-${relation.toLowerCase()}-active`;
      expect(relationMarkerId(relation)).toBe(normalId);
      expect(relationMarkerId(relation, 'active')).toBe(activeId);
      expect(relationVisual(relation)).toEqual({
        relation,
        label,
        dashed,
        lineStyle: dashed ? 'dashed' : 'solid',
        markerKind,
        markerId: normalId,
        activeMarkerId: activeId,
      });
    },
  );

  it('covers every declared relation exactly once', () => {
    expect(cases.map((entry) => entry.relation)).toEqual([...RELATION_KINDS]);
  });

  it('falls back safely for missing or unknown relations', () => {
    expect(relationLabel(null)).toBe('关联');
    expect(relationLabel(undefined)).toBe('关联');
    expect(relationIsDashed(null)).toBe(false);
    expect(relationMarkerId(null)).toBeNull();
    expect(relationMarkerKind(undefined)).toBeNull();
    expect(relationVisual(null)).toEqual({
      relation: null,
      label: '关联',
      dashed: false,
      lineStyle: 'solid',
      markerKind: null,
      markerId: null,
      activeMarkerId: null,
    });

    expect(relationLabel('Owns')).toBe('Owns');
    expect(relationIsDashed('Owns')).toBe(false);
    expect(relationLineStyle('Owns')).toBe('solid');
    expect(relationMarkerKind('Owns')).toBeNull();
    expect(relationMarkerId('Owns')).toBeNull();
    expect(relationVisual('Owns')).toEqual({
      relation: null,
      label: 'Owns',
      dashed: false,
      lineStyle: 'solid',
      markerKind: null,
      markerId: null,
      activeMarkerId: null,
    });
  });
});
