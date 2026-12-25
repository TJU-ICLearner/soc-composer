import { describe, expect, it } from 'vitest';
import { acceptanceEdges, acceptanceState } from '../preview/fixture';
import { layoutCanvas } from './elkLayout';
import { BOUNDARY_HEADER_HEIGHT, HEADER_HEIGHT, nodeGeometry, visibleEdges } from './geometry';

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
});
