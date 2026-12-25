import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { previewMapping, validModes, WidthMappingPopover } from './WidthMappingPopover';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('filters modes by direction and target width, and validates custom literals and slices', () => {
  const prompt = { source: 's', target: 't', sourceWidth: 4, targetWidth: 2, screenX: 0, screenY: 0,
    allowedMappings: ['EXTEND_SIGN', 'PART_SELECT', 'BIT_SELECT'] };
  expect(validModes(prompt)).toEqual(['PART_SELECT']);
  expect(validModes({ ...prompt, targetWidth: 1 })).toEqual(['PART_SELECT', 'BIT_SELECT']);
  expect(previewMapping('EXTEND_CUSTOM', 2, 4, '10', 0, 0)?.expression).toBe("{2'b10, src}");
  expect(previewMapping('EXTEND_CUSTOM', 2, 4, "3'b10", 0, 0)).toBeUndefined();
  expect(previewMapping('PART_SELECT', 4, 2, '', 3, 2)?.expression).toBe('src[3:2]');
  expect(previewMapping('PART_SELECT', 4, 2, '', 3, 1)).toBeUndefined();
  expect(previewMapping('BIT_SELECT', 4, 1, '', 0, 2)?.expression).toBe('src[2]');
});

it('previews the expression and submits the exact width-mapping fields', () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  const onApply = vi.fn();
  render(<WidthMappingPopover prompt={{ source: 'a', target: 'b', sourceWidth: 2, targetWidth: 4,
    allowedMappings: ['EXTEND_ZERO', 'EXTEND_CUSTOM'], screenX: 50, screenY: 60 }} language="en"
    onClose={vi.fn()} onApply={onApply} />);
  fireEvent.click(screen.getByRole('button', { name: 'EXTEND_CUSTOM' }));
  expect((screen.getByRole('button', { name: 'Apply & Sync Code' }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('Pad Bits'), { target: { value: '10' } });
  expect(screen.getByRole('status').textContent).toBe("{2'b10, src}");
  fireEvent.click(screen.getByRole('button', { name: 'Apply & Sync Code' }));
  expect(onApply).toHaveBeenCalledWith({ widthMapping: 'EXTEND_CUSTOM', customPad: "2'b10" });
});
