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

it('displays parameter metadata, previews affected connections, and blocks apply on preview errors', () => {
  const options = props();
  const onPreview = vi.fn();
  const { rerender } = render(<InstanceEditPopover {...options} onPreview={onPreview} />);
  const name = screen.getByRole<HTMLInputElement>('textbox', { name: 'Instance Name' });
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply' });
  const previewBtn = screen.getByRole<HTMLButtonElement>('button', { name: 'Preview Changes' });
  expect(name.value).toBe('u_fifo64');
  expect(apply.disabled).toBe(true);
  expect(screen.getByText('DATA_WIDTH')).toBeTruthy();
  expect(screen.getByText('32')).toBeTruthy();

  fireEvent.change(name, { target: { value: '1invalid' } });
  expect(previewBtn.disabled).toBe(true);
  fireEvent.change(name, { target: { value: 'u_apb' } });
  expect(screen.getByRole('status').textContent).toMatch(/already exists/);
  fireEvent.submit(screen.getByRole('dialog'));
  expect(options.onSave).not.toHaveBeenCalled();

  fireEvent.change(name, { target: { value: 'u_fifo$wide' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'DATA_WIDTH Override' }), { target: { value: '128' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'ADDR_WIDTH Override' }), { target: { value: '' } });
  fireEvent.click(previewBtn);
  expect(onPreview).toHaveBeenCalledExactlyOnceWith({
    instanceName: 'u_fifo64', newName: 'u_fifo$wide', params: { DATA_WIDTH: '128' },
  });

  const ctx = { sessionId: 's1', revision: 1, instancePath: [] };
  rerender(<InstanceEditPopover {...options} onPreview={onPreview} preview={{
    type: 'instancePreview', ctx, requestId: 'r1',
    parameters: [{ name: 'DATA_WIDTH', defaultExpr: '32', effective: '128', overridable: true }],
    affectedConnIds: ['conn_1'],
    issues: [{ code: 'BAD_PARAM', severity: 'error', message: 'DATA_WIDTH exceeds limit' }],
  }} />);
  expect(screen.getByText('1 affected connection')).toBeTruthy();
  expect(screen.getByText('DATA_WIDTH exceeds limit')).toBeTruthy();
  expect(apply.disabled).toBe(true);

  rerender(<InstanceEditPopover {...options} onPreview={onPreview} preview={{
    type: 'instancePreview', ctx, requestId: 'r2',
    parameters: [
      { name: 'DATA_WIDTH', defaultExpr: '32', effective: '128', overridable: true },
      { name: 'ADDR_WIDTH', defaultExpr: '4', effective: '4', overridable: true },
    ],
    affectedConnIds: ['conn_1', 'conn_2'],
    issues: [],
  }} />);
  expect(screen.getByText('2 affected connections')).toBeTruthy();
  expect(apply.disabled).toBe(false);
  fireEvent.click(apply);
  expect(options.onSave).toHaveBeenCalledExactlyOnceWith({
    instanceName: 'u_fifo64', newName: 'u_fifo$wide', params: { DATA_WIDTH: '128' },
  });
  expect(options.node.params).toEqual({ DATA_WIDTH: '64', ADDR_WIDTH: '6' });
});

it('supports legacy free-form parameter editing when node.parameters metadata is absent', () => {
  const options = props();
  const legacyNode = { ...options.node, parameters: undefined };
  render(<InstanceEditPopover {...options} node={legacyNode} />);
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply' });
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
    instanceName: 'u_fifo64', newName: 'u_fifo64', params: { DATA_WIDTH: '128', DEPTH: "8'd4" },
  });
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
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'ADDR_WIDTH Override' }).value).toBe('8');
});
