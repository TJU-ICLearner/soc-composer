import type { Node, NodeProps } from '@xyflow/react';
import { CONCAT_SIZE } from '../layout/geometry';
import type { CanvasNodeData } from '../types';
import { strings } from '../i18n';
import { NodeSocket } from './NodeSocket';

export type ConcatFlowNode = Node<CanvasNodeData & { onActivate: (trace: boolean) => void }, 'concat'>;

export function ConcatNode({ data }: NodeProps<ConcatFlowNode>) {
  const { card, language, onActivate } = data;
  const label = `${strings(language).concat} · ${card.concatTarget}`;
  return <div className="concat-junction" style={CONCAT_SIZE}>
    <NodeSocket id="in" side="left" label={label} proxy />
    <button type="button" className="edge-badge concat-badge nodrag nopan" title={label}
      aria-label={label} onClick={(event) => onActivate(event.altKey)}>{'{}'}</button>
    <NodeSocket id="out" side="right" label={label} proxy />
  </div>;
}
