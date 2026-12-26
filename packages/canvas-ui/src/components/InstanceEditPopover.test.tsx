import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { acceptanceNodes } from '../preview/fixture';
import { InstanceEditPopover } from './InstanceEditPopover';

beforeEach(() => vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function props() {
  return {
    node: acceptanceNodes().find(({ id }) => id === 'u_fifo64')!, language: 'en' as const,
    x: 12, y: 24, existingNames: ['u_fifo64', 'u_apb'],
    onSave: vi.fn(), onDuplicate: vi.fn(), onDelete: vi.fn(), onClose: vi.fn(),
  };
}

it('allows the current name, rejects invalid and taken names, and saves complete parameter overrides', () => {
  const options = props();
  render(<InstanceEditPopover {...options} />);
  const name = screen.getByRole<HTMLInputElement>('textbox', { name: 'Instance Name' });
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply' });
  expect(name.value).toBe('u_fifo64');
  expect(apply.disabled).toBe(false);

  fireEvent.change(name, { target: { value: '1invalid' } });
  expect(apply.disabled).toBe(true);
  fireEvent.change(name, { target: { value: 'u_apb' } });
  expect(screen.getByRole('status').textContent).toMatch(/already exists/);
  fireEvent.submit(screen.getByRole('dialog'));
  expect(options.onSave).not.toHaveBeenCalled();

  fireEvent.change(name, { target: { value: 'u_fifo$wide' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'Value 1' }), { target: { value: '128' } });
  fireEvent.click(screen.getByRole('button', { name: 'Remove Parameter 2' }));
  fireEvent.click(screen.getByRole('button', { name: 'Add Parameter' }));
  expect(apply.disabled).toBe(true);
  const parameter = screen.getByRole('textbox', { name: 'Parameter Name 2' });
  fireEvent.change(parameter, { target: { value: 'DATA_WIDTH' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'Value 2' }), { target: { value: "8'd4" } });
  expect(parameter.getAttribute('aria-invalid')).toBe('true');
  expect(apply.disabled).toBe(true);
  fireEvent.change(parameter, { target: { value: 'DEPTH' } });
  fireEvent.click(apply);
  expect(options.onSave).toHaveBeenCalledExactlyOnceWith({
    instanceName: 'u_fifo64', newName: 'u_fifo$wide', params: { DATA_WIDTH: '128', DEPTH: "8'd4" },
  });
  expect(options.node.params).toEqual({ DATA_WIDTH: '64', ADDR_WIDTH: '6' });
});

it('duplicates the selected instance and requires a second click to delete it', () => {
  const options = props();
  render(<InstanceEditPopover {...options} language="zh" />);
  const dialog = screen.getByRole('dialog');
  fireEvent.click(screen.getByRole('button', { name: '复制实例' }));
  expect(options.onDuplicate).toHaveBeenCalledExactlyOnceWith('u_fifo64');
  fireEvent.click(screen.getByRole('button', { name: '删除实例' }));
  expect(options.onDelete).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: '确认删除？' })).toBeTruthy();
  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(screen.queryByRole('button', { name: '确认删除？' })).toBeNull();
  expect(options.onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '删除实例' }));
  fireEvent.click(screen.getByRole('button', { name: '确认删除？' }));
  expect(options.onDelete).toHaveBeenCalledExactlyOnceWith('u_fifo64');
  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(options.onClose).toHaveBeenCalledOnce();
});

it('starts a new draft when the selected instance changes', () => {
  const options = props();
  const { rerender } = render(<InstanceEditPopover {...options} />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Instance Name' }), { target: { value: 'draft' } });
  const node = acceptanceNodes().find(({ id }) => id === 'u_apb')!;
  rerender(<InstanceEditPopover {...options} node={node} />);
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'Instance Name' }).value).toBe('u_apb');
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'Parameter Name 1' }).value).toBe('ADDR_WIDTH');
});
