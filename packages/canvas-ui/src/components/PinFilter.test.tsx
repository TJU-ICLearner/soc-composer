import { ReactFlowProvider, Position, type NodeProps } from '@xyflow/react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { defaultPinFilter, hasPinFilter, nodeGeometry, PIN_PAGE_SIZE } from '../layout/geometry';
import type { CanvasNode } from '../types';
import { IpNode, type IpFlowNode } from './IpNode';
import { PinFilter } from './PinFilter';

afterEach(cleanup);

function largeCard(count = 60): CanvasNode {
  return {
    id: 'u_big', kind: 'ip', title: 'u_big', subtitle: 'big_ip', params: {},
    yamlLine: null, verilogLine: null, sourceFile: 'rtl/big_ip.sv', sourceLine: 1,
    hasError: true, hasWarning: false,
    busGroups: Array.from({ length: count }, (_, index) => {
      const direction = index < 45 ? 'INPUT' as const : 'OUTPUT' as const;
      const portName = `very_long_signal_name_${String(index).padStart(2, '0')}`;
      const endpoint = `u_big.${portName}`;
      return {
        id: endpoint, label: portName, protocol: '', side: direction === 'INPUT' ? 'left' as const : 'right' as const,
        count: 1,
        pins: [{
          endpoint, portName, direction, width: 32, range: '[31:0]',
          connected: index % 3 === 0, tieOff: '', isFloating: false,
          stale: false, hasError: index === 5, hasWarning: index === 12,
          yamlLine: null, verilogLine: null,
        }],
      };
    }),
  };
}

it('emits mode, query, and pagination updates in both English and Chinese', () => {
  const onChange = vi.fn();
  const { rerender } = render(
    <PinFilter language="en" filter={defaultPinFilter} page={0} lastPage={7} count={60} onChange={onChange} />,
  );
  expect(screen.getByRole('button', { name: 'All', pressed: true })).toBeTruthy();
  expect(screen.getByText('1/8')).toBeTruthy();
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Previous pins' }).disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: 'Unconnected' }));
  expect(onChange).toHaveBeenLastCalledWith({ mode: 'unconnected', query: '', page: 0 });

  fireEvent.change(screen.getByRole('searchbox', { name: 'Filter pin names' }), { target: { value: '59' } });
  expect(onChange).toHaveBeenLastCalledWith({ mode: 'all', query: '59', page: 0 });

  fireEvent.click(screen.getByRole('button', { name: 'Next pins' }));
  expect(onChange).toHaveBeenLastCalledWith({ mode: 'all', query: '', page: 1 });

  rerender(<PinFilter language="zh" filter={{ mode: 'issues', query: '', page: 0 }} page={0} lastPage={0} count={0} onChange={onChange} />);
  expect(screen.getByRole('button', { name: '错误/警告', pressed: true })).toBeTruthy();
  expect(screen.getByText('0')).toBeTruthy();
});

it('keeps 60-pin IP cards compact, filters pins cleanly, and keeps proxy sockets for hidden pins', () => {
  const card = largeCard(60);
  expect(hasPinFilter(card)).toBe(true);
  expect(nodeGeometry(card, new Set()).height).toBeLessThan(500);

  const props: NodeProps<IpFlowNode> = {
    id: card.id, type: 'ipNode', selected: false, dragging: false, zIndex: 0,
    selectable: false, deletable: false, draggable: true, isConnectable: true,
    positionAbsoluteX: 0, positionAbsoluteY: 0, sourcePosition: Position.Right,
    data: {
      card, open: new Set(), synced: new Set(), language: 'en',
      onReveal: vi.fn(), onPromote: vi.fn(), onEditTieOff: vi.fn(),
      onSetFloating: vi.fn(), onRevealRtl: vi.fn(), onToggle: vi.fn(),
    },
  };
  const { container } = render(<ReactFlowProvider><IpNode {...props} /></ReactFlowProvider>);

  expect(container.querySelectorAll('.pin-row')).toHaveLength(PIN_PAGE_SIZE);
  expect(screen.getByText(`Hidden pins (${60 - PIN_PAGE_SIZE})`)).toBeTruthy();
  expect(container.querySelector('.hidden-pins .proxy-socket[data-handleid="u_big.very_long_signal_name_59"]')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'Errors/Warn' }));
  expect(container.querySelectorAll('.pin-row')).toHaveLength(2);
  expect(screen.getByRole('button', { name: /^IN very_long_signal_name_05/ })).toBeTruthy();
  expect(screen.getByRole('button', { name: /^IN very_long_signal_name_12/ })).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'OUT' }));
  expect(screen.getByText('1/2')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', { name: 'All' }));
  fireEvent.change(screen.getByRole('searchbox', { name: 'Filter pin names' }), { target: { value: 'name_59' } });
  expect(container.querySelectorAll('.pin-row')).toHaveLength(1);
  expect(screen.getByRole('button', { name: /^OUT very_long_signal_name_59/ })).toBeTruthy();
});
