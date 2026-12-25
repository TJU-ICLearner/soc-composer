import { ReactFlowProvider, Position, type NodeProps } from '@xyflow/react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { groupKey } from '../layout/geometry';
import { acceptanceNodes } from '../preview/fixture';
import { IpNode, type IpFlowNode } from './IpNode';

afterEach(cleanup);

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

it('shows pin annotations, exposes inline actions on editable rows and preserves the badges in read-only mode', () => {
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

  fireEvent.click(tiedRow.getByRole('button', { name: "⊥ 1'b0" }), { clientX: 90, clientY: 30 });
  expect(editTieOff).toHaveBeenCalledWith(tied, 90, 30);
  expect(untiedRow.getByRole('button', { name: 'Promote rd_en to Top' })).toBeTruthy();
  const tieAction = untiedRow.getByRole('button', { name: '⊥ Tie' });
  expect(tieAction.classList.contains('pin-action')).toBe(true);
  fireEvent.click(tieAction);
  expect(editTieOff).toHaveBeenLastCalledWith(untied, 0, 0);
  const floatingBadge = floatingRow.getByRole('button', { name: '⊘ NC' });
  expect(floatingBadge.getAttribute('title')).toBe('Intentional Float (NC) — click to unmark');
  fireEvent.click(floatingBadge);
  expect(setFloating).toHaveBeenLastCalledWith('u_fifo.empty', false);
  expect(freeOutputRow.getByRole('button', { name: 'Promote full to Top' })).toBeTruthy();
  const floatAction = freeOutputRow.getByRole('button', { name: '⊘ NC' });
  expect(floatAction.classList.contains('pin-action')).toBe(true);
  fireEvent.click(floatAction);
  expect(setFloating).toHaveBeenLastCalledWith('u_fifo.full', true);

  rerender(<ReactFlowProvider><IpNode {...props} data={{ ...props.data, language: 'zh' }} /></ReactFlowProvider>);
  expect(untiedRow.getByRole('button', { name: '⊥ 绑值' })).toBeTruthy();
  expect(freeOutputRow.getByRole('button', { name: '⊘ 悬空' })).toBeTruthy();
  expect(floatingRow.getByTitle('有意悬空 (NC) — 点击取消')).toBeTruthy();

  rerender(<ReactFlowProvider><IpNode {...props} data={{ ...props.data, readOnly: true }} /></ReactFlowProvider>);
  expect(tiedRow.getByText("⊥ 1'b0").tagName).toBe('SPAN');
  expect(floatingRow.getByText('⊘ NC').tagName).toBe('SPAN');
  expect(screen.queryByRole('button', { name: /⊥|⊘|Promote/ })).toBeNull();
});
