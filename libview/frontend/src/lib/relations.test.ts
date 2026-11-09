import { describe, expect, it } from 'vitest';
import {
  RELATION_KINDS,
  relationIsDashed,
  relationLabel,
  relationVisual,
  type RelationKind,
} from './relations';

interface RelationCase {
  relation: RelationKind;
  label: string;
  dashed: boolean;
}

const cases: RelationCase[] = [
  {
    relation: 'Primary',
    label: '主要',
    dashed: false,
  },
  {
    relation: 'Related',
    label: '相关',
    dashed: true,
  },
];

describe('relation visual mapping', () => {
  it.each(cases)(
    'maps $relation to $label and dashed=$dashed',
    ({ relation, label, dashed }) => {
      expect(relationLabel(relation)).toBe(label);
      expect(relationIsDashed(relation)).toBe(dashed);
      expect(relationVisual(relation)).toEqual({
        relation,
        label,
        dashed,
      });
    },
  );

  it('covers every declared relation exactly once', () => {
    expect(cases.map((entry) => entry.relation)).toEqual([...RELATION_KINDS]);
  });

  it('falls back safely for missing or unknown relations', () => {
    expect(relationLabel(null)).toBe('');
    expect(relationLabel(undefined)).toBe('');
    expect(relationIsDashed(null)).toBe(false);
    expect(relationVisual(null)).toEqual({
      relation: null,
      label: '',
      dashed: false,
    });

    expect(relationLabel('Owns')).toBe('Owns');
    expect(relationIsDashed('Owns')).toBe(false);
    expect(relationVisual('Owns')).toEqual({
      relation: null,
      label: 'Owns',
      dashed: false,
    });
  });
});
