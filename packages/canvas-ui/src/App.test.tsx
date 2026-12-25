import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App } from './App';
import { HostBridge } from './bridge';
import { acceptanceEdges, acceptanceNodes, acceptanceState } from './preview/fixture';
import type { CanvasMessage, HierarchyContext, SmartConnectMismatch } from './types';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function connectedCanvas() {
  vi.stubGlobal('ResizeObserver', class {
    private observed = new Map<Element, ReturnType<typeof setTimeout>>();
    constructor(private callback: ResizeObserverCallback) {}
    observe(target: Element) {
      this.observed.set(target, setTimeout(() => this.callback([{ target } as ResizeObserverEntry], this), 0));
    }
    unobserve(target: Element) {
      clearTimeout(this.observed.get(target));
      this.observed.delete(target);
    }
    disconnect() {
      this.observed.forEach((timer) => clearTimeout(timer));
      this.observed.clear();
    }
  });
  vi.stubGlobal('DOMMatrixReadOnly', class { m22 = 1; });
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(200);
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(100);
  const windowHost = new EventTarget();
  const postMessage = vi.fn();
  const bridge = new HostBridge(Object.assign(windowHost, { acquireVsCodeApi: () => ({ postMessage }) }) as unknown as Window);
  const push = (data: CanvasMessage) => act(() => windowHost.dispatchEvent(new MessageEvent('message', { data })));
  return { ...render(<App bridge={bridge} />), postMessage, push };
}

it('initializes and updates the theme through the bridge and sends toolbar actions in both languages', () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  const windowHost = new EventTarget();
  const postMessage = vi.fn();
  const bridge = new HostBridge(Object.assign(windowHost, { acquireVsCodeApi: () => ({ postMessage }) }) as unknown as Window);
  const push = (data: CanvasMessage) => act(() => windowHost.dispatchEvent(new MessageEvent('message', { data })));
  const { container } = render(<App bridge={bridge} />);
  const root = container.querySelector('.stitch-workbench');
  const { state } = acceptanceState([], false, []);
  push({ type: 'state', state, theme: 'light' });
  expect(root?.getAttribute('data-theme')).toBe('light');
  expect(screen.getByRole('button', { name: 'Smart Connect' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Switch to dark theme' }));
  expect(root?.getAttribute('data-theme')).toBe('dark');
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'toggleTheme', theme: 'dark' });
  push({ type: 'themeChanged', theme: 'light' });
  expect(root?.getAttribute('data-theme')).toBe('light');
  fireEvent.click(screen.getByRole('button', { name: 'Open YAML' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'openYaml' });
  push({ type: 'cursorChanged', fileKind: 'verilog', line: 18 });
  expect(screen.getByRole('status').textContent).toContain('Synced · Wrapper Line 18');
  const language = screen.getByRole('button', { name: 'Switch language' });
  expect(language.textContent).toBe('EN/中文');
  fireEvent.click(language);
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'toggleLanguage', language: 'zh' });
  expect(screen.getByRole('button', { name: '智能连线' })).toBeTruthy();
  expect(screen.getByRole('button', { name: '打开 YAML' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Verilator' })).toBeTruthy();
  expect(screen.getByRole('status').textContent).toContain('已同步 · RTL 第 18 行');
  push({ type: 'cursorChanged', fileKind: 'yaml', line: 3 });
  expect(screen.getByRole('status').textContent).toContain('已同步 · YAML 第 3 行');
});

it('reveals verilog line first on clicks and falls back to yaml only when verilogLine is missing', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal('DOMMatrixReadOnly', class { m22 = 1; });
  const windowHost = new EventTarget();
  const postMessage = vi.fn();
  const bridge = new HostBridge(Object.assign(windowHost, { acquireVsCodeApi: () => ({ postMessage }) }) as unknown as Window);
  const push = (data: CanvasMessage) => act(() => windowHost.dispatchEvent(new MessageEvent('message', { data })));
  const { container } = render(<App bridge={bridge} />);
  const apbOnly = acceptanceNodes().filter((node) => node.id === 'u_apb');
  const { state } = acceptanceState([], false, apbOnly);
  const apb = state.nodes[0];
  apb.verilogLine = 42;
  apb.yamlLine = 11;
  apb.busGroups[0].pins[0].verilogLine = null;
  apb.busGroups[0].pins[0].yamlLine = 15;
  push({ type: 'state', state, bundleBuses: false });
  const headerButton = await waitFor(() => {
    const button = container.querySelector<HTMLButtonElement>('button.ip-heading');
    expect(button).toBeTruthy();
    return button!;
  });
  fireEvent.click(headerButton);
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'revealSource', file: 'verilog', line: 42 });
  const pclkButton = container.querySelector<HTMLButtonElement>('button.pin-reveal[title="u_apb.pclk"]')!;
  fireEvent.click(pclkButton);
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'revealSource', file: 'yaml', line: 15 });
});

it('filters the rendered preview wires by legend kind and restores the full set', async () => {
  const { container, push } = connectedCanvas();
  const { state } = acceptanceState(acceptanceEdges(), true);
  push({ type: 'state', state });
  await waitFor(() => expect(container.querySelectorAll('.bus-edge')).toHaveLength(state.edges.length));
  const paths = [...container.querySelectorAll('.bus-edge')];
  const clock = screen.getByRole('button', { name: /^Clock / });
  const clockIds = paths.filter((path) => path.classList.contains('signal-clock')).map((path) => path.id);
  fireEvent.click(clock);
  await waitFor(() => expect([...container.querySelectorAll('.bus-edge.filtered-match')].map((path) => path.id)).toEqual(clockIds));
  expect(container.querySelectorAll('.bus-edge.dimmed')).toHaveLength(paths.length - clockIds.length);
  expect(container.querySelector('.edge-badge.dimmed')).toBeTruthy();
  fireEvent.click(clock);
  await waitFor(() => expect(container.querySelectorAll('.bus-edge')).toHaveLength(paths.length));
  expect(container.querySelector('.bus-edge.dimmed, .bus-edge.filtered-match')).toBeNull();
});

it('keeps navigation and inspection interactive while blocking edits in read-only RTL', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const hierarchyContext: HierarchyContext = {
    breadcrumb: [
      { instance: 'acceptance_top', module: 'acceptance_top' },
      { instance: 'u_cluster', module: 'cluster' },
      { instance: 'u_peri', module: 'peripherals' },
    ], mode: 'readonly_rtl', canPromoteEditable: true,
  };
  const { state } = acceptanceState(acceptanceEdges(), false, acceptanceNodes(), hierarchyContext);
  push({ type: 'state', state, bundleBuses: false });
  expect(screen.queryByRole('button', { name: 'Smart Connect' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Verilator' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Open YAML' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Auto Layout' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Switch language' })).toBeTruthy();
  expect(screen.getByRole('region', { name: 'Signal Legend' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Fold Buses' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'toggleBundle', bundleBuses: true });
  await waitFor(() => expect(container.querySelector('.bus-edge')).toBeTruthy());
  expect(container.querySelectorAll('.react-flow__handle').length).toBeGreaterThan(0);
  expect(container.querySelector('.react-flow__handle.connectable, .promote-pin, .boundary-actions')).toBeNull();

  const edge = container.querySelector('.bus-edge')!;
  fireEvent.contextMenu(edge);
  expect(screen.queryByRole('button', { name: 'Disconnect' })).toBeNull();
  fireEvent.click(edge);
  expect(postMessage).toHaveBeenLastCalledWith(expect.objectContaining({ type: 'revealSource', file: 'verilog' }));
  fireEvent.keyDown(edge, { key: 'Delete' });
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'disconnect' }));

  fireEvent.click(await screen.findByRole('button', { name: '↳ Enter' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'drillDown', instance: 'u_gpio', module: 'gpio_ctrl' });
  fireEvent.click(screen.getByRole('button', { name: 'Make Editable' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'promoteSubProject' });
  fireEvent.keyDown(document.body, { key: 'Escape' });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'navigateBreadcrumb', depth: 1 });
  fireEvent.keyDown(screen.getByRole('button', { name: 'Auto Layout' }), { key: 'ArrowLeft', altKey: true });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'navigateBreadcrumb', depth: 1 });

  push({ type: 'state', state: { ...state, hierarchyContext: { ...hierarchyContext, mode: 'editable' } } });
  expect(screen.getByText('Editable Sub-Canvas')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Smart Connect' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Verilator' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Open YAML' })).toBeTruthy();
  push({ type: 'widthMismatch', prompt: { source: 'TOP:gpio_oe', target: 'u_gpio.oe', sourceWidth: 6,
    targetWidth: 8, allowedMappings: ['EXTEND_CUSTOM'], screenX: 0, screenY: 0 } });
  postMessage.mockClear();
  const input = screen.getByRole('textbox', { name: 'Pad Bits' });
  input.focus();
  fireEvent.keyDown(input, { key: 'ArrowLeft', altKey: true });
  fireEvent.keyDown(input, { key: 'Escape' });
  expect(postMessage).not.toHaveBeenCalled();
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('opens a tie-off editor from the pin and emits tie-off and NC edits without revealing source', async () => {
  const { push, postMessage } = connectedCanvas();
  const pins = acceptanceNodes().filter((node) => node.id === 'u_gpio' || node.id === 'u_fifo');
  const { state } = acceptanceState([], false, pins);
  push({ type: 'state', state, bundleBuses: false });
  const row = (pin: HTMLElement) => within(pin.closest<HTMLElement>('.pin-row')!);
  const input = await screen.findByRole('button', { name: /^IN irq_enable/ });
  fireEvent.click(row(input).getByRole('button', { name: '⊥ Tie' }), { clientX: 120, clientY: 80 });
  const dialog = screen.getByRole('dialog', { name: 'Tie-Off Value · irq_enable' });
  fireEvent.click(within(dialog).getByRole('button', { name: "Zero 1'b0" }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Apply Tie-Off' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'setTieOff', endpoint: 'u_gpio.irq_enable', value: "1'b0" });
  expect(screen.queryByRole('dialog')).toBeNull();

  const tied = row(await screen.findByRole('button', { name: /^IN wr_en/ }));
  fireEvent.click(tied.getByRole('button', { name: "⊥ 1'b0" }));
  const editor = screen.getByRole('dialog', { name: 'Tie-Off Value · wr_en' });
  expect(within(editor).getByRole<HTMLInputElement>('textbox').value).toBe("1'b0");
  fireEvent.click(within(editor).getByRole('button', { name: 'Clear' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'setTieOff', endpoint: 'u_fifo.wr_en', value: '' });

  const free = row(await screen.findByRole('button', { name: /^OUT full/ }));
  fireEvent.click(free.getByRole('button', { name: '⊘ NC' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'setFloating', endpoint: 'u_fifo.full', floating: true });
  const floating = row(await screen.findByRole('button', { name: /^OUT empty/ }));
  fireEvent.click(floating.getByRole('button', { name: '⊘ NC' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'setFloating', endpoint: 'u_fifo.empty', floating: false });
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'revealSource' }));
});

it('opens the existing edge mapping with saved values and only replaces that connection on submit', async () => {
  const { push, postMessage, container } = connectedCanvas();
  const edges = acceptanceEdges().filter((wire) => Boolean(wire.mappingLabel));
  const { state } = acceptanceState(edges, false);
  push({ type: 'state', state, bundleBuses: false });
  const badge = await screen.findByRole('button', { name: 'PART_SELECT[3:2]' });
  expect(badge.getAttribute('title')).toBe('Click to edit width mapping');
  fireEvent.click(badge, { clientX: 220, clientY: 160 });
  const dialog = screen.getByRole('dialog', { name: 'Width Mapping (32b → 2b)' });
  const msb = within(dialog).getByRole<HTMLInputElement>('spinbutton', { name: 'MSB' });
  const lsb = within(dialog).getByRole<HTMLInputElement>('spinbutton', { name: 'LSB' });
  expect(msb.value).toBe('3');
  expect(lsb.value).toBe('2');
  fireEvent.change(msb, { target: { value: '5' } });
  fireEvent.change(lsb, { target: { value: '4' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Apply & Sync Code' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'connect', source: 'u_fifo.dout', target: 'TOP:debug_status',
    widthMapping: 'PART_SELECT', msb: 5, lsb: 4, replaceExisting: true });
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'revealSource' }));
  expect(container.querySelector('.bus-edge[stroke-dasharray]')).toBeNull();
  const extension = await screen.findByRole('button', { name: "EXTEND_CUSTOM[2'b10]" });
  fireEvent.click(extension);
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'Pad Bits' }).value).toBe("2'b10");
});

it('maps Smart Connect mismatches individually and clears the banner after the last pair', () => {
  const { push, postMessage } = connectedCanvas();
  const { state } = acceptanceState([], false, []);
  push({ type: 'state', state });
  fireEvent.click(screen.getByRole('button', { name: 'Smart Connect' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'smartConnect' });
  const widthMismatches: SmartConnectMismatch[] = [
    { source: 'a.out', target: 'b.in', sourceWidth: 8, targetWidth: 4, allowedMappings: ['TRUNCATE'],
      rule: 'WIDTH_MISMATCH', reason: 'Different widths.' },
    { source: 'c.out', target: 'd.in', sourceWidth: 4, targetWidth: 8, allowedMappings: ['EXTEND_SIGN'],
      rule: 'WIDTH_MISMATCH', reason: 'Different widths.' },
  ];
  const message = { type: 'smartConnectResult', applied: 3, skipped: 5, widthMismatches } as const;
  push(message);
  const banner = screen.getByRole('region', { name: 'Smart Connect: 3 connected, 2 skipped due to width mismatch' });
  fireEvent.click(within(banner).getAllByRole('button', { name: 'Map Width' })[0]);
  let dialog = screen.getByRole('dialog', { name: 'Width Mapping (8b → 4b)' });
  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(within(banner).getAllByRole('button', { name: 'Map Width' })).toHaveLength(2);

  fireEvent.click(within(banner).getAllByRole('button', { name: 'Map Width' })[0]);
  dialog = screen.getByRole('dialog', { name: 'Width Mapping (8b → 4b)' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Apply & Sync Code' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'connect', source: 'a.out', target: 'b.in', widthMapping: 'TRUNCATE' });
  expect(screen.getByRole('region', { name: 'Smart Connect: 3 connected, 1 skipped due to width mismatch' })).toBe(banner);

  fireEvent.click(within(banner).getByRole('button', { name: 'Map Width' }));
  dialog = screen.getByRole('dialog', { name: 'Width Mapping (4b → 8b)' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Apply & Sync Code' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'connect', source: 'c.out', target: 'd.in', widthMapping: 'EXTEND_SIGN' });
  expect(screen.queryByRole('region', { name: /^Smart Connect:/ })).toBeNull();
  push(message);
  fireEvent.click(within(screen.getByRole('region', { name: /^Smart Connect:/ })).getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('region', { name: /^Smart Connect:/ })).toBeNull();
});
