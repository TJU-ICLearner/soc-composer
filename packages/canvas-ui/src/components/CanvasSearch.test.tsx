import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { acceptanceEdges, acceptanceNodes } from '../preview/fixture';
import { CanvasSearch } from './CanvasSearch';

afterEach(cleanup);

function props() {
  const [wire, bus] = acceptanceEdges();
  return {
    open: true, language: 'en' as const, nodes: acceptanceNodes(),
    edges: [{ ...wire, netName: 'sys_clk' }, { ...bus, isBus: true, label: 'APB · 5' }],
    onSelectNode: vi.fn(), onSelectEdge: vi.fn(), onClose: vi.fn(),
  };
}

it('ranks exact matches before prefixes and substrings and navigates the active option', () => {
  const options = props();
  const extraNode = { ...options.nodes[0], kind: 'ip' as const, busGroups: [] };
  options.nodes.unshift({ ...extraNode, id: 'ctrl_u_fifo', title: 'ctrl_u_fifo' });
  render(<CanvasSearch {...options} />);
  const input = screen.getByRole('combobox', { name: 'Search IP, port, or net…' });
  expect(document.activeElement).toBe(input);
  fireEvent.change(input, { target: { value: '  U_FIFO  ' } });
  const choices = screen.getAllByRole('option');
  expect(choices[0].textContent).toBe('IPu_fifofifo');
  expect(choices[1].textContent).toBe('IPu_fifo64fifo');
  expect(within(choices.at(-1)!).getByText('ctrl_u_fifo')).toBeTruthy();
  fireEvent.keyDown(input, { key: 'ArrowUp' });
  expect(input.getAttribute('aria-activedescendant')).toBe(choices.at(-1)?.id);
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  expect(input.getAttribute('aria-activedescendant')).toBe(choices[0].id);
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(options.onSelectNode).toHaveBeenCalledExactlyOnceWith('u_fifo64');
  expect(options.onClose).toHaveBeenCalledOnce();
});

it('finds modules, folded pins, top ports, wire names, and bus labels', () => {
  const options = props();
  render(<CanvasSearch {...options} />);
  const input = screen.getByRole('combobox');
  function find(query: string, category: string, text: string) {
    fireEvent.change(input, { target: { value: query } });
    const option = screen.getAllByRole('option').find((choice) =>
      within(choice).queryByText(category) && within(choice).queryByText(text));
    expect(option).toBeDefined();
    fireEvent.click(option!);
  }
  find('SRAM_CTRL', 'IP', 'u_sram_ctrl');
  expect(options.onSelectNode).toHaveBeenLastCalledWith('u_sram_ctrl');
  find('paddr', 'PIN', 'u_apb.paddr');
  expect(options.onSelectNode).toHaveBeenLastCalledWith('u_apb', 'u_apb.paddr');
  find('TOP:CLK_IN', 'TOP', 'TOP:clk_in');
  expect(options.onSelectNode).toHaveBeenLastCalledWith('top_inputs', 'TOP:clk_in');
  find('sys_CLK', 'NET', 'sys_clk');
  expect(options.onSelectEdge).toHaveBeenLastCalledWith(options.edges[0].id);
  find('apb · 5', 'NET', 'APB · 5');
  expect(options.onSelectEdge).toHaveBeenLastCalledWith(options.edges[1].id);
});

it('uses Chinese labels, closes with Escape, and clears the query when reopened', () => {
  const options = props();
  const { rerender } = render(<CanvasSearch {...options} language="zh" />);
  const input = screen.getByRole<HTMLInputElement>('combobox', { name: '搜索 IP、端口或信号名…' });
  fireEvent.change(input, { target: { value: 'unknown signal' } });
  expect(screen.getByRole('status').textContent).toBe('未找到匹配项');
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(options.onSelectNode).not.toHaveBeenCalled();
  expect(options.onSelectEdge).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: 'Escape' });
  expect(options.onClose).toHaveBeenCalledOnce();
  rerender(<CanvasSearch {...options} open={false} language="zh" />);
  expect(screen.queryByRole('dialog')).toBeNull();
  rerender(<CanvasSearch {...options} language="zh" />);
  expect(screen.getByRole<HTMLInputElement>('combobox').value).toBe('');
});
