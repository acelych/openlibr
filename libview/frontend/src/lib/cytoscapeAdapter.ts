import cytoscape from 'cytoscape';
import type {
  KnowledgeGraphEdgeSpec,
  KnowledgeGraphNodeSpec,
  KnowledgeGraphSnapshot,
} from './knowledgeGraphModel';
import type { RelationMarkerKind } from './relations';

export interface KnowledgeGraphViewport {
  x: number;
  y: number;
  zoom: number;
}

export interface ApplyKnowledgeGraphOptions {
  duration: number;
  instant: boolean;
}

interface CoreState {
  generation: number;
  lastSnapshot: KnowledgeGraphSnapshot | null;
}

const STATES = new WeakMap<cytoscape.Core, CoreState>();

const EASING = 'ease-in-out-cubic';
const SELECTED_COLOR = '#0b5f59';
const NORMAL_LINE = '#cbd2db';
const LABEL_COLOR = '#0b5f59';

const ARROWS: Record<
  RelationMarkerKind | 'none',
  { shape: string; fill: 'filled' | 'hollow' }
> = {
  'open-arrow': { shape: 'vee', fill: 'hollow' },
  'hollow-diamond': { shape: 'diamond', fill: 'hollow' },
  'filled-diamond': { shape: 'diamond', fill: 'filled' },
  'hollow-triangle': { shape: 'triangle', fill: 'hollow' },
  none: { shape: 'none', fill: 'filled' },
};

function cytoscapeColor(color: string): string {
  const hsl = /^hsl\(([-\d.]+)\s+([-\d.]+)%\s+([-\d.]+)%\)$/.exec(color);
  return hsl ? `hsl(${hsl[1]}, ${hsl[2]}%, ${hsl[3]}%)` : color;
}

function stateOf(core: cytoscape.Core): CoreState {
  let state = STATES.get(core);
  if (!state) {
    state = { generation: 0, lastSnapshot: null };
    STATES.set(core, state);
  }
  return state;
}

function opacityOf(element: cytoscape.NodeSingular | cytoscape.EdgeSingular): number {
  const value = Number.parseFloat(String(element.style('opacity')));
  return Number.isFinite(value) ? value : 1;
}

function animateElement(
  element: cytoscape.NodeSingular | cytoscape.EdgeSingular,
  properties: Record<string, unknown>,
  duration: number,
  complete?: () => void,
): void {
  const target = element as unknown as {
    animation(
      properties: Record<string, unknown>,
      params?: Record<string, unknown>,
    ): { play(): void };
  };
  target
    .animation(properties, { duration, easing: EASING, complete })
    .play();
}

function removeIfPresent(
  element: cytoscape.NodeSingular | cytoscape.EdgeSingular,
  generation: number,
  state: CoreState,
): void {
  if (state.generation === generation && !element.removed()) {
    element.remove();
  }
}

function nodeStyle(spec: KnowledgeGraphNodeSpec): cytoscape.Css.Node {
  const isHyperedge = spec.kind === 'hyperedge';
  return {
    width: spec.width,
    height: spec.height,
    shape: isHyperedge ? 'ellipse' : 'round-rectangle',
    'background-color': cytoscapeColor(spec.color),
    label: spec.label,
    color: '#ffffff',
    'text-valign': 'center',
    'text-halign': 'center',
    'text-wrap': isHyperedge ? 'none' : 'wrap',
    'text-max-width': `${Math.max(40, spec.width - 16)}px`,
    'font-size': isHyperedge ? 11 : 12.5,
    'font-weight': isHyperedge ? 700 : 700,
    'border-width': spec.selected ? 3 : 2,
    'border-color': spec.selected
      ? SELECTED_COLOR
      : isHyperedge
        ? '#ffffff'
        : cytoscapeColor(spec.color),
    'overlay-opacity': 0,
    'active-bg-opacity': 0,
  } as cytoscape.Css.Node;
}

function edgeArrow(
  spec: KnowledgeGraphEdgeSpec,
): { shape: string; fill: 'filled' | 'hollow' } {
  return ARROWS[spec.marker ?? 'none'];
}

function edgeStyle(spec: KnowledgeGraphEdgeSpec): cytoscape.Css.Edge {
  const arrow = edgeArrow(spec);
  const color = spec.highlighted ? SELECTED_COLOR : NORMAL_LINE;
  return {
    'curve-style': 'straight',
    width: spec.width,
    'line-color': color,
    'line-style': spec.dashed ? 'dashed' : 'solid',
    'line-dash-pattern': [5, 4],
    'target-arrow-shape': arrow.shape,
    'target-arrow-fill': arrow.fill,
    'target-arrow-color': color,
    'source-arrow-shape': 'none',
    label: spec.label ?? '',
    color: LABEL_COLOR,
    'font-size': 10,
    'font-weight': 600,
    'text-background-color': '#ffffff',
    'text-background-opacity': 0.94,
    'text-background-padding': '2px',
    'text-rotation': 'none',
    'text-margin-y': -8,
    'overlay-opacity': 0,
    'active-bg-opacity': 0,
  } as cytoscape.Css.Edge;
}

function nodeDefinition(
  spec: KnowledgeGraphNodeSpec,
  position: { x: number; y: number },
): cytoscape.ElementDefinition {
  return {
    group: 'nodes',
    data: {
      id: spec.id,
      kind: spec.kind,
      title: spec.title,
      label: spec.label,
      count: spec.count,
      tagCount: spec.tagCount,
    },
    position,
    selectable: false,
    grabbable: false,
  };
}

function edgeDefinition(
  spec: KnowledgeGraphEdgeSpec,
): cytoscape.ElementDefinition {
  return {
    group: 'edges',
    data: {
      id: spec.id,
      source: spec.source,
      target: spec.target,
      relation: spec.relation,
      label: spec.label,
      composite: spec.composite,
      count: spec.count,
    },
    selectable: false,
  };
}

function nodeData(spec: KnowledgeGraphNodeSpec): Record<string, unknown> {
  return {
    id: spec.id,
    kind: spec.kind,
    title: spec.title,
    label: spec.label,
    count: spec.count,
    tagCount: spec.tagCount,
  };
}

function edgeData(spec: KnowledgeGraphEdgeSpec): Record<string, unknown> {
  return {
    id: spec.id,
    source: spec.source,
    target: spec.target,
    relation: spec.relation,
    label: spec.label,
    composite: spec.composite,
    count: spec.count,
  };
}

function sameNodeContent(
  previous: KnowledgeGraphNodeSpec | undefined,
  next: KnowledgeGraphNodeSpec,
): boolean {
  return Boolean(
    previous &&
      previous.kind === next.kind &&
      previous.title === next.title &&
      previous.label === next.label &&
      previous.width === next.width &&
      previous.height === next.height &&
      previous.color === next.color &&
      previous.count === next.count &&
      previous.tagCount === next.tagCount &&
      previous.selected === next.selected,
  );
}

function sameEdgeContent(
  previous: KnowledgeGraphEdgeSpec | undefined,
  next: KnowledgeGraphEdgeSpec,
): boolean {
  return Boolean(
    previous &&
      previous.source === next.source &&
      previous.target === next.target &&
      previous.relation === next.relation &&
      previous.label === next.label &&
      previous.dashed === next.dashed &&
      previous.marker === next.marker &&
      previous.composite === next.composite &&
      previous.count === next.count &&
      previous.width === next.width &&
      previous.highlighted === next.highlighted,
  );
}

function enterPositions(
  core: cytoscape.Core,
  snapshot: KnowledgeGraphSnapshot,
  existingNodeIds: ReadonlySet<string>,
): Map<string, { x: number; y: number }> {
  const neighbors = new Map<string, string[]>();
  const link = (left: string, right: string): void => {
    const current = neighbors.get(left);
    if (current) {
      current.push(right);
    } else {
      neighbors.set(left, [right]);
    }
  };
  for (const edge of snapshot.edges) {
    link(edge.source, edge.target);
    link(edge.target, edge.source);
  }

  const positions = new Map<string, { x: number; y: number }>();
  for (const node of snapshot.nodes) {
    if (existingNodeIds.has(node.id)) {
      continue;
    }
    let x = 0;
    let y = 0;
    let count = 0;
    for (const neighborId of neighbors.get(node.id) ?? []) {
      if (!existingNodeIds.has(neighborId)) {
        continue;
      }
      const neighbor = core.getElementById(neighborId);
      if (neighbor.nonempty()) {
        const point = neighbor.position();
        x += point.x;
        y += point.y;
        count += 1;
      }
    }
    positions.set(
      node.id,
      count > 0 ? { x: x / count, y: y / count } : { x: node.x, y: node.y },
    );
  }
  return positions;
}

function applyInstant(
  core: cytoscape.Core,
  snapshot: KnowledgeGraphSnapshot,
): void {
  const nodeIds = new Set(snapshot.nodes.map((node) => node.id));
  const edgeIds = new Set(snapshot.edges.map((edge) => edge.id));

  core.batch(() => {
    core.edges().forEach((edge) => {
      if (!edgeIds.has(edge.id())) {
        edge.remove();
      }
    });
    core.nodes().forEach((node) => {
      if (!nodeIds.has(node.id())) {
        node.remove();
      }
    });

    for (const spec of snapshot.nodes) {
      const existing = core.getElementById(spec.id);
      const element = (existing.nonempty()
        ? existing
        : core.add(nodeDefinition(spec, { x: spec.x, y: spec.y }))) as
        cytoscape.NodeSingular;
      element.data(nodeData(spec));
      element.style(nodeStyle(spec));
      element.position({ x: spec.x, y: spec.y });
      element.style('opacity', spec.opacity);
    }

    for (const spec of snapshot.edges) {
      if (!nodeIds.has(spec.source) || !nodeIds.has(spec.target)) {
        continue;
      }
      const existing = core.getElementById(spec.id);
      const element = (existing.nonempty()
        ? existing
        : core.add(edgeDefinition(spec))) as cytoscape.EdgeSingular;
      element.data(edgeData(spec));
      element.style(edgeStyle(spec));
      element.style('opacity', spec.opacity);
    }
  });
}

export function createKnowledgeGraphCore(
  container: HTMLElement | null,
): cytoscape.Core {
  const options: cytoscape.CytoscapeOptions = {
    elements: [],
    layout: { name: 'preset', fit: false },
    styleEnabled: true,
    boxSelectionEnabled: false,
    autounselectify: true,
    autoungrabify: true,
    minZoom: 0.2,
    maxZoom: 2,
    textureOnViewport: false,
    motionBlur: false,
    hideEdgesOnViewport: false,
  };
  if (container) {
    options.container = container;
  } else {
    options.headless = true;
  }
  return cytoscape(options);
}

export function applyKnowledgeGraphSnapshot(
  core: cytoscape.Core,
  snapshot: KnowledgeGraphSnapshot,
  options: ApplyKnowledgeGraphOptions,
): void {
  const state = stateOf(core);
  const previousSnapshot = state.lastSnapshot;
  state.generation += 1;
  const generation = state.generation;
  state.lastSnapshot = snapshot;

  const instant = options.instant || options.duration <= 0;
  if (instant) {
    core.elements().stop(true, false);
  } else {
    core.elements().stop(false, false);
  }

  if (instant) {
    applyInstant(core, snapshot);
    return;
  }

  const nodeSpecs = new Map(snapshot.nodes.map((node) => [node.id, node]));
  const validEdges = snapshot.edges.filter(
    (edge) => nodeSpecs.has(edge.source) && nodeSpecs.has(edge.target),
  );
  const edgeSpecs = new Map(validEdges.map((edge) => [edge.id, edge]));
  const previousNodes = new Map(
    (previousSnapshot?.nodes ?? []).map((node) => [node.id, node]),
  );
  const previousEdges = new Map(
    (previousSnapshot?.edges ?? []).map((edge) => [edge.id, edge]),
  );
  const existingNodes = core.nodes();
  const existingEdges = core.edges();
  const currentNodeIds = new Set(existingNodes.map((node) => node.id()));
  const currentEdgeIds = new Set(existingEdges.map((edge) => edge.id()));
  const enteringPositions = enterPositions(core, snapshot, currentNodeIds);

  core.batch(() => {
    for (const spec of snapshot.nodes) {
      if (currentNodeIds.has(spec.id)) {
        continue;
      }
      const start = enteringPositions.get(spec.id) ?? { x: spec.x, y: spec.y };
      const element = core.add(nodeDefinition(spec, start));
      element.style(nodeStyle(spec));
      element.style('opacity', 0);
    }

    for (const spec of validEdges) {
      if (currentEdgeIds.has(spec.id)) {
        continue;
      }
      const element = core.add(edgeDefinition(spec));
      element.style(edgeStyle(spec));
      element.style('opacity', 0);
    }

    for (const spec of snapshot.nodes) {
      const element = core.getElementById(spec.id) as cytoscape.NodeSingular;
      if (!element.nonempty() || !currentNodeIds.has(spec.id)) {
        continue;
      }
      if (!sameNodeContent(previousNodes.get(spec.id), spec)) {
        element.data(nodeData(spec));
        element.style(nodeStyle(spec));
      }
    }

    for (const spec of validEdges) {
      const element = core.getElementById(spec.id) as cytoscape.EdgeSingular;
      if (!element.nonempty() || !currentEdgeIds.has(spec.id)) {
        continue;
      }
      if (!sameEdgeContent(previousEdges.get(spec.id), spec)) {
        element.data(edgeData(spec));
        element.style(edgeStyle(spec));
      }
    }
  });

  const animateSelection = previousSnapshot?.layoutKey !== snapshot.layoutKey;
  for (const spec of snapshot.nodes) {
    const element = core.getElementById(spec.id) as cytoscape.NodeSingular;
    if (!element.nonempty()) {
      continue;
    }
    const retained = currentNodeIds.has(spec.id);
    if (retained) {
      const position = element.position();
      const opacity = opacityOf(element);
      const moved =
        Math.abs(position.x - spec.x) > 1e-9 ||
        Math.abs(position.y - spec.y) > 1e-9;
      const faded = Math.abs(opacity - spec.opacity) > 1e-9;
      if (moved || faded) {
        if (faded && !moved && !animateSelection) {
          element.style('opacity', spec.opacity);
          continue;
        }
        const properties: Record<string, unknown> = {
          style: { opacity: spec.opacity },
        };
        if (moved) {
          properties.position = { x: spec.x, y: spec.y };
        }
        animateElement(element, properties, options.duration);
      }
    } else {
      animateElement(
        element,
        {
          position: { x: spec.x, y: spec.y },
          style: { opacity: spec.opacity },
        },
        options.duration,
      );
    }
  }

  for (const spec of validEdges) {
    const element = core.getElementById(spec.id) as cytoscape.EdgeSingular;
    if (!element.nonempty()) {
      continue;
    }
    const retained = currentEdgeIds.has(spec.id);
    if (retained) {
      if (Math.abs(opacityOf(element) - spec.opacity) > 1e-9) {
        if (!animateSelection) {
          element.style('opacity', spec.opacity);
          continue;
        }
        animateElement(
          element,
          { style: { opacity: spec.opacity } },
          options.duration,
        );
      }
    } else {
      animateElement(
        element,
        { style: { opacity: spec.opacity } },
        options.duration,
      );
    }
  }

  existingEdges.forEach((edge) => {
    if (edgeSpecs.has(edge.id())) {
      return;
    }
    animateElement(edge, { style: { opacity: 0 } }, options.duration, () => {
      removeIfPresent(edge, generation, state);
    });
  });

  existingNodes.forEach((node) => {
    if (nodeSpecs.has(node.id())) {
      return;
    }
    animateElement(node, { style: { opacity: 0 } }, options.duration, () => {
      removeIfPresent(node, generation, state);
    });
  });
}

export function finishKnowledgeGraphAnimations(core: cytoscape.Core): void {
  const state = stateOf(core);
  const snapshot = state.lastSnapshot;
  if (!snapshot) {
    core.elements().stop(true, true);
    return;
  }
  applyKnowledgeGraphSnapshot(core, snapshot, { duration: 0, instant: true });
}

export function setKnowledgeGraphViewport(
  core: cytoscape.Core,
  viewport: KnowledgeGraphViewport,
): void {
  core.viewport({
    zoom: viewport.zoom,
    pan: { x: viewport.x, y: viewport.y },
  });
}

export function animateKnowledgeGraphViewport(
  core: cytoscape.Core,
  viewport: KnowledgeGraphViewport,
  duration: number,
): void {
  core.stop(true, false);
  core.animate(
    {
      zoom: viewport.zoom,
      pan: { x: viewport.x, y: viewport.y },
    },
    { duration, easing: EASING },
  );
}

export function readKnowledgeGraphViewport(
  core: cytoscape.Core,
): KnowledgeGraphViewport {
  const pan = core.pan();
  return { x: pan.x, y: pan.y, zoom: core.zoom() };
}

export function centerKnowledgeGraphNode(
  core: cytoscape.Core,
  id: string,
): void {
  const node = core.getElementById(id);
  if (!node.nonempty()) {
    return;
  }
  const point = node.position();
  const zoom = core.zoom();
  core.pan({
    x: core.width() / 2 - point.x * zoom,
    y: core.height() / 2 - point.y * zoom,
  });
}

export function centerKnowledgeGraphPoint(
  core: cytoscape.Core,
  point: { x: number; y: number },
): void {
  const zoom = core.zoom();
  core.pan({
    x: core.width() / 2 - point.x * zoom,
    y: core.height() / 2 - point.y * zoom,
  });
}

export function zoomKnowledgeGraphCore(
  core: cytoscape.Core,
  factor: number,
  renderedPosition: { x: number; y: number } = {
    x: core.width() / 2,
    y: core.height() / 2,
  },
): void {
  const level = Math.min(2, Math.max(0.2, core.zoom() * factor));
  core.zoom({ level, renderedPosition });
}

export function resizeKnowledgeGraphCore(core: cytoscape.Core): void {
  core.resize();
}

export function subscribeKnowledgeGraphViewport(
  core: cytoscape.Core,
  listener: () => void,
): () => void {
  core.on('pan zoom resize', listener);
  return () => {
    core.off('pan zoom resize', listener);
  };
}
