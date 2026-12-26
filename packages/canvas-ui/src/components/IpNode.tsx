import { memo, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent } from 'react';
import { useStore, useUpdateNodeInternals, type Node, type NodeProps } from '@xyflow/react';
import { strings } from '../i18n';
import { defaultPinFilter, groupKey, hasPinFilter, ipSummaryGeometry, isIndividualGroup, LOD_ZOOM,
  nodeGeometry, pinSide, pinStub, pinWindow, PORT_STUB_LENGTH, PORT_STUB_WIDTH, sockets } from '../layout/geometry';
import type { BusGroup, CanvasNodeData, PinPort } from '../types';
import { NodeSocket, pinRange } from './NodeSocket';
import { hiddenPinsLabel, PinFilter } from './PinFilter';

export type IpFlowNode = Node<CanvasNodeData & {
  showClockDomains?: boolean;
  cdcCount?: number;
  onRevealRtl: (path: string, line: number) => void;
  onPromote: (endpoint: string) => void;
  onEditTieOff: (pin: PinPort, screenX: number, screenY: number) => void;
  onSetFloating: (endpoint: string, floating: boolean) => void;
  onDrillDown?: (instance: string, module: string) => void;
  onEditInstance?: (card: CanvasNodeData['card'], x: number, y: number) => void;
}, 'ipNode'>;

const directions = { INPUT: 'IN', OUTPUT: 'OUT', INOUT: 'INOUT' } as const;

function health(hasError: boolean, hasWarning: boolean) {
  return hasError ? 'error' : hasWarning ? 'warning' : undefined;
}

type PinProps = { pin: PinPort; group: BusGroup; data: IpFlowNode['data'] };

function editTieOff(event: MouseEvent<HTMLButtonElement>, pin: PinPort, data: IpFlowNode['data']) {
  const bounds = event.currentTarget.getBoundingClientRect();
  const x = bounds.left + bounds.width / 2;
  const y = bounds.top + bounds.height / 2;
  const stub = pinStub(pin);
  data.onEditTieOff(pin, stub ? x : event.clientX || x, stub ? y : event.clientY || y);
}

function PortStub({ pin, group, data }: PinProps) {
  const stub = pinStub(pin);
  if (!stub) return null;
  const copy = strings(data.language);
  const Stub = data.readOnly ? 'span' : 'button';
  return <Stub className={`port-stub port-stub-${stub} nodrag nopan`} data-side={pinSide(data.card, group, pin)}
    style={{ '--stub-length': `${PORT_STUB_LENGTH}px`, '--stub-max-width': `${PORT_STUB_WIDTH[stub]}px` } as CSSProperties}
    title={stub === 'tie' ? `${copy.tieOffValue} · ${pin.tieOff}` : data.readOnly ? copy.floating : copy.unmarkFloating}
    {...(!data.readOnly && { type: 'button', onClick: stub === 'tie'
      ? (event: MouseEvent<HTMLButtonElement>) => editTieOff(event, pin, data) : () => data.onSetFloating(pin.endpoint, false) })}>
    <span>{stub === 'tie' ? `⊥ ${pin.tieOff}` : copy.floatPin}</span>
  </Stub>;
}

function PinRow({ pin, group, data }: PinProps) {
  const side = pinSide(data.card, group, pin);
  const stub = pinStub(pin);
  const disconnected = !pin.connected && !stub;
  const copy = strings(data.language);
  const range = pinRange(pin);
  const status = stub === 'tie' ? copy.tieOffValue : stub === 'float' ? copy.floating : disconnected ? copy.unconnected : '';
  const label = [directions[pin.direction], pin.portName, range, status].filter(Boolean).join(' ');
  return (
    <div className="pin-row" data-synced={data.synced.has(pin.endpoint)} data-highlighted={data.highlighted?.has(pin.endpoint)}
      data-health={health(pin.hasError, pin.hasWarning || pin.stale)}>
      <button type="button" className="pin-reveal nodrag" onClick={(event) =>
        event.altKey && data.onTracePin ? data.onTracePin(pin.endpoint) : data.onReveal(pin)}
        title={pin.endpoint} aria-label={label}>
        <span className="pin-direction" data-direction={pin.direction}>{directions[pin.direction]}</span>
        <strong className="pin-name">{pin.portName}</strong>
        <span className="pin-range">{range}</span>
        {disconnected && <span className="pin-unconnected" title={copy.unconnected} aria-label={copy.unconnected} />}
      </button>
      <PortStub pin={pin} group={group} data={data} />
      {!data.readOnly && !pin.connected && <div className="pin-actions">
        <button type="button" className="pin-action promote-pin nodrag nopan" data-direction={pin.direction}
          title={copy.promotePin(pin.portName)} aria-label={copy.promotePin(pin.portName)}
          onClick={() => data.onPromote(pin.endpoint)}>{copy.promoteTop}</button>
        {disconnected && pin.direction === 'INPUT' &&
          <button type="button" className="pin-action tie-pin nodrag nopan" onClick={(event) => editTieOff(event, pin, data)}>{copy.tiePin}</button>}
        {disconnected && pin.direction === 'INPUT' && (pin.width ?? 0) > 1 && data.onConcat &&
          <button type="button" className="pin-action concat-pin nodrag nopan" aria-label={copy.concat} title={copy.concat}
            onClick={() => data.onConcat?.(pin)}>{'{}'}</button>}
        {disconnected && pin.direction === 'OUTPUT' &&
          <button type="button" className="pin-action float-pin nodrag nopan" title={copy.floating}
            onClick={() => data.onSetFloating(pin.endpoint, true)}>{copy.floatPin}</button>}
      </div>}
      <NodeSocket id={pin.endpoint} side={side} label={pin.endpoint} readOnly={data.readOnly} onTrace={data.onTracePin} />
    </div>
  );
}

const IpSummary = memo(function IpSummary({ id, data, selected }: Pick<NodeProps<IpFlowNode>, 'id' | 'data' | 'selected'>) {
  const { card, language, open, cdcCount = 0 } = data;
  const copy = strings(language);
  const { stubs, headerHeight, ports, interfaces, errors, warnings } = useMemo(() => {
    const { stubs, headerHeight } = ipSummaryGeometry(card, open);
    const stubIds = new Set([...stubs.left, ...stubs.right].map(({ pin }) => pin.endpoint));
    const ports = nodeGeometry(card, open).ports.filter(({ id }) => !stubIds.has(id));
    const interfaces = new Set<string>();
    let errors = 0;
    let warnings = 0;
    for (const group of card.busGroups) {
      if (group.interfaceId || group.pins.some((pin) => pin.signalKind === 'sv_interface') ||
        (!isIndividualGroup(group) && group.protocol && !/^(clk|clock|reset)/i.test(group.protocol))) {
        interfaces.add(group.interfaceId ?? group.id);
      }
      for (const pin of group.pins) {
        if (pin.hasError) errors++;
        if (pin.hasWarning || pin.stale) warnings++;
      }
    }
    return { stubs, headerHeight, ports,
      interfaces: interfaces.size, errors: errors || Number(card.hasError), warnings: warnings || Number(card.hasWarning) };
  }, [card, open]);
  const domains = card.clockDomains?.join(' · ');
  return <article className="ip-card ip-summary" data-lod="summary" data-kind={card.kind} data-selected={selected}
    data-synced={data.synced.has(id)} data-highlighted={data.highlighted?.has(id)} data-health={health(errors > 0, warnings + cdcCount > 0)}>
    <div className="ip-header" style={{ height: headerHeight }}>
      <button type="button" className="ip-heading nodrag" aria-label={`${card.title} ${card.subtitle}`} onClick={() => data.onReveal(card)}>
        <span className="ip-heading-text"><strong title={card.title}>{card.title}</strong>
          <span className="ip-module" title={card.subtitle}>{card.subtitle}</span></span>
      </button>
      <div className="ip-summary-badges">
        {domains && <span className="clock-domain-pill" title={`${copy.clockDomains} · ${domains}`}>{domains}</span>}
        <span className="ip-interface-pill" title={copy.interfaces}>IF {interfaces}</span>
        {(errors + warnings + cdcCount > 0) && <span className="ip-issue-pill" aria-label={copy.issueCounts(errors, warnings, cdcCount)}
          title={copy.issueCounts(errors, warnings, cdcCount)}>
          {[errors > 0 && `⛔ ${errors}`, warnings > 0 && `⚠ ${warnings}`, cdcCount > 0 && `CDC ${cdcCount}`].filter(Boolean).join(' · ')}
        </span>}
      </div>
      {(['left', 'right'] as const).flatMap((side) => {
        const sidePorts = ports.filter((port) => port.side === side);
        const markers = stubs[side];
        const markerY = (index: number) => headerHeight * (index + 1) / (markers.length + 1);
        return [
          ...sidePorts.map(({ id }, index) => <NodeSocket key={id} id={id} side={side} label={id}
            style={{ top: 5 + (markers.length ? markerY(0) - 10 : headerHeight - 10) * (index + 1) / (sidePorts.length + 1) }}
            readOnly={data.readOnly} onTrace={data.onTracePin} />),
          ...markers.map(({ pin, group }, index) => <div key={pin.endpoint} className="lod-stub-anchor" style={{ top: markerY(index) }}>
            <PortStub pin={pin} group={group} data={data} />
            <NodeSocket id={pin.endpoint} side={side} label={pin.endpoint} readOnly={data.readOnly} onTrace={data.onTracePin} />
          </div>),
        ];
      })}
    </div>
  </article>;
});

export function IpNode(props: NodeProps<IpFlowNode>) {
  const summary = useStore((store) => store.transform[2] < LOD_ZOOM);
  const updateNodeInternals = useUpdateNodeInternals();
  const { id, data } = props;
  useLayoutEffect(() => {
    if (summary) updateNodeInternals(id);
  }, [summary, id, data.card, data.open, updateNodeInternals]);
  return summary ? <IpSummary {...props} /> : <DetailedIpNode {...props} />;
}

function DetailedIpNode({ id, data, selected }: NodeProps<IpFlowNode>) {
  const { card, open, synced, language } = data;
  const copy = strings(language);
  const [localFilter, setLocalFilter] = useState(defaultPinFilter);
  const filter = card.pinFilter ?? (data.onPinFilter ? defaultPinFilter : localFilter);
  const window = hasPinFilter(card) ? pinWindow({ ...card, pinFilter: filter }, open) : undefined;
  const visible = (pin: PinPort) => !window || window.visible.has(pin.endpoint);
  const hidden = card.busGroups.filter((group) => isIndividualGroup(group) && !visible(group.pins[0]));
  const updateNodeInternals = useUpdateNodeInternals();
  const visibleGroups = JSON.stringify([card.busGroups.filter((group) => open.has(groupKey(card, group))).map(({ id }) => id),
    window && [...window.visible]]);
  useLayoutEffect(() => updateNodeInternals(id), [id, card.busGroups, visibleGroups, updateNodeInternals]);
  const isSynced = synced.has(id) || card.busGroups.some((group) =>
    synced.has(group.id) || group.pins.some((pin) => synced.has(pin.endpoint)),
  );
  const parameters = Object.entries(card.params).map(([name, value]) => `${name}=${value}`);
  const domains = data.showClockDomains && card.clockDomains?.join(' · ');
  const canDrillDown = card.kind === 'ip' && card.hasChildren === true;
  const revealTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useLayoutEffect(() => () => clearTimeout(revealTimer.current), [id]);
  const enter = () => {
    clearTimeout(revealTimer.current);
    data.onDrillDown?.(card.id, card.subtitle);
  };
  const proxy = (pin: PinPort, group: BusGroup) => <NodeSocket key={pin.endpoint}
    id={pin.endpoint} side={pinSide(card, group, pin)} label={pin.endpoint} readOnly proxy />;
  return (
    <article className="ip-card" data-kind={card.kind} data-selected={selected} data-synced={isSynced} data-highlighted={data.highlighted?.has(id)}
      data-health={health(card.hasError, card.hasWarning)}>
      <div className="ip-header" onDoubleClick={canDrillDown ? (event) => {
        event.stopPropagation();
        if (event.target instanceof Element && event.target.closest('.rtl-link, .ip-enter, .ip-edit')) return;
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
            {(domains || parameters.length > 0) && <span className="ip-header-meta">
              {domains && <span className="clock-domain-pill" title={`${copy.clockDomains} · ${domains}`}>{domains}</span>}
              {parameters.length > 0 && <span className="ip-params" title={parameters.join(' · ')}>
                {parameters.slice(0, 2).join(' · ')}{parameters.length > 2 && ` · +${parameters.length - 2}`}
              </span>}
            </span>}
          </span>
        </button>
        {card.sourceFile && card.sourceLine && <button type="button" className="rtl-link nodrag"
          title={copy.openRtl} aria-label={copy.openRtl}
          onClick={() => data.onRevealRtl(card.sourceFile, card.sourceLine!)}>↗</button>}
        {canDrillDown && <button type="button" className="ip-enter nodrag" title={copy.drillInto(card.subtitle, card.childCount ?? 0)}
          onClick={(event) => { if (event.detail < 2) enter(); }}>{copy.enterIp}</button>}
        {!data.readOnly && card.kind === 'ip' && data.onEditInstance &&
          <button type="button" className="ip-edit nodrag nopan" title={copy.editInstance} aria-label={copy.editInstance}
            onClick={(event) => {
              const { left, top, width, height } = event.currentTarget.getBoundingClientRect();
              data.onEditInstance?.(card, event.clientX || left + width / 2, event.clientY || top + height / 2);
            }}>⚙</button>}
      </div>
      {window && <PinFilter language={language} filter={filter} page={window.page} lastPage={window.lastPage}
        count={window.pins.length} onChange={data.onPinFilter ?? setLocalFilter} />}
      {card.busGroups.map((group) => {
        if (isIndividualGroup(group)) return visible(group.pins[0])
          ? <PinRow key={group.id} pin={group.pins[0]} group={group} data={data} /> : null;
        const key = groupKey(card, group);
        const expanded = open.has(key);
        const source = group.pins.find((pin) => pin.verilogLine) ?? group.pins.find((pin) => pin.yamlLine) ?? card;
        const kind = group.pins[0]?.signalKind;
        const signalClass = kind && group.pins.every((pin) => pin.signalKind === kind) ? ` signal-${kind}` : '';
        return (
          <div key={group.id} className={`ip-group${signalClass}`} data-protocol={group.protocol.toUpperCase()} data-side={group.side}>
            <div className="group-row" data-expanded={expanded}
              data-highlighted={group.pins.some((pin) => data.highlighted?.has(pin.endpoint))}
              data-synced={synced.has(group.id) || group.pins.some((pin) => synced.has(pin.endpoint))}>
              <button type="button" className="group-reveal nodrag" onClick={() => data.onReveal(source)}>
                <span className="protocol-square" aria-hidden="true" />
                <strong>{group.label}</strong> <span className="group-count">({group.count})</span>
              </button>
              <button type="button" className="group-toggle nodrag" aria-expanded={expanded}
                aria-label={expanded ? copy.collapse(group.label) : copy.expand(group.label)}
                onClick={() => data.onToggle(key, id)}>{expanded ? '▾' : '▸'}</button>
              {sockets(card, group).map((socket) =>
                <NodeSocket key={socket.id} {...socket} label={group.label} readOnly={data.readOnly} onTrace={data.onTracePin} />)}
              {expanded && group.pins.filter((pin) => !visible(pin)).map((pin) => proxy(pin, group))}
            </div>
            {expanded && group.pins.filter(visible).map((pin) => <PinRow key={pin.endpoint} pin={pin} group={group} data={data} />)}
          </div>
        );
      })}
      {hidden.length > 0 && <div className="group-row hidden-pins"
        data-highlighted={hidden.some(({ pins }) => data.highlighted?.has(pins[0].endpoint))}>
        <span>{hiddenPinsLabel(language)} ({hidden.length})</span>
        {hidden.map((group) => proxy(group.pins[0], group))}
      </div>}
    </article>
  );
}
