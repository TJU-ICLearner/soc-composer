import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath, type Edge, type EdgeProps } from '@xyflow/react';
import type { Point } from '../layout/geometry';
import type { CanvasEdge } from '../types';

export type BusFlowEdge = Edge<{
  wire: CanvasEdge;
  protocol: string;
  active: boolean;
  route?: Point[];
}, 'bus'>;

function moveToward(from: Point, to: Point, radius: number) {
  const length = Math.hypot(from.x - to.x, from.y - to.y);
  const scale = length === 0 ? 0 : Math.min(radius / length, 0.5);
  return `${from.x + (to.x - from.x) * scale},${from.y + (to.y - from.y) * scale}`;
}

function routedPath(points: Point[]) {
  let path = `M${points[0].x},${points[0].y}`;
  let labelX = 0;
  let labelY = 0;
  let longest = -1;
  for (let index = 1; index < points.length; index++) {
    const previous = points[index - 1];
    const corner = points[index];
    const next = points[index + 1];
    const length = Math.hypot(corner.x - previous.x, corner.y - previous.y);
    if (previous.y === corner.y && length > longest) {
      longest = length;
      labelX = (previous.x + corner.x) / 2;
      labelY = corner.y;
    }
    path += next
      ? ` L${moveToward(corner, previous, 8)} Q${corner.x},${corner.y} ${moveToward(corner, next, 8)}`
      : ` L${corner.x},${corner.y}`;
  }
  const center = points[Math.floor(points.length / 2)];
  return longest >= 0 ? [path, labelX, labelY] as const : [path, center.x, center.y] as const;
}

export function BusEdge(props: EdgeProps<BusFlowEdge>) {
  const { data, selected } = props;
  if (!data) return null;
  const { wire, active, route, protocol } = data;
  const [path, labelX, labelY] = route && route.length > 1
    ? routedPath(route)
    : getSmoothStepPath({ ...props, borderRadius: 8, offset: 22 });
  const color = wire.hasError ? 'error' : wire.hasWarning || wire.isStale ? 'warning'
    : /sram|fifo|data/i.test(protocol) ? 'violet'
    : wire.isBus || /clk|clock|rst|reset|apb|axi/i.test(protocol) ? 'emerald' : 'normal';
  const label = wire.mappingLabel || (wire.isBus ? wire.label : '');
  return (
    <>
      <BaseEdge id={props.id} path={path} interactionWidth={18}
        className={`bus-edge ${color}${active || selected ? ' active' : ''}${wire.isBus ? ' bundled' : ''}`} />
      {label && <EdgeLabelRenderer>
        <span className="edge-badge" data-color={wire.mappingLabel ? 'mapping' : color}
          style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}>{label}</span>
      </EdgeLabelRenderer>}
    </>
  );
}
