import type { CanvasEdge, CanvasNode, CanvasRegion } from '../types';
import { CARD_WIDTH, ipSummaryGeometry, nodeGeometry, type OpenGroups, type Point } from './geometry';

const frameInset = 18;
const headerHeight = 44;
export const REGION_SUMMARY_HEIGHT = 80;
const summaryWidth = 286;

export const regionNodeId = (id: string) => `::region:${encodeURIComponent(id)}`;

export type RegionSocket = { id: string; side: 'left' | 'right'; label: string };

export function canvasRegions(regions: CanvasRegion[] | undefined, nodes: CanvasNode[]) {
  const ipNodes = nodes.filter(({ kind }) => kind === 'ip');
  const pending = new Map(ipNodes.map((node) => [node.id, node]));
  const groups = new Map<string, CanvasRegion>();
  for (const region of regions ?? []) {
    const nodeIds = region.nodeIds.filter((id) => pending.delete(id));
    groups.set(region.id, { ...region, nodeIds });
  }
  for (const [id, node] of pending) {
    if (!node.regionId) continue;
    const region = groups.get(node.regionId);
    if (region) region.nodeIds.push(id);
    else if (regions === undefined) groups.set(node.regionId, { id: node.regionId, label: node.regionId, nodeIds: [id] });
  }
  return [...groups.values()].filter(({ nodeIds }) => nodeIds.length);
}

export function projectRegions<Edge extends CanvasEdge>(regions: CanvasRegion[], collapsed: ReadonlySet<string>, edges: Edge[]) {
  const hidden = new Map<string, string>();
  for (const { id, nodeIds } of regions) {
    if (collapsed.has(id)) for (const nodeId of nodeIds) hidden.set(nodeId, id);
  }
  const sockets = new Map<string, Map<string, RegionSocket>>();
  const redirect = (regionId: string, nodeId: string, handle: string, side: RegionSocket['side'], label: string) => {
    const id = [side, encodeURIComponent(nodeId), encodeURIComponent(handle)].join(':');
    let ports = sockets.get(regionId);
    if (!ports) sockets.set(regionId, ports = new Map());
    if (!ports.has(id)) ports.set(id, { id, side, label });
    return id;
  };
  const wires = edges.flatMap((edge) => {
    const source = hidden.get(edge.sourceNode);
    const target = hidden.get(edge.targetNode);
    if (source === undefined && target === undefined) return [edge];
    if (source === target) return [];
    return [{ ...edge,
      ...(source !== undefined && { sourceNode: regionNodeId(source),
        sourceHandle: redirect(source, edge.sourceNode, edge.sourceHandle, 'right', edge.sourceEndpoint) }),
      ...(target !== undefined && { targetNode: regionNodeId(target),
        targetHandle: redirect(target, edge.targetNode, edge.targetHandle, 'left', edge.targetEndpoint) }),
    }];
  });
  return { hidden, sockets, wires };
}

export function regionBounds(cards: CanvasNode[], positionFor: (id: string) => Point | undefined,
  open: OpenGroups, lod: boolean, collapsed: boolean) {
  const bounds = cards.flatMap((node) => {
    const point = positionFor(node.id);
    if (!point) return [];
    const geometry = lod ? ipSummaryGeometry(node, open) : nodeGeometry(node, open);
    return [{ left: point.x - geometry.stubClearance.left, top: point.y,
      right: point.x + geometry.width + geometry.stubClearance.right, bottom: point.y + geometry.height }];
  });
  if (!bounds.length) return;
  const x = Math.min(...bounds.map(({ left }) => left)) - frameInset;
  const y = Math.min(...bounds.map(({ top }) => top)) - headerHeight;
  return { x, y, width: collapsed ? summaryWidth : Math.max(CARD_WIDTH,
    Math.max(...bounds.map(({ right }) => right)) - x + frameInset),
  height: collapsed ? REGION_SUMMARY_HEIGHT : Math.max(...bounds.map(({ bottom }) => bottom)) - y + frameInset };
}
