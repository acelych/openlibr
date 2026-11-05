import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import {
  RELATION_KINDS,
  relationMarkerId,
  relationMarkerKind,
  type RelationKind,
  type RelationMarkerKind,
} from '../lib/relations';
import { KnowledgeEdgeMarkers } from './KnowledgeEdgeMarkers';

const NORMAL_COLOR = 'var(--line-strong)';
const ACTIVE_COLOR = 'var(--teal-strong)';
const HOLLOW_FILL = 'var(--surface)';

interface MarkerCase {
  relation: RelationKind;
  markerKind: RelationMarkerKind;
  fill: string;
}

const markerCases: MarkerCase[] = RELATION_KINDS.flatMap((relation) => {
  const markerKind = relationMarkerKind(relation);
  if (!markerKind) {
    return [];
  }
  return [
    {
      relation,
      markerKind,
      fill:
        markerKind === 'filled-diamond'
          ? 'color'
          : markerKind === 'open-arrow'
            ? 'none'
            : HOLLOW_FILL,
    },
  ];
});

function markerElement(
  container: HTMLElement,
  relation: RelationKind,
  variant: 'normal' | 'active',
): SVGSVGElement {
  const marker = container.querySelector<SVGSVGElement>(
    `marker[data-relation="${relation}"][data-variant="${variant}"]`,
  );
  if (!marker) {
    throw new Error(`missing marker ${relation} ${variant}`);
  }
  return marker;
}

describe('KnowledgeEdgeMarkers', () => {
  it('renders one defs block and no marker for Association', () => {
    const { container } = render(<KnowledgeEdgeMarkers />);

    expect(container.querySelectorAll('svg')).toHaveLength(1);
    expect(container.querySelectorAll('defs')).toHaveLength(1);
    expect(container.querySelectorAll('marker')).toHaveLength(
      markerCases.length * 2,
    );
    expect(
      container.querySelector('marker[data-relation="Association"]'),
    ).toBeNull();
  });

  it('keeps marker ids stable and unique across normal and active variants', () => {
    const { container } = render(<KnowledgeEdgeMarkers />);
    const markers = Array.from(container.querySelectorAll('marker'));
    const ids = markers.map((marker) => marker.id);

    expect(new Set(ids).size).toBe(ids.length);
    for (const { relation } of markerCases) {
      expect(markerElement(container, relation, 'normal').id).toBe(
        relationMarkerId(relation, 'normal'),
      );
      expect(markerElement(container, relation, 'active').id).toBe(
        relationMarkerId(relation, 'active'),
      );
    }
  });

  it.each(markerCases)(
    'renders $relation as $markerKind with user-space marker geometry',
    ({ relation, markerKind, fill }) => {
      const { container } = render(<KnowledgeEdgeMarkers />);

      for (const variant of ['normal', 'active'] as const) {
        const marker = markerElement(container, relation, variant);
        const color = variant === 'active' ? ACTIVE_COLOR : NORMAL_COLOR;
        const path = marker.querySelector('path');

        expect(marker.getAttribute('markerUnits')).toBe('userSpaceOnUse');
        expect(marker.getAttribute('orient')).toBe('auto');
        expect(marker.getAttribute('viewBox')).toBe('0 0 12 12');
        expect(marker.getAttribute('refX')).toBe('11');
        expect(marker.getAttribute('refY')).toBe('6');
        expect(marker.getAttribute('data-marker-kind')).toBe(markerKind);
        expect(path).not.toBeNull();
        expect(path?.getAttribute('stroke')).toBe(color);
        expect(path?.getAttribute('fill')).toBe(
          fill === 'color' ? color : fill,
        );
      }
    },
  );
});
