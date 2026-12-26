import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { Issue, OpenProgress } from '../types';
import { SmartOpenBar } from './SmartOpenBar';

afterEach(cleanup);

it('renders cancellable scan progress across phases and disables repeat cancel clicks', () => {
  const onCancel = vi.fn();
  const progress: OpenProgress = { type: 'openProgress', scanId: 'scan-1', phase: 'parse', done: 4, total: 10 };
  const { rerender } = render(<SmartOpenBar progress={progress} language="en" onCancel={onCancel} />);

  const step = screen.getByText('Parsing units');
  expect(step.getAttribute('aria-current')).toBe('step');
  expect(screen.getByText('Scanning files').getAttribute('data-done')).toBe('true');
  expect(screen.getByText('Building hierarchy').getAttribute('data-done')).toBe('false');
  const bar = screen.getByRole<HTMLProgressElement>('progressbar', { name: 'Parsing units' });
  expect(bar.value).toBe(4);
  expect(bar.max).toBe(10);

  const cancel = screen.getByRole<HTMLButtonElement>('button', { name: 'Cancel' });
  fireEvent.click(cancel);
  expect(onCancel).toHaveBeenCalledExactlyOnceWith('scan-1');
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Cancelling…' }).disabled).toBe(true);

  rerender(<SmartOpenBar progress={{ type: 'openProgress', scanId: 'scan-2', phase: 'elaborate', done: 1 }}
    language="zh" onCancel={onCancel} />);
  expect(screen.getByText('建立层次').getAttribute('aria-current')).toBe('step');
  fireEvent.click(screen.getByRole('button', { name: '取消' }));
  expect(onCancel).toHaveBeenLastCalledWith('scan-2');
});

it('shows draft and inspect status pills with Save as .soc.yaml and expandable issues', () => {
  const onSave = vi.fn();
  const issues: Issue[] = [
    { code: 'UNRESOLVED_MOD', severity: 'warning', message: 'Blackbox module u_phy', path: 'rtl/top.sv', line: 42 },
    { code: 'BAD_EXPR', severity: 'error', message: 'Unsupported generate', expression: 'gen_lane[i]' },
  ];
  const { rerender } = render(
    <SmartOpenBar mode="draft" issues={issues} language="en" onCancel={vi.fn()} onSave={onSave} />,
  );

  expect(screen.getByText('Draft (Unsaved)')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Save as .soc.yaml' }));
  expect(onSave).toHaveBeenCalledOnce();

  const issueToggle = screen.getByRole('button', { name: '2 issues' });
  expect(issueToggle.getAttribute('aria-expanded')).toBe('false');
  fireEvent.click(issueToggle);
  expect(issueToggle.getAttribute('aria-expanded')).toBe('true');
  expect(screen.getByText('rtl/top.sv:42')).toBeTruthy();
  expect(screen.getByText('gen_lane[i]')).toBeTruthy();

  rerender(<SmartOpenBar mode="inspect" issues={issues} language="zh" error="Save failed"
    pending onCancel={vi.fn()} onSave={onSave} />);
  expect(screen.getByText('只读透视')).toBeTruthy();
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '另存为 .soc.yaml' }).disabled).toBe(true);
  expect(screen.getByRole('button', { name: '2 个问题' })).toBeTruthy();
  expect(screen.getByRole('alert').textContent).toBe('Save failed');

  rerender(<SmartOpenBar mode="existing" language="en" onCancel={vi.fn()} />);
  expect(screen.queryByRole('button')).toBeNull();
});
