import { ReactFlowProvider, type NodeProps } from '@xyflow/react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { nodeGeometry } from '../layout/geometry';
import { acceptanceNodes } from '../preview/fixture';
import type { CanvasNode } from '../types';
import { BoundaryPortNode, type BoundaryFlowNode } from './BoundaryPortNode';

afterEach(cleanup);

function renderRail(kind: Exclude<CanvasNode['kind'], 'ip' | 'concat'>, update?: (card: CanvasNode) => void) {
  const card = { ...acceptanceNodes().find((node) => node.kind === kind)!, kind };
  update?.(card);
  const reveal = vi.fn();
  const rename = vi.fn();
  const remove = vi.fn();
  function Harness() {
    const [open, setOpen] = useState(new Set<string>());
    const node: NodeProps<BoundaryFlowNode> = { id: card.id, type: 'boundaryPort', selected: false, dragging: false,
      zIndex: 0, selectable: false, deletable: false, draggable: true, isConnectable: true,
      positionAbsoluteX: 0, positionAbsoluteY: 0,
      data: { card, open, synced: new Set(), language: 'en', onReveal: reveal, onRename: rename, onRemove: remove,
        onToggle: (key) => setOpen((previous) => previous.has(key) ? new Set() : new Set([key])) } };
    return <ReactFlowProvider><BoundaryPortNode {...node} /></ReactFlowProvider>;
  }
  return { ...render(<Harness />), card, reveal, rename, remove };
}

it.each([
  ['top_inputs', 'TOP INPUTS', '▶', 'Expand APB (3)'],
  ['top_outputs', 'TOP OUTPUTS', '◀', 'Expand APB (2)'],
  ['top_inouts', 'TOP INOUTS', '◆', 'gpio [7:0]'],
] as const)('renders a dedicated %s rail with its directional chip marker', (kind, title, marker, chipLabel) => {
  const { container } = renderRail(kind);
  const rail = screen.getByRole('article');
  expect(rail.getAttribute('data-kind')).toBe(kind);
  expect(rail.className).toBe('boundary-rail');
  expect(container.querySelector('.ip-card')).toBeNull();
  expect(within(rail).getByRole('button', { name: title }).textContent).toContain(marker);
  expect(within(rail).getByRole('button', { name: chipLabel }).textContent).toContain(marker);
});

it('opens a bus chip to reveal its pins and emits rename and remove callbacks on individual ports', () => {
  const { reveal, rename, remove } = renderRail('top_inputs', (card) => {
    card.busGroups.find((group) => group.label === 'APB')!.pins[0].verilogLine = 7;
  });
  expect(screen.queryByRole('button', { name: 'paddr [7:0]' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Expand APB (3)' }));
  fireEvent.click(screen.getByRole('button', { name: 'paddr [7:0]' }));
  expect(reveal).toHaveBeenCalledWith(expect.objectContaining({ endpoint: 'TOP:paddr', verilogLine: 7 }));
  fireEvent.click(screen.getByRole('button', { name: 'Rename Top Port paddr' }));
  const cancelInput = screen.getByRole('textbox', { name: 'Rename Top Port paddr' });
  fireEvent.change(cancelInput, { target: { value: 'ignored_name' } });
  fireEvent.keyDown(cancelInput, { key: 'Escape' });
  expect(rename).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Rename Top Port paddr' }));
  const input = screen.getByRole('textbox', { name: 'Rename Top Port paddr' });
  fireEvent.change(input, { target: { value: ' apb_addr ' } });
  fireEvent.submit(input.closest('form')!);
  expect(rename).toHaveBeenCalledWith('paddr', 'apb_addr');
  fireEvent.click(screen.getByRole('button', { name: 'Remove Top Port paddr' }));
  expect(remove).toHaveBeenCalledWith('paddr');
  fireEvent.click(screen.getByRole('button', { name: 'Collapse APB (3)' }));
  expect(screen.queryByRole('button', { name: 'paddr [7:0]' })).toBeNull();
});

it('folds only the pins beyond the first twelve and retains their wire anchors', () => {
  const { container, card } = renderRail('top_inouts', (node) => {
    const original = node.busGroups[0];
    node.busGroups = Array.from({ length: 14 }, (_, index) => {
      const name = `pin_${index + 1}`;
      const endpoint = `TOP:${name}`;
      return { ...original, id: endpoint, label: name, pins: [{ ...original.pins[0], endpoint, portName: name }] };
    });
  });
  expect(screen.getByRole('button', { name: 'pin_12 [7:0]' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'pin_13 [7:0]' })).toBeNull();
  const hiddenSocket = container.querySelector('[data-handleid="TOP:pin_13"]');
  expect(hiddenSocket?.classList.contains('folded-socket')).toBe(true);
  const collapsed = nodeGeometry(card, new Set()).ports.slice(-2);
  expect(collapsed.map(({ id }) => id)).toEqual(['TOP:pin_13', 'TOP:pin_14']);
  expect(collapsed[0].y).toBe(collapsed[1].y);
  fireEvent.click(screen.getByRole('button', { name: 'Expand Misc Ports (2)' }));
  expect(screen.getByRole('button', { name: 'pin_13 [7:0]' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'pin_14 [7:0]' })).toBeTruthy();
  expect(container.querySelectorAll('[data-handleid="TOP:pin_13"]')).toHaveLength(1);
  expect(container.querySelector('[data-handleid="TOP:pin_13"]')?.classList.contains('folded-socket')).toBe(false);
});
