import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { StitchPlan } from '../types';
import { StitchReview } from './StitchReview';

afterEach(cleanup);

function samplePlan(): StitchPlan {
  return {
    planId: 'plan-1',
    fingerprint: 'fp-1',
    planned: 3,
    skipped: 2,
    unmatched: ['u_gpio.spare_in'],
    issues: [{ code: 'MULTI_CLK', severity: 'warning', message: 'Two clock domains detected' }],
    rows: [
      { id: 'r_clk', source: 'u_clk.clk_out', target: 'u_apb.pclk', rule: 'clk-rst', reason: 'Unique clock source',
        status: 'ready', confidence: 'high', checked: true, sourceWidth: 1, targetWidth: 1, allowedMappings: [] },
      { id: 'r_bus', source: 'TOP:paddr', target: 'u_apb.paddr', rule: 'bus', reason: 'APB interface match',
        status: 'ready', confidence: 'medium', checked: true, sourceWidth: 8, targetWidth: 8, allowedMappings: [] },
      { id: 'r_exact', source: 'u_dma.irq', target: 'TOP:irq', rule: 'exact', reason: 'Exact signal match',
        status: 'ready', confidence: 'high', checked: true, sourceWidth: 1, targetWidth: 1, allowedMappings: [] },
      { id: 'r_width', source: 'u_fifo.dout', target: 'TOP:dout', rule: 'exact', reason: '32b to 8b mismatch',
        status: 'width', confidence: 'medium', checked: false, sourceWidth: 32, targetWidth: 8,
        allowedMappings: ['TRUNCATE', 'PART_SELECT'] },
      { id: 'r_blocked', source: 'u_a.data', target: 'u_b.data', rule: 'exact', reason: 'Ambiguous drivers (u_a, u_c)',
        status: 'blocked', confidence: 'low', checked: false, sourceWidth: 8, targetWidth: 8, allowedMappings: [] },
    ],
  };
}

it('categorizes rows, defaults to high-confidence ready rows, supports inline width mapping, and applies choices', () => {
  const onHighlight = vi.fn();
  const onApply = vi.fn();
  const onClose = vi.fn();
  render(<StitchReview plan={samplePlan()} language="en" onHighlight={onHighlight} onApply={onApply} onClose={onClose} />);

  for (const heading of ['Clock / Reset', 'Bus', 'Exact Signal', 'Width Mismatch', 'Blocked / Ambiguous']) {
    expect(screen.getByRole('heading', { name: heading })).toBeTruthy();
  }
  const clkBox = screen.getByRole<HTMLInputElement>('checkbox', { name: 'u_clk.clk_out → u_apb.pclk' });
  const busBox = screen.getByRole<HTMLInputElement>('checkbox', { name: 'TOP:paddr → u_apb.paddr' });
  const widthBox = screen.getByRole<HTMLInputElement>('checkbox', { name: 'u_fifo.dout → TOP:dout' });
  const blockedBox = screen.getByRole<HTMLInputElement>('checkbox', { name: 'u_a.data → u_b.data' });
  expect(clkBox.checked).toBe(true);
  expect(busBox.checked).toBe(false);
  expect(widthBox.checked).toBe(false);
  expect(blockedBox.disabled).toBe(true);

  fireEvent.click(screen.getByRole('button', { name: 'u_clk.clk_out → u_apb.pclk' }));
  expect(onHighlight).toHaveBeenCalledExactlyOnceWith('u_clk.clk_out', 'u_apb.pclk');

  fireEvent.click(screen.getByRole('button', { name: 'Select All Ready' }));
  expect(busBox.checked).toBe(true);

  const picker = screen.getByRole('combobox', { name: 'Select width mapping' });
  fireEvent.change(picker, { target: { value: 'PART_SELECT' } });
  expect(widthBox.checked).toBe(true);
  fireEvent.change(screen.getByRole('spinbutton', { name: 'MSB' }), { target: { value: '15' } });
  fireEvent.change(screen.getByRole('spinbutton', { name: 'LSB' }), { target: { value: '8' } });

  fireEvent.click(screen.getByRole('button', { name: 'Apply Selected (4)' }));
  expect(onApply).toHaveBeenCalledExactlyOnceWith([
    { id: 'r_clk' },
    { id: 'r_bus' },
    { id: 'r_exact' },
    { id: 'r_width', widthMapping: 'PART_SELECT', msb: 15, lsb: 8, customPad: undefined },
  ]);

  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  expect(onClose).toHaveBeenCalledOnce();
});

it('shows empty-state guidance, scope replan, error alerts, and Chinese labels', () => {
  const onReplan = vi.fn();
  const emptyPlan: StitchPlan = {
    planId: 'plan-empty', fingerprint: 'fp-2', planned: 0, skipped: 1, unmatched: ['u_a.x'], issues: [],
    rows: [{ id: 'r_1', source: 'u_a.d', target: 'u_b.d', rule: 'exact', reason: 'Destination has Tie value',
      status: 'blocked', confidence: 'low', checked: false, sourceWidth: 1, targetWidth: 1, allowedMappings: [] }],
  };
  render(<StitchReview plan={emptyPlan} language="zh" error="计划已过期" owners={['u_a', 'u_b']}
    onHighlight={vi.fn()} onApply={vi.fn()} onClose={vi.fn()} onReplan={onReplan} />);

  expect(screen.getByRole('status').textContent).toContain('没有就绪的连接');
  expect(screen.getByRole('alert').textContent).toBe('计划已过期');
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '应用所选 (0)' }).disabled).toBe(true);

  fireEvent.click(screen.getByRole('checkbox', { name: 'u_a' }));
  fireEvent.change(screen.getByRole('textbox', { name: '时钟域 · u_a' }), { target: { value: 'sys_clk' } });
  fireEvent.click(screen.getByRole('button', { name: '重新规划' }));
  expect(onReplan).toHaveBeenCalledExactlyOnceWith(['u_a'], { u_a: 'sys_clk' });
});
