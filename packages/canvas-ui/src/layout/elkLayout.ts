import ELK from 'elkjs/lib/elk.bundled.js';
import type { ElkNode } from 'elkjs/lib/elk-api';
import type { CanvasEdge, CanvasNode } from '../types';
import { CARD_WIDTH, LAYER_GAP, NODE_GAP, nodeGeometry, type OpenGroups, type Point } from './geometry';

export interface CanvasLayout {
  positions: Record<string, Point>;
  routes: Record<string, Point[]>;
}

const anchor = (nodeId: string, handle: string) => JSON.stringify([nodeId, handle]);

const fixedLayer = (node: CanvasNode) => {
  if (node.kind === 'top_inputs') return 'FIRST';
  if (node.kind === 'top_outputs') return 'LAST';
  return undefined;
};

function fallbackLayout(nodes: CanvasNode[], open: OpenGroups): CanvasLayout {
  const first = nodes.filter((node) => node.kind === 'top_inputs');
  const middle = nodes.filter((node) => node.kind === 'ip' || node.kind === 'top_inouts');
  const last = nodes.filter((node) => node.kind === 'top_outputs');
  const columns = [first];
  for (let offset = 0; offset < middle.length; offset += 3) columns.push(middle.slice(offset, offset + 3));
  columns.push(last);
  const positions: Record<string, Point> = Object.create(null);
  columns.filter((column) => column.length).forEach((column, index) => {
    let y = 0;
    for (const node of column) {
      positions[node.id] = { x: index * (CARD_WIDTH + LAYER_GAP), y };
      y += nodeGeometry(node, open).height + NODE_GAP;
    }
  });
  return { positions, routes: {} };
}

const elk = new ELK();

export async function layoutCanvas(
  nodes: CanvasNode[],
  edges: CanvasEdge[],
  open: OpenGroups = new Set(),
  engine: Pick<typeof elk, 'layout'> = elk,
): Promise<CanvasLayout> {
  try {
    const portIds = new Set<string>();
    const children = nodes.map((node): ElkNode => {
      const geometry = nodeGeometry(node, open);
      const layer = fixedLayer(node);
      return {
        id: node.id,
        width: geometry.width,
        height: geometry.height,
        layoutOptions: {
          'elk.portConstraints': 'FIXED_POS',
          ...(layer ? { 'elk.layered.layering.layerConstraint': layer } : {}),
        },
        ports: geometry.ports.map((port) => {
          const id = anchor(node.id, port.id);
          portIds.add(id);
          return {
            id, width: 0, height: 0, x: port.side === 'left' ? 0 : geometry.width, y: port.y,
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
        return portIds.has(source) && portIds.has(target)
          ? [{ id: edge.id, sources: [source], targets: [target] }]
          : [];
      }),
    };
    const graph = await engine.layout(input);
    const positions = Object.fromEntries(graph.children?.map((node) => [node.id, { x: node.x ?? 0, y: node.y ?? 0 }]) ?? []);
    const routes = Object.fromEntries(graph.edges?.flatMap((edge) => {
      const section = edge.sections?.[0];
      return section ? [[edge.id, [section.startPoint, ...(section.bendPoints ?? []), section.endPoint]]] : [];
    }) ?? []);
    return { positions, routes };
  } catch {
    return fallbackLayout(nodes, open);
  }
}
