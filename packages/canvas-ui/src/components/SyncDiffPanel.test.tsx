import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { IpSyncDiffPayload } from '../types';
import { SyncDiffPanel } from './SyncDiffPanel';

afterEach(cleanup);

const fifoDiff: IpSyncDiffPayload = {
  hasChanges: true,
  modules: [{ module: 'fifo', addedPorts: [{ portName: 'wr_enable', direction: 'INPUT', range: '', width: 1 }],
    removedPorts: [{ portName: 'wr_en', direction: 'INPUT', range: '', width: 1 }],
    widthChangedPorts: [{ portName: 'din', oldWidth: 8, newWidth: 16 }],
    directionChangedPorts: [{ portName: 'mode', oldDirection: 'INPUT', newDirection: 'OUTPUT' }] }],
  affectedConnections: [{ connId: 'c1', source: 'TOP:wr_en', destination: 'u_fifo.wr_en', netName: 'write_enable' }],
  suggestedRenames: [{ oldPort: 'u_fifo.wr_en', newPort: 'u_fifo.wr_enable', confidence: 0.9 }, ['u_fifo.old', 'u_fifo.new']],
};

it('shows the IP changes and affected nets and applies only selected rename pairs', () => {
  const onApply = vi.fn();
  render(<SyncDiffPanel diff={fifoDiff} language="en" onApply={onApply} onClose={vi.fn()} />);
  expect(screen.getByRole('dialog', { name: 'IP Upgrade Sync Diff' })).toBeTruthy();
  for (const title of ['fifo', '+ Added', '− Removed', '↔ Width Changed', '↔ Direction Changed', 'Affected Nets (1)']) {
    expect(screen.getByRole('heading', { name: title })).toBeTruthy();
  }
  expect(screen.getByText('din · 8 → 16')).toBeTruthy();
  expect(screen.getByText('TOP:wr_en → u_fifo.wr_en')).toBeTruthy();
  const [first, second] = screen.getAllByRole<HTMLInputElement>('checkbox');
  expect(first.checked).toBe(false);
  fireEvent.click(first);
  fireEvent.click(second);
  fireEvent.click(second);
  fireEvent.click(screen.getByRole('button', { name: 'Apply Sync' }));
  expect(onApply).toHaveBeenCalledWith([['u_fifo.wr_en', 'u_fifo.wr_enable']]);
});

it('localizes progress, disables editing while pending, and reports errors and no-change results', () => {
  const onClose = vi.fn();
  const props = { language: 'zh' as const, onApply: vi.fn(), onClose };
  const { rerender } = render(<SyncDiffPanel {...props} pending />);
  expect(screen.getByRole('status').textContent).toBe('正在检查 IP 变更…');
  rerender(<SyncDiffPanel {...props} diff={fifoDiff} pending />);
  expect(screen.getAllByRole<HTMLInputElement>('checkbox').every(({ disabled }) => disabled)).toBe(true);
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '应用同步' }).disabled).toBe(true);
  rerender(<SyncDiffPanel {...props} diff={{ hasChanges: false, modules: [], affectedConnections: [], suggestedRenames: [] }}
    error="Disk changed" />);
  expect(screen.getByRole('status').textContent).toBe('没有需要同步的 IP 变更。');
  expect(screen.getByRole('alert').textContent).toBe('Disk changed');
  expect(screen.queryByRole('button', { name: '应用同步' })).toBeNull();
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  expect(onClose).toHaveBeenCalledOnce();
});
