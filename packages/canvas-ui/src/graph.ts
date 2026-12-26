import type { Connection } from '@xyflow/react';
import { groupKey, isIndividualGroup, layoutGroups, sockets, type OpenGroups } from './layout/geometry';
import type { BusGroup, CanvasEdge, CanvasEdgeMember, CanvasNode, CanvasState, FileKind, HostCanvasState, PinPort, SignalKind } from './types';

export type DisplayEdge = CanvasEdge & { originId?: string };

export const signalKinds = ['clock', 'reset', 'bus_ctrl', 'bus_data', 'irq', 'inout', 'sv_interface', 'signal'] as const satisfies readonly SignalKind[];

type SignalWire = Pick<CanvasEdge, 'signalKind' | 'interfaceType' | 'isInout' | 'isBus' | 'netName' | 'sourceEndpoint' | 'targetEndpoint'>;

export function inferSignalKind(wire: SignalWire, protocol: string): SignalKind {
  if (wire.interfaceType) return 'sv_interface';
  if (wire.signalKind) return wire.signalKind;
  if (wire.isInout) return 'inout';
  const iface = protocol.toLowerCase().split(/[_:]/)[0];
  const dataBus = /^(sram|mem(?:ory)?|dram|ddr\d*|fifo|data|axistream|axis)$/.test(iface);
  const controlBus = /^(apb\d*|ahb\d*|axi\d*|wishbone|i2c|spi|uart|ctrl|control)$/.test(iface);
  if (wire.isBus) return controlBus ? 'bus_ctrl' : 'bus_data';
  const names = [wire.netName, wire.sourceEndpoint, wire.targetEndpoint]
    .map((name) => name.split(/[.:]/).pop()).join('_').toLowerCase();
  if (/(^|_)([a-z]?(?:reset|rst)[nb]?)(\d*_|\d*$)/.test(names) || iface === 'reset' || iface === 'rst') return 'reset';
  if (/(^|_)([a-z]?clk|clock)(\d*_|\d*$)/.test(names) || /^(clk|clock)$/.test(iface)) return 'clock';
  if (/(^|_)(irq|interrupt|sideband)(\d*_|\d*$)/.test(names) || /^(irq|interrupt|sideband)$/.test(iface)) return 'irq';
  return controlBus ? 'bus_ctrl' : dataBus ? 'bus_data' : 'signal';
}

export function classifyEdges<Edge extends CanvasEdge & { protocol: string }>(nodes: CanvasNode[], edges: Edge[]) {
  const pins = new Map(nodes.flatMap((node) => node.busGroups.flatMap((group) =>
    group.pins.map((pin) => [pin.endpoint, pin] as const),
  )));
  return edges.map((edge) => {
    const from = pins.get(edge.sourceEndpoint);
    const to = pins.get(edge.targetEndpoint);
    const signalKind = edge.signalKind ?? (!edge.isBus ? from?.signalKind ?? to?.signalKind : undefined);
    const isInout = edge.isInout || from?.direction === 'INOUT' || to?.direction === 'INOUT';
    return { ...edge, signalKind: inferSignalKind({ ...edge, signalKind, isInout }, edge.protocol) };
  });
}

const nodeKinds = {
  top_input: 'top_inputs', top_inout: 'top_inouts', top_output: 'top_outputs',
  top_inputs: 'top_inputs', top_inouts: 'top_inouts', top_outputs: 'top_outputs', ip: 'ip', concat: 'concat',
} satisfies Record<HostCanvasState['nodes'][number]['kind'], CanvasNode['kind']>;

function interfaceLabel(node: CanvasNode, group: BusGroup) {
  const protocol = group.protocol.toLowerCase();
  if (protocol === 'clk_rst') return 'CLK/RST';
  if (node.kind !== 'ip') return group.label;
  if (protocol === 'apb' && group.label === 'APB' && group.pins.some((pin) =>
    pin.portName.toLowerCase() === 'paddr' && pin.direction === 'INPUT')) return 'APB_S';
  if (protocol === 'sram' && group.label === 'SRAM' && group.pins.some((pin) =>
    pin.portName.toLowerCase() === 'req' && pin.direction === 'INPUT')) return 'SRAM_S';
  if (protocol === 'fifo' && group.label === 'FIFO') return 'FIFO_IF';
  return group.label;
}

export function presentationState(state: HostCanvasState): CanvasState {
  const nodes = state.nodes.map((node) => {
    const kind = nodeKinds[node.kind];
    const card = { ...node, kind };
    const groups = new Map<string, BusGroup & { oppositeId?: string }>();
    for (const group of card.busGroups) {
      const key = group.id.includes('::bus:') ? group.id.replace(/:out$/, '') : group.id;
      const existing = groups.get(key);
      if (existing && existing.side !== group.side) {
        const primary = existing.side === 'left' ? existing : group;
        const opposite = primary === existing ? group : existing;
        groups.set(key, { ...primary, oppositeId: opposite.id, count: primary.count + opposite.count,
          pins: [...primary.pins, ...opposite.pins] });
      } else groups.set(key, group);
    }
    card.busGroups = [...groups.values()].map((group) => ({ ...group, label: interfaceLabel(card, group) }));
    return card;
  });
  return { ...state, nodes };
}

export const allGroups = (nodes: CanvasNode[]) => new Set(nodes.flatMap((node) =>
  layoutGroups(node).filter((group) => !isIndividualGroup(group)).map((group) => groupKey(node, group)),
));

function pinRole(node: CanvasNode, pin: PinPort) {
  if (node.kind === 'top_inputs') return 'right';
  if (node.kind === 'top_outputs') return 'left';
  if (pin.direction === 'INOUT') return 'both';
  return pin.direction === 'OUTPUT' ? 'right' : 'left';
}

export function connectionEndpoints(nodes: CanvasNode[], connection: Pick<Connection, 'source' | 'target'> & Partial<Connection>) {
  function find(nodeId: string, handleId: string | null | undefined) {
    const node = nodes.find((candidate) => candidate.id === nodeId);
    if (!node || !handleId) return;
    for (const group of node.busGroups) {
      const pin = group.pins.find((candidate) => candidate.endpoint === handleId);
      if (pin) return { endpoint: pin.endpoint, side: pinRole(node, pin), bus: false };
      const socket = sockets(node, group).find((candidate) => candidate.id === handleId);
      if (socket) return { endpoint: socket.endpoint, side: socket.side, bus: true };
    }
  }
  const source = find(connection.source, connection.sourceHandle);
  const target = find(connection.target, connection.targetHandle);
  if (!source || !target || source.bus !== target.bus || source.endpoint === target.endpoint) return;
  if (source.side !== 'left' && target.side !== 'right') {
    return { source: source.endpoint, target: target.endpoint, isBus: source.bus };
  }
  if (target.side !== 'left' && source.side !== 'right') {
    return { source: target.endpoint, target: source.endpoint, isBus: source.bus };
  }
}

export const structuredMembers = (edge: CanvasEdge) => edge.members?.filter(
  (member): member is CanvasEdgeMember => 'connId' in member,
) ?? [];

export function expandBundles(state: CanvasState, edges: CanvasEdge[], open: OpenGroups,
  forcedMembers: ReadonlySet<string> = new Set()): DisplayEdge[] {
  const assignments = new Map<string, number>();
  state.wrapperCode.split('\n').forEach((line, index) => {
    const assignment = /^\s*assign\s+(\S+)\s*=/.exec(line);
    if (assignment) assignments.set(`TOP:${assignment[1]}`, index + 1);
  });
  const pins = new Map(state.nodes.flatMap((node) => node.busGroups.flatMap((group) =>
    group.pins.map((pin) => [pin.endpoint, { pin, key: groupKey(node, group), protocol: group.protocol }] as const),
  )));
  return edges.flatMap((edge) => {
    if (!edge.isBus || edge.signalKind === 'sv_interface' || edge.interfaceType) return [edge];
    const structured = structuredMembers(edge);
    const details: (Partial<CanvasEdgeMember> & Pick<CanvasEdgeMember, 'sourceEndpoint' | 'targetEndpoint' | 'connId'>)[] =
      structured.length ? structured : edge.signals.length === edge.connIds.length
      ? edge.signals.map((signal, index) => {
        const [sourceEndpoint, targetEndpoint] = signal.split(' -> ');
        return { ...edge.members?.[index], sourceEndpoint, targetEndpoint, connId: edge.connIds[index], signalKind: undefined };
      }) : [];
    const members = details.flatMap((member) => {
      const { sourceEndpoint: from, targetEndpoint: to } = member;
      const source = pins.get(from);
      const target = pins.get(to);
      if (!source || !target) return [];
      const signalKind = inferSignalKind({
        signalKind: member.signalKind ?? source.pin.signalKind ?? target.pin.signalKind ?? edge.signalKind,
        isInout: source.pin.direction === 'INOUT' || target.pin.direction === 'INOUT',
        isBus: false, netName: source.pin.portName, sourceEndpoint: from, targetEndpoint: to,
      }, source.protocol || target.protocol);
      return [{ member, source, target, signalKind }];
    });
    if (!members.length || members.length !== details.length) return [edge];
    const kinds = new Set(members.map(({ signalKind }) => signalKind));
    const mixedClockReset = kinds.has('clock') && kinds.has('reset');
    if (!mixedClockReset && !members.some(({ member, source, target }) =>
      forcedMembers.has(member.connId) || open.has(source.key) || open.has(target.key))) return [edge];
    return members.map(({ member, source, target, signalKind }, index) => {
      const from = source.pin;
      const to = target.pin;
      return {
        ...edge, id: `${edge.id}/${member.connId}`, originId: edge.id, label: from.portName,
        isBus: false, busCount: 1, signals: [`${from.endpoint} -> ${to.endpoint}`], connIds: [member.connId],
        members: structured.length ? [structured[index]] : undefined,
        netId: member.netId ?? (index === 0 ? edge.netId : ''),
        netName: member.netName ?? (index === 0 ? edge.netName : from.portName),
        signalKind,
        widthMapping: member.widthMapping ?? edge.widthMapping,
        mappingLabel: member.mappingLabel ?? edge.mappingLabel,
        sourceWidth: member.sourceWidth === undefined ? from.width : member.sourceWidth,
        targetWidth: member.targetWidth === undefined ? to.width : member.targetWidth,
        mappingMsb: member.mappingMsb,
        mappingLsb: member.mappingLsb,
        mappingCustom: member.mappingCustom,
        allowedMappings: member.allowedMappings,
        invert: member.invert ?? (index === 0 ? edge.invert : undefined),
        sourceHandle: from.endpoint, targetHandle: to.endpoint, sourceEndpoint: from.endpoint, targetEndpoint: to.endpoint,
        yamlLine: member.yamlLine ?? (to.yamlLine || from.yamlLine || edge.yamlLine),
        verilogLine: member.verilogLine ?? (assignments.get(to.endpoint) || to.verilogLine || from.verilogLine || edge.verilogLine),
      };
    });
  });
}

export function concatGraph(state: CanvasState) {
  const nodes: CanvasNode[] = [];
  const edges: CanvasEdge[] = [];
  if (!state.concats?.length) return { nodes, edges };
  const owners = new Map(state.nodes.flatMap((node) => node.busGroups.flatMap((group) =>
    group.pins.map((pin) => [pin.endpoint, node.id] as const),
  )));
  for (const { target, sources, verilogLine } of state.concats) {
    const id = `::concat:${target}`;
    const sink = owners.get(target);
    if (!sink) continue;
    nodes.push({ id, kind: 'concat', concatTarget: target, title: '{}', subtitle: target, params: {}, busGroups: [],
      yamlLine: null, verilogLine: verilogLine ?? null, sourceFile: '', sourceLine: null, hasError: false, hasWarning: false });
    const wire = {
      concatTarget: target, netId: '', netName: '', label: '', isBus: false, busCount: 1,
      signals: [], connIds: [], widthMapping: 'FULL', mappingLabel: '', isInout: false, isStale: false,
      hasError: false, hasWarning: false, yamlLine: null, verilogLine: verilogLine ?? null,
    };
    sources.forEach((source, index) => {
      const owner = owners.get(source);
      if (owner) edges.push({ ...wire, id: `${id}/${index}`, sourceNode: owner, sourceHandle: source,
        sourceEndpoint: source, targetNode: id, targetHandle: 'in', targetEndpoint: id });
    });
    edges.push({ ...wire, id: `${id}/out`, sourceNode: id, sourceHandle: 'out',
      sourceEndpoint: id, targetNode: sink, targetHandle: target, targetEndpoint: target });
  }
  return { nodes, edges };
}

export function syncIds(state: CanvasState | undefined, cursor?: { fileKind: FileKind; line: number }) {
  if (!state || !cursor) return new Set<string>();
  const { fileKind, line } = cursor;
  const field = fileKind === 'yaml' ? 'yamlLine' : 'verilogLine';
  const ids = new Set(state.lineIndex[fileKind][line] ?? []);
  for (const node of state.nodes) {
    if (node[field] === line) ids.add(node.id);
    for (const group of node.busGroups) {
      for (const pin of group.pins) {
        if (pin[field] === line) ids.add(pin.endpoint);
      }
    }
  }
  for (const edge of state.edges) {
    if (edge[field] === line || ids.has(edge.id)) {
      ids.add(edge.id);
      ids.add(edge.sourceNode);
      ids.add(edge.targetNode);
    }
  }
  return ids;
}
