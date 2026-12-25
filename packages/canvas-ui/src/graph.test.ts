import { expect, it } from 'vitest';
import { connectionEndpoints, presentationState } from './graph';
import { nodeGeometry } from './layout/geometry';
import { acceptanceEdges, acceptanceState } from './preview/fixture';
import type { CanvasState } from './types';

it('presents a split backend bus in one row while preserving both host handles', () => {
  const { state } = acceptanceState(acceptanceEdges(), true);
  const ip = state.nodes.find((node) => node.id === 'u_apb')!;
  const clock = ip.busGroups[0];
  const apb = ip.busGroups[1];
  const left = 'u_apb::bus:apb';
  const right = `${left}:out`;
  ip.busGroups = [clock, { ...apb, id: left, label: 'APB', count: 3, pins: apb.pins.slice(0, 3) },
    { ...apb, id: right, label: 'APB', side: 'right', count: 2, pins: apb.pins.slice(3) }];
  const output = state.nodes.find((node) => node.kind === 'top_outputs')!;
  (output as { kind: string }).kind = 'top_output';
  const shown: CanvasState = presentationState(state);
  const card = shown.nodes.find((node) => node.id === ip.id)!;
  expect(card.busGroups.map((group) => [group.label, group.count])).toEqual([['CLK/RST', 2], ['APB_S', 5]]);
  const ports = nodeGeometry(card, new Set()).ports;
  expect(ports.find((port) => port.id === left)?.y).toBe(ports.find((port) => port.id === right)?.y);
  expect(shown.nodes.find((node) => node.id === output.id)?.kind).toBe('top_outputs');
  expect(connectionEndpoints(shown.nodes, {
    source: ip.id, sourceHandle: right, target: output.id, targetHandle: output.busGroups[0].id,
  })).toEqual({ source: right, target: output.busGroups[0].id, isBus: true });
});
