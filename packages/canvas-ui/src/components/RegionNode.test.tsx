import { ReactFlowProvider, type NodeProps } from '@xyflow/react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { projectRegions, regionBounds, regionNodeId, REGION_SUMMARY_HEIGHT } from '../layout/regions';
import { acceptanceNodes, fixtureEdge } from '../preview/fixture';
import { RegionNode, type RegionFlowNode } from './RegionNode';

afterEach(cleanup);

const memory = { id: 'memory', label: 'Memory Subsys', nodeIds: ['u_fifo', 'u_sram_ctrl'], color: '#818cf8' };

it('shows a localized region size and toggle, and renders external sockets only in the compact card', () => {
  const onToggle = vi.fn();
  const props: NodeProps<RegionFlowNode> = { id: regionNodeId(memory.id), type: 'region', selected: false, dragging: false,
    zIndex: -1, selectable: false, deletable: false, draggable: false, isConnectable: false, positionAbsoluteX: 0, positionAbsoluteY: 0,
    data: { region: memory, collapsed: false, language: 'en', onToggle, sockets: [{ id: 'data', side: 'right', label: 'u_fifo.dout' }] } };
  const { container, rerender } = render(<ReactFlowProvider><RegionNode {...props} /></ReactFlowProvider>);
  const toggle = screen.getByRole('button', { name: 'Collapse Memory Subsys' });
  expect(toggle.getAttribute('aria-expanded')).toBe('true');
  expect(screen.getByText('· 2 IPs')).toBeTruthy();
  expect(container.querySelector('[data-handleid]')).toBeNull();
  expect(container.querySelector<HTMLElement>('.region-node')?.style.getPropertyValue('--region-accent')).toBe(memory.color);
  fireEvent.click(toggle);
  expect(onToggle).toHaveBeenCalledOnce();
  rerender(<ReactFlowProvider><RegionNode {...props} data={{ ...props.data, collapsed: true, language: 'zh' }} /></ReactFlowProvider>);
  expect(screen.getByRole('button', { name: '展开 Memory Subsys' }).getAttribute('aria-expanded')).toBe('false');
  expect(screen.getByText('· 2 个 IP')).toBeTruthy();
  expect(container.querySelector('[data-handleid="data"][data-handlepos="right"]')?.classList.contains('connectable')).toBe(false);
});

it('hides internal signals, redirects links independently at both ends, and restores the same edges on expand', () => {
  const io = { id: 'io', label: 'I/O', nodeIds: ['u_gpio'] };
  const inbound = fixtureEdge('inbound', 'TOP:fifo64_wr_en', 'u_fifo.wr_en');
  const outbound = fixtureEdge('outbound', 'u_fifo.dout', 'u_gpio.out_data');
  const internal = fixtureEdge('internal', 'u_fifo.dout', 'u_sram_ctrl.wdata');
  const unrelated = fixtureEdge('unrelated', 'u_clk_gen.clk_out', 'u_rst_ctrl.clk');
  const edges = [inbound, outbound, internal, unrelated];
  const { wires, hidden, sockets } = projectRegions([memory, io], new Set(['memory', 'io']), edges);
  expect([...hidden.keys()]).toEqual(['u_fifo', 'u_sram_ctrl', 'u_gpio']);
  expect(wires).toHaveLength(3);
  expect(wires[0]).toMatchObject({ id: inbound.id, sourceNode: inbound.sourceNode, targetNode: regionNodeId(memory.id),
    targetEndpoint: inbound.targetEndpoint });
  expect(wires[1]).toMatchObject({ id: outbound.id, sourceNode: regionNodeId(memory.id), targetNode: regionNodeId(io.id),
    sourceEndpoint: outbound.sourceEndpoint, targetEndpoint: outbound.targetEndpoint });
  expect(sockets.get('memory')?.get(wires[0].targetHandle)?.side).toBe('left');
  expect(sockets.get('memory')?.get(wires[1].sourceHandle)?.side).toBe('right');
  expect(sockets.get('io')?.get(wires[1].targetHandle)?.side).toBe('left');
  expect(wires[2]).toBe(unrelated);
  expect(projectRegions([memory, io], new Set(), edges).wires).toEqual(edges);
});

it('encloses positioned members and anchors the compact card at the same region origin', () => {
  const cards = acceptanceNodes().filter(({ id }) => memory.nodeIds.includes(id));
  const positions = new Map([['u_fifo', { x: 100, y: 160 }], ['u_sram_ctrl', { x: 400, y: 90 }]]);
  const getPosition = (id: string) => positions.get(id);
  const bounds = regionBounds(cards, getPosition, new Set(), false, false)!;
  const summary = regionBounds(cards, getPosition, new Set(), false, true)!;
  expect(bounds.x).toBeLessThan(100);
  expect(bounds.y).toBeLessThan(90);
  expect(bounds.x + bounds.width).toBeGreaterThan(654);
  expect(summary).toMatchObject({ x: bounds.x, y: bounds.y, height: REGION_SUMMARY_HEIGHT });
  expect(summary.width).toBeLessThan(bounds.width);
});
