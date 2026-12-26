import { expect, it } from 'vitest';
import { acceptanceEdges, acceptanceNodes, fixtureEdge } from '../preview/fixture';
import { traceFromEdge, traceFromEndpoint } from './traceNet';

it('walks upstream from a sink and includes every fanout of its driver', () => {
  const nodes = acceptanceNodes();
  const edges = acceptanceEdges();
  const trace = traceFromEndpoint(nodes, edges, 'u_gpio.clk');
  expect(trace.edgeIds).toEqual(new Set(['conn_4', 'conn_5', 'conn_6', 'conn_7', 'conn_8', 'conn_9']));
  expect(trace.nodeIds).toEqual(new Set(['u_clk_gen', 'u_rst_ctrl', 'u_apb', 'u_sram_ctrl', 'u_fifo', 'u_fifo64', 'u_gpio']));
  expect(trace.endpoints).toEqual(new Set([
    'u_clk_gen.clk_out', 'u_rst_ctrl.clk', 'u_apb.pclk', 'u_sram_ctrl.clk', 'u_fifo.clk', 'u_fifo64.clk', 'u_gpio.clk',
  ]));
  expect(traceFromEdge(nodes, edges, 'conn_6')).toEqual(trace);
});

it('starts all folded bus lanes from the displayed edge and keeps pin traces on their own nets', () => {
  const nodes = acceptanceNodes();
  const address = fixtureEdge('addr', 'TOP:paddr', 'u_apb.paddr');
  const write = fixtureEdge('wr', 'TOP:pwrite', 'u_apb.pwrite');
  const bundle = { ...address, id: 'bundle', isBus: true, sourceHandle: 'top_inputs::bus:apb',
    signals: [...address.signals, ...write.signals, 'malformed'], connIds: ['addr', 'wr'] };
  const branch = fixtureEdge('fanout', 'TOP:pwrite', 'u_sram_ctrl.we');
  const edges = [bundle, branch];

  const tracedBus = traceFromEdge(nodes, edges, bundle.id);
  expect(tracedBus.edgeIds).toEqual(new Set(['bundle', 'fanout']));
  expect(tracedBus.endpoints).toEqual(new Set(['TOP:paddr', 'u_apb.paddr', 'TOP:pwrite', 'u_apb.pwrite', 'u_sram_ctrl.we']));
  expect(traceFromEndpoint(nodes, edges, bundle.sourceHandle)).toEqual(tracedBus);
  expect(traceFromEndpoint(nodes, edges, 'TOP:paddr').endpoints).toEqual(new Set(['TOP:paddr', 'u_apb.paddr']));
  expect(traceFromEndpoint(nodes, edges, 'u_apb.pwrite').endpoints)
    .toEqual(new Set(['TOP:pwrite', 'u_apb.pwrite', 'u_sram_ctrl.we']));
});

it('follows cycles and named net segments without merging independent same-name or expanded lanes', () => {
  const a = fixtureEdge('a', 'TOP:gpio', 'u_gpio.gpio');
  const b = fixtureEdge('b', 'u_gpio.gpio', 'u_sram_ctrl.we');
  const c = fixtureEdge('c', 'u_sram_ctrl.we', 'TOP:gpio');
  const sameNet = { ...fixtureEdge('same-net', 'TOP:pwrite', 'u_apb.pwrite'), netId: a.netId };
  const sameName = { ...fixtureEdge('same-name', 'TOP:paddr', 'u_apb.paddr'), netName: a.netName };
  const expandedLane = { ...fixtureEdge('expanded', 'TOP:pwdata', 'u_apb.pwdata'), netId: a.netId, originId: 'folded' };
  const edges = [a, b, c, sameNet, sameName, expandedLane];
  const trace = traceFromEdge([], edges, 'c');
  expect(trace.edgeIds).toEqual(new Set(['a', 'b', 'c', 'same-net']));
  expect(trace.endpoints.size).toBe(5);
  expect([...traceFromEdge([], edges, 'c').edgeIds]).toEqual([...trace.edgeIds]);
});

it('returns only the owner of an isolated pin and empty sets for unknown selections', () => {
  const nodes = acceptanceNodes();
  const empty = { nodeIds: new Set(), edgeIds: new Set(), endpoints: new Set() };
  expect(traceFromEdge(nodes, [], 'missing')).toEqual(empty);
  expect(traceFromEndpoint(nodes, [], 'missing')).toEqual(empty);
  expect(traceFromEndpoint(nodes, [], 'u_gpio.irq_enable')).toEqual({
    ...empty, nodeIds: new Set(['u_gpio']), endpoints: new Set(['u_gpio.irq_enable']),
  });
});
