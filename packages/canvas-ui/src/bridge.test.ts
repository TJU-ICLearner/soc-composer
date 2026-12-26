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

  it('persists tie-off, floating and width mapping changes in the standalone preview', () => {
    const bridge = new HostBridge(new EventTarget() as unknown as Window);
    const receive = vi.fn<(message: CanvasMessage) => void>();
    bridge.subscribe(receive);
    const lastState = () => receive.mock.calls.map(([message]) => message).reverse()
      .find((message) => message.type === 'state')?.state;
    const pin = (endpoint: string) => lastState()?.nodes.flatMap((node) => node.busGroups.flatMap((group) => group.pins))
      .find((candidate) => candidate.endpoint === endpoint);

    bridge.post({ type: 'ready' });
    bridge.post({ type: 'setTieOff', endpoint: 'u_gpio.irq_enable', value: "1'b0" });
    expect(pin('u_gpio.irq_enable')?.tieOff).toBe("1'b0");
    expect(lastState()?.wrapperCode).toContain(".irq_enable(1'b0)");
    expect(bridge.preview?.readYaml()).toContain("u_gpio.irq_enable = 1'b0");
    bridge.post({ type: 'setTieOff', endpoint: 'u_gpio.irq_enable', value: '' });
    expect(pin('u_gpio.irq_enable')?.tieOff).toBe('');
    expect(lastState()?.wrapperCode).toContain('.irq_enable()');
    bridge.post({ type: 'setFloating', endpoint: 'u_fifo.full', floating: true });
    expect(pin('u_fifo.full')?.isFloating).toBe(true);
    expect(lastState()?.wrapperCode).toContain('.full()');
    bridge.post({ type: 'setFloating', endpoint: 'u_fifo.full', floating: false });
    expect(pin('u_fifo.full')?.isFloating).toBe(false);
    expect(lastState()?.wrapperCode).toContain('.full(u_fifo__full)');

    bridge.post({ type: 'smartConnect' });
    expect(receive).toHaveBeenLastCalledWith({ type: 'smartConnectResult', applied: 0, skipped: 1,
      widthMismatches: [expect.objectContaining({ source: 'u_fifo.dout', target: 'TOP:fifo_dout', sourceWidth: 32, targetWidth: 8,
        allowedMappings: ['TRUNCATE', 'PART_SELECT'] })] });
    bridge.post({ type: 'connect', source: 'u_fifo.dout', target: 'TOP:fifo_dout', widthMapping: 'TRUNCATE' });
    const mapped = lastState()!.edges.find((edge) => edge.targetEndpoint === 'TOP:fifo_dout')!;
    expect(mapped.mappingLabel).toBe('TRUNCATE');
    expect(lastState()?.wrapperCode).toContain('assign fifo_dout = u_fifo__dout[7:0];');
    bridge.post({ type: 'connect', source: 'u_fifo.dout', target: 'TOP:fifo_dout', widthMapping: 'PART_SELECT',
      msb: 15, lsb: 8, replaceExisting: true });
    expect(lastState()?.edges.filter((edge) => edge.targetEndpoint === 'TOP:fifo_dout')).toEqual([
      expect.objectContaining({ id: mapped.id, mappingMsb: 15, mappingLsb: 8, mappingLabel: 'PART_SELECT[15:8]' }),
    ]);
    expect(lastState()?.wrapperCode).toContain('assign fifo_dout = u_fifo__dout[15:8];');
    bridge.post({ type: 'smartConnect' });
    expect(receive).toHaveBeenLastCalledWith({ type: 'smartConnectResult', applied: 0, skipped: 0, widthMismatches: [] });
  });

  it('forwards v2.1 inbound protocol messages and supports preview planStitch, previewInstance, and quickAdd', () => {
    const host = new EventTarget();
    const postMessage = vi.fn();
    const bridge = new HostBridge(Object.assign(host, { acquireVsCodeApi: () => ({ postMessage }) }) as unknown as Window);
    const receive = vi.fn();
    bridge.subscribe(receive);
    const ctx = { sessionId: 's1', revision: 1, instancePath: [] };
    const messages: CanvasMessage[] = [
      { type: 'openProgress', scanId: 'scan-1', phase: 'walk', done: 1, total: 3 },
      { type: 'stitchPlan', ctx, requestId: 'r1', plan: { planId: 'p1', fingerprint: '1', rows: [], unmatched: [], planned: 0, skipped: 0, issues: [] } },
      { type: 'instancePreview', ctx, requestId: 'r2', parameters: [], affectedConnIds: [], issues: [] },
      { type: 'operationResult', ctx, requestId: 'r3', ok: true, issues: [], applied: 1 },
      { type: 'syncDiffResult', ctx, requestId: 'r4', diff: { hasChanges: false, modules: [], affectedConnections: [], suggestedRenames: [] } },
    ];
    for (const data of messages) host.dispatchEvent(new MessageEvent('message', { data }));
    expect(receive.mock.calls.map(([msg]) => msg)).toEqual(messages);

    const preview = new HostBridge(new EventTarget() as unknown as Window);
    const previewEvents: CanvasMessage[] = [];
    preview.subscribe((msg) => previewEvents.push(msg));
    preview.post({ type: 'ready', api: 1 });
    const latestCtx = () => {
      const stateMsg = [...previewEvents].reverse().find((msg) => msg.type === 'state');
      return stateMsg && stateMsg.type === 'state' ? stateMsg.ctx! : ctx;
    };
    preview.post({ type: 'planStitch', ctx: latestCtx(), requestId: 'req-plan', scope: { mode: 'auto', owners: [] } });
    expect(previewEvents.at(-1)).toMatchObject({ type: 'stitchPlan', requestId: 'req-plan' });
    preview.post({ type: 'quickAdd', ctx: latestCtx(), requestId: 'req-add', packageId: 'apb_slave', position: { x: 120, y: 80 } });
    expect(previewEvents.at(-1)).toMatchObject({ type: 'operationResult', requestId: 'req-add', ok: true });
    preview.post({ type: 'previewInstance', ctx: latestCtx(), requestId: 'req-prev', instanceName: 'u_apb', newName: 'u_apb',
      params: { ADDR_WIDTH: '16' } });
    expect(previewEvents.at(-1)).toMatchObject({ type: 'instancePreview', requestId: 'req-prev', issues: [] });
    preview.post({ type: 'saveRegions', ctx: latestCtx(), requestId: 'req-reg',
      regions: [{ id: 'mem', label: 'Memory', nodeIds: ['u_fifo', 'u_sram_ctrl'] }] });
    expect(previewEvents.at(-1)).toMatchObject({ type: 'operationResult', requestId: 'req-reg', ok: true });
    preview.post({ type: 'requestSyncDiff', ctx: latestCtx(), requestId: 'req-diff' });
    expect(previewEvents.at(-1)).toMatchObject({ type: 'syncDiffResult', requestId: 'req-diff', diff: { hasChanges: false } });
  });
});
