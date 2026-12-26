import ELK from 'elkjs/lib/elk.bundled.js';
import type { ElkNode } from 'elkjs/lib/elk-api';
import type { CanvasEdge, CanvasNode } from '../types';
import { CARD_WIDTH, LAYER_GAP, NODE_GAP, nodeGeometry, type OpenGroups, type Point } from './geometry';

export interface CanvasLayout {
  positions: Record<string, Point>;
  routes: Record<string, Point[]>;
}

type RouteBox = { left: number; right: number; top: number; bottom: number };
type RouteNode = { position: Point; geometry: ReturnType<typeof nodeGeometry>; box: RouteBox };

function socketPosition(node: RouteNode, handle: string) {
  const port = node.geometry.ports.find(({ id }) => id === handle);
  if (!port) return;
  const { side, y } = port;
  const point = { x: node.position.x + (side === 'right' ? node.geometry.width : 0), y: node.position.y + y };
  const offset = node.geometry.stubClearance[side] + 22;
  return { point, end: { x: point.x + (side === 'right' ? offset : -offset), y: point.y }, side };
}

function crossesBox(a: Point, b: Point, box: RouteBox) {
  return a.x === b.x
    ? box.left < a.x && a.x < box.right && Math.min(a.y, b.y) < box.bottom && Math.max(a.y, b.y) > box.top
    : box.top < a.y && a.y < box.bottom && Math.min(a.x, b.x) < box.right && Math.max(a.x, b.x) > box.left;
}

/** Recompute the incident routes against the existing layout and keep all other coordinates and paths. */
export function rerouteMovedNodes(layout: CanvasLayout, nodes: CanvasNode[], edges: CanvasEdge[], open: OpenGroups,
  changes: CanvasLayout['positions']): CanvasLayout {
  const updates = new Map(Object.entries(changes).filter(([id, { x, y }]) => Number.isFinite(x) && Number.isFinite(y) &&
    (layout.positions[id]?.x !== x || layout.positions[id]?.y !== y)));
  if (!updates.size) return layout;
  const positions = { ...layout.positions, ...Object.fromEntries(updates) };
  const routes = { ...layout.routes };
  const boxes = new Map(nodes.flatMap((node) => {
    const position = positions[node.id];
    if (!position) return [];
    const geometry = nodeGeometry(node, open);
    const box = { left: position.x - geometry.stubClearance.left - 8,
      right: position.x + geometry.width + geometry.stubClearance.right + 8,
      top: position.y - 8, bottom: position.y + geometry.height + 8 };
    return [[node.id, { position, geometry, box }] as const];
  }));
  const obstacles = Array.from(boxes.values(), ({ box }) => box);
  for (const edge of edges) {
    if (!updates.has(edge.sourceNode) && !updates.has(edge.targetNode)) continue;
    const from = boxes.get(edge.sourceNode);
    const to = boxes.get(edge.targetNode);
    const source = from && socketPosition(from, edge.sourceHandle);
    const target = to && socketPosition(to, edge.targetHandle);
    if (!source || !target) { delete routes[edge.id]; continue; }
    const a = source.end;
    const b = target.end;
    const middleX = (a.x + b.x) / 2;
    const candidates = [];
    if ((source.side === 'right' ? a.x <= middleX : a.x >= middleX) &&
      (target.side === 'left' ? b.x >= middleX : b.x <= middleX)) {
      candidates.push([a, { x: middleX, y: a.y }, { x: middleX, y: b.y }, b]);
    }
    const nearby = obstacles.filter(({ left, right }) => left < Math.max(a.x, b.x) && right > Math.min(a.x, b.x));
    for (const y of [(a.y + b.y) / 2,
      Math.min(a.y, b.y, ...nearby.map(({ top }) => top)) - 12,
      Math.max(a.y, b.y, ...nearby.map(({ bottom }) => bottom)) + 12]) {
      candidates.push([a, { x: a.x, y }, { x: b.x, y }, b]);
    }
    const best = candidates.map((path) => {
      let intersections = 0;
      let length = 0;
      for (let index = 1; index < path.length; index++) {
        const previous = path[index - 1];
        const point = path[index];
        length += Math.abs(point.x - previous.x) + Math.abs(point.y - previous.y);
        intersections += obstacles.filter((box) => crossesBox(previous, point, box)).length;
      }
      return { path, intersections, length };
    }).sort((left, right) => left.intersections - right.intersections || left.length - right.length)[0];
    routes[edge.id] = [source.point, ...best.path, target.point].filter((point, index, path) =>
      index === 0 || point.x !== path[index - 1].x || point.y !== path[index - 1].y);
  }
  return { positions, routes };
}

const anchor = (nodeId: string, handle: string) => JSON.stringify([nodeId, handle]);

const fixedLayer = (node: CanvasNode) => {
  if (node.kind === 'top_inputs') return 'FIRST';
  if (node.kind === 'top_outputs') return 'LAST';
  return undefined;
};

function fallbackLayout(nodes: CanvasNode[], open: OpenGroups): CanvasLayout {
  const first = nodes.filter((node) => node.kind === 'top_inputs');
  const middle = nodes.filter((node) => node.kind === 'ip' || node.kind === 'top_inouts' || node.kind === 'concat');
  const last = nodes.filter((node) => node.kind === 'top_outputs');
  const columns = [first];
  for (let offset = 0; offset < middle.length; offset += 3) columns.push(middle.slice(offset, offset + 3));
  columns.push(last);
  const positions: Record<string, Point> = Object.create(null);
  let x = 0;
  for (const column of columns.filter((items) => items.length)) {
    const entries = column.map((node) => ({ node, geometry: nodeGeometry(node, open) }));
    const left = Math.max(...entries.map(({ geometry }) => geometry.stubClearance.left));
    const right = Math.max(...entries.map(({ geometry }) => geometry.stubClearance.right));
    let y = 0;
    for (const { node, geometry } of entries) {
      positions[node.id] = { x: x + left, y };
      y += geometry.height + NODE_GAP;
    }
    x += left + CARD_WIDTH + right + LAYER_GAP;
  }
  return { positions, routes: {} };
}

const elk = new ELK();

function preservePositions(layout: CanvasLayout, nodes: CanvasNode[], edges: CanvasEdge[], open: OpenGroups,
  saved: CanvasLayout['positions']): CanvasLayout {
  const fixed = nodes.filter(({ id }) => Number.isFinite(saved[id]?.x) && Number.isFinite(saved[id]?.y));
  if (!fixed.length) return layout;
  const positions = { ...layout.positions };
  const moved = new Set<string>();
  const boxes: { left: number; right: number; top: number; bottom: number }[] = [];
  const fixedIds = new Set(fixed.map(({ id }) => id));
  for (const node of [...fixed, ...nodes.filter(({ id }) => !fixedIds.has(id))]) {
    const original = layout.positions[node.id];
    const point = fixedIds.has(node.id) ? saved[node.id] : original;
    if (!point) continue;
    const { width, height, stubClearance } = nodeGeometry(node, open);
    const left = point.x - stubClearance.left;
    const right = point.x + width + stubClearance.right;
    let y = point.y;
    if (!fixedIds.has(node.id)) {
      const neighbors = boxes.filter((box) => left < box.right + NODE_GAP && right + NODE_GAP > box.left)
        .sort((a, b) => a.top - b.top);
      for (const box of neighbors) {
        if (y < box.bottom + NODE_GAP && y + height + NODE_GAP > box.top) y = box.bottom + NODE_GAP;
      }
    }
    boxes.push({ left, right, top: y, bottom: y + height });
    positions[node.id] = { x: point.x, y };
    if (original?.x !== point.x || original?.y !== y) moved.add(node.id);
  }
  const routes = { ...layout.routes };
  for (const edge of edges) {
    if (moved.has(edge.sourceNode) || moved.has(edge.targetNode)) delete routes[edge.id];
  }
  return { positions, routes };
}

export async function layoutCanvas(
  nodes: CanvasNode[],
  edges: CanvasEdge[],
  open: OpenGroups = new Set(),
  engine: Pick<typeof elk, 'layout'> = elk,
  saved: CanvasLayout['positions'] = {},
): Promise<CanvasLayout> {
  try {
    const portInsets = new Map<string, number>();
    const nodeInsets = new Map<string, number>();
    const children = nodes.map((node): ElkNode => {
      const geometry = nodeGeometry(node, open);
      const { left, right } = geometry.stubClearance;
      // Route around the stub envelope and project the rendered sockets back to the card edge.
      const width = left + geometry.width + right;
      nodeInsets.set(node.id, left);
      const layer = fixedLayer(node);
      return {
        id: node.id,
        width,
        height: geometry.height,
        layoutOptions: {
          'elk.portConstraints': 'FIXED_POS',
          ...(layer ? { 'elk.layered.layering.layerConstraint': layer } : {}),
        },
        ports: geometry.ports.map((port) => {
          const id = anchor(node.id, port.id);
          portInsets.set(id, port.side === 'left' ? left : -right);
          return {
            id, width: 0, height: 0, x: port.side === 'left' ? 0 : width, y: port.y,
            layoutOptions: { 'elk.port.side': port.side === 'left' ? 'WEST' : 'EAST' },
          };
        }),
      };
    });
    const input: ElkNode = {
      id: 'canvas',
      layoutOptions: {
        'elk.algorithm': 'layered',
        'elk.direction': 'RIGHT',
        'elk.edgeRouting': 'ORTHOGONAL',
        'elk.spacing.nodeNode': String(NODE_GAP),
        'elk.spacing.edgeEdge': '22',
        'elk.spacing.edgeNode': '26',
        'elk.layered.spacing.nodeNodeBetweenLayers': String(LAYER_GAP),
        'elk.layered.spacing.edgeNodeBetweenLayers': '34',
        'elk.layered.spacing.edgeEdgeBetweenLayers': '24',
        'elk.layered.mergeEdges': 'true',
      },
      children,
      edges: edges.flatMap((edge) => {
        const source = anchor(edge.sourceNode, edge.sourceHandle);
        const target = anchor(edge.targetNode, edge.targetHandle);
        return portInsets.has(source) && portInsets.has(target)
          ? [{ id: edge.id, sources: [source], targets: [target] }]
          : [];
      }),
    };
    const graph = await engine.layout(input);
    const positions = Object.fromEntries(graph.children?.map((node) => [node.id, {
      x: (node.x ?? 0) + (nodeInsets.get(node.id) ?? 0), y: node.y ?? 0,
    }]) ?? []);
    const routes = Object.fromEntries(graph.edges?.flatMap((edge) => {
      const section = edge.sections?.[0];
      if (!section) return [];
      const { startPoint, endPoint, bendPoints = [] } = section;
      const path = [startPoint, ...bendPoints, endPoint];
      const startInset = portInsets.get(edge.sources[0]) ?? 0;
      const endInset = portInsets.get(edge.targets[0]) ?? 0;
      if (startInset) {
        const socket = { x: startPoint.x + startInset, y: startPoint.y };
        if (path[1].y === socket.y) path[0] = socket;
        else path.unshift(socket);
      }
      if (endInset) {
        const socket = { x: endPoint.x + endInset, y: endPoint.y };
        if (path[path.length - 2].y === socket.y) path[path.length - 1] = socket;
        else path.push(socket);
      }
      return [[edge.id, path]];
    }) ?? []);
    return preservePositions({ positions, routes }, nodes, edges, open, saved);
  } catch {
    return preservePositions(fallbackLayout(nodes, open), nodes, edges, open, saved);
  }
}
