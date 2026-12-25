import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { TieOffPopover } from './TieOffPopover';

const prompt = { endpoint: 'u_ip.enable', portName: 'enable', width: 8, tieOff: '', screenX: 0, screenY: 0 };

beforeEach(() => { vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} }); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it.each([
  { width: 1, zero: "1'b0", ones: "1'b1" },
  { width: 8, zero: "8'b0", ones: "8'hFF" },
  { width: 32, zero: "32'b0", ones: "32'hFFFFFFFF" },
  { width: 3, zero: "3'b0", ones: "'1" },
])('provides zero and all-ones presets for a $width-bit input', ({ width, zero, ones }) => {
  const onApply = vi.fn();
  render(<TieOffPopover prompt={{ ...prompt, width }} language="en" onClose={vi.fn()} onApply={onApply} />);
  expect(screen.getByRole('dialog', { name: 'Tie-Off Value · enable' })).toBeTruthy();
  expect(screen.getByText(`${width}b`)).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Clear' })).toBeNull();
  const input = screen.getByRole<HTMLInputElement>('textbox', { name: 'Verilog literal' });
  fireEvent.click(screen.getByRole('button', { name: `Zero ${zero}` }));
  expect(input.value).toBe(zero);
  fireEvent.click(screen.getByRole('button', { name: `Ones ${ones}` }));
  expect(input.value).toBe(ones);
  fireEvent.click(screen.getByRole('button', { name: 'Apply Tie-Off' }));
  expect(onApply).toHaveBeenCalledWith({ type: 'setTieOff', endpoint: prompt.endpoint, value: ones });
});

it('validates Verilog literals live and clears the existing value through the same message', () => {
  const onApply = vi.fn();
  const onClose = vi.fn();
  render(<TieOffPopover prompt={{ ...prompt, tieOff: "8'hA5" }} language="en" onApply={onApply} onClose={onClose} />);
  const input = screen.getByRole<HTMLInputElement>('textbox', { name: 'Verilog literal' });
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply Tie-Off' });
  expect(input.value).toBe("8'hA5");

  for (const value of ['reset', "8'qFF", "8'h", '-1', "'9"]) {
    fireEvent.change(input, { target: { value } });
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByRole('status').textContent).toBe('Enter a valid Verilog literal.');
    expect(apply.disabled).toBe(true);
    fireEvent.submit(screen.getByRole('dialog'));
  }
  expect(onApply).not.toHaveBeenCalled();
  for (const value of ["8'hA5", "4'b1010", "32'd0", "'0", "'1", "'X", '42', "12'O7_xZ?"]) {
    fireEvent.change(input, { target: { value } });
    expect(input.getAttribute('aria-invalid')).toBe('false');
    expect(apply.disabled).toBe(false);
    fireEvent.click(apply);
    expect(onApply).toHaveBeenLastCalledWith({ type: 'setTieOff', endpoint: prompt.endpoint, value });
  }
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(onApply).toHaveBeenLastCalledWith({ type: 'setTieOff', endpoint: prompt.endpoint, value: '' });
  fireEvent.keyDown(input, { key: 'Escape' });
  expect(onClose).toHaveBeenCalledOnce();
});

it('clamps the localized popover within the canvas at a bottom-right anchor', () => {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(320);
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(280);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(160);
  render(<TieOffPopover prompt={{ ...prompt, tieOff: "8'b0", screenX: 390, screenY: 310 }}
    language="zh" onClose={vi.fn()} onApply={vi.fn()} />);
  const dialog = screen.getByRole('dialog', { name: 'Tie 值 · enable' });
  expect(dialog.style.left).toBe('96px');
  expect(dialog.style.top).toBe('152px');
  expect(screen.getByRole('button', { name: '应用 Tie 值' })).toBeTruthy();
  expect(screen.getByRole('button', { name: '清除 Tie 值' })).toBeTruthy();
  expect(dialog.textContent).not.toContain('\u7ed1值');
});
