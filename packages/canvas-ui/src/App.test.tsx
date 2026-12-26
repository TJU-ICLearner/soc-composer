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
  const getRect = HTMLElement.prototype.getBoundingClientRect;
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    return this.matches('.react-flow, .react-flow__renderer') ? new DOMRect(0, 0, 1000, 700) : getRect.call(this);
  });
  const windowHost = new EventTarget();
  const postMessage = vi.fn();
  const bridge = new HostBridge(Object.assign(windowHost, { acquireVsCodeApi: () => ({ postMessage }) }) as unknown as Window);
  const push = (data: CanvasMessage) => act(() => windowHost.dispatchEvent(new MessageEvent('message', { data })));
  return { ...render(<App bridge={bridge} />), postMessage, push };
}

function mouse(target: Element | Document | Window, type: string, init: MouseEventInit) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, ...init });
  Object.defineProperty(event, 'view', { value: document.defaultView });
  fireEvent(target, event);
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

it('groups selected IPs, redirects external wires on collapse, and saves ungrouping', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const ctx = { sessionId: 'regions', revision: 1, instancePath: [] };
  const { state } = acceptanceState(acceptanceEdges(), true);
  const card = (id: string) => container.querySelector<HTMLElement>(`.react-flow__node[data-id="${id}"]`);
  const header = (id: string) => card(id)!.querySelector('.ip-header')!;
  push({ type: 'state', state, ctx });
  await waitFor(() => expect(card('u_fifo')).toBeTruthy());
  fireEvent.click(header('u_fifo'));
  fireEvent.keyDown(window, { key: 'Control', ctrlKey: true });
  fireEvent.click(header('u_sram_ctrl'), { ctrlKey: true });
  fireEvent.keyUp(window, { key: 'Control' });
  expect(card('u_fifo')?.classList.contains('selected')).toBe(true);
  expect(card('u_sram_ctrl')?.classList.contains('selected')).toBe(true);
  fireEvent.contextMenu(header('u_fifo'), { clientX: 315, clientY: 180 });
  fireEvent.click(screen.getByRole('button', { name: 'Group into Subsystem Region' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Subsystem name' }), { target: { value: 'Memory Subsys' } });
  fireEvent.click(screen.getByRole('button', { name: 'Group into Subsystem Region' }));
  const save = postMessage.mock.lastCall?.[0];
  expect(save).toMatchObject({ type: 'saveRegions', ctx,
    regions: [{ id: expect.any(String), label: 'Memory Subsys', nodeIds: expect.arrayContaining(['u_sram_ctrl', 'u_fifo']) }] });
  expect(save.regions[0].nodeIds).toHaveLength(2);
  push({ type: 'operationResult', requestId: save.requestId, ctx, ok: true, issues: [] });

  const fifoPosition = card('u_fifo')?.style.transform;
  fireEvent.click(screen.getByRole('button', { name: 'Collapse Memory Subsys' }));
  expect(card('u_fifo')).toBeNull();
  expect(card('u_sram_ctrl')).toBeNull();
  const region = screen.getByRole('region', { name: 'Memory Subsys' });
  expect(region.querySelectorAll('[data-handleid]').length).toBeGreaterThan(0);
  const wire = state.edges.find(({ sourceEndpoint, targetEndpoint }) => sourceEndpoint === 'u_fifo.dout' && targetEndpoint === 'TOP:debug_status')!;
  await waitFor(() => expect([...container.querySelectorAll('.bus-edge')].map((path) => path.id)).toContain(wire.id));
  fireEvent.click(screen.getByRole('button', { name: 'Expand Memory Subsys' }));
  expect(card('u_fifo')?.style.transform).toBe(fifoPosition);
  fireEvent.contextMenu(region.querySelector('.region-header')!);
  fireEvent.click(screen.getByRole('button', { name: 'Ungroup Subsystem Region' }));
  const ungroup = postMessage.mock.lastCall?.[0];
  expect(ungroup).toMatchObject({ type: 'saveRegions', regions: [], ctx });
  push({ type: 'operationResult', requestId: ungroup.requestId, ctx, ok: true, issues: [] });
  expect(screen.queryByRole('region', { name: 'Memory Subsys' })).toBeNull();
});

it('requests a scoped Sync Diff and applies the checked rename through the toolbar drawer', () => {
  const { push, postMessage } = connectedCanvas();
  const { state } = acceptanceState([], true, []);
  const ctx = { sessionId: 'sync', revision: 1, instancePath: [] };
  push({ type: 'state', state, ctx });
  fireEvent.click(screen.getByRole('button', { name: 'Sync Diff' }));
  const request = postMessage.mock.lastCall?.[0];
  expect(request).toMatchObject({ type: 'requestSyncDiff', ctx, requestId: expect.any(String) });
  const rename: [string, string] = ['u_fifo.wr_en', 'u_fifo.wr_enable'];
  const diff = { hasChanges: true, modules: [], affectedConnections: [], suggestedRenames: [rename] };
  push({ type: 'syncDiffResult', ctx: { ...ctx, instancePath: ['sub'] }, requestId: request.requestId, diff });
  expect(screen.queryByRole('checkbox')).toBeNull();
  push({ type: 'syncDiffResult', ctx, requestId: request.requestId, diff });
  fireEvent.click(screen.getByRole('checkbox', { name: 'u_fifo.wr_en → u_fifo.wr_enable' }));
  fireEvent.click(screen.getByRole('button', { name: 'Apply Sync' }));
  const apply = postMessage.mock.lastCall?.[0];
  expect(apply).toMatchObject({ type: 'applySyncDiff', ctx, acceptRenames: [rename] });
  push({ type: 'operationResult', ctx, requestId: apply.requestId, ok: true, issues: [] });
  expect(screen.queryByRole('dialog', { name: 'IP Upgrade Sync Diff' })).toBeNull();
});

it('connects two bus group sockets in a single drag', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const { state } = acceptanceState([], true);
  push({ type: 'state', state, bundleBuses: true });
  const sourceGroup = state.nodes.find((node) => node.id === 'top_inputs')!.busGroups.find((group) => group.protocol === 'APB')!;
  const targetGroup = state.nodes.find((node) => node.id === 'u_apb')!.busGroups.find((group) => group.protocol === 'APB')!;
  const socket = (id: string) => container.querySelector<HTMLElement>(`[data-handleid="${id}"]`)!;
  await waitFor(() => expect(socket(targetGroup.id)).toBeTruthy());
  await waitFor(() => expect(socket(sourceGroup.id).closest('.react-flow__node')?.getAttribute('style')).not.toContain('visibility: hidden'));
  const elementFromPoint = vi.fn(() => socket(targetGroup.id));
  Object.defineProperty(document, 'elementFromPoint', { configurable: true, value: elementFromPoint });
  try {
    mouse(socket(sourceGroup.id), 'mousedown', { clientX: 100, clientY: 100, buttons: 1 });
    mouse(document, 'mousemove', { clientX: 300, clientY: 100, buttons: 1 });
    mouse(document, 'mouseup', { clientX: 300, clientY: 100 });
    expect(postMessage).toHaveBeenLastCalledWith({ type: 'connectBus', sourceGroup: sourceGroup.id, targetGroup: targetGroup.id });
    expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'connect' }));
  } finally {
    Reflect.deleteProperty(document, 'elementFromPoint');
  }
});

it('opens wire actions, traces fanout and deletes a multi-selection with one message', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const { state } = acceptanceState(acceptanceEdges(), false);
  push({ type: 'state', state, bundleBuses: false });
  const wire = state.edges.find((edge) => edge.sourceEndpoint === 'u_clk_gen.clk_out')!;
  const other = state.edges.find((edge) => edge.sourceEndpoint === 'TOP:paddr')!;
  const path = (id: string) => container.querySelector(`[data-testid="rf__edge-${id}"] .bus-edge`)!;
  await waitFor(() => expect(path(wire.id)).toBeTruthy());
  fireEvent.click(path(wire.id), { clientX: 330, clientY: 245 });
  const menu = screen.getByRole('dialog', { name: wire.netName });
  fireEvent.click(within(menu).getByRole('button', { name: '~ Invert' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'toggleInvert', connId: wire.connIds[0], invert: true });
  fireEvent.click(within(menu).getByRole('button', { name: 'Rename Net' }));
  const name = within(menu).getByRole('textbox');
  fireEvent.change(name, { target: { value: 'core_clock' } });
  fireEvent.keyDown(name, { key: 'Backspace' });
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'disconnect' }));
  fireEvent.click(within(menu).getByRole('button', { name: 'Apply' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'renameNet', netId: wire.netId, newName: 'core_clock' });
  fireEvent.click(within(menu).getByRole('button', { name: 'Trace Path' }));
  const fanout = state.edges.filter((edge) => edge.sourceEndpoint === wire.sourceEndpoint);
  expect(fanout.every((edge) => path(edge.id).classList.contains('filtered-match'))).toBe(true);
  expect(path(other.id).classList.contains('dimmed')).toBe(true);
  expect(container.querySelectorAll('.ip-card[data-highlighted="true"]').length).toBeGreaterThan(1);
  expect(container.querySelector('.pin-row[data-highlighted="true"]')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Clear Trace' }));
  expect(path(other.id).classList.contains('dimmed')).toBe(false);

  fireEvent.click(path(other.id), { metaKey: true });
  fireEvent.keyDown(window, { key: 'Delete' });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'disconnect', connIds: [...wire.connIds, ...other.connIds] });
  fireEvent.click(path(other.id), { altKey: true });
  expect(screen.getByRole('button', { name: 'Clear Trace' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Clear Trace' }));
  fireEvent.click(container.querySelector('button.pin-reveal[title="u_apb.paddr"]')!, { altKey: true });
  expect(path(other.id).classList.contains('filtered-match')).toBe(true);
  expect(path(wire.id).classList.contains('dimmed')).toBe(true);
});

it('opens search from keyboard and host commands, reveals a folded pin, and toggles the minimap', async () => {
  const { container, push } = connectedCanvas();
  const { state } = acceptanceState(acceptanceEdges(), true);
  push({ type: 'state', state, bundleBuses: true, theme: 'dark' });
  expect(fireEvent.keyDown(window, { key: 'f', metaKey: true })).toBe(false);
  const input = screen.getByRole('combobox');
  fireEvent.change(input, { target: { value: 'u_apb.paddr' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(container.querySelector('button.pin-reveal[title="u_apb.paddr"]')
    ?.closest('.pin-row')?.getAttribute('data-highlighted')).toBe('true'));
  expect(screen.queryByRole('combobox')).toBeNull();
  expect(container.querySelector('.react-flow__minimap')).toBeNull();
  const minimap = screen.getByRole('button', { name: 'Minimap' });
  fireEvent.click(minimap);
  const map = container.querySelector<HTMLElement>('.react-flow__minimap')!;
  const mapSvg = map.querySelector('svg')!;
  expect(map.style.width).toBe(`${mapSvg.getAttribute('width')}px`);
  expect(map.style.height).toBe(`${mapSvg.getAttribute('height')}px`);
  expect(minimap.getAttribute('aria-pressed')).toBe('true');
  fireEvent.click(minimap);
  expect(container.querySelector('.react-flow__minimap')).toBeNull();

  push({ type: 'languageChanged', language: 'zh' });
  push({ type: 'openSearch' });
  const chineseInput = screen.getByRole('combobox', { name: '搜索 IP、端口或信号名…' });
  const wire = state.edges.find((edge) => !edge.isBus && edge.netName === 'clk_out')!;
  fireEvent.change(chineseInput, { target: { value: wire.netName } });
  fireEvent.click(screen.getAllByRole('option').find((option) => option.textContent?.startsWith('NET'))!);
  await waitFor(() => expect(container.querySelector(`[data-testid="rf__edge-${wire.id}"] .bus-edge.active`)).toBeTruthy());
  expect(screen.getByRole('button', { name: '缩略图' })).toBeTruthy();
});

it('edits, duplicates and removes instances through the editor and submits ordered concat drivers', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const { state } = acceptanceState(acceptanceEdges().filter((edge) => edge.targetEndpoint !== 'TOP:debug_status'), false);
  push({ type: 'state', state, bundleBuses: false });
  const apb = () => within(container.querySelector<HTMLElement>('.react-flow__node[data-id="u_apb"]')!);
  const edit = () => {
    fireEvent.click(apb().getByRole('button', { name: 'Edit Instance' }));
    return within(screen.getByRole('dialog', { name: 'Edit Instance apb_slave' }));
  };
  await waitFor(() => expect(apb().getByRole('button', { name: 'Edit Instance' })).toBeTruthy());
  let editor = edit();
  fireEvent.change(editor.getByRole('textbox', { name: 'Instance Name' }), { target: { value: 'u_peripheral' } });
  fireEvent.change(editor.getByRole('textbox', { name: 'ADDR_WIDTH Override' }), { target: { value: '16' } });
  fireEvent.click(editor.getByRole('button', { name: 'Apply' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'updateInstance', instanceName: 'u_apb', newName: 'u_peripheral',
    params: { ADDR_WIDTH: '16' } });
  editor = edit();
  fireEvent.click(editor.getByRole('button', { name: 'Duplicate' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'duplicateInstance', instanceName: 'u_apb' });
  editor = edit();
  fireEvent.click(editor.getByRole('button', { name: 'Delete' }));
  fireEvent.click(editor.getByRole('button', { name: 'Confirm Delete?' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'removeInstance', instanceName: 'u_apb' });

  const pin = screen.getByRole('button', { name: /^debug_status/ }).closest<HTMLElement>('.boundary-pin')!;
  fireEvent.click(within(pin).getByRole('button', { name: 'Concat' }));
  const builder = within(screen.getByRole('dialog', { name: 'Concatenate Signals TOP:debug_status' }));
  const sources = ['TOP:pwrite', 'u_gpio.gpio_irq'];
  for (const value of sources) {
    fireEvent.change(builder.getByRole('combobox'), { target: { value } });
    fireEvent.click(builder.getByRole('button', { name: 'Add' }));
  }
  fireEvent.click(builder.getByRole('button', { name: 'Apply' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'setConcat', target: 'TOP:debug_status', sources });
});

it('keeps saved coordinates across refresh, saves on drag end, clears layout and handles undo/redo', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const { state } = acceptanceState([], false, acceptanceNodes().filter((node) => node.id === 'u_apb'));
  state.savedPositions = { u_apb: { x: 123, y: 456 } };
  push({ type: 'state', state });
  const node = () => container.querySelector<HTMLElement>('.react-flow__node[data-id="u_apb"]')!;
  await waitFor(() => expect(node()?.style.transform).toBe('translate(123px,456px)'));
  const updated = acceptanceState([], false, acceptanceNodes().filter((item) => item.id === 'u_apb' || item.id === 'u_gpio')).state;
  push({ type: 'state', state: { ...updated, savedPositions: state.savedPositions } });
  await waitFor(() => expect(container.querySelector('.react-flow__node[data-id="u_gpio"]')).toBeTruthy());
  expect(node().style.transform).toBe('translate(123px,456px)');
  mouse(node().querySelector('.ip-header')!, 'mousedown', { clientX: 150, clientY: 480, buttons: 1 });
  mouse(window, 'mousemove', { clientX: 155, clientY: 485, buttons: 1 });
  mouse(window, 'mousemove', { clientX: 185, clientY: 505, buttons: 1 });
  expect(postMessage).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'saveLayout' }));
  mouse(window, 'mouseup', { clientX: 185, clientY: 505 });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'saveLayout', positions: { u_apb: { x: 153, y: 476 } } });
  // d3 suppresses the synthetic click immediately following a drag.
  await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
  fireEvent.click(screen.getByRole('button', { name: 'Auto Layout' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'clearLayout' });
  await waitFor(() => expect(node().style.transform).not.toBe('translate(153px,476px)'));
  fireEvent.keyDown(window, { key: 'z', metaKey: true });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'undo' });
  fireEvent.keyDown(window, { key: 'Z', metaKey: true, shiftKey: true });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'redo' });
  fireEvent.keyDown(window, { key: 'z', ctrlKey: true });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'undo' });
  fireEvent.keyDown(window, { key: 'y', ctrlKey: true });
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'redo' });
});

it('preserves unrelated node coordinates and edge paths across a versioned drag save and host echo', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const ctx = { sessionId: 'drag', revision: 1, instancePath: [] };
  const { state } = acceptanceState(acceptanceEdges(), true);
  push({ type: 'state', state, ctx });
  const positions = () => new Map([...container.querySelectorAll<HTMLElement>('.react-flow__node')]
    .map((item) => [item.dataset.id, item.style.transform]));
  const paths = () => new Map([...container.querySelectorAll<SVGPathElement>('.bus-edge')].map((path) => [path.id, path.getAttribute('d')]));
  await waitFor(() => expect(paths().size).toBe(state.edges.length));
  const beforePositions = positions();
  const beforePaths = paths();
  const moved = 'u_fifo';
  const wire = state.edges.find(({ sourceEndpoint, targetEndpoint }) => sourceEndpoint === 'u_fifo.dout' && targetEndpoint === 'TOP:debug_status')!;
  const node = container.querySelector(`.react-flow__node[data-id="${moved}"] .ip-header`)!;
  mouse(node, 'mousedown', { clientX: 150, clientY: 480, buttons: 1 });
  mouse(window, 'mousemove', { clientX: 155, clientY: 485, buttons: 1 });
  mouse(window, 'mousemove', { clientX: 185, clientY: 505, buttons: 1 });
  mouse(window, 'mouseup', { clientX: 185, clientY: 505 });
  const save = postMessage.mock.lastCall?.[0];
  expect(save).toMatchObject({ type: 'saveLayout', ctx, positions: { [moved]: { x: expect.any(Number), y: expect.any(Number) } } });
  const nextContext = { ...ctx, revision: 2 };
  push({ type: 'state', state: { ...state, savedPositions: save.positions }, ctx: nextContext });
  push({ type: 'operationResult', requestId: save.requestId, ctx: nextContext, ok: true, issues: [] });
  const afterPositions = positions();
  const afterPaths = paths();
  expect(afterPositions.get(moved)).not.toBe(beforePositions.get(moved));
  expect(afterPaths.get(wire.id)).not.toBe(beforePaths.get(wire.id));
  for (const [id, position] of beforePositions) if (id !== moved) expect(afterPositions.get(id)).toBe(position);
  for (const edge of state.edges) {
    if (edge.sourceNode !== moved && edge.targetNode !== moved) expect(afterPaths.get(edge.id)).toBe(beforePaths.get(edge.id));
  }
  await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
});

it('exports a standalone SVG from both the toolbar and the extension command', async () => {
  const { push, postMessage } = connectedCanvas();
  const { state } = acceptanceState(acceptanceEdges(), true);
  push({ type: 'state', state, theme: 'light' });
  const exportButton = screen.getByRole<HTMLButtonElement>('button', { name: 'Export SVG' });
  await waitFor(() => expect(exportButton.disabled).toBe(false));
  fireEvent.click(exportButton);
  const exported = { type: 'exportDiagram', format: 'svg', suggestedName: 'acceptance_top.svg',
    content: expect.stringMatching(/<svg[^>]+xmlns="http:\/\/www\.w3\.org\/2000\/svg"[\s\S]*<title>acceptance_top<\/title>/) };
  await waitFor(() => expect(postMessage).toHaveBeenLastCalledWith(exported));
  postMessage.mockClear();
  push({ type: 'requestExportDiagram', format: 'svg' });
  await waitFor(() => expect(postMessage).toHaveBeenLastCalledWith(exported));
});

it('emits exportReviewPack with live non-dashed SVG from toolbar and host command', async () => {
  const { push, postMessage } = connectedCanvas();
  const { state } = acceptanceState(acceptanceEdges(), true);
  push({ type: 'state', state, theme: 'light', language: 'zh' });
  const reviewButton = screen.getByRole<HTMLButtonElement>('button', { name: '导出设计评审包' });
  await waitFor(() => expect(reviewButton.disabled).toBe(false));
  fireEvent.click(reviewButton);
  await waitFor(() => expect(postMessage).toHaveBeenLastCalledWith({
    type: 'exportReviewPack',
    payload: {
      lang: 'zh',
      canvasSvg: expect.stringMatching(/<svg[^>]+xmlns="http:\/\/www\.w3\.org\/2000\/svg"[\s\S]*<title>acceptance_top<\/title>/),
    },
  }));
  const firstCall = postMessage.mock.calls.at(-1)?.[0] as { type: string; payload: { canvasSvg: string; lang: string } };
  expect(firstCall.payload.canvasSvg).not.toContain('stroke-dasharray');

  postMessage.mockClear();
  push({ type: 'requestExportReviewPack', lang: 'en' });
  await waitFor(() => expect(postMessage).toHaveBeenLastCalledWith({
    type: 'exportReviewPack',
    payload: {
      lang: 'en',
      canvasSvg: expect.stringMatching(/<svg[^>]+xmlns="http:\/\/www\.w3\.org\/2000\/svg"/),
    },
  }));
  const secondCall = postMessage.mock.calls.at(-1)?.[0] as { type: string; payload: { canvasSvg: string; lang: string } };
  expect(secondCall.payload.canvasSvg).not.toContain('stroke-dasharray');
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

  fireEvent.contextMenu(container.querySelector('.bus-edge')!);
  expect(screen.getByRole('button', { name: 'Trace Path' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
  const edge = container.querySelector('.bus-edge')!;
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

it('supports v2.1 SmartOpenBar, StitchReview, Quick Add context menu, rollback on error, stale Verilator clearing, and concat wires', async () => {
  const { container, push, postMessage } = connectedCanvas();
  const ctx = { sessionId: 'sess-1', revision: 1, instancePath: [] };
  const baseEdges = acceptanceEdges().filter((edge) => edge.targetEndpoint !== 'TOP:debug_status');
  const { state } = acceptanceState(baseEdges, true, undefined, undefined, {
    'TOP:debug_status': ['TOP:pwrite', 'u_gpio.gpio_irq'],
  });
  state.issues = [{ code: 'PARTIAL', severity: 'warning', message: 'Blackbox u_phy', path: 'rtl/top.sv', line: 12 }];
  state.ipTree = [{
    kind: 'ip_package', id: 'pkg_uart', label: 'UART Core', topModule: 'uart_top',
    sourcePath: 'rtl/uart.sv', inCanvas: false, instanceNames: [], hierarchy: [],
  }];

  // 1. Open progress & cancelOpen
  push({ type: 'openProgress', scanId: 'scan-9', phase: 'walk', done: 2, total: 5 });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(postMessage).toHaveBeenLastCalledWith({ type: 'cancelOpen', scanId: 'scan-9' });

  // 2. Root-level draft bar + Save as .soc.yaml + visible solid concat node/wires
  push({ type: 'state', state, ctx, mode: 'draft', fingerprint: 'fp-1', bundleBuses: true });
  expect(screen.getByText('Draft (Unsaved)')).toBeTruthy();
  expect(screen.getByRole('button', { name: '1 issue' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Save as .soc.yaml' }));
  const saveCall = postMessage.mock.calls.at(-1)?.[0];
  expect(saveCall).toMatchObject({ type: 'saveDraft', ctx });
  push({ type: 'operationResult', ctx, requestId: saveCall.requestId, ok: true, issues: [] });

  await waitFor(() => expect(container.querySelector('.concat-badge')).toBeTruthy());
  expect(container.querySelectorAll('.bus-edge.concat-wire')).toHaveLength(3);
  expect(container.querySelector('.bus-edge.concat-wire[stroke-dasharray]')).toBeNull();
  fireEvent.click(container.querySelector('.concat-badge')!);
  expect(screen.getByRole('dialog', { name: 'Concatenate Signals TOP:debug_status' })).toBeTruthy();
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });

  // 3. Smart Connect with v2.1 ctx opens StitchReview and sends planStitch -> applyStitch
  fireEvent.click(screen.getByRole('button', { name: 'Smart Connect' }));
  const planCall = postMessage.mock.calls.at(-1)?.[0];
  expect(planCall).toMatchObject({ type: 'planStitch', ctx, scope: { mode: 'auto', owners: [] } });
  push({
    type: 'stitchPlan', ctx, requestId: planCall.requestId,
    plan: {
      planId: 'plan-42', fingerprint: 'fp-1', planned: 1, skipped: 0, unmatched: [], issues: [],
      rows: [{
        id: 'row-1', source: 'u_clk_gen.clk_out', target: 'u_apb.pclk', rule: 'clk-rst',
        reason: 'Unique clock', status: 'ready', confidence: 'high', checked: true,
        sourceWidth: 1, targetWidth: 1, allowedMappings: [],
      }],
    },
  });
  const reviewDialog = screen.getByRole('dialog', { name: 'Smart Connect Review' });
  fireEvent.click(within(reviewDialog).getByRole('button', { name: 'Apply Selected (1)' }));
  const applyCall = postMessage.mock.calls.at(-1)?.[0];
  expect(applyCall).toMatchObject({ type: 'applyStitch', ctx, planId: 'plan-42', selected: [{ id: 'row-1' }] });
  push({ type: 'operationResult', ctx, requestId: applyCall.requestId, ok: true, issues: [], applied: 1 });
  expect(screen.queryByRole('dialog', { name: 'Smart Connect Review' })).toBeNull();

  // 4. Right-click empty canvas -> Quick Add IP -> error keeps dialog open
  fireEvent.contextMenu(container.querySelector('.react-flow__pane')!, { clientX: 200, clientY: 160 });
  fireEvent.click(screen.getByRole('button', { name: 'Quick Add IP…' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Search IP library…' }), { target: { value: 'uart' } });
  fireEvent.click(screen.getByRole('button', { name: /UART Core/ }));
  const addCall = postMessage.mock.calls.at(-1)?.[0];
  expect(addCall).toMatchObject({ type: 'quickAdd', ctx, packageId: 'pkg_uart', position: expect.objectContaining({ x: expect.any(Number), y: expect.any(Number) }) });
  push({ type: 'operationResult', ctx, requestId: addCall.requestId, ok: false,
    issues: [{ code: 'ERR', severity: 'error', message: 'Duplicate module' }] });
  expect(screen.getByRole('alert').textContent).toBe('Duplicate module');
  expect(screen.getByRole<HTMLInputElement>('textbox', { name: 'Search IP library…' }).value).toBe('uart');
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Search IP library…' }), { key: 'Escape' });

  // 5. Stale Verilator PASS clears automatically when state revision/fingerprint changes
  fireEvent.click(screen.getByRole('button', { name: 'Verilator' }));
  push({ type: 'verilatorResult', ctx, fingerprint: 'fp-1', passed: true, walltimeMs: 12, message: 'OK' });
  expect(screen.getByRole('button', { name: /Verilator PASS/ })).toBeTruthy();
  push({ type: 'state', state, ctx: { ...ctx, revision: 2 }, mode: 'draft', fingerprint: 'fp-2', bundleBuses: true });
  expect(screen.queryByRole('button', { name: /Verilator PASS/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Verilator' })).toBeTruthy();

  // 6. Unfold 2nd member of folded bus and rename it using its real netId
  const apbBundle = state.edges.find((edge) => edge.isBus && edge.label.startsWith('APB'))!;
  const secondMember = apbBundle.members![1];
  const bundlePath = container.querySelector(`[data-testid="rf__edge-${apbBundle.id}"] .bus-edge`)!;
  fireEvent.click(bundlePath, { clientX: 300, clientY: 200 });
  fireEvent.change(screen.getByRole('combobox', { name: 'Open signal' }), {
    target: { value: 'connId' in secondMember ? secondMember.connId : '' },
  });
  const memberMenu = await screen.findByRole('dialog', { name: 'connId' in secondMember ? secondMember.netName : '' });
  fireEvent.click(within(memberMenu).getByRole('button', { name: 'Rename Net' }));
  fireEvent.change(within(memberMenu).getByRole('textbox', { name: 'Rename Net' }), { target: { value: 'pwrite_bus' } });
  fireEvent.click(within(memberMenu).getByRole('button', { name: 'Apply' }));
  expect(postMessage).toHaveBeenLastCalledWith(expect.objectContaining({
    type: 'renameNet',
    netId: 'connId' in secondMember ? secondMember.netId : '',
    newName: 'pwrite_bus',
  }));
});

it('collapses TopToolbar secondary actions into More menu on narrow viewports (< 680px)', async () => {
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(600);
  const { container, push } = connectedCanvas();
  const { state } = acceptanceState([], false, []);
  push({ type: 'state', state });
  const summary = await waitFor(() => {
    const el = container.querySelector<HTMLElement>('.toolbar-more summary');
    expect(el).toBeTruthy();
    return el!;
  });
  expect(summary.getAttribute('aria-label')).toBe('More actions');
  expect(container.querySelector('.toolbar-utilities')).toBeNull();
});
