import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fixtureEdge } from '../preview/fixture';
import { EdgeActionMenu } from './EdgeActionMenu';

beforeEach(() => vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function props() {
  return {
    wire: { ...fixtureEdge('conn_irq', 'u_gpio.gpio_irq', 'TOP:gpio_irq'), netName: 'sys_irq' },
    language: 'en' as const, readOnly: false, x: 390, y: 310, tracing: false,
    onRenameNet: vi.fn(), onDelete: vi.fn(), onEditMapping: vi.fn(), onToggleInvert: vi.fn(),
    onToggleTrace: vi.fn(), onClose: vi.fn(),
  };
}

it('clamps inside the canvas and forwards trace, invert, map, and delete actions', () => {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(320);
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(260);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(60);
  const options = props();
  const { rerender } = render(<EdgeActionMenu {...options} />);
  const menu = screen.getByRole('dialog', { name: 'sys_irq' });
  expect(parseInt(menu.style.left) + 260).toBeLessThanOrEqual(392);
  expect(parseInt(menu.style.left)).toBeGreaterThanOrEqual(8);
  expect(menu.style.top).toBe('252px');
  expect(screen.getByText('IRQ / Sideband')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Trace Path', pressed: false }));
  expect(options.onToggleTrace).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: '~ Invert' }));
  expect(options.onToggleInvert).toHaveBeenLastCalledWith('conn_irq', true);
  rerender(<EdgeActionMenu {...options} tracing wire={{ ...options.wire, invert: true }} />);
  expect(screen.getByRole('button', { name: 'Trace Path', pressed: true })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '~ Invert', pressed: true }));
  expect(options.onToggleInvert).toHaveBeenLastCalledWith('conn_irq', false);
  fireEvent.click(screen.getByRole('button', { name: 'Map Width' }));
  expect(options.onEditMapping).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  expect(options.onDelete).toHaveBeenCalledExactlyOnceWith(['conn_irq']);
});

it('validates Verilog identifiers on form submission and lets Escape cancel a rename', () => {
  const options = props();
  render(<EdgeActionMenu {...options} />);
  const dialog = screen.getByRole('dialog');
  fireEvent.click(screen.getByRole('button', { name: 'Rename Net' }));
  const input = screen.getByRole<HTMLInputElement>('textbox', { name: 'Rename Net' });
  expect(input.value).toBe('sys_irq');
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply' });
  for (const invalid of ['', '1reset', 'sys-irq', ' sys_irq']) {
    fireEvent.change(input, { target: { value: invalid } });
    expect(apply.disabled).toBe(true);
    fireEvent.submit(dialog);
  }
  expect(options.onRenameNet).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: '_irq$3' } });
  expect(apply.disabled).toBe(false);
  fireEvent.submit(dialog);
  expect(options.onRenameNet).toHaveBeenCalledExactlyOnceWith(options.wire.netId, '_irq$3');
  fireEvent.click(screen.getByRole('button', { name: 'Rename Net' }));
  fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape' });
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(options.onClose).not.toHaveBeenCalled();
  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(options.onClose).toHaveBeenCalledOnce();
});

it('shows only applicable actions for read-only wires, buses, and inouts', () => {
  const options = props();
  const { rerender } = render(<EdgeActionMenu {...options} readOnly language="zh" />);
  expect(screen.getByRole('button', { name: '追踪路径' })).toBeTruthy();
  for (const name of ['重命名信号', '~ 取反', '位宽映射', '删除']) {
    expect(screen.queryByRole('button', { name })).toBeNull();
  }
  const onExpandMember = vi.fn();
  rerender(<EdgeActionMenu {...options} onExpandMember={onExpandMember} wire={{
    ...options.wire, isBus: true, label: 'APB · 5', connIds: ['a', 'b'],
    members: [
      { connId: 'a', netId: 'net:paddr', netName: 'paddr', sourceEndpoint: 'TOP:paddr', targetEndpoint: 'u_apb.paddr',
        signalKind: 'bus_ctrl', sourceWidth: 8, targetWidth: 8, invert: false, yamlLine: null, verilogLine: null,
        widthMapping: 'FULL', mappingLabel: '' },
      { connId: 'b', netId: 'net:pwrite', netName: 'pwrite', sourceEndpoint: 'TOP:pwrite', targetEndpoint: 'u_apb.pwrite',
        signalKind: 'bus_ctrl', sourceWidth: 1, targetWidth: 1, invert: false, yamlLine: null, verilogLine: null,
        widthMapping: 'FULL', mappingLabel: '' },
    ],
  }} />);
  expect(screen.getByRole('dialog', { name: 'APB · 5' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Rename Net' })).toBeNull();
  expect(screen.queryByRole('button', { name: '~ Invert' })).toBeNull();
  fireEvent.change(screen.getByRole('combobox', { name: 'Open signal' }), { target: { value: 'b' } });
  expect(onExpandMember).toHaveBeenCalledExactlyOnceWith('b');
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  expect(options.onDelete).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Delete 2 signals in APB?' }));
  expect(options.onDelete).toHaveBeenCalledExactlyOnceWith(['a', 'b']);
  rerender(<EdgeActionMenu {...options} onEditMapping={undefined} awaitResult error="Net name already exists"
    wire={{ ...options.wire, isInout: true }} />);
  expect(screen.getByRole('button', { name: 'Rename Net' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: '~ Invert' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Map Width' })).toBeNull();
  expect(screen.getByRole('alert').textContent).toBe('Net name already exists');
});
