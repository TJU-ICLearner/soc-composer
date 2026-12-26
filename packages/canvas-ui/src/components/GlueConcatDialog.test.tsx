import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { GlueConcatDialog } from './GlueConcatDialog';

afterEach(cleanup);

function props() {
  return {
    open: true, language: 'en' as const, targetEndpoint: 'TOP:debug_status', targetWidth: 4,
    candidateDrivers: [
      { endpoint: 'u_dma.dma_irq', label: 'DMA interrupt', width: 2 },
      { endpoint: 'u_uart.uart_irq', label: 'UART interrupt', width: 2 },
      { endpoint: 'u_gpio.gpio_data', label: 'GPIO data', width: 3 },
    ],
    onApply: vi.fn(), onClose: vi.fn(),
  };
}

function add(endpoint: string) {
  fireEvent.change(screen.getByRole('combobox', { name: 'Source Signal' }), { target: { value: endpoint } });
  fireEvent.click(screen.getByRole('button', { name: 'Add' }));
}

it('counts widths live and applies sources in the previewed MSB-to-LSB order', () => {
  const options = props();
  render(<GlueConcatDialog {...options} />);
  const [dma, uart] = options.candidateDrivers;
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply' });
  const preview = screen.getByLabelText('Verilog Preview');
  expect(apply.disabled).toBe(true);
  add(dma.endpoint);
  expect(screen.getByText('2 / 4 bits')).toBeTruthy();
  expect(screen.queryByRole('option', { name: 'DMA interrupt · 2 bits' })).toBeNull();
  expect(apply.disabled).toBe(true);
  fireEvent.submit(screen.getByRole('dialog'));
  expect(options.onApply).not.toHaveBeenCalled();

  add(uart.endpoint);
  expect(preview.textContent).toBe('{u_dma.dma_irq, u_uart.uart_irq}');
  expect(screen.getByText('4 / 4 bits')).toBeTruthy();
  expect(apply.disabled).toBe(false);
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Move Up u_dma.dma_irq' }).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: 'Move Up u_uart.uart_irq' }));
  expect(preview.textContent).toBe('{u_uart.uart_irq, u_dma.dma_irq}');
  fireEvent.click(apply);
  expect(options.onApply).toHaveBeenCalledExactlyOnceWith(options.targetEndpoint, [uart.endpoint, dma.endpoint]);
  fireEvent.click(screen.getByRole('button', { name: 'Move Down u_uart.uart_irq' }));
  expect(preview.textContent).toBe('{u_dma.dma_irq, u_uart.uart_irq}');
});

it('rejects over-width concatenations and restores removed sources to the picker', () => {
  const options = props();
  const candidates = [...options.candidateDrivers, { endpoint: options.targetEndpoint, width: 4, label: 'Target' },
    { endpoint: 'invalid.zero', width: 0, label: 'Invalid' }];
  render(<GlueConcatDialog {...options} candidateDrivers={candidates} />);
  const picker = screen.getByRole('combobox');
  expect(within(picker).getAllByRole('option')).toHaveLength(4);
  options.candidateDrivers.forEach(({ endpoint }) => add(endpoint));
  const apply = screen.getByRole<HTMLButtonElement>('button', { name: 'Apply' });
  expect(screen.getByText('7 / 4 bits')).toBeTruthy();
  expect(apply.disabled).toBe(true);
  fireEvent.click(screen.getByRole('button', { name: 'Remove u_gpio.gpio_data' }));
  expect(apply.disabled).toBe(false);
  expect(within(picker).getByRole('option', { name: 'GPIO data · 3 bits' })).toBeTruthy();
});

it('localizes controls and clears selections on close and reopen', () => {
  const options = props();
  const { rerender } = render(<GlueConcatDialog {...options} language="zh" />);
  const picker = screen.getByRole('combobox', { name: '源信号' });
  fireEvent.change(picker, { target: { value: options.candidateDrivers[0].endpoint } });
  fireEvent.click(screen.getByRole('button', { name: '添加' }));
  expect(screen.getByText('2 / 4 位')).toBeTruthy();
  fireEvent.keyDown(picker, { key: 'Escape' });
  expect(options.onClose).toHaveBeenCalledOnce();
  rerender(<GlueConcatDialog {...options} open={false} language="zh" />);
  expect(screen.queryByRole('dialog')).toBeNull();
  rerender(<GlueConcatDialog {...options} language="zh" />);
  expect(screen.getByText('0 / 4 位')).toBeTruthy();
});
