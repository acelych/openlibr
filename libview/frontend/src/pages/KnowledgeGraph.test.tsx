import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { KnowledgeGraphSnapshot } from '../lib/knowledgeGraphModel';
import { KnowledgeGraph } from '../components/KnowledgeGraph';
import { adapterMock } from '../test/libraryTestHarness';

vi.mock('../lib/cytoscapeAdapter', async () => {
  const { cytoscapeAdapterModule: createModule } = await import(
    '../test/libraryTestHarness'
  );
  return createModule();
});

const snapshot: KnowledgeGraphSnapshot = {
  layoutKey: 'layout:test',
  nodes: [
    {
      id: 'tag-a',
      kind: 'tag',
      title: '标签 A',
      label: '标签 A',
      x: 100,
      y: 100,
      width: 120,
      height: 44,
      color: '#123456',
      opacity: 1,
      selected: false,
      dimmed: false,
      count: 1,
      tagCount: 1,
    },
    {
      id: 'hyperedge:1:tag-a',
      kind: 'hyperedge',
      title: '超边 · 1 个经验',
      label: '1',
      x: 300,
      y: 100,
      width: 26,
      height: 26,
      color: '#8c8c8c',
      opacity: 1,
      selected: false,
      dimmed: false,
      count: 1,
      tagCount: 1,
    },
  ],
  edges: [
    {
      id: 'spoke:hyperedge:1:tag-a->tag-a',
      source: 'hyperedge:1:tag-a',
      target: 'tag-a',
      relation: 'Primary',
      label: null,
      dashed: false,
      composite: false,
      count: 1,
      width: 1.3,
      opacity: 0.72,
      highlighted: false,
      dimmed: false,
    },
  ],
};

function renderGraph(): ReturnType<typeof render> {
  return render(
    <KnowledgeGraph
      snapshot={snapshot}
      centerRequest={{ token: 0, nodeId: null, layoutKey: null }}
      onSelectNode={vi.fn()}
      onOpenNode={vi.fn()}
      onPaneClick={vi.fn()}
    />,
  );
}

beforeEach(() => {
  adapterMock.reset();
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
    configurable: true,
    get: () => 900,
  });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
    configurable: true,
    get: () => 600,
  });
});

describe('KnowledgeGraph', () => {
  it('renders the accessible node list and hides decorative canvases', async () => {
    const { container } = renderGraph();

    const list = screen.getByRole('list', { name: '关系图节点' });
    expect(
      within(list).getByRole('button', { name: '节点 标签 A' }),
    ).toHaveAttribute('data-node-variant', 'tag');
    expect(
      within(list).getByRole('button', { name: '节点 超边 · 1 个经验' }),
    ).toHaveAttribute('data-node-variant', 'hyperedge');
    expect(container.querySelector('.knowledge-graph__canvas')).toHaveAttribute(
      'aria-hidden',
      'true',
    );
    expect(container.querySelector('canvas.knowledge-minimap')).toHaveAttribute(
      'aria-hidden',
      'true',
    );
    await waitFor(() =>
      expect(screen.queryByText('正在加载关系图…')).toBeNull(),
    );
  });

  it('uses wheel input for graph zoom without scrolling the page', () => {
    const { container } = renderGraph();
    const canvas = container.querySelector('.knowledge-graph__canvas');
    const minimap = container.querySelector('.knowledge-minimap');
    expect(canvas).not.toBeNull();
    expect(minimap).not.toBeNull();
    const pageWheel = vi.fn();
    document.body.addEventListener('wheel', pageWheel);

    for (const target of [canvas!, minimap!]) {
      const wheel = new WheelEvent('wheel', {
        bubbles: true,
        cancelable: true,
        clientX: 120,
        clientY: 90,
        deltaY: 100,
      });
      target.dispatchEvent(wheel);
      expect(wheel.defaultPrevented).toBe(true);
    }

    expect(pageWheel).not.toHaveBeenCalled();
    expect(adapterMock.zoom).toHaveBeenCalledTimes(2);
    expect(adapterMock.zoom).toHaveBeenLastCalledWith(
      expect.anything(),
      Math.exp(-0.25),
      { x: 120, y: 90 },
    );
    document.body.removeEventListener('wheel', pageWheel);
  });

  it('opens a node when it is double-clicked', () => {
    const onOpenNode = vi.fn();
    render(
      <KnowledgeGraph
        snapshot={snapshot}
        centerRequest={{ token: 0, nodeId: null, layoutKey: null }}
        onSelectNode={vi.fn()}
        onOpenNode={onOpenNode}
        onPaneClick={vi.fn()}
      />,
    );

    fireEvent.doubleClick(
      screen.getByRole('button', { name: '节点 超边 · 1 个经验' }),
    );
    expect(onOpenNode).toHaveBeenCalledWith('hyperedge:1:tag-a');
  });

  it('applies the graph atomically when reduced motion is requested', async () => {
    const media = {
      matches: true,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
    };
    vi.stubGlobal('matchMedia', vi.fn(() => media));

    renderGraph();

    await waitFor(() =>
      expect(adapterMock.state.applyCalls.length).toBeGreaterThan(0),
    );
    expect(
      adapterMock.state.applyCalls[adapterMock.state.applyCalls.length - 1]
        .options,
    ).toMatchObject({ instant: true });
  });
});
