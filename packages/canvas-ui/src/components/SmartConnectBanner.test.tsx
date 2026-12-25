import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { SmartConnectMismatch } from '../types';
import { SmartConnectBanner } from './SmartConnectBanner';

afterEach(cleanup);

const mismatches: SmartConnectMismatch[] = [
  { source: 'u_fifo.dout', target: 'TOP:debug', sourceWidth: 32, targetWidth: 2, allowedMappings: ['PART_SELECT'],
    rule: 'WIDTH_MISMATCH', reason: 'Source is wider than target.' },
  { source: 'TOP:en', target: 'u_gpio.oe', sourceWidth: 6, targetWidth: 8, allowedMappings: ['EXTEND_ZERO'],
    rule: 'WIDTH_MISMATCH', reason: 'Target is wider than source.' },
];

it('lists skipped pairs and passes the selected pair and click location to the mapper', () => {
  const onMapWidth = vi.fn();
  const onClose = vi.fn();
  const props = { applied: 3, widthMismatches: mismatches, onMapWidth, onClose };
  const { rerender } = render(<SmartConnectBanner {...props} language="en" />);
  const banner = screen.getByRole('region', { name: 'Smart Connect: 3 connected, 2 skipped due to width mismatch' });
  const rows = within(banner).getAllByRole('listitem');
  expect(rows[0].textContent).toContain('u_fifo.dout (32b) → TOP:debug (2b)');
  expect(rows[1].textContent).toContain('TOP:en (6b) → u_gpio.oe (8b)');
  fireEvent.click(within(rows[1]).getByRole('button', { name: 'Map Width' }), { clientX: 354, clientY: 271 });
  expect(onMapWidth).toHaveBeenCalledWith(mismatches[1], 354, 271);
  fireEvent.click(within(banner).getByRole('button', { name: 'Close' }));
  expect(onClose).toHaveBeenCalledOnce();

  rerender(<SmartConnectBanner {...props} language="zh" />);
  expect(screen.getByRole('region', { name: '智能连线：已连 3 条，2 条因位宽不齐跳过' })).toBeTruthy();
  expect(screen.getAllByRole('button', { name: '配置位宽' })).toHaveLength(2);
  rerender(<SmartConnectBanner {...props} widthMismatches={[]} language="zh" />);
  expect(screen.queryByRole('region')).toBeNull();
});
