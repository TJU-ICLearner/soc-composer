import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App } from './App';
import { HostBridge } from './bridge';
import { acceptanceEdges, acceptanceNodes, acceptanceState } from './preview/fixture';
import type { CanvasMessage, HierarchyContext } from './types';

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
