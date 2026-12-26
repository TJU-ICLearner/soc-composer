import { ReactFlowProvider, Position, useStoreApi, type NodeProps } from '@xyflow/react';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { groupKey } from '../layout/geometry';
import { acceptanceNodes } from '../preview/fixture';
import { IpNode, type IpFlowNode } from './IpNode';

afterEach(cleanup);

it('uses summary LOD strictly below 0.55 with the same socket IDs and both external stubs', () => {
  const card = acceptanceNodes().find(({ id }) => id === 'u_fifo')!;
  const group = card.busGroups.find(({ label }) => label === 'FIFO_IF')!;
  card.clockDomains = ['clk_a', 'clk_b'];
  card.hasError = true;
  card.hasWarning = true;
  const props: NodeProps<IpFlowNode> = { id: card.id, type: 'ipNode', selected: false, dragging: false,
    zIndex: 0, selectable: true, deletable: false, draggable: true, isConnectable: true, positionAbsoluteX: 0, positionAbsoluteY: 0,
    data: { card, open: new Set([groupKey(card, group)]), synced: new Set(), language: 'zh', showClockDomains: true, cdcCount: 2,
      onReveal: vi.fn(), onPromote: vi.fn(), onToggle: vi.fn(), onRevealRtl: vi.fn(), onEditTieOff: vi.fn(), onSetFloating: vi.fn() } };
  let setZoom: (zoom: number) => void;
  function Harness() {
    const store = useStoreApi();
    setZoom = (zoom) => store.setState({ transform: [0, 0, zoom] });
    return <IpNode {...props} />;
  }
  const { container } = render(<ReactFlowProvider><Harness /></ReactFlowProvider>);
  const handles = () => [...container.querySelectorAll('[data-handleid]')].map((handle) => handle.getAttribute('data-handleid'));
  const detail = handles();
  act(() => setZoom(0.55));
  expect(container.querySelector('.pin-row')).toBeTruthy();
  expect(screen.getByText('clk_a · clk_b')).toBeTruthy();
  act(() => setZoom(0.549));
  expect(container.querySelector('[data-lod="summary"]')).toBeTruthy();
  expect(container.querySelector('.pin-row, .group-row')).toBeNull();
  expect(screen.getByText(/^IF [1-9]/)).toBeTruthy();
  expect(screen.getByLabelText('1 个错误 · 1 个警告 · 2 个 CDC')).toBeTruthy();
  expect(screen.getByText('clk_a · clk_b')).toBeTruthy();
  expect(handles()).toEqual(expect.arrayContaining(detail));
  const tie = container.querySelector('.port-stub-tie[data-side="left"]');
  expect(tie?.getAttribute('title')).toContain('Tie 值');
  expect(tie?.textContent).toBe("⊥ 1'b0");
  expect(container.querySelector('.port-stub-float[data-side="right"]')?.textContent).toBe('⊘ NC');
  act(() => setZoom(0.55));
  expect(handles()).toEqual(detail);
  const singleDomain = render(<ReactFlowProvider><IpNode {...props}
    data={{ ...props.data, showClockDomains: false, card: { ...card, clockDomains: ['clk_sys'] } }} /></ReactFlowProvider>);
  expect(singleDomain.container.querySelector('.clock-domain-pill')).toBeNull();
});

it('unfolds pins in place with individual handles and reveals the selected source', () => {
  const card = acceptanceNodes().find((node) => node.id === 'u_apb')!;
  const apb = card.busGroups.find((group) => group.label === 'APB_S')!;
  const pin = apb.pins[0];
  pin.yamlLine = 19;
  pin.verilogLine = 31;
  const reveal = vi.fn();
  const post = vi.fn();
  apb.pins[1].connected = true;
  function Harness() {
    const [open, setOpen] = useState(new Set<string>());
    const node: NodeProps<IpFlowNode> = { id: card.id, type: 'ipNode', selected: false, dragging: false,
      zIndex: 0, selectable: false, deletable: false, draggable: true, isConnectable: true,
      positionAbsoluteX: 0, positionAbsoluteY: 0, sourcePosition: Position.Right,
      data: { card, open, synced: new Set(), language: 'en', onReveal: reveal,
        onPromote: (endpoint) => post({ type: 'promoteToTop', endpoint }),
        onEditTieOff: vi.fn(), onSetFloating: vi.fn(),
        onRevealRtl: vi.fn(), onToggle: () => setOpen(open.size ? new Set() : new Set([groupKey(card, apb)])) } };
    return <ReactFlowProvider><IpNode {...node} /></ReactFlowProvider>;
  }
  const { container } = render(<Harness />);
  expect(container.querySelector(`[data-handleid="${apb.id}"]`)).toBeTruthy();
  expect(screen.queryByRole('button', { name: pin.endpoint })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Expand APB_S' }));
  expect(container.querySelector(`[data-handleid="${pin.endpoint}"]`)).toBeTruthy();
  const pinButton = screen.getByRole('button', { name: /IN paddr/ });
  fireEvent.click(pinButton);
  expect(reveal).toHaveBeenCalledWith(expect.objectContaining({ yamlLine: 19, verilogLine: 31 }));
  expect(screen.queryByRole('button', { name: 'Promote pwrite to Top' })).toBeNull();
  const promote = screen.getByRole('button', { name: 'Promote paddr to Top' });
  expect(promote.textContent).toBe('↗ Top');
  fireEvent.click(promote);
  expect(post).toHaveBeenCalledOnce();
  expect(post).toHaveBeenCalledWith({ type: 'promoteToTop', endpoint: pin.endpoint });
  fireEvent.click(screen.getByRole('button', { name: 'Collapse APB_S' }));
  expect(container.querySelector(`[data-handleid="${pin.endpoint}"]`)).toBeNull();
});

it('shows Enter only for hierarchical IPs and drills down from the button or the header', () => {
  const card = acceptanceNodes().find((node) => node.id === 'u_gpio')!;
  const post = vi.fn();
  const reveal = vi.fn();
  const props: NodeProps<IpFlowNode> = {
    id: card.id, type: 'ipNode', selected: false, dragging: false,
    zIndex: 0, selectable: false, deletable: false, draggable: true, isConnectable: false,
    positionAbsoluteX: 0, positionAbsoluteY: 0,
    data: { card, open: new Set(), synced: new Set(), language: 'en', readOnly: true,
      onReveal: reveal, onPromote: vi.fn(), onToggle: vi.fn(), onRevealRtl: vi.fn(),
      onEditTieOff: vi.fn(), onSetFloating: vi.fn(),
      onDrillDown: (instance, module) => post({ type: 'drillDown', instance, module }) },
  };
  const { rerender } = render(<ReactFlowProvider><IpNode {...props} /></ReactFlowProvider>);
  const enter = screen.getByRole('button', { name: '↳ Enter' });
  expect(enter.getAttribute('title')).toBe('Drill into gpio_ctrl (2 submodules)');
  fireEvent.click(enter);
  const heading = screen.getByRole('button', { name: 'u_gpio gpio_ctrl' });
  fireEvent.click(heading, { detail: 1 });
  fireEvent.click(heading, { detail: 2 });
  fireEvent.doubleClick(heading);
  expect(post.mock.calls.flat()).toEqual(Array(2).fill({ type: 'drillDown', instance: 'u_gpio', module: 'gpio_ctrl' }));
  expect(reveal).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Open RTL definition' })).toBeTruthy();

  rerender(<ReactFlowProvider><IpNode {...props} data={{ ...props.data, card: { ...card, hasChildren: false } }} /></ReactFlowProvider>);
  expect(screen.queryByRole('button', { name: '↳ Enter' })).toBeNull();
  fireEvent.doubleClick(screen.getByRole('button', { name: 'u_gpio gpio_ctrl' }));
  expect(post).toHaveBeenCalledTimes(2);
});

it('offers localized instance and concat actions only for eligible editable rows and traces Alt-clicks', () => {
  const card = acceptanceNodes().find((node) => node.id === 'u_apb')!;
  const group = card.busGroups[1];
  const [address, write, writeData] = group.pins;
  writeData.connected = true;
  const onEditInstance = vi.fn();
  const onConcat = vi.fn();
  const onTracePin = vi.fn();
  const onReveal = vi.fn();
  const props: NodeProps<IpFlowNode> = {
    id: card.id, type: 'ipNode', selected: false, dragging: false, zIndex: 0, selectable: false, deletable: false,
    draggable: true, isConnectable: true, positionAbsoluteX: 0, positionAbsoluteY: 0,
    data: { card, open: new Set([groupKey(card, group)]), synced: new Set(), language: 'zh', onEditInstance, onConcat, onTracePin,
      onReveal, onPromote: vi.fn(), onToggle: vi.fn(), onRevealRtl: vi.fn(), onEditTieOff: vi.fn(), onSetFloating: vi.fn() },
  };
  const { container, rerender } = render(<ReactFlowProvider><IpNode {...props} /></ReactFlowProvider>);
  fireEvent.click(screen.getByRole('button', { name: '编辑实例' }), { clientX: 96, clientY: 42 });
  expect(onEditInstance).toHaveBeenCalledWith(card, 96, 42);
  const findRow = (name: string) => screen.getByRole('button', { name: new RegExp(`^IN ${name}\\b`) }).closest<HTMLElement>('.pin-row')!;
  fireEvent.click(within(findRow(address.portName)).getByRole('button', { name: '拼接' }));
  expect(onConcat).toHaveBeenCalledWith(address);
  expect(within(findRow(write.portName)).queryByRole('button', { name: '拼接' })).toBeNull();
  expect(within(findRow(writeData.portName)).queryByRole('button', { name: '拼接' })).toBeNull();
  fireEvent.click(container.querySelector(`[data-handleid="${address.endpoint}"]`)!, { altKey: true });
  expect(onTracePin).toHaveBeenCalledWith(address.endpoint);
  expect(onReveal).not.toHaveBeenCalled();

  rerender(<ReactFlowProvider><IpNode {...props} data={{ ...props.data, readOnly: true }} /></ReactFlowProvider>);
  expect(screen.queryByRole('button', { name: '编辑实例' })).toBeNull();
  expect(screen.queryByRole('button', { name: '拼接' })).toBeNull();
});

it('renders Tie and NC stubs at their sockets and keeps quick actions on editable rows', () => {
  const card = acceptanceNodes().find((node) => node.id === 'u_fifo')!;
  const group = card.busGroups.find((candidate) => candidate.label === 'FIFO_IF')!;
  const tied = group.pins.find((pin) => pin.portName === 'wr_en')!;
  const untied = group.pins.find((pin) => pin.portName === 'rd_en')!;
  untied.tieOff = '';
  const editTieOff = vi.fn();
  const setFloating = vi.fn();
  const props: NodeProps<IpFlowNode> = {
    id: card.id, type: 'ipNode', selected: false, dragging: false, zIndex: 0, selectable: false, deletable: false,
    draggable: true, isConnectable: true, positionAbsoluteX: 0, positionAbsoluteY: 0,
    data: { card, open: new Set([groupKey(card, group)]), synced: new Set(), language: 'en',
      onReveal: vi.fn(), onPromote: vi.fn(), onToggle: vi.fn(), onRevealRtl: vi.fn(),
      onEditTieOff: editTieOff, onSetFloating: setFloating },
  };
  const { rerender } = render(<ReactFlowProvider><IpNode {...props} /></ReactFlowProvider>);
  const row = (name: RegExp) => within(screen.getByRole('button', { name }).closest<HTMLElement>('.pin-row')!);
  const tiedRow = row(/^IN wr_en/);
  const untiedRow = row(/^IN rd_en/);
  const floatingRow = row(/^OUT empty/);
  const freeOutputRow = row(/^OUT full/);

  const tieStub = tiedRow.getByRole('button', { name: "⊥ 1'b0" });
  expect(tieStub.matches('.port-stub-tie[data-side="left"]')).toBe(true);
  expect(tieStub.parentElement?.querySelector('.react-flow__handle-left')?.getAttribute('data-handleid')).toBe(tied.endpoint);
  expect(tiedRow.getByRole('button', { name: /^IN wr_en/ }).textContent).toBe('INwr_en');
  vi.spyOn(tieStub, 'getBoundingClientRect').mockReturnValue(new DOMRect(60, 21, 54, 18));
  fireEvent.click(tieStub, { clientX: 90, clientY: 32 });
  expect(editTieOff).toHaveBeenCalledWith(tied, 87, 30);
  expect(untiedRow.getByRole('button', { name: 'Promote rd_en to Top' })).toBeTruthy();
  const tieAction = untiedRow.getByRole('button', { name: '⊥ Tie' });
  expect(tieAction.classList.contains('pin-action')).toBe(true);
  fireEvent.click(tieAction);
  expect(editTieOff).toHaveBeenLastCalledWith(untied, 0, 0);
  const floatStub = floatingRow.getByRole('button', { name: '⊘ NC' });
  expect(floatStub.matches('.port-stub-float[data-side="right"]')).toBe(true);
  expect(floatStub.parentElement?.querySelector('.react-flow__handle-right')?.getAttribute('data-handleid')).toBe('u_fifo.empty');
  expect(floatingRow.getByRole('button', { name: /^OUT empty/ }).textContent).toBe('OUTempty');
  expect(floatStub.getAttribute('title')).toBe('Intentional Float (NC) — click to unmark');
  fireEvent.click(floatStub);
  expect(setFloating).toHaveBeenLastCalledWith('u_fifo.empty', false);
  expect(freeOutputRow.getByRole('button', { name: 'Promote full to Top' })).toBeTruthy();
  const floatAction = freeOutputRow.getByRole('button', { name: '⊘ NC' });
  expect(floatAction.classList.contains('pin-action')).toBe(true);
  fireEvent.click(floatAction);
  expect(setFloating).toHaveBeenLastCalledWith('u_fifo.full', true);

  rerender(<ReactFlowProvider><IpNode {...props} data={{ ...props.data, language: 'zh' }} /></ReactFlowProvider>);
  expect(untiedRow.getByRole('button', { name: '⊥ Tie 值' })).toBeTruthy();
  expect(freeOutputRow.getByRole('button', { name: '⊘ NC' })).toBeTruthy();
  expect(tiedRow.getByTitle("Tie 值 · 1'b0")).toBeTruthy();
  expect(floatingRow.getByTitle('Float (NC) — 点击取消')).toBeTruthy();

  rerender(<ReactFlowProvider><IpNode {...props} data={{ ...props.data, readOnly: true }} /></ReactFlowProvider>);
  expect(tiedRow.getByText("⊥ 1'b0").closest('.port-stub')?.tagName).toBe('SPAN');
  expect(floatingRow.getByText('⊘ NC').closest('.port-stub')?.tagName).toBe('SPAN');
  expect(screen.queryByRole('button', { name: /⊥|⊘|Promote/ })).toBeNull();
});
