import { describe, expect, it } from 'vitest';
import { acceptanceEdges, acceptanceState } from '../preview/fixture';
import { layoutCanvas, rerouteMovedNodes } from './elkLayout';
import { BOUNDARY_HEADER_HEIGHT, groupKey, HEADER_HEIGHT, NODE_GAP, nodeGeometry, PORT_STUB_LENGTH, PORT_STUB_WIDTH, visibleEdges } from './geometry';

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

  it('places unsaved cards clear of saved card positions and refreshes routes attached to the moved cards', async () => {
    const wire = edges.find((edge) => edge.sourceNode === 'u_clk_gen' && edge.targetNode === 'u_rst_ctrl')!;
    const nodes = state.nodes.filter((node) => node.id === wire.sourceNode || node.id === wire.targetNode);
    const driver = nodes.find((node) => node.id === wire.sourceNode)!;
    const baseline = await layoutCanvas(nodes, [wire], open);
    const saved = { [driver.id]: baseline.positions[wire.targetNode] };
    const combined = await layoutCanvas(nodes, [wire], open, undefined, saved);
    expect(combined.positions[driver.id]).toEqual(saved[driver.id]);
    expect(combined.positions[wire.targetNode].y).toBeGreaterThanOrEqual(
      saved[driver.id].y + nodeGeometry(driver, open).height + NODE_GAP,
    );
    expect(baseline.routes[wire.id]).toBeDefined();
    expect(combined.routes[wire.id]).toBeUndefined();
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

  it('reroutes only incident wires after a drag and keeps all other node and route references', async () => {
    const baseline = await layoutCanvas(state.nodes, edges);
    const moved = 'u_fifo';
    const point = { x: baseline.positions[moved].x + 120, y: baseline.positions[moved].y + 64 };
    const result = rerouteMovedNodes(baseline, state.nodes, edges, open, { [moved]: point });
    expect(result.positions[moved]).toEqual(point);
    expect(Object.keys(result.routes)).toEqual(Object.keys(baseline.routes));
    for (const node of state.nodes.filter(({ id }) => id !== moved)) expect(result.positions[node.id]).toBe(baseline.positions[node.id]);
    for (const edge of edges) {
      const route = result.routes[edge.id];
      if (edge.sourceNode !== moved && edge.targetNode !== moved) {
        expect(route).toBe(baseline.routes[edge.id]);
        continue;
      }
      expect(route).not.toEqual(baseline.routes[edge.id]);
      const socket = (id: string, handle: string) => {
        const card = state.nodes.find((node) => node.id === id)!;
        const { width, ports } = nodeGeometry(card, open);
        const port = ports.find((candidate) => candidate.id === handle)!;
        return { x: result.positions[id].x + (port.side === 'right' ? width : 0), y: result.positions[id].y + port.y };
      };
      expect(route[0]).toEqual(socket(edge.sourceNode, edge.sourceHandle));
      expect(route.at(-1)).toEqual(socket(edge.targetNode, edge.targetHandle));
      expect(route.slice(1).every((next, index) => next.x === route[index].x || next.y === route[index].y)).toBe(true);
    }
    expect(rerouteMovedNodes(result, state.nodes, edges, open, { [moved]: point })).toBe(result);
  });
});
