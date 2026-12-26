import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it } from 'vitest';
import type { SignalKind } from '../types';
import { SignalLegend } from './SignalLegend';

afterEach(cleanup);

it('orders the signal classes, shows counts and lets the user toggle or clear the active filter', () => {
  const counts = new Map<SignalKind, number>([
    ['signal', 8], ['inout', 1], ['bus_data', 2], ['clock', 3], ['irq', 4], ['bus_ctrl', 5], ['reset', 6], ['sv_interface', 2],
  ]);
  function Harness() {
    const [filter, setFilter] = useState<SignalKind | null>(null);
    return <SignalLegend counts={counts} language="en" activeFilter={filter} onFilter={setFilter} markerPrefix="test" />;
  }
  render(<Harness />);
  const legend = screen.getByRole('region', { name: 'Signal Legend' });
  const rows = within(within(legend).getByRole('list')).getAllByRole('button');
  expect(rows.map((row) => row.textContent)).toEqual([
    'Clock3', 'Reset6', 'Control Bus5', 'Data / MEM Bus2', 'IRQ / Sideband4', 'Inout (Bi-dir)1', 'SV Interface2', 'General Signal8',
  ]);
  const iface = within(legend).getByRole('button', { name: 'SV Interface 2' });
  expect(iface.querySelector('path')?.getAttribute('stroke-dasharray')).toBe('none');
  fireEvent.click(iface);
  expect(iface.getAttribute('aria-pressed')).toBe('true');
  const clock = within(legend).getByRole('button', { name: 'Clock 3' });
  fireEvent.click(clock);
  expect(clock.getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(clock);
  expect(clock.getAttribute('aria-pressed')).toBe('false');
  expect(within(legend).queryByRole('button', { name: 'All' })).toBeNull();

  fireEvent.click(clock);
  fireEvent.click(within(legend).getByRole('button', { name: 'Collapse Signal Legend' }));
  expect(within(legend).queryByRole('list')).toBeNull();
  expect(within(legend).getByRole('button', { name: 'Expand Signal Legend' }).getAttribute('aria-expanded')).toBe('false');
  fireEvent.click(within(legend).getByRole('button', { name: 'All' }));
  fireEvent.click(within(legend).getByRole('button', { name: 'Expand Signal Legend' }));
  expect(within(legend).getByRole('button', { name: 'Clock 3' }).getAttribute('aria-pressed')).toBe('false');
});

it('localizes the legend and shows only signal kinds on the canvas', () => {
  render(<SignalLegend counts={new Map([['inout', 1], ['sv_interface', 2]])} language="zh" activeFilter={null} onFilter={() => {}} markerPrefix="test" />);
  expect(screen.getByRole('region', { name: '信号图例' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Inout 双向 1' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'SV 接口 2' })).toBeTruthy();
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
});
