import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { App } from './App';
import { HostBridge } from './bridge';
import { acceptanceNodes, acceptanceState } from './preview/fixture';
import type { CanvasMessage } from './types';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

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
