import {
  RELATION_KINDS,
  relationMarkerId,
  relationMarkerKind,
  type RelationKind,
  type RelationMarkerKind,
} from '../lib/relations';

const NORMAL_COLOR = 'var(--line-strong)';
const ACTIVE_COLOR = 'var(--teal-strong)';
const HOLLOW_FILL = 'var(--surface)';

const VARIANTS = ['normal', 'active'] as const;

interface MarkerGeometry {
  path: string;
  fill: 'color' | 'surface' | 'none';
}

const markerGeometry: Record<RelationMarkerKind, MarkerGeometry> = {
  'open-arrow': {
    path: 'M 1 1 L 11 6 L 1 11',
    fill: 'none',
  },
  'hollow-diamond': {
    path: 'M 1 6 L 6 1 L 11 6 L 6 11 Z',
    fill: 'surface',
  },
  'filled-diamond': {
    path: 'M 1 6 L 6 1 L 11 6 L 6 11 Z',
    fill: 'color',
  },
  'hollow-triangle': {
    path: 'M 1 1 L 11 6 L 1 11 Z',
    fill: 'surface',
  },
};

function markerFill(
  geometry: MarkerGeometry,
  color: string,
): string {
  if (geometry.fill === 'surface') {
    return HOLLOW_FILL;
  }
  if (geometry.fill === 'none') {
    return 'none';
  }
  return color;
}

function markerFor(
  relation: RelationKind,
  variant: (typeof VARIANTS)[number],
): JSX.Element | null {
  const markerKind = relationMarkerKind(relation);
  if (!markerKind) {
    return null;
  }
  const geometry = markerGeometry[markerKind];
  const color = variant === 'active' ? ACTIVE_COLOR : NORMAL_COLOR;
  return (
    <marker
      key={`${relation}-${variant}`}
      id={relationMarkerId(relation, variant) ?? undefined}
      data-relation={relation}
      data-variant={variant}
      data-marker-kind={markerKind}
      viewBox="0 0 12 12"
      markerWidth={12}
      markerHeight={12}
      refX={11}
      refY={6}
      markerUnits="userSpaceOnUse"
      orient="auto"
    >
      <path
        d={geometry.path}
        fill={markerFill(geometry, color)}
        stroke={color}
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </marker>
  );
}

export function KnowledgeEdgeMarkers(): JSX.Element {
  return (
    <svg
      aria-hidden="true"
      data-testid="knowledge-edge-markers"
      width={0}
      height={0}
      focusable="false"
      style={{
        position: 'absolute',
        width: 0,
        height: 0,
        overflow: 'hidden',
      }}
    >
      <defs>
        {RELATION_KINDS.flatMap((relation) =>
          VARIANTS.map((variant) => markerFor(relation, variant)).filter(
            (marker): marker is JSX.Element => marker !== null,
          ),
        )}
      </defs>
    </svg>
  );
}
