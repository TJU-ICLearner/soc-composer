import { ReactFlowProvider, Position, type NodeProps } from '@xyflow/react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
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
