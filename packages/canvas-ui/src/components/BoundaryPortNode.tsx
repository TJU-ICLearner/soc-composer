import { useLayoutEffect, useState } from 'react';
import { useUpdateNodeInternals, type Node, type NodeProps } from '@xyflow/react';
import { strings } from '../i18n';
import { groupKey, isIndividualGroup, layoutGroups, pinSide, sockets } from '../layout/geometry';
import type { BusGroup, CanvasNode, CanvasNodeData, PinPort } from '../types';
import { NodeSocket, pinRange } from './NodeSocket';

type BoundaryKind = Exclude<CanvasNode['kind'], 'ip'>;

export type BoundaryFlowNode = Node<CanvasNodeData & {
  card: CanvasNode & { kind: BoundaryKind };
  onRename: (oldName: string, newName: string) => void;
  onRemove: (portName: string) => void;
}, 'boundaryPort'>;

const markers = { top_inputs: '▶', top_outputs: '◀', top_inouts: '◆' };

function BoundaryPin({ pin, group, data }: { pin: PinPort; group: BusGroup; data: BoundaryFlowNode['data'] }) {
  const [draft, setDraft] = useState<string>();
  const copy = strings(data.language);
  const rename = copy.renamePort(pin.portName);
  const remove = copy.removePort(pin.portName);
  const range = pinRange(pin);
  return (
    <div className="boundary-row boundary-pin" data-synced={data.synced.has(pin.endpoint)}
      data-health={pin.hasError ? 'error' : pin.hasWarning || pin.stale ? 'warning' : undefined}>
      {data.readOnly || draft === undefined ? (
        <button type="button" className="boundary-chip nodrag" onClick={() => data.onReveal(pin)} title={pin.endpoint}
          aria-label={range ? `${pin.portName} ${range}` : pin.portName}>
          <span aria-hidden="true">{markers[data.card.kind]}</span>
          <strong>{pin.portName}</strong>{range && <span className="boundary-detail">{range}</span>}
        </button>
      ) : (
        <form className="boundary-rename nodrag" onSubmit={(event) => {
          event.preventDefault();
          const name = draft.trim();
          if (name && name !== pin.portName) data.onRename(pin.portName, name);
          setDraft(undefined);
        }}>
          <input autoFocus aria-label={rename} value={draft} spellCheck={false} onFocus={(event) => event.target.select()}
            onBlur={() => setDraft(undefined)} onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') { event.stopPropagation(); setDraft(undefined); }
            }} />
        </form>
      )}
      {!data.readOnly && draft === undefined && <div className="boundary-actions">
        <button type="button" className="nodrag" title={rename} aria-label={rename} onClick={() => setDraft(pin.portName)}>✎</button>
        <button type="button" className="nodrag" title={remove} aria-label={remove} onClick={() => data.onRemove(pin.portName)}>×</button>
      </div>}
      <NodeSocket id={pin.endpoint} side={pinSide(data.card, group, pin)} label={pin.endpoint} readOnly={data.readOnly} />
    </div>
  );
}

export function BoundaryPortNode({ id, data }: NodeProps<BoundaryFlowNode>) {
  const { card, open, synced, language } = data;
  const copy = strings(language);
  const marker = markers[card.kind];
  const groups = layoutGroups(card);
  const visibleGroups = groups.filter((group) => open.has(groupKey(card, group))).map((group) => group.id).join('|');
  const updateNodeInternals = useUpdateNodeInternals();
  useLayoutEffect(() => updateNodeInternals(id), [id, card.busGroups, visibleGroups, updateNodeInternals]);
  const groupSynced = (group: BusGroup) => synced.has(group.id) || group.pins.some((pin) => synced.has(pin.endpoint));
  return (
    <article className="boundary-rail" data-kind={card.kind} data-synced={synced.has(id) || groups.some(groupSynced)}
      data-health={card.hasError ? 'error' : card.hasWarning ? 'warning' : undefined}>
      <div className="boundary-header">
        <button type="button" className="boundary-title nodrag" onClick={() => data.onReveal(card)} title={card.subtitle}>
          <span aria-hidden="true">{marker}</span> {copy[card.kind]}
        </button>
      </div>
      {groups.map((group) => {
        if (isIndividualGroup(group)) return <BoundaryPin key={group.id} pin={group.pins[0]} group={group} data={data} />;
        const key = groupKey(card, group);
        const expanded = open.has(key);
        const label = group.overflow ? copy.miscPorts : group.label;
        return (
          <div key={group.id} className="boundary-group">
            <div className="boundary-row boundary-bus" data-synced={groupSynced(group)}>
              <button type="button" className="boundary-chip nodrag" aria-expanded={expanded}
                aria-label={`${expanded ? copy.collapse(label) : copy.expand(label)} (${group.count})`}
                onClick={() => data.onToggle(key, id)}>
                <span aria-hidden="true">{marker}</span><strong>{label}</strong>
                <span className="boundary-detail">({group.count})</span>
                <span className="boundary-caret" aria-hidden="true">▾</span>
              </button>
              {group.overflow ? !expanded && group.pins.map((pin) =>
                <NodeSocket key={pin.endpoint} id={pin.endpoint} side={pinSide(card, group, pin)} label={pin.endpoint} folded />,
              ) : sockets(card, group).map((socket) => <NodeSocket key={socket.id} {...socket} label={label} readOnly={data.readOnly} />)}
            </div>
            {expanded && <div className="boundary-group-pins">
              {group.pins.map((pin) => <BoundaryPin key={pin.endpoint} pin={pin} group={group} data={data} />)}
            </div>}
          </div>
        );
      })}
    </article>
  );
}
