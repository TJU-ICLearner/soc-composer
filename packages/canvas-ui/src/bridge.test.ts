import { describe, expect, it, vi } from 'vitest';
import { HostBridge } from './bridge';
import type { CanvasMessage, HostMessage } from './types';

describe('host bridge', () => {
  it('posts the webview contract unchanged and receives only protocol events', () => {
    const host = new EventTarget();
    const postMessage = vi.fn();
    const acquireVsCodeApi = vi.fn(() => ({ postMessage }));
    const bridge = new HostBridge(Object.assign(host, { acquireVsCodeApi }) as unknown as Window);
    const receive = vi.fn();
    const unsubscribe = bridge.subscribe(receive);
    const connect: HostMessage = { type: 'connect', source: 'a.data', target: 'b.data', widthMapping: 'PART_SELECT', msb: 3, lsb: 2 };
    const update: CanvasMessage = { type: 'cursorChanged', fileKind: 'yaml', line: 9 };
    bridge.post({ type: 'ready' });
    bridge.post(connect);
    host.dispatchEvent(new MessageEvent('message', { data: update }));
    host.dispatchEvent(new MessageEvent('message', { data: { type: 'unrelated' } }));
    unsubscribe();
    host.dispatchEvent(new MessageEvent('message', { data: update }));
    expect(acquireVsCodeApi).toHaveBeenCalledTimes(1);
    expect(postMessage.mock.calls).toEqual([[{ type: 'ready' }], [connect]]);
    expect(receive.mock.calls).toEqual([[update]]);
  });

  it('publishes a folded acceptance fixture and echoes exact source reveals in the browser', () => {
    const bridge = new HostBridge(new EventTarget() as unknown as Window);
    const receive = vi.fn<(message: CanvasMessage) => void>();
    bridge.subscribe(receive);
    bridge.post({ type: 'ready' });
    const state = receive.mock.calls[0][0];
    expect(state.type).toBe('state');
    if (state.type !== 'state') return;
    expect(state.state.protocolVersion).toBe(2);
    expect(state.state.nodes.some((node) => node.title === 'u_apb')).toBe(true);
    expect(state.state.edges.some((edge) => edge.isBus)).toBe(true);
    bridge.post({ type: 'revealSource', file: 'verilog', line: 9 });
    expect(receive).toHaveBeenLastCalledWith({ type: 'cursorChanged', fileKind: 'verilog', line: 9 });
  });

  it('keeps preview RTL, YAML and routing in sync when a port is promoted, renamed and removed', () => {
    const bridge = new HostBridge(new EventTarget() as unknown as Window);
    const receive = vi.fn<(message: CanvasMessage) => void>();
    bridge.subscribe(receive);
    const lastState = () => receive.mock.calls.map(([message]) => message).reverse()
      .find((message) => message.type === 'state')?.state;

    bridge.post({ type: 'ready' });
    bridge.post({ type: 'promoteToTop', endpoint: 'u_gpio.irq_enable' });
    expect(lastState()?.wrapperCode).toContain('input wire irq_enable');
    expect(lastState()?.edges.some((edge) => edge.sourceEndpoint === 'TOP:irq_enable' && edge.targetEndpoint === 'u_gpio.irq_enable')).toBe(true);
    bridge.post({ type: 'renameTopPort', oldName: 'irq_enable', newName: 'board_irq_enable' });
    expect(lastState()?.wrapperCode).toContain('.irq_enable(board_irq_enable)');
    expect(bridge.preview?.readYaml()).toContain("source: 'TOP:board_irq_enable'");
    bridge.post({ type: 'removeTopPort', portName: 'board_irq_enable' });
    expect(lastState()?.wrapperCode).not.toContain('board_irq_enable');
    expect(lastState()?.edges.some((edge) => edge.targetEndpoint === 'u_gpio.irq_enable')).toBe(false);
    bridge.post({ type: 'openYaml' });
    expect(receive).toHaveBeenLastCalledWith({ type: 'cursorChanged', fileKind: 'yaml', line: 1 });
  });
});
