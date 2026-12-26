import type { BusGroup, CanvasEdge, CanvasNode, CanvasState, HierarchyContext, PinPort, SignalKind } from '../types';

type PinSpec = [name: string, direction: PinPort['direction'], width?: number, tieOff?: string, signalKind?: SignalKind, isFloating?: boolean];
type GroupSpec = [label: string, protocol: string, side: BusGroup['side'], pins: PinSpec[]];

const input = (name: string, width = 1, tieOff = ''): PinSpec => [name, 'INPUT', width, tieOff];
const output = (name: string, width = 1, signalKind?: SignalKind, isFloating?: boolean): PinSpec =>
  [name, 'OUTPUT', width, undefined, signalKind, isFloating];
const clock = (clk = 'clk', rst = 'rst_n'): GroupSpec => ['CLK/RST', 'CLOCK', 'left', [input(clk), input(rst)]];
const leafPort = (pin: PinSpec, side: BusGroup['side']): GroupSpec => [pin[0], '', side, [pin]];

function node(id: string, subtitle: string, groups: GroupSpec[], kind: CanvasNode['kind'] = 'ip',
  params: Record<string, string> = {}): CanvasNode {
  const defaults: Record<string, string> = subtitle === 'fifo' ? { ADDR_WIDTH: '4', DATA_WIDTH: '32' } :
    subtitle === 'apb_slave' ? { ADDR_WIDTH: '8' } : {};
  return {
    id, kind, title: kind === 'ip' ? id : id.replaceAll('_', ' ').toUpperCase(), subtitle, params,
    parameters: kind === 'ip' ? Object.entries(defaults).map(([name, defaultExpr]) =>
      ({ name, defaultExpr, effective: params[name] ?? defaultExpr, overridable: true })) : undefined,
    yamlLine: null, verilogLine: null, sourceFile: kind === 'ip' ? `rtl/${subtitle}.sv` : '',
    sourceLine: kind === 'ip' ? 1 : null, hasError: false, hasWarning: false,
    busGroups: groups.map(([label, protocol, side, pins], index) => ({
      id: protocol ? `${id}::bus:${index}` : kind === 'ip' ? `${id}.${pins[0][0]}` : `TOP:${pins[0][0]}`,
      label, protocol, side, count: pins.length,
      pins: pins.map(([portName, direction, width = 1, tieOff = '', signalKind, isFloating]) => ({
        endpoint: kind === 'ip' ? `${id}.${portName}` : `TOP:${portName}`, portName, direction, width, signalKind,
        range: width > 1 ? `[${width - 1}:0]` : '', tieOff, isFloating, connected: false, stale: false,
        hasError: false, hasWarning: false, yamlLine: null, verilogLine: null,
      })),
    })),
  };
}

export function acceptanceNodes(): CanvasNode[] {
  const fifo = (width: number, tie = ''): GroupSpec => ['FIFO_IF', 'FIFO', 'left', [
    input('wr_en', 1, tie), input('rd_en', 1, tie), input('din', width, tie && `${width}'b0`),
    output('dout', width), output('empty', 1, undefined, Boolean(tie)), output('full'),
  ]];
  return [
    node('top_inputs', '14 ports', [
      ['CLK/RST', 'CLOCK', 'right', [input('clk_in'), input('arst_n')]],
      ['APB', 'APB', 'right', [input('paddr', 8), input('pwrite'), input('pwdata', 32)]],
      ['SRAM', 'SRAM', 'right', [input('sram_req'), input('sram_we'), input('sram_addr', 8), input('sram_wdata', 32)]],
      ['FIFO', 'FIFO', 'right', [input('fifo64_wr_en'), input('fifo64_rd_en'), input('fifo64_din', 64)]],
      ['GPIO', 'GPIO', 'right', [input('gpio_oe', 6), input('gpio_out', 8)]],
    ], 'top_inputs'),
    node('u_clk_gen', 'clk_gen', [clock('clk_in'), ['CLOCK OUT', 'CLOCK', 'right', [output('clk_out')]]]),
    node('u_rst_ctrl', 'rst_ctrl', [clock('clk', 'arst_n'), ['RESET OUT', 'CLOCK', 'right', [output('srst_n')]]]),
    node('u_apb', 'apb_slave', [clock('pclk', 'presetn'), ['APB_S', 'APB', 'left', [
      input('paddr', 8), input('pwrite'), input('pwdata', 32), output('prdata', 32), output('pslverr'),
    ]]], 'ip', { ADDR_WIDTH: '8' }),
    node('u_sram_ctrl', 'sram_ctrl', [clock(), ['SRAM_S', 'SRAM', 'left', [
      input('req'), input('we'), input('addr', 8), input('wdata', 32), output('rdata', 32), output('ready'),
    ]]]),
    node('u_fifo', 'fifo', [clock(), fifo(32, "1'b0")]),
    node('u_fifo64', 'fifo', [clock(), fifo(64)], 'ip', { DATA_WIDTH: '64', ADDR_WIDTH: '6' }),
    { ...node('u_gpio', 'gpio_ctrl', [clock(), ['GPIO_IF', 'GPIO', 'left', [
      input('oe', 8), input('out_data', 8), output('in_data', 8), ['gpio', 'INOUT', 8],
    ]], leafPort(input('irq_enable'), 'left'), leafPort(output('gpio_irq', 1, 'irq'), 'right')]),
      hasChildren: true, childCount: 2 },
    node('top_inouts', '1 port', [['gpio', '', 'right', [['gpio', 'INOUT', 8]]]], 'top_inouts'),
    node('top_outputs', '11 ports', [
      ['APB', 'APB', 'left', [output('prdata', 32), output('pslverr')]],
      ['SRAM', 'SRAM', 'left', [output('sram_rdata', 32), output('sram_ready')]],
      ['FIFO', 'FIFO', 'left', [output('fifo64_dout', 64), output('fifo64_empty'), output('fifo64_full')]],
      ['debug_status', '', 'left', [output('debug_status', 2)]],
      leafPort(output('fifo_dout', 8), 'left'),
      ['gpio_in', '', 'left', [output('gpio_in', 8)]],
      leafPort(output('gpio_irq', 1, 'irq'), 'left'),
    ], 'top_outputs'),
  ];
}

export function endpoints(nodes: CanvasNode[]) {
  return new Map(nodes.flatMap((node) => node.busGroups.flatMap((group) =>
    group.pins.map((pin) => [pin.endpoint, { node, group, pin }] as const),
  )));
}

export function allowedWidthMappings(sourceWidth: number | null, targetWidth: number | null) {
  if (!sourceWidth || !targetWidth || sourceWidth === targetWidth) return [];
  if (sourceWidth < targetWidth) return ['EXTEND_ZERO', 'EXTEND_SIGN', 'EXTEND_CUSTOM'];
  return ['TRUNCATE', 'PART_SELECT', ...(targetWidth === 1 ? ['BIT_SELECT'] : [])];
}

export function fixtureEdge(index: string, source: string, target: string, mapping = '', options: {
  customPad?: string; msb?: number | null; lsb?: number | null;
} = {}, pinEntries = endpoints(acceptanceNodes())): CanvasEdge {
  const from = pinEntries.get(source)!;
  const to = pinEntries.get(target)!;
  const sourceWidth = from.pin.width;
  const targetWidth = to.pin.width;
  const isInout = from.pin.direction === 'INOUT' || to.pin.direction === 'INOUT';
  const mappingDetail = options.customPad ?? (options.msb != null ? `${options.msb}:${options.lsb}` : options.lsb);
  const mappingLabel = mapping && mapping !== 'FULL' ? `${mapping}${mappingDetail != null ? `[${mappingDetail}]` : ''}` : '';
  return {
    id: index, netId: `net:${source}`, netName: from.pin.portName, sourceNode: from.node.id, sourceHandle: source,
    targetNode: to.node.id, targetHandle: target, sourceEndpoint: source, targetEndpoint: target, isBus: false,
    busCount: 1, label: from.pin.portName, signals: [`${source} -> ${target}`], connIds: [index], widthMapping: mapping || 'FULL',
    mappingLabel, sourceWidth, targetWidth, mappingMsb: options.msb, mappingLsb: options.lsb, mappingCustom: options.customPad,
    allowedMappings: isInout ? [] : allowedWidthMappings(sourceWidth, targetWidth),
    signalKind: from.pin.signalKind ?? to.pin.signalKind, isInout, isStale: false, hasError: false, hasWarning: false,
    yamlLine: null, verilogLine: null,
  };
}

export function acceptanceEdges(): CanvasEdge[] {
  const pairs = [
    ['TOP:clk_in', 'u_clk_gen.clk_in'], ['TOP:arst_n', 'u_clk_gen.rst_n'], ['TOP:arst_n', 'u_rst_ctrl.arst_n'],
    ['u_clk_gen.clk_out', 'u_rst_ctrl.clk'],
    ...['u_apb.pclk', 'u_sram_ctrl.clk', 'u_fifo.clk', 'u_fifo64.clk', 'u_gpio.clk'].map((pin) => ['u_clk_gen.clk_out', pin]),
    ...['u_apb.presetn', 'u_sram_ctrl.rst_n', 'u_fifo.rst_n', 'u_fifo64.rst_n', 'u_gpio.rst_n'].map((pin) => ['u_rst_ctrl.srst_n', pin]),
    ...['paddr', 'pwrite', 'pwdata'].map((pin) => [`TOP:${pin}`, `u_apb.${pin}`]),
    ...['prdata', 'pslverr'].map((pin) => [`u_apb.${pin}`, `TOP:${pin}`]),
    ...['req', 'we', 'addr', 'wdata'].map((pin) => [`TOP:sram_${pin}`, `u_sram_ctrl.${pin}`]),
    ...['rdata', 'ready'].map((pin) => [`u_sram_ctrl.${pin}`, `TOP:sram_${pin}`]),
    ...['wr_en', 'rd_en', 'din'].map((pin) => [`TOP:fifo64_${pin}`, `u_fifo64.${pin}`]),
    ...['dout', 'empty', 'full'].map((pin) => [`u_fifo64.${pin}`, `TOP:fifo64_${pin}`]),
    ['TOP:gpio_out', 'u_gpio.out_data'], ['u_gpio.in_data', 'TOP:gpio_in'], ['TOP:gpio', 'u_gpio.gpio'],
  ];
  return [...pairs.map(([source, target], i) => fixtureEdge(`conn_${i + 1}`, source, target)),
    fixtureEdge('conn_35', 'TOP:gpio_oe', 'u_gpio.oe', 'EXTEND_CUSTOM', { customPad: "2'b10" }),
    fixtureEdge('conn_36', 'u_fifo.dout', 'TOP:debug_status', 'PART_SELECT', { msb: 3, lsb: 2 }),
    fixtureEdge('conn_37', 'u_gpio.gpio_irq', 'TOP:gpio_irq')];
}

export function acceptanceSmartConnectEdges(connections: CanvasEdge[]) {
  return [...connections, fixtureEdge('conn_38', 'u_fifo.dout', 'TOP:fifo_dout')];
}

export function previewSubCanvas(module: string) {
  const irq = output('gpio_irq', 1, 'irq');
  const inputs = node('top_inputs', '', [
    ['CLK/RST', 'CLOCK', 'right', [input('clk'), input('rst_n')]], leafPort(input('irq_enable'), 'right'),
  ], 'top_inputs');
  const outputs = node('top_outputs', '', [leafPort(irq, 'left')], 'top_outputs');
  const irqGroups = [clock(), leafPort(input('irq_enable'), 'left'), leafPort(irq, 'right')];
  const child = module === 'gpio_ctrl'
    ? { ...node('u_irq', 'gpio_irq', irqGroups), hasChildren: true, childCount: 1 }
    : node('u_event_latch', 'event_latch', irqGroups);
  const nodes = [inputs, child, outputs];
  if (module === 'gpio_ctrl') nodes.push(node('u_gpio_pad', 'gpio_pad', [leafPort(input('clk'), 'left')]));
  const pairs = [['TOP:clk', `${child.id}.clk`], ['TOP:rst_n', `${child.id}.rst_n`],
    ['TOP:irq_enable', `${child.id}.irq_enable`], [`${child.id}.gpio_irq`, 'TOP:gpio_irq']];
  if (module === 'gpio_ctrl') pairs.push(['TOP:clk', 'u_gpio_pad.clk']);
  const pins = endpoints(nodes);
  const edges = pairs.map(([from, to], index) => fixtureEdge(`conn_${index + 1}`, from, to, '', {}, pins));
  return { nodes, edges };
}

export function emptyRail(kind: Exclude<CanvasNode['kind'], 'ip' | 'concat'>) {
  return node(kind, '0 ports', [], kind);
}

function bundle(edges: CanvasEdge[], pins: ReturnType<typeof endpoints>) {
  const groups = new Map<string, CanvasEdge[]>();
  for (const edge of edges) {
    const left = pins.get(edge.sourceEndpoint)!;
    const right = pins.get(edge.targetEndpoint)!;
    if (left.group.protocol === 'CLOCK' || right.group.protocol === 'CLOCK' || edge.mappingLabel || edge.isInout || edge.invert) continue;
    const key = `${left.group.id}/${right.group.id}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(edge);
  }
  const replacements = new Map<string, CanvasEdge | null>();
  for (const members of groups.values()) {
    if (members.length < 2) continue;
    const first = members[0];
    const { group } = pins.get(first.sourceEndpoint)!;
    for (const member of members) replacements.set(member.id, null);
    replacements.set(first.id, {
      ...first, id: `bundle:${first.id}`, isBus: true, busCount: members.length,
      label: `${group.protocol} · ${members.length}`, signals: members.flatMap((edge) => edge.signals),
      connIds: members.flatMap((edge) => edge.connIds),
      members: members.map((wire) => ({
        connId: wire.connIds[0], netId: wire.netId, netName: wire.netName,
        sourceEndpoint: wire.sourceEndpoint, targetEndpoint: wire.targetEndpoint, signalKind: wire.signalKind ?? 'signal',
        sourceWidth: wire.sourceWidth ?? null, targetWidth: wire.targetWidth ?? null, invert: wire.invert ?? false,
        yamlLine: wire.yamlLine, verilogLine: wire.verilogLine, widthMapping: wire.widthMapping, mappingLabel: wire.mappingLabel,
      })),
    });
  }
  return edges.flatMap((edge) => {
    const replacement = replacements.get(edge.id);
    return replacement === null ? [] : [replacement ?? edge];
  });
}

export function acceptanceState(connections: CanvasEdge[], folded: boolean, sourceNodes = acceptanceNodes(),
  hierarchyContext?: HierarchyContext, concats: Record<string, string[]> = {}) {
  const nodes = structuredClone(sourceNodes);
  const pins = endpoints(nodes);
  const edges = connections.map((edge) => ({ ...edge }));
  const lineIndex: CanvasState['lineIndex'] = { yaml: {}, verilog: {} };
  const topModule = hierarchyContext?.breadcrumb.at(-1)?.module ?? 'acceptance_top';
  const yamlPath = hierarchyContext?.specPath ?? (topModule === 'acceptance_top' ? 'acceptance_example.yaml' : `${topModule}.yaml`);
  const yaml = [`top_module: ${topModule}`, 'rtl_files:', ...new Set(nodes.filter((node) => node.sourceFile)
    .map((node) => `  - ${node.sourceFile}`)), '', 'instances:'];
  const wrapper = [`// SoC Composer · ${topModule}`, `module ${topModule} (`];
  const top = [...pins.values()].filter(({ node }) => node.kind !== 'ip');
  const assignLine = (file: keyof typeof lineIndex, line: number, ...ids: string[]) => {
    lineIndex[file][line] = [...new Set([...(lineIndex[file][line] ?? []), ...ids])];
  };
  for (const [index, { node, pin }] of top.entries()) {
    wrapper.push(`  ${pin.direction.toLowerCase()} wire ${pin.range ? `${pin.range} ` : ''}${pin.portName}${index === top.length - 1 ? '' : ','}`);
    pin.verilogLine = wrapper.length;
    node.verilogLine ??= wrapper.length;
    assignLine('verilog', wrapper.length, node.id, pin.endpoint);
  }
  for (const node of nodes.filter((item) => item.kind !== 'ip')) {
    const count = node.busGroups.reduce((total, group) => total + group.pins.length, 0);
    node.subtitle = `${count} ${count === 1 ? 'port' : 'ports'}`;
  }
  wrapper.push(');', '');
  const ipNodes = nodes.filter((node) => node.kind === 'ip');
  for (const ip of ipNodes) {
    yaml.push(`  - name: ${ip.id}`, `    module: ${ip.subtitle}`);
    ip.yamlLine = yaml.length - 1;
    assignLine('yaml', ip.yamlLine, ip.id);
    for (const [name, value] of Object.entries(ip.params)) yaml.push(`    # Parameter ${name} = ${value}`);
  }
  yaml.push('', 'top_ports:');
  for (const { node, pin } of top) {
    yaml.push(`  - {name: ${pin.portName}, direction: ${pin.direction}, width: ${pin.width}}`);
    pin.yamlLine = yaml.length;
    node.yamlLine ??= yaml.length;
    assignLine('yaml', yaml.length, node.id, pin.endpoint);
  }
  const renamed = new Map(edges.filter((edge) => edge.netName !== pins.get(edge.sourceEndpoint)?.pin.portName)
    .map((edge) => [edge.sourceEndpoint, edge.netName]));
  const net = (endpoint: string) => endpoint.startsWith('TOP:') ? endpoint.slice(4) : renamed.get(endpoint) ?? endpoint.replace('.', '__');
  const concat = (sources: string[]) => `{${sources.map(net).join(', ')}}`;
  for (const { node, pin } of pins.values()) {
    if (node.kind === 'ip' && pin.direction === 'OUTPUT' && !pin.isFloating) {
      wrapper.push(`  wire ${pin.range ? `${pin.range} ` : ''}${net(pin.endpoint)};`);
    }
  }
  wrapper.push('');
  for (const ip of ipNodes) {
    const options = Object.entries(ip.params).map(([name, value]) => `.${name}(${value})`).join(', ');
    wrapper.push(`  ${ip.subtitle}${options ? ` #(${options})` : ''} ${ip.id} (`);
    ip.verilogLine = wrapper.length;
    assignLine('verilog', wrapper.length, ip.id);
    const ipPins = ip.busGroups.flatMap((group) => group.pins);
    for (const [index, pin] of ipPins.entries()) {
      const driver = edges.find((edge) => edge.targetEndpoint === pin.endpoint);
      const signal = driver ? net(driver.sourceEndpoint) : pin.direction === 'OUTPUT' && !pin.isFloating ? net(pin.endpoint) : '';
      const sources = concats[pin.endpoint];
      const value = driver ? mappedSignal(driver, signal, pins) : sources ? concat(sources) : signal || pin.tieOff;
      wrapper.push(`    .${pin.portName}(${value})${index === ipPins.length - 1 ? '' : ','}`);
      pin.verilogLine = wrapper.length;
      assignLine('verilog', wrapper.length, ip.id, pin.endpoint);
    }
    wrapper.push('  );', '');
  }
  yaml.push('', 'connections:');
  for (const { node, pin } of pins.values()) {
    if (pin.isFloating) yaml.push(`  # ${pin.endpoint} is intentionally floating`);
    if (!pin.tieOff) continue;
    yaml.push(`  - tie: "${pin.endpoint} = ${pin.tieOff}"`);
    pin.yamlLine = yaml.length;
    assignLine('yaml', yaml.length, node.id, pin.endpoint);
  }
  for (const edge of edges) {
    const source = pins.get(edge.sourceEndpoint)!;
    const target = pins.get(edge.targetEndpoint)!;
    yaml.push(`  - {source: '${edge.sourceEndpoint}', target: '${edge.targetEndpoint}'${edge.mappingLabel ? `, mapping: "${edge.mappingLabel}"` : ''}${edge.invert ? ', invert: true' : ''}}`);
    edge.yamlLine = yaml.length;
    source.pin.yamlLine ??= edge.yamlLine;
    target.pin.yamlLine ??= edge.yamlLine;
    source.pin.connected = target.pin.connected = true;
    if (target.node.kind === 'top_outputs') {
      wrapper.push(`  assign ${net(edge.targetEndpoint)} = ${mappedSignal(edge, net(edge.sourceEndpoint), pins)};`);
      edge.verilogLine = wrapper.length;
    } else edge.verilogLine = target.pin.verilogLine;
    const refs = [edge.id, source.node.id, target.node.id, source.pin.endpoint, target.pin.endpoint];
    assignLine('yaml', edge.yamlLine, ...refs);
    if (edge.verilogLine) assignLine('verilog', edge.verilogLine, ...refs);
  }
  const concatEdges: NonNullable<CanvasState['concats']> = [];
  for (const [target, sources] of Object.entries(concats)) {
    const entry = pins.get(target);
    if (!entry) continue;
    if (entry.node.kind === 'top_outputs') wrapper.push(`  assign ${net(target)} = ${concat(sources)};`);
    concatEdges.push({ target, sources, verilogLine: entry.node.kind === 'top_outputs' ? wrapper.length : entry.pin.verilogLine ?? undefined });
    entry.pin.connected = true;
    for (const source of sources) {
      const pin = pins.get(source)?.pin;
      if (pin) pin.connected = true;
    }
  }
  if (Object.keys(concats).length) {
    yaml.push('', 'concatenations:');
    for (const [target, sources] of Object.entries(concats)) {
      yaml.push(`  - {target: '${target}', sources: [${sources.map((source) => `'${source}'`).join(', ')}]}`);
    }
  }
  for (const { node, pin } of pins.values()) pin.yamlLine ??= node.yamlLine;
  wrapper.push('endmodule');
  const visibleEdges = folded ? bundle(edges, pins) : edges;
  for (const edge of visibleEdges.filter((item) => item.isBus)) {
    for (const member of edges.filter((item) => edge.connIds.includes(item.id))) {
      if (member.yamlLine) assignLine('yaml', member.yamlLine, edge.id);
      if (member.verilogLine) assignLine('verilog', member.verilogLine, edge.id);
    }
  }
  const state: CanvasState = {
    protocolVersion: 2, topModule, language: 'verilog', yamlPath,
    wrapperPath: hierarchyContext?.mode === 'readonly_rtl' ? hierarchyContext.rtlFile ?? `${topModule}.v` : `${topModule}.v`,
    wrapperCode: wrapper.join('\n'), hierarchyContext,
    stats: { ips: ipNodes.length, modules: new Set(ipNodes.map((node) => node.subtitle)).size,
      connections: edges.length, topPorts: top.length, drcErrors: 0, drcWarnings: 0 },
    ipTree: [], nodes, edges: visibleEdges, concats: concatEdges, issues: [], drcFindings: [], lineIndex,
  };
  return { state, yaml: yaml.join('\n') };
}

function mappedSignal(edge: CanvasEdge, signal: string, pins: ReturnType<typeof endpoints>) {
  const mapped = mapWidth(edge, signal, pins);
  return edge.invert ? `~(${mapped})` : mapped;
}

function mapWidth(edge: CanvasEdge, signal: string, pins: ReturnType<typeof endpoints>) {
  const sourceWidth = pins.get(edge.sourceEndpoint)?.pin.width ?? 1;
  const targetWidth = pins.get(edge.targetEndpoint)?.pin.width ?? 1;
  const detail = edge.mappingLabel.match(/\[(.+)\]/)?.[1];
  switch (edge.widthMapping) {
    case 'EXTEND_CUSTOM': return `{${detail}, ${signal}}`;
    case 'EXTEND_ZERO': return `{{${targetWidth - sourceWidth}{1'b0}}, ${signal}}`;
    case 'EXTEND_SIGN': return `{{${targetWidth - sourceWidth}{${signal}[${sourceWidth - 1}]}}, ${signal}}`;
    case 'TRUNCATE': return `${signal}[${targetWidth - 1}:0]`;
    case 'PART_SELECT':
    case 'BIT_SELECT': return `${signal}[${detail}]`;
    default: return signal;
  }
}
