import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath, type Edge, type EdgeProps } from '@xyflow/react';
import { inferSignalKind } from '../graph';
import { strings } from '../i18n';
import type { Point } from '../layout/geometry';
import type { CanvasEdge, Language, SignalKind } from '../types';

export type BusFlowEdge = Edge<{
  wire: CanvasEdge;
  protocol: string;
  active: boolean;
  route?: Point[];
  activeSignalFilter?: SignalKind | null;
  traced?: boolean;
  markerPrefix: string;
  language?: Language;
  readOnly?: boolean;
  onEditMapping?: (wire: CanvasEdge, screenX: number, screenY: number) => void;
}, 'bus'>;

export function signalMarkerProps(kind: SignalKind, prefix: string) {
  if (kind !== 'irq' && kind !== 'inout') return {};
  const marker = `url(#${prefix}-${kind})`;
  return { markerEnd: marker, markerStart: kind === 'inout' ? marker : undefined };
}

export function SignalMarkers({ prefix }: { prefix: string }) {
  return (
    <svg className="signal-markers" width="0" height="0" aria-hidden="true">
      <defs>
        {(['irq', 'inout'] as const).map((kind) => (
          <marker key={kind} id={`${prefix}-${kind}`} className={`signal-${kind}`} orient="auto-start-reverse"
            viewBox="0 0 12 10" refX="12" refY="5" markerWidth="12" markerHeight="10" markerUnits="userSpaceOnUse">
            <path d="M 0 1 L 8 5 L 0 9 Z" />
          </marker>
        ))}
      </defs>
    </svg>
  );
}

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
  const { wire, active, route, protocol, activeSignalFilter, traced, markerPrefix, onEditMapping } = data;
  const [path, labelX, labelY] = route && route.length > 1
    ? routedPath(route)
    : getSmoothStepPath({ ...props, borderRadius: 8, offset: 22 });
  const kind = inferSignalKind(wire, protocol);
  const isInterface = kind === 'sv_interface';
  const cdc = wire.cdcCrossing;
  const health = wire.hasError ? 'error' : wire.hasWarning || wire.isStale ? 'warning' : '';
  const filterClass = traced !== undefined ? traced ? 'filtered-match' : 'dimmed' :
    activeSignalFilter ? activeSignalFilter === kind ? 'filtered-match' : 'dimmed' : '';
  const mappingLabel = wire.invert ? wire.mappingLabel.replace(/^~\s*/, '') : wire.mappingLabel;
  const label = mappingLabel || (!isInterface && wire.isBus ? wire.label : '');
  const editable = mappingLabel && !wire.isBus && !data.readOnly && onEditMapping && wire.allowedMappings?.length &&
    wire.sourceWidth != null && wire.targetWidth != null && wire.sourceWidth !== wire.targetWidth;
  const badge = {
    'data-health': health || undefined,
    'data-mapping': Boolean(mappingLabel),
  };
  const colorClass = [`signal-${kind}`, filterClass].filter(Boolean).join(' ');
  const inverted = strings(data.language ?? 'en').inverted;
  const content = <>{wire.invert && <span className="edge-invert" role="img" aria-label={inverted} title={inverted}>~</span>}
    {label && wire.invert ? ` ${label}` : label}</>;
  return (
    <>
      {cdc && <path d={path} className={`cdc-halo ${colorClass}`} fill="none" strokeDasharray="none" aria-hidden="true" />}
      <BaseEdge id={props.id} path={path} interactionWidth={18} style={{ strokeDasharray: 'none' }} {...signalMarkerProps(kind, markerPrefix)}
        className={['bus-edge', `signal-${kind}`, wire.concatTarget && 'concat-wire', health, filterClass,
          cdc && 'cdc-crossing', (active || selected) && 'active'].filter(Boolean).join(' ')} />
      {(label || wire.invert || isInterface || cdc) && <EdgeLabelRenderer>
        <div className="edge-label-stack" style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}>
          {isInterface && <span className={`edge-badge interface-badge ${colorClass}`}>IF{wire.interfaceType && ` · ${wire.interfaceType}`}</span>}
          {cdc && <span className={`edge-badge cdc-badge ${colorClass}`} title={cdc.suggestion}>
            CDC · {cdc.sourceDomain} → {cdc.targetDomain}
          </span>}
          {(label || wire.invert) && (editable ? <button type="button" className={`edge-badge mapping-editable nodrag nopan ${colorClass}`} {...badge}
            title={strings(data.language ?? 'en').editMapping}
            onClick={(event) => { event.stopPropagation(); onEditMapping(wire, event.clientX, event.clientY); }}>{content}</button> :
            <span className={`edge-badge ${colorClass}`} {...badge}>{content}</span>)}
        </div>
      </EdgeLabelRenderer>}
    </>
  );
}
