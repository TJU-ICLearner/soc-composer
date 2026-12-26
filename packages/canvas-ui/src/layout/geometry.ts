import type { BusGroup, CanvasEdge, CanvasNode, PinFilterState, PinPort } from '../types';

export const CARD_WIDTH = 254;
export const HEADER_HEIGHT = 59;
export const LOD_ZOOM = 0.55;
export const LOD_HEADER_HEIGHT = 98;
export const BOUNDARY_WIDTH = 206;
export const BOUNDARY_HEADER_HEIGHT = 43;
export const GROUP_HEIGHT = 30;
export const PIN_HEIGHT = 27;
export const CARD_BOTTOM = 8;
export const NODE_GAP = 40;
export const LAYER_GAP = 118;
export const PORT_STUB_LENGTH = 14;
export const PORT_STUB_WIDTH = { tie: 84, float: 42 } as const;
export const PIN_FILTER_HEIGHT = 62;
export const PIN_PAGE_SIZE = 8;
export const CONCAT_SIZE = { width: 34, height: 26 };
export const defaultPinFilter: PinFilterState = { mode: 'all', query: '', page: 0 };

export type OpenGroups = ReadonlySet<string>;
export type Point = { x: number; y: number };

export function groupKey(node: CanvasNode, group: BusGroup) {
  return `${node.id}/${group.id}`;
}

export function isIndividualGroup(group: BusGroup) {
  return group.pins.length === 1 && group.id === group.pins[0].endpoint;
}

export function layoutGroups(node: CanvasNode): (BusGroup & { overflow?: true })[] {
  if (node.kind === 'ip') return node.busGroups;
  const singlePins = node.busGroups.filter(isIndividualGroup);
  const excess = singlePins.slice(12);
  if (!excess.length) return node.busGroups;
  const hidden = new Set(excess);
  return [...node.busGroups.filter((group) => !hidden.has(group)), {
    id: '::misc', label: 'Misc Ports', protocol: '', side: excess[0].side,
    count: excess.length, pins: excess.map((group) => group.pins[0]), overflow: true,
  }];
}

export function hasPinFilter(node: CanvasNode) {
  return node.kind === 'ip' && node.busGroups.reduce((count, group) => count + group.pins.length, 0) >= 10;
}

export function pinWindow(node: CanvasNode, open: OpenGroups) {
  const filter = node.pinFilter ?? defaultPinFilter;
  const query = filter.query.trim().toLowerCase();
  const pinMatches = (pin: PinPort) => pin.portName.toLowerCase().includes(query) && (
    filter.mode === 'all' ||
    (filter.mode === 'input' && pin.direction === 'INPUT') ||
    (filter.mode === 'output' && pin.direction === 'OUTPUT') ||
    (filter.mode === 'unconnected' && !pin.connected && !pinStub(pin)) ||
    (filter.mode === 'issues' && (pin.hasError || pin.hasWarning || pin.stale))
  );
  const visibleGroups = node.busGroups.filter((group) => isIndividualGroup(group) || open.has(groupKey(node, group)));
  const pins = visibleGroups.flatMap((group) => group.pins.filter(pinMatches));
  const lastPage = Math.max(0, Math.ceil(pins.length / PIN_PAGE_SIZE) - 1);
  const page = Math.min(filter.page, lastPage);
  return { page, lastPage, pins, visible: new Set(pins.slice(page * PIN_PAGE_SIZE, (page + 1) * PIN_PAGE_SIZE)
    .map((pin) => pin.endpoint)) };
}

export function pinSide(node: CanvasNode, group: BusGroup, pin: PinPort) {
  if (node.kind === 'top_inputs') return 'right';
  if (node.kind === 'top_outputs') return 'left';
  if (pin.direction === 'INOUT') {
    return group.id === '::misc' ? node.busGroups.find((item) => item.id === pin.endpoint)?.side ?? group.side : group.side;
  }
  return pin.direction === 'OUTPUT' ? 'right' : 'left';
}

export function pinStub(pin: PinPort) {
  if (pin.tieOff) return 'tie';
  if (pin.direction === 'OUTPUT' && pin.isFloating) return 'float';
  return undefined;
}

export function ipSummaryGeometry(node: CanvasNode, open: OpenGroups) {
  const visible = hasPinFilter(node) ? pinWindow(node, open).visible : undefined;
  const stubs = { left: [] as { group: BusGroup; pin: PinPort }[], right: [] as { group: BusGroup; pin: PinPort }[] };
  const stubClearance = { left: 0, right: 0 };
  for (const group of node.busGroups) {
    if (!isIndividualGroup(group) && !open.has(groupKey(node, group))) continue;
    for (const pin of group.pins) {
      const stub = pinStub(pin);
      if (!stub || (visible && !visible.has(pin.endpoint))) continue;
      const side = pinSide(node, group, pin);
      stubs[side].push({ group, pin });
      stubClearance[side] = Math.max(stubClearance[side], PORT_STUB_LENGTH + PORT_STUB_WIDTH[stub]);
    }
  }
  const headerHeight = Math.max(LOD_HEADER_HEIGHT, 18 * (1 + Math.max(stubs.left.length, stubs.right.length)));
  return { stubs, width: CARD_WIDTH, height: headerHeight + CARD_BOTTOM, headerHeight, stubClearance };
}

export function sockets(node: CanvasNode, group: BusGroup) {
  const ports = [{ id: group.id, side: group.side, endpoint: group.id }];
  const otherSide = group.side === 'left' ? 'right' : 'left';
  const opposite = (group as BusGroup & { oppositeId?: string }).oppositeId;
  if (group.pins.some((pin) => pinSide(node, group, pin) === otherSide)) {
    ports.push({ id: opposite ?? `${group.id}::opposite`, side: otherSide, endpoint: opposite ?? group.id });
  }
  return ports;
}

export function nodeGeometry(node: CanvasNode, open: OpenGroups) {
  const ports: { id: string; side: BusGroup['side']; y: number }[] = [];
  const stubClearance = { left: 0, right: 0 };
  if (node.kind === 'concat') {
    return { ...CONCAT_SIZE, stubClearance, ports: [
      { id: 'in', side: 'left' as const, y: CONCAT_SIZE.height / 2 },
      { id: 'out', side: 'right' as const, y: CONCAT_SIZE.height / 2 },
    ] };
  }
  const isIp = node.kind === 'ip';
  let y = isIp ? HEADER_HEIGHT : BOUNDARY_HEADER_HEIGHT;
  const filtered = hasPinFilter(node) ? pinWindow(node, open).visible : undefined;
  if (filtered) y += PIN_FILTER_HEIGHT;
  const hidden: [BusGroup, PinPort][] = [];
  const addPin = (group: BusGroup, pin: PinPort) => {
    const side = pinSide(node, group, pin);
    ports.push({ id: pin.endpoint, side, y: y + PIN_HEIGHT / 2 });
    const stub = isIp && pinStub(pin);
    if (stub) stubClearance[side] = Math.max(stubClearance[side], PORT_STUB_LENGTH + PORT_STUB_WIDTH[stub]);
    y += PIN_HEIGHT;
  };
  for (const group of layoutGroups(node)) {
    if (isIndividualGroup(group)) {
      const [pin] = group.pins;
      if (!filtered || filtered.has(pin.endpoint)) addPin(group, pin);
      else hidden.push([group, pin]);
      continue;
    }
    const expanded = open.has(groupKey(node, group));
    if (!group.overflow) {
      ports.push(...sockets(node, group).map((socket) => ({ ...socket, y: y + GROUP_HEIGHT / 2 })));
    } else if (!expanded) {
      // Collapsed overflow pins share a row while retaining their individual wire IDs.
      ports.push(...group.pins.map((pin) => ({ id: pin.endpoint, side: pinSide(node, group, pin), y: y + GROUP_HEIGHT / 2 })));
    }
    if (expanded && filtered) for (const pin of group.pins) {
      if (!filtered.has(pin.endpoint)) ports.push({ id: pin.endpoint, side: pinSide(node, group, pin), y: y + GROUP_HEIGHT / 2 });
    }
    y += GROUP_HEIGHT;
    if (!expanded) continue;
    for (const pin of group.pins) if (!filtered || filtered.has(pin.endpoint)) addPin(group, pin);
  }
  if (hidden.length) {
    for (const [group, pin] of hidden) ports.push({ id: pin.endpoint, side: pinSide(node, group, pin), y: y + GROUP_HEIGHT / 2 });
    y += GROUP_HEIGHT;
  }
  return { width: isIp ? CARD_WIDTH : BOUNDARY_WIDTH, height: y + CARD_BOTTOM, ports, stubClearance };
}

function resolveHandle(node: CanvasNode, handle: string, endpoint: string, open: OpenGroups, bundled: boolean) {
  const group = node.busGroups.find((candidate) =>
    sockets(node, candidate).some((socket) => socket.id === handle) ||
      candidate.pins.some((pin) => pin.endpoint === endpoint || pin.endpoint === handle),
  );
  if (!group) return handle;
  if (isIndividualGroup(group)) return group.pins[0].endpoint;
  const pin = group.pins.find((candidate) => candidate.endpoint === endpoint || candidate.endpoint === handle);
  if (pin && !bundled && open.has(groupKey(node, group))) return pin.endpoint;
  const side = pin ? pinSide(node, group, pin) : group.side;
  return sockets(node, group).find((socket) => socket.side === side)?.id ?? group.id;
}

export function visibleEdges<Edge extends CanvasEdge>(nodes: CanvasNode[], edges: Edge[], open: OpenGroups): (Edge & { protocol: string })[] {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return edges.flatMap((edge) => {
    const source = byId.get(edge.sourceNode);
    const target = byId.get(edge.targetNode);
    if (!source || !target) return [];
    const sourceGroup = source.busGroups.find((group) => group.pins.some((pin) => pin.endpoint === edge.sourceEndpoint));
    const targetGroup = target.busGroups.find((group) => group.pins.some((pin) => pin.endpoint === edge.targetEndpoint));
    const protocol = sourceGroup?.protocol || targetGroup?.protocol || 'BUS';
    return [{
      ...edge,
      protocol,
      label: edge.isBus ? `${protocol.toUpperCase().split(/[_:]/)[0]} · ${edge.busCount}` : edge.label,
      sourceHandle: resolveHandle(source, edge.sourceHandle, edge.sourceEndpoint, open, edge.isBus),
      targetHandle: resolveHandle(target, edge.targetHandle, edge.targetEndpoint, open, edge.isBus),
    }];
  });
}
