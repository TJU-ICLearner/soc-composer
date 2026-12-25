import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { HierarchyContext } from '../types';
import { BreadcrumbBar } from './BreadcrumbBar';

afterEach(cleanup);

const context: HierarchyContext = {
  mode: 'readonly_rtl', canPromoteEditable: true,
  breadcrumb: [
    { instance: 'peri_subsys_top', module: 'peri_subsys_top' },
    { instance: 'u_dma', module: 'dma_top' },
    { instance: 'u_fifo', module: 'dma_fifo' },
  ],
};

it('renders the current module and emits exact depths and promotion', () => {
  const post = vi.fn();
  const onNavigate = (depth: number) => post({ type: 'navigateBreadcrumb', depth });
  const onPromote = () => post({ type: 'promoteSubProject' });
  const { rerender } = render(<BreadcrumbBar context={context} language="en" onNavigate={onNavigate} onPromote={onPromote} />);
  expect(screen.getByText('u_fifo (dma_fifo)').getAttribute('aria-current')).toBe('location');
  expect(screen.queryByRole('button', { name: 'u_fifo (dma_fifo)' })).toBeNull();
  expect(screen.getByText('Inspect · Read-only')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: '← Back' }));
  fireEvent.click(screen.getByRole('button', { name: 'peri_subsys_top' }));
  fireEvent.click(screen.getByRole('button', { name: 'u_dma (dma_top)' }));
  fireEvent.click(screen.getByRole('button', { name: 'Make Editable' }));
  expect(post.mock.calls.flat()).toEqual([
    { type: 'navigateBreadcrumb', depth: 1 },
    { type: 'navigateBreadcrumb', depth: 0 },
    { type: 'navigateBreadcrumb', depth: 1 },
    { type: 'promoteSubProject' },
  ]);

  rerender(<BreadcrumbBar context={{ ...context, canPromoteEditable: false }} language="zh" onNavigate={onNavigate} onPromote={onPromote} />);
  expect(screen.getByText('只读透视')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '转为可编辑' })).toBeNull();

  rerender(<BreadcrumbBar context={{ ...context, mode: 'editable' }} language="zh" onNavigate={onNavigate} onPromote={onPromote} />);
  expect(screen.getByText('可编辑子画布')).toBeTruthy();
  expect(screen.getByRole('button', { name: '← 返回上层' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: '转为可编辑' })).toBeNull();

  rerender(<BreadcrumbBar context={{ ...context, breadcrumb: context.breadcrumb.slice(0, 1) }}
    language="zh" onNavigate={onNavigate} onPromote={onPromote} />);
  expect(screen.queryByRole('navigation')).toBeNull();
});
