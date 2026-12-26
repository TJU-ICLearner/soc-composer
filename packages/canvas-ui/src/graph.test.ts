import { expect, it } from 'vitest';
import { classifyEdges, concatGraph, connectionEndpoints, expandBundles, inferSignalKind, presentationState } from './graph';
import { nodeGeometry, visibleEdges } from './layout/geometry';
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

it('preserves explicit types and classifies legacy fixtures, including a folded clock/reset group', () => {
  const { state } = acceptanceState(acceptanceEdges(), false);
  const [clock, reset] = state.edges;
  expect(inferSignalKind({ ...clock, signalKind: 'signal' }, 'CLOCK')).toBe('signal');
  expect(inferSignalKind(reset, 'clk_rst')).toBe('reset');
  const legacyBundle = { ...clock, isBus: true, busCount: 2,
    signals: [...clock.signals, ...reset.signals], connIds: [...clock.connIds, ...reset.connIds] };
  const open = new Set<string>();
  const expanded = expandBundles(state, [legacyBundle], open);
  expect(expanded.map((edge) => edge.signalKind)).toEqual(['clock', 'reset']);
  expect(expanded.map((edge) => edge.netId)).toEqual([clock.netId, '']);
  const edges = classifyEdges(state.nodes, visibleEdges(state.nodes, state.edges, open));
  expect(new Set(edges.map((edge) => edge.signalKind))).toEqual(new Set(['clock', 'reset', 'bus_ctrl', 'bus_data', 'irq', 'inout', 'signal']));
});

it('unfolds structured bundle members with real per-member netId/netName and builds visible concat graphs', () => {
  const { state } = acceptanceState(
    acceptanceEdges().filter((edge) => edge.targetEndpoint !== 'TOP:debug_status'),
    true, undefined, undefined, { 'TOP:debug_status': ['TOP:pwrite', 'u_gpio.gpio_irq'] },
  );
  const apbBundle = state.edges.find((edge) => edge.isBus && edge.label.startsWith('APB'))!;
  const secondMember = apbBundle.members![1];
  expect('connId' in secondMember && secondMember.netId).toBeTruthy();
  const expanded = expandBundles(state, [apbBundle], new Set(), new Set(['connId' in secondMember ? secondMember.connId : '']));
  expect(expanded).toHaveLength(apbBundle.connIds.length);
  expect(expanded[1].netId).toBe('connId' in secondMember ? secondMember.netId : '');
  expect(expanded[1].netName).toBe('connId' in secondMember ? secondMember.netName : '');

  const concat = concatGraph(state);
  expect(concat.nodes).toEqual([expect.objectContaining({ id: '::concat:TOP:debug_status', kind: 'concat', title: '{}' })]);
  expect(concat.edges).toHaveLength(3);
  expect(concat.edges.map((edge) => [edge.sourceEndpoint, edge.targetEndpoint])).toEqual([
    ['TOP:pwrite', '::concat:TOP:debug_status'],
    ['u_gpio.gpio_irq', '::concat:TOP:debug_status'],
    ['::concat:TOP:debug_status', 'TOP:debug_status'],
  ]);
});
