import { useLayoutEffect, useRef } from 'react';
import { useUpdateNodeInternals, type Node, type NodeProps } from '@xyflow/react';
import { strings } from '../i18n';
import { groupKey, isIndividualGroup, pinSide, sockets } from '../layout/geometry';
import type { BusGroup, CanvasNodeData, PinPort } from '../types';
import { NodeSocket, pinRange } from './NodeSocket';

export type IpFlowNode = Node<CanvasNodeData & {
  onRevealRtl: (path: string, line: number) => void;
  onPromote: (endpoint: string) => void;
  onDrillDown?: (instance: string, module: string) => void;
}, 'ipNode'>;

const directions = { INPUT: 'IN', OUTPUT: 'OUT', INOUT: 'INOUT' } as const;

function health(hasError: boolean, hasWarning: boolean) {
  return hasError ? 'error' : hasWarning ? 'warning' : undefined;
}

function PinRow({ pin, group, data }: { pin: PinPort; group: BusGroup; data: IpFlowNode['data'] }) {
  const disconnected = !pin.connected && !pin.tieOff;
  const copy = strings(data.language);
  const range = pinRange(pin);
  const status = pin.tieOff ? 'Tie-off' : disconnected ? copy.unconnected : '';
  const label = [directions[pin.direction], pin.portName, range, status].filter(Boolean).join(' ');
  return (
    <div className="pin-row" data-synced={data.synced.has(pin.endpoint)}
      data-health={health(pin.hasError, pin.hasWarning || pin.stale)}>
      <button type="button" className="pin-reveal nodrag" onClick={() => data.onReveal(pin)}
        title={pin.endpoint} aria-label={label}>
        <span className="pin-direction" data-direction={pin.direction}>{directions[pin.direction]}</span>
        <strong className="pin-name">{pin.portName}</strong>
        <span className="pin-range">{range}</span>
        {pin.tieOff && <span className="pin-tie" title={pin.tieOff}>Tie-off</span>}
        {disconnected && <span className="pin-unconnected" title={copy.unconnected} aria-label={copy.unconnected} />}
      </button>
      {!data.readOnly && !pin.connected && <button type="button" className="promote-pin nodrag" data-direction={pin.direction}
        title={copy.promotePin(pin.portName)} aria-label={copy.promotePin(pin.portName)}
        onClick={() => data.onPromote(pin.endpoint)}>{copy.promoteTop}</button>}
      <NodeSocket id={pin.endpoint} side={pinSide(data.card, group, pin)} label={pin.endpoint} readOnly={data.readOnly} />
    </div>
  );
}

export function IpNode({ id, data }: NodeProps<IpFlowNode>) {
  const { card, open, synced, language } = data;
  const copy = strings(language);
  const updateNodeInternals = useUpdateNodeInternals();
  const visibleGroups = card.busGroups.map((group) => open.has(groupKey(card, group)) ? group.id : '').join('|');
  useLayoutEffect(() => updateNodeInternals(id), [id, card.busGroups, visibleGroups, updateNodeInternals]);
  const isSynced = synced.has(id) || card.busGroups.some((group) =>
    synced.has(group.id) || group.pins.some((pin) => synced.has(pin.endpoint)),
  );
  const parameters = Object.entries(card.params).map(([name, value]) => `${name}=${value}`);
  const canDrillDown = card.kind === 'ip' && card.hasChildren === true;
  const revealTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useLayoutEffect(() => () => clearTimeout(revealTimer.current), [id]);
  const enter = () => {
    clearTimeout(revealTimer.current);
    data.onDrillDown?.(card.id, card.subtitle);
  };
  return (
    <article className="ip-card" data-kind={card.kind} data-synced={isSynced}
      data-health={health(card.hasError, card.hasWarning)}>
      <div className="ip-header" onDoubleClick={canDrillDown ? (event) => {
        event.stopPropagation();
        if (event.target instanceof Element && event.target.closest('.rtl-link, .ip-enter')) return;
        enter();
      } : undefined}>
        <button type="button" className="ip-heading nodrag" aria-label={`${card.title} ${card.subtitle}`} onClick={(event) => {
          if (!canDrillDown || event.detail === 0) data.onReveal(card);
          else if (event.detail === 1) {
            // Opening the source can move focus out of the canvas before a second click arrives.
            revealTimer.current = setTimeout(() => data.onReveal(card), 500);
          }
        }}>
          <span className="ip-icon" aria-hidden="true">◇</span>
          <span className="ip-heading-text">
            <strong title={card.title}>{card.title}</strong>
            <span className="ip-module" title={card.subtitle}>{card.subtitle}</span>
            {parameters.length > 0 && <span className="ip-params" title={parameters.join(' · ')}>
              {parameters.slice(0, 2).join(' · ')}{parameters.length > 2 && ` · +${parameters.length - 2}`}
            </span>}
          </span>
        </button>
        {card.sourceFile && card.sourceLine && <button type="button" className="rtl-link nodrag"
          title={copy.openRtl} aria-label={copy.openRtl}
          onClick={() => data.onRevealRtl(card.sourceFile, card.sourceLine!)}>↗</button>}
        {canDrillDown && <button type="button" className="ip-enter nodrag" title={copy.drillInto(card.subtitle, card.childCount ?? 0)}
          onClick={(event) => { if (event.detail < 2) enter(); }}>{copy.enterIp}</button>}
      </div>
      {card.busGroups.map((group) => {
        if (isIndividualGroup(group)) return <PinRow key={group.id} pin={group.pins[0]} group={group} data={data} />;
        const key = groupKey(card, group);
        const expanded = open.has(key);
        const source = group.pins.find((pin) => pin.verilogLine) ?? group.pins.find((pin) => pin.yamlLine) ?? card;
        const kind = group.pins[0]?.signalKind;
        const signalClass = kind && group.pins.every((pin) => pin.signalKind === kind) ? ` signal-${kind}` : '';
        return (
          <div key={group.id} className={`ip-group${signalClass}`} data-protocol={group.protocol.toUpperCase()} data-side={group.side}>
            <div className="group-row" data-expanded={expanded}
              data-synced={synced.has(group.id) || group.pins.some((pin) => synced.has(pin.endpoint))}>
              <button type="button" className="group-reveal nodrag" onClick={() => data.onReveal(source)}>
                <span className="protocol-square" aria-hidden="true" />
                <strong>{group.label}</strong> <span className="group-count">({group.count})</span>
              </button>
              <button type="button" className="group-toggle nodrag" aria-expanded={expanded}
                aria-label={expanded ? copy.collapse(group.label) : copy.expand(group.label)}
                onClick={() => data.onToggle(key, id)}>{expanded ? '▾' : '▸'}</button>
              {sockets(card, group).map((socket) => <NodeSocket key={socket.id} {...socket} label={group.label} readOnly={data.readOnly} />)}
            </div>
            {expanded && group.pins.map((pin) => <PinRow key={pin.endpoint} pin={pin} group={group} data={data} />)}
          </div>
        );
      })}
    </article>
  );
}
