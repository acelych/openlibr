import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react';
import type { Stage } from '../api/types';
import { formatClock } from '../lib/format';
import { stageStatusLabel, stageTone } from '../lib/status';
import { Chip } from './Chip';

interface StageNodeData extends Record<string, unknown> {
  stage: Stage;
  index: number;
}

type StageNode = Node<StageNodeData, 'stage'>;

const positions = [
  { x: 0, y: 70 },
  { x: 230, y: 70 },
  { x: 460, y: 70 },
  { x: 690, y: 70 },
  { x: 920, y: 70 },
];

function StageNodeView({ data }: NodeProps<StageNode>): JSX.Element {
  const { stage, index } = data;
  return (
    <div className={`stage-node stage-node--${stage.status}`}>
      <Handle type="target" position={Position.Left} className="stage-node__handle" />
      <div className="stage-node__top">
        <span className="stage-node__index mono">
          {String(index + 1).padStart(2, '0')}
        </span>
        <Chip tone={stageTone(stage.status)} dot pulse={stage.status === 'active'}>
          {stageStatusLabel(stage.status)}
        </Chip>
      </div>
      <div className="stage-node__label">{stage.label}</div>
      <div className="stage-node__foot mono">
        {stage.enteredAt ? formatClock(stage.enteredAt) : '尚未进入'}
      </div>
      <Handle type="source" position={Position.Right} className="stage-node__handle" />
    </div>
  );
}

const nodeTypes = { stage: StageNodeView };

const edgeStyle = { stroke: '#b7c2bd', strokeWidth: 1.5 };

export function StageGraph({
  stages,
  selectedId,
  onSelect,
}: {
  stages: Stage[];
  selectedId: string | null;
  onSelect: (stageId: string) => void;
}): JSX.Element {
  const nodes: StageNode[] = stages.map((stage, index) => ({
    id: stage.id,
    type: 'stage',
    position: positions[index] ?? { x: index * 230, y: 70 },
    data: { stage, index },
    selected: selectedId === stage.id,
    draggable: false,
    connectable: false,
  }));

  const edges: Edge[] = stages.slice(0, -1).map((stage, index) => {
    const next = stages[index + 1];
    const nextActive = next?.status === 'active';
    return {
      id: `${stage.id}->${next?.id ?? index}`,
      source: stage.id,
      target: next?.id ?? stage.id,
      type: 'smoothstep',
      animated: nextActive,
      style: nextActive
        ? { stroke: '#0f8a80', strokeWidth: 2 }
        : stage.status === 'completed'
          ? { stroke: '#3f8a79', strokeWidth: 1.8 }
          : edgeStyle,
    };
  });

  return (
    <div className="stage-graph" aria-label="OpenLibr 五状态工作流">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodeClick={(_event, node) => onSelect(node.id)}
        fitView
        fitViewOptions={{ padding: 0.12, maxZoom: 1 }}
        minZoom={0.35}
        maxZoom={1.6}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#cfd8d3" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
