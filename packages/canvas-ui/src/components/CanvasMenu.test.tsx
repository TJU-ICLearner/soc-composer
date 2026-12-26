import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { acceptanceNodes } from '../preview/fixture';
import type { IpTreeEntry } from '../types';
import { CanvasMenu } from './CanvasMenu';

beforeEach(() => vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const packages: IpTreeEntry[] = [
  { kind: 'ip_package', id: 'pkg_apb', label: 'APB Slave', topModule: 'apb_slave', sourcePath: 'rtl/apb_slave.sv',
    inCanvas: true, instanceNames: ['u_apb'], hierarchy: [] },
  { kind: 'ip_package', id: 'pkg_uart', label: 'UART Core', topModule: 'uart_top', sourcePath: 'rtl/uart/uart_top.sv',
    inCanvas: false, instanceNames: [], hierarchy: [] },
];

function callbacks() {
  return {
    onAdd: vi.fn(), onEdit: vi.fn(), onDuplicate: vi.fn(), onEnter: vi.fn(),
    onOpenRtl: vi.fn(), onDelete: vi.fn(), onClose: vi.fn(),
  };
}

it('filters IP packages in empty-canvas Quick Add menu and submits selection', () => {
  const actions = callbacks();
  render(<CanvasMenu language="en" x={40} y={50} packages={packages} {...actions} />);

  fireEvent.click(screen.getByRole('button', { name: 'Quick Add IP…' }));
  const search = screen.getByRole('textbox', { name: 'Search IP library…' });
  fireEvent.change(search, { target: { value: 'uart' } });
  expect(screen.queryByRole('button', { name: /APB Slave/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /UART Core/ }));
  expect(actions.onAdd).toHaveBeenCalledExactlyOnceWith('pkg_uart');

  fireEvent.change(search, { target: { value: 'missing_ip' } });
  expect(screen.getByRole('status').textContent).toBe('No matching IP packages');
  fireEvent.keyDown(search, { key: 'Escape' });
  expect(actions.onClose).toHaveBeenCalledOnce();
});

it('shows applicable IP card actions, confirms delete, and hides mutating actions in read-only mode', () => {
  const gpio = acceptanceNodes().find((node) => node.id === 'u_gpio')!;
  const actions = callbacks();
  const { rerender } = render(
    <CanvasMenu language="en" x={40} y={50} packages={packages} node={gpio} {...actions} />,
  );

  fireEvent.click(screen.getByRole('button', { name: 'Edit Instance & Params' }));
  expect(actions.onEdit).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Duplicate' }));
  expect(actions.onDuplicate).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Enter Sub-Layer' }));
  expect(actions.onEnter).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Open RTL' }));
  expect(actions.onOpenRtl).toHaveBeenCalledOnce();

  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  expect(actions.onDelete).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Delete' }));
  expect(actions.onDelete).toHaveBeenCalledOnce();

  rerender(<CanvasMenu language="zh" x={40} y={50} packages={packages} node={gpio} readOnly error="操作被拒绝" {...actions} />);
  expect(screen.queryByRole('button', { name: '编辑实例和参数' })).toBeNull();
  expect(screen.queryByRole('button', { name: '复制实例' })).toBeNull();
  expect(screen.queryByRole('button', { name: '删除' })).toBeNull();
  expect(screen.getByRole('button', { name: '进入子层' })).toBeTruthy();
  expect(screen.getByRole('button', { name: '打开 RTL' })).toBeTruthy();
  expect(screen.getByRole('alert').textContent).toBe('操作被拒绝');
});
