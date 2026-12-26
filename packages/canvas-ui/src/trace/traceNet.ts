import type { DisplayEdge } from '../graph';
import { structuredMembers } from '../graph';
import type { CanvasEdge, CanvasNode } from '../types';

export interface TraceResult {
  nodeIds: Set<string>;
  edgeIds: Set<string>;
  endpoints: Set<string>;
}

interface Connection {
  edge: CanvasEdge;
  source: string;
  target: string;
  netId?: string;
}

function edgeConnections(edge: DisplayEdge): Connection[] {
  const primary = { edge, source: edge.sourceEndpoint, target: edge.targetEndpoint,
    netId: edge.originId && !structuredMembers(edge).length ? undefined : edge.netId || undefined };
  if (!edge.isBus) return [primary];
  const structured = structuredMembers(edge);
  if (structured.length) return structured.map(({ sourceEndpoint: source, targetEndpoint: target, netId }) =>
    ({ edge, source, target, netId }));

  // Bundles are visual groups. Their net ID belongs to the primary connection only.
  const members = edge.signals.flatMap((signal) => {
    const [source, target, rest] = signal.split(/\s*->\s*/).map((endpoint) => endpoint.trim());
    if (!source || !target || rest !== undefined) return [];
    if (source === primary.source && target === primary.target) return [];
    return [{ edge, source, target }];
  });
  return [primary, ...members];
}

function append<K, V>(map: Map<K, V[]>, key: K, value: V) {
  const values = map.get(key);
  if (values) values.push(value);
  else map.set(key, [value]);
}

function trace(nodes: CanvasNode[], edges: CanvasEdge[], start: { endpoint: string } | { edgeId: string }): TraceResult {
  const result: TraceResult = { nodeIds: new Set(), edgeIds: new Set(), endpoints: new Set() };
  const owners = new Map<string, string>();
  for (const node of nodes) {
    for (const group of node.busGroups) {
      for (const pin of group.pins) owners.set(pin.endpoint, node.id);
    }
  }
  const byEndpoint = new Map<string, Connection[]>();
  const byNet = new Map<string, Connection[]>();
  const byHandle = new Map<string, Connection[]>();
  const pending: Connection[] = [];
  for (const edge of edges) {
    for (const connection of edgeConnections(edge)) {
      const { source, target, netId } = connection;
      for (const [endpoint, nodeId] of [[source, edge.sourceNode], [target, edge.targetNode]]) {
        if (!endpoint) continue;
        if (!owners.has(endpoint)) owners.set(endpoint, nodeId);
        append(byEndpoint, endpoint, connection);
      }
      if (netId) append(byNet, netId, connection);
      if (edge.isBus) {
        if (edge.sourceHandle && edge.sourceHandle !== edge.sourceEndpoint) append(byHandle, edge.sourceHandle, connection);
        if (edge.targetHandle && edge.targetHandle !== edge.targetEndpoint) append(byHandle, edge.targetHandle, connection);
      }
      if ('edgeId' in start && edge.id === start.edgeId) pending.push(connection);
    }
  }

  function visitEndpoint(endpoint: string) {
    if (!endpoint || result.endpoints.has(endpoint)) return;
    result.endpoints.add(endpoint);
    const owner = owners.get(endpoint);
    if (owner !== undefined) result.nodeIds.add(owner);
    for (const connection of byEndpoint.get(endpoint) ?? []) pending.push(connection);
  }

  if ('endpoint' in start) {
    if (owners.has(start.endpoint)) visitEndpoint(start.endpoint);
    else for (const connection of byHandle.get(start.endpoint) ?? []) pending.push(connection);
  }

  const visited = new Set<Connection>();
  const visitedNets = new Set<string>();
  for (let index = 0; index < pending.length; index++) {
    const connection = pending[index];
    if (visited.has(connection)) continue;
    visited.add(connection);
    const { edge, source, target, netId } = connection;
    result.edgeIds.add(edge.id);
    result.nodeIds.add(edge.sourceNode);
    result.nodeIds.add(edge.targetNode);
    visitEndpoint(source);
    visitEndpoint(target);
    if (netId && !visitedNets.has(netId)) {
      visitedNets.add(netId);
      for (const member of byNet.get(netId) ?? []) pending.push(member);
    }
  }
  return result;
}

export function traceFromEndpoint(nodes: CanvasNode[], edges: CanvasEdge[], endpoint: string): TraceResult {
  return trace(nodes, edges, { endpoint });
}

export function traceFromEdge(nodes: CanvasNode[], edges: CanvasEdge[], edgeId: string): TraceResult {
  return trace(nodes, edges, { edgeId });
}
