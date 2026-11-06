import { LoaderCircle, Minus, Plus } from 'lucide-react';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import {
  applyKnowledgeGraphSnapshot,
  animateKnowledgeGraphViewport,
  centerKnowledgeGraphNode,
  centerKnowledgeGraphPoint,
  createKnowledgeGraphCore,
  finishKnowledgeGraphAnimations,
  readKnowledgeGraphViewport,
  resizeKnowledgeGraphCore,
  setKnowledgeGraphViewport,
  subscribeKnowledgeGraphViewport,
  zoomKnowledgeGraphCore,
  type KnowledgeGraphViewport,
} from '../lib/cytoscapeAdapter';
import {
  initialHypergraphViewport,
  tagNodeGeometry,
} from '../lib/hypergraphLayout';
import type { KnowledgeGraphSnapshot } from '../lib/knowledgeGraphModel';
import type cytoscape from 'cytoscape';

const TRANSITION_DURATION = 600;

export interface KnowledgeGraphCenterRequest {
  token: number;
  nodeId: string | null;
  layoutKey: string | null;
}

export interface KnowledgeGraphProps {
  snapshot: KnowledgeGraphSnapshot;
  centerRequest: KnowledgeGraphCenterRequest;
  onSelectNode: (id: string) => void;
  onOpenNode: (id: string) => void;
  onPaneClick: () => void;
  initialViewport?: KnowledgeGraphViewport | null;
  onViewportChange?: (viewport: KnowledgeGraphViewport) => void;
}

function prefersReducedMotion(): boolean {
  if (
    typeof window === 'undefined' ||
    typeof window.matchMedia !== 'function'
  ) {
    return false;
  }
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
}

function documentHidden(): boolean {
  return (
    typeof document !== 'undefined' &&
    document.visibilityState === 'hidden'
  );
}

function shouldApplyInstantly(): boolean {
  return documentHidden() || prefersReducedMotion();
}

function drawMinimap(
  canvas: HTMLCanvasElement,
  snapshot: KnowledgeGraphSnapshot,
  viewport: KnowledgeGraphViewport,
  viewWidth: number,
  viewHeight: number,
): void {
  const context = canvas.getContext('2d');
  if (!context) {
    return;
  }
  const width = canvas.width;
  const height = canvas.height;
  context.clearRect(0, 0, width, height);
  if (snapshot.nodes.length === 0) {
    return;
  }

  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const node of snapshot.nodes) {
    const halfWidth = node.width / 2;
    const halfHeight = node.height / 2;
    minX = Math.min(minX, node.x - halfWidth);
    minY = Math.min(minY, node.y - halfHeight);
    maxX = Math.max(maxX, node.x + halfWidth);
    maxY = Math.max(maxY, node.y + halfHeight);
  }
  const padding = 6;
  const spanX = Math.max(1, maxX - minX);
  const spanY = Math.max(1, maxY - minY);
  const scale = Math.min(
    (width - padding * 2) / spanX,
    (height - padding * 2) / spanY,
  );
  const offsetX = (width - spanX * scale) / 2 - minX * scale;
  const offsetY = (height - spanY * scale) / 2 - minY * scale;
  const project = (x: number, y: number): { x: number; y: number } => ({
    x: x * scale + offsetX,
    y: y * scale + offsetY,
  });

  for (const node of snapshot.nodes) {
    const point = project(node.x, node.y);
    context.beginPath();
    context.fillStyle = node.color;
    context.arc(
      point.x,
      point.y,
      node.kind === 'hyperedge' ? 2 : 2.6,
      0,
      Math.PI * 2,
    );
    context.fill();
  }

  const topLeft = project(
    (-viewport.x) / viewport.zoom,
    (-viewport.y) / viewport.zoom,
  );
  const bottomRight = project(
    (viewWidth - viewport.x) / viewport.zoom,
    (viewHeight - viewport.y) / viewport.zoom,
  );
  context.strokeStyle = '#0b5f59';
  context.lineWidth = 1.2;
  context.strokeRect(
    topLeft.x,
    topLeft.y,
    bottomRight.x - topLeft.x,
    bottomRight.y - topLeft.y,
  );
}

function minimapWorldPoint(
  canvas: HTMLCanvasElement,
  snapshot: KnowledgeGraphSnapshot,
  clientX: number,
  clientY: number,
): { x: number; y: number } | null {
  if (snapshot.nodes.length === 0) {
    return null;
  }
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  for (const node of snapshot.nodes) {
    minX = Math.min(minX, node.x - node.width / 2);
    minY = Math.min(minY, node.y - node.height / 2);
    maxX = Math.max(maxX, node.x + node.width / 2);
    maxY = Math.max(maxY, node.y + node.height / 2);
  }
  const padding = 6;
  const spanX = Math.max(1, maxX - minX);
  const spanY = Math.max(1, maxY - minY);
  const scale = Math.min(
    (canvas.width - padding * 2) / spanX,
    (canvas.height - padding * 2) / spanY,
  );
  const offsetX = (canvas.width - spanX * scale) / 2 - minX * scale;
  const offsetY = (canvas.height - spanY * scale) / 2 - minY * scale;
  const bounds = canvas.getBoundingClientRect();
  const x = ((clientX - bounds.left) * canvas.width) / bounds.width;
  const y = ((clientY - bounds.top) * canvas.height) / bounds.height;
  return { x: (x - offsetX) / scale, y: (y - offsetY) / scale };
}

export function KnowledgeGraph({
  snapshot,
  centerRequest,
  onSelectNode,
  onOpenNode,
  onPaneClick,
  initialViewport = null,
  onViewportChange,
}: KnowledgeGraphProps): JSX.Element {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const minimapRef = useRef<HTMLCanvasElement | null>(null);
  const coreRef = useRef<cytoscape.Core | null>(null);
  const initialViewportRef = useRef(initialViewport);
  const initialCenterTokenRef = useRef(centerRequest.token);
  const snapshotRef = useRef(snapshot);
  snapshotRef.current = snapshot;
  const lastCenterTokenRef = useRef<number | null>(null);
  const lastCenteredCoreRef = useRef<cytoscape.Core | null>(null);
  const hasSizedCoreRef = useRef(false);
  const hasAppliedSnapshotRef = useRef(false);
  const callbacksRef = useRef({
    onSelectNode,
    onOpenNode,
    onPaneClick,
    onViewportChange,
  });
  callbacksRef.current = {
    onSelectNode,
    onOpenNode,
    onPaneClick,
    onViewportChange,
  };
  const [core, setCore] = useState<cytoscape.Core | null>(null);
  const [applied, setApplied] = useState(false);
  const [sizeVersion, setSizeVersion] = useState(0);

  const redrawMinimap = useCallback((instance: cytoscape.Core): void => {
    const canvas = minimapRef.current;
    const container = containerRef.current;
    if (!canvas || !container) {
      return;
    }
    drawMinimap(
      canvas,
      snapshotRef.current,
      readKnowledgeGraphViewport(instance),
      container.clientWidth,
      container.clientHeight,
    );
  }, []);

  useEffect(() => {
    const container = canvasRef.current;
    if (!container) {
      return;
    }
    const instance = createKnowledgeGraphCore(container);
    coreRef.current = instance;
    if (initialViewportRef.current) {
      setKnowledgeGraphViewport(instance, initialViewportRef.current);
      lastCenterTokenRef.current = initialCenterTokenRef.current;
      lastCenteredCoreRef.current = instance;
    }
    setCore(instance);

    const syncViewport = (): void => {
      const next = readKnowledgeGraphViewport(instance);
      callbacksRef.current.onViewportChange?.(next);
      redrawMinimap(instance);
    };
    const unsubscribe = subscribeKnowledgeGraphViewport(instance, syncViewport);

    const handleTap = (event: cytoscape.EventObject): void => {
      if (event.target === instance) {
        callbacksRef.current.onPaneClick();
      }
    };
    const handleNodeTap = (event: cytoscape.EventObject): void => {
      callbacksRef.current.onSelectNode(event.target.id());
    };
    const handleNodeDoubleTap = (event: cytoscape.EventObject): void => {
      callbacksRef.current.onOpenNode(event.target.id());
    };
    instance.on('tap', handleTap);
    instance.on('tap', 'node', handleNodeTap);
    instance.on('dbltap', 'node', handleNodeDoubleTap);

    return () => {
      unsubscribe();
      instance.off('tap', handleTap);
      instance.off('tap', 'node', handleNodeTap);
      instance.off('dbltap', 'node', handleNodeDoubleTap);
      instance.destroy();
      hasSizedCoreRef.current = false;
      hasAppliedSnapshotRef.current = false;
      coreRef.current = null;
      setCore(null);
    };
  }, [redrawMinimap]);

  useEffect(() => {
    if (!core) {
      return;
    }
    applyKnowledgeGraphSnapshot(core, snapshot, {
      duration: TRANSITION_DURATION,
      instant: shouldApplyInstantly(),
    });
    hasAppliedSnapshotRef.current = true;
    if (lastCenteredCoreRef.current === core) {
      setApplied(true);
    }
    redrawMinimap(core);
  }, [core, redrawMinimap, snapshot]);

  useEffect(() => {
    if (!core) {
      return;
    }
    const handleVisibility = (): void => {
      if (documentHidden()) {
        finishKnowledgeGraphAnimations(core);
      }
    };
    const handleMotion = (): void => {
      if (prefersReducedMotion()) {
        finishKnowledgeGraphAnimations(core);
      }
    };
    document.addEventListener('visibilitychange', handleVisibility);
    let media: MediaQueryList | null = null;
    if (typeof window.matchMedia === 'function') {
      media = window.matchMedia('(prefers-reduced-motion: reduce)');
      if (typeof media.addEventListener === 'function') {
        media.addEventListener('change', handleMotion);
      } else if (typeof media.addListener === 'function') {
        media.addListener(handleMotion);
      }
    }
    return () => {
      document.removeEventListener('visibilitychange', handleVisibility);
      if (media) {
        if (typeof media.removeEventListener === 'function') {
          media.removeEventListener('change', handleMotion);
        } else if (typeof media.removeListener === 'function') {
          media.removeListener(handleMotion);
        }
      }
    };
  }, [core]);

  useEffect(() => {
    const container = canvasRef.current;
    if (!container || !core) {
      return;
    }
    const apply = (): void => {
      resizeKnowledgeGraphCore(core);
      hasSizedCoreRef.current = true;
      setSizeVersion((value) => value + 1);
      redrawMinimap(core);
    };
    const observer =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(apply)
        : null;
    observer?.observe(container);
    window.addEventListener('resize', apply);
    apply();
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', apply);
    };
  }, [core, redrawMinimap]);

  const center = useCallback((): boolean => {
    const instance = coreRef.current;
    const container = containerRef.current;
    if (!instance) {
      return false;
    }
    if (snapshot.nodes.length === 0) {
      return false;
    }
    if (!hasSizedCoreRef.current) {
      return false;
    }
    resizeKnowledgeGraphCore(instance);
    if (centerRequest.nodeId) {
      if (
        !snapshot.nodes.some((node) => node.id === centerRequest.nodeId)
      ) {
        return false;
      }
      centerKnowledgeGraphNode(instance, centerRequest.nodeId);
      callbacksRef.current.onViewportChange?.(
        readKnowledgeGraphViewport(instance),
      );
      redrawMinimap(instance);
      return true;
    }
    const width = container?.clientWidth ?? instance.width();
    const height = container?.clientHeight ?? instance.height();
    if (width <= 0 || height <= 0) {
      return false;
    }
    const positions = new Map<string, { x: number; y: number }>();
    const tagIds: string[] = [];
    const tagWidths: number[] = [];
    for (const node of snapshot.nodes) {
      positions.set(node.id, { x: node.x, y: node.y });
      if (node.kind === 'tag') {
        tagIds.push(node.id);
        tagWidths.push(tagNodeGeometry(node.title).width);
      }
    }
    const nextViewport = initialHypergraphViewport(
      positions,
      tagIds,
      tagWidths,
      width,
      height,
    );
    if (centerRequest.layoutKey) {
      animateKnowledgeGraphViewport(
        instance,
        nextViewport,
        TRANSITION_DURATION,
      );
    } else {
      setKnowledgeGraphViewport(instance, nextViewport);
    }
    callbacksRef.current.onViewportChange?.(
      readKnowledgeGraphViewport(instance),
    );
    redrawMinimap(instance);
    return true;
  }, [
    centerRequest.layoutKey,
    centerRequest.nodeId,
    redrawMinimap,
    snapshot.nodes,
  ]);

  useEffect(() => {
    if (!core) {
      return;
    }
    if (
      lastCenterTokenRef.current === centerRequest.token &&
      lastCenteredCoreRef.current === core
    ) {
      return;
    }
    const firstCenter = lastCenteredCoreRef.current !== core;
    if (firstCenter && !centerRequest.nodeId && !centerRequest.layoutKey) {
      let cancelled = false;
      const frame = window.requestAnimationFrame(() => {
        if (cancelled || !center()) {
          return;
        }
        lastCenterTokenRef.current = centerRequest.token;
        lastCenteredCoreRef.current = core;
        if (hasAppliedSnapshotRef.current) {
          setApplied(true);
        }
      });
      return () => {
        cancelled = true;
        window.cancelAnimationFrame(frame);
      };
    }
    if (
      centerRequest.layoutKey &&
      centerRequest.layoutKey !== snapshot.layoutKey
    ) {
      if (lastCenteredCoreRef.current !== core && !centerRequest.nodeId) {
        center();
        lastCenteredCoreRef.current = core;
      }
      lastCenterTokenRef.current = centerRequest.token;
      return;
    }
    if (!center()) {
      return;
    }
    lastCenterTokenRef.current = centerRequest.token;
    lastCenteredCoreRef.current = core;
    if (hasAppliedSnapshotRef.current) {
      setApplied(true);
    }
    return;
  }, [center, centerRequest, core, sizeVersion, snapshot.layoutKey]);

  useEffect(() => {
    if (core) {
      redrawMinimap(core);
    }
  }, [core, redrawMinimap, sizeVersion, snapshot]);

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>): void => {
    if (event.key === 'Escape') {
      onPaneClick();
    }
  };

  const handlePointerDown = (
    event: ReactPointerEvent<HTMLDivElement>,
  ): void => {
    if (
      event.target === canvasRef.current ||
      canvasRef.current?.contains(event.target as Node)
    ) {
      containerRef.current?.focus({ preventScroll: true });
    }
  };

  const moveFromMinimap = (
    event: ReactPointerEvent<HTMLCanvasElement>,
  ): void => {
    const instance = coreRef.current;
    const point = minimapWorldPoint(
      event.currentTarget,
      snapshotRef.current,
      event.clientX,
      event.clientY,
    );
    if (!instance || !point) {
      return;
    }
    centerKnowledgeGraphPoint(instance, point);
    callbacksRef.current.onViewportChange?.(
      readKnowledgeGraphViewport(instance),
    );
    redrawMinimap(instance);
  };

  const handleMinimapPointerDown = (
    event: ReactPointerEvent<HTMLCanvasElement>,
  ): void => {
    event.currentTarget.setPointerCapture(event.pointerId);
    moveFromMinimap(event);
  };

  const handleMinimapPointerMove = (
    event: ReactPointerEvent<HTMLCanvasElement>,
  ): void => {
    if (event.buttons === 1) {
      moveFromMinimap(event);
    }
  };

  const handleMinimapWheel = (
    event: ReactWheelEvent<HTMLCanvasElement>,
  ): void => {
    const instance = coreRef.current;
    if (!instance) {
      return;
    }
    event.preventDefault();
    zoomKnowledgeGraphCore(instance, event.deltaY < 0 ? 1.2 : 1 / 1.2);
    callbacksRef.current.onViewportChange?.(
      readKnowledgeGraphViewport(instance),
    );
    redrawMinimap(instance);
  };

  const handleGraphWheel = (
    event: ReactWheelEvent<HTMLDivElement>,
  ): void => {
    const instance = coreRef.current;
    const canvas = canvasRef.current;
    if (!instance || !canvas) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    const bounds = canvas.getBoundingClientRect();
    const delta = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY;
    const factor = Math.exp(-delta * 0.0025);
    zoomKnowledgeGraphCore(instance, factor, {
      x: event.clientX - bounds.left,
      y: event.clientY - bounds.top,
    });
    callbacksRef.current.onViewportChange?.(
      readKnowledgeGraphViewport(instance),
    );
    redrawMinimap(instance);
  };

  return (
    <div
      ref={containerRef}
      className="knowledge-graph"
      data-testid="knowledge-graph"
      tabIndex={-1}
      onKeyDown={handleKeyDown}
      onPointerDown={handlePointerDown}
    >
      <div
        ref={canvasRef}
        className="knowledge-graph__canvas"
        aria-hidden="true"
        onWheelCapture={handleGraphWheel}
      />
      <canvas
        ref={minimapRef}
        className="knowledge-minimap"
        width={168}
        height={112}
        aria-hidden="true"
        onPointerDown={handleMinimapPointerDown}
        onPointerMove={handleMinimapPointerMove}
        onWheel={handleMinimapWheel}
      />
      <div className="knowledge-graph__controls" role="group" aria-label="图视图控制">
        <button
          type="button"
          className="button button--ghost button--icon"
          aria-label="放大"
          onClick={() => {
            if (coreRef.current) {
              zoomKnowledgeGraphCore(coreRef.current, 1.2);
              callbacksRef.current.onViewportChange?.(
                readKnowledgeGraphViewport(coreRef.current),
              );
              redrawMinimap(coreRef.current);
            }
          }}
        >
          <Plus size={14} />
        </button>
        <button
          type="button"
          className="button button--ghost button--icon"
          aria-label="缩小"
          onClick={() => {
            if (coreRef.current) {
              zoomKnowledgeGraphCore(coreRef.current, 1 / 1.2);
              callbacksRef.current.onViewportChange?.(
                readKnowledgeGraphViewport(coreRef.current),
              );
              redrawMinimap(coreRef.current);
            }
          }}
        >
          <Minus size={14} />
        </button>
      </div>
      <ul className="knowledge-graph__a11y" aria-label="关系图节点">
        {snapshot.nodes.map((node) => (
          <li key={node.id}>
            <button
              type="button"
              className="knowledge-graph__a11y-node"
              data-testid="knowledge-graph-node"
              data-node-id={node.id}
              data-node-variant={node.kind}
              data-selected={node.selected ? 'true' : 'false'}
              data-dimmed={node.dimmed ? 'true' : 'false'}
              aria-current={node.selected ? 'true' : undefined}
              aria-label={`节点 ${node.title}`}
              onClick={() => onSelectNode(node.id)}
              onDoubleClick={() => onOpenNode(node.id)}
            >
              节点 {node.title}
            </button>
          </li>
        ))}
      </ul>
      {!applied ? (
        <div
          className="knowledge-graph__loading"
          role="status"
          aria-live="polite"
        >
          <LoaderCircle size={16} className="spin" aria-hidden="true" />
          <span>正在加载关系图…</span>
        </div>
      ) : null}
    </div>
  );
}
