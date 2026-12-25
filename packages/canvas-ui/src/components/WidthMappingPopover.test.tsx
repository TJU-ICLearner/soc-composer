import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { previewMapping, validModes, WidthMappingPopover } from './WidthMappingPopover';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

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

it('keeps the Smart Connect banner clear when the mapping button is near the canvas corner', () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(640);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(400);
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(280);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(160);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return this.classList.contains('smart-connect-banner') ? new DOMRect(35, 295, 570, 89) : new DOMRect(0, 0, 640, 400);
  });
  render(<>
    <section className="smart-connect-banner" />
    <WidthMappingPopover prompt={{ source: 'a', target: 'b', sourceWidth: 8, targetWidth: 1,
      allowedMappings: ['TRUNCATE'], screenX: 563, screenY: 350 }} language="en" onClose={vi.fn()} onApply={vi.fn()} />
  </>);
  const dialog = screen.getByRole('dialog');
  expect(parseFloat(dialog.style.top) + 160).toBeLessThan(295);
});

it.each([
  { sourceWidth: 8, targetWidth: 2, allowedMappings: ['TRUNCATE', 'PART_SELECT'],
    initialMapping: 'PART_SELECT', initialMsb: 5, initialLsb: 4, expression: 'src[5:4]', fields: { msb: 5, lsb: 4 } },
  { sourceWidth: 8, targetWidth: 1, allowedMappings: ['TRUNCATE', 'BIT_SELECT'],
    initialMapping: 'BIT_SELECT', initialLsb: 0, expression: 'src[0]', fields: { lsb: 0 } },
  { sourceWidth: 2, targetWidth: 4, allowedMappings: ['EXTEND_ZERO', 'EXTEND_CUSTOM'],
    initialMapping: 'EXTEND_CUSTOM', initialPad: "2'bxz", expression: "{2'bxz, src}", fields: { customPad: "2'bxz" } },
])('loads the existing $initialMapping values and marks the submission as a replacement', ({ expression, fields, ...prompt }) => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  const onApply = vi.fn();
  render(<WidthMappingPopover prompt={{ ...prompt, source: 'a', target: 'b', screenX: 0, screenY: 0, replaceExisting: true }}
    language="en" onApply={onApply} onClose={vi.fn()} />);
  expect(screen.getByRole('button', { name: prompt.initialMapping }).getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByRole('status').textContent).toBe(expression);
  fireEvent.click(screen.getByRole('button', { name: 'Apply & Sync Code' }));
  expect(onApply).toHaveBeenCalledWith({ widthMapping: prompt.initialMapping, ...fields, replaceExisting: true });
});
