import { describe, expect, it } from 'vitest';
import { acceptanceEdges, acceptanceState } from '../preview/fixture';
import { layoutCanvas } from './elkLayout';
import { BOUNDARY_HEADER_HEIGHT, groupKey, HEADER_HEIGHT, nodeGeometry, PORT_STUB_LENGTH, PORT_STUB_WIDTH, visibleEdges } from './geometry';

const { state } = acceptanceState(acceptanceEdges(), true);
const open = new Set<string>();
const edges = visibleEdges(state.nodes, state.edges, open);

describe('ELK canvas layout', () => {
  it('routes orthogonally outside card titles and reserves the outer layers for Top Ports', async () => {
    const { positions, routes } = await layoutCanvas(state.nodes, edges);
    const xs = Object.values(positions).map(({ x }) => x);
    expect(positions.top_inputs.x).toBe(Math.min(...xs));
    expect(positions.top_outputs.x).toBe(Math.max(...xs));
    expect(Object.keys(routes)).toHaveLength(edges.length);
    for (const path of Object.values(routes)) {
      for (const [index, point] of path.entries()) {
        if (!index) continue;
        const previous = path[index - 1];
        expect(point.x === previous.x || point.y === previous.y).toBe(true);
        for (const node of state.nodes) {
          const { x, y } = positions[node.id];
          const { width } = nodeGeometry(node, open);
          const headerHeight = node.kind === 'ip' ? HEADER_HEIGHT : BOUNDARY_HEADER_HEIGHT;
          const horizontal = point.y > y && point.y < y + headerHeight &&
            Math.min(point.x, previous.x) < x + width && Math.max(point.x, previous.x) > x;
          const vertical = point.x > x && point.x < x + width &&
            Math.min(point.y, previous.y) < y + headerHeight && Math.max(point.y, previous.y) > y;
          expect(point.y === previous.y ? horizontal : vertical).toBe(false);
        }
      }
    }
  });

  it('uses deterministic non-overlapping positions if ELK throws', async () => {
    const failure = { layout: async () => { throw new Error('ELK unavailable'); } };
    const first = await layoutCanvas(state.nodes, edges, open, failure);
    expect(first).toEqual(await layoutCanvas(state.nodes, edges, open, failure));
    expect(Object.keys(first.positions)).toHaveLength(state.nodes.length);
    expect(first.positions.top_inputs.x).toBeLessThan(first.positions.u_apb.x);
    expect(first.positions.u_apb.x).toBeLessThan(first.positions.top_outputs.x);
    expect(first.routes).toEqual({});
  });

  it('reserves room for visible stubs and keeps routes anchored to the physical sockets', async () => {
    const card = state.nodes.find(({ id }) => id === 'u_fifo')!;
    const group = card.busGroups.find(({ label }) => label === 'FIFO_IF')!;
    const expanded = new Set([groupKey(card, group)]);
    expect(nodeGeometry(card, open).stubClearance).toEqual({ left: 0, right: 0 });
    expect(nodeGeometry(card, expanded).stubClearance).toEqual({
      left: PORT_STUB_LENGTH + PORT_STUB_WIDTH.tie,
      right: PORT_STUB_LENGTH + PORT_STUB_WIDTH.float,
    });

    const expandedEdges = visibleEdges(state.nodes, state.edges, expanded);
    const { positions, routes } = await layoutCanvas(state.nodes, expandedEdges, expanded);
    const socket = (id: string, handle: string) => {
      const node = state.nodes.find((item) => item.id === id)!;
      const { width, ports } = nodeGeometry(node, expanded);
      const port = ports.find((item) => item.id === handle)!;
      return { x: positions[id].x + (port.side === 'right' ? width : 0), y: positions[id].y + port.y };
    };
    for (const edge of expandedEdges) {
      const path = routes[edge.id];
      expect(path[0]).toEqual(socket(edge.sourceNode, edge.sourceHandle));
      expect(path.at(-1)).toEqual(socket(edge.targetNode, edge.targetHandle));
    }
  });
});
