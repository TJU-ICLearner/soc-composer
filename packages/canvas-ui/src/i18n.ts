import type { FileKind, Language, SignalKind } from './types';

const en = {
  smartConnect: 'Smart Connect', foldBuses: 'Fold Buses', autoLayout: 'Auto Layout',
  verilatorRunning: 'Verilator running…',
  syncedLine: (fileKind: FileKind, line: number) => `Synced · ${fileKind === 'verilog' ? 'Wrapper' : 'YAML'} Line ${line}`,
  widthMapping: 'Width Mapping', padBits: 'Pad Bits', applyMapping: 'Apply & Sync Code',
  badPad: (width: number) => `Enter ${width} binary bits (0, 1, x or z).`,
  badSlice: (width: number) => `Select a range of ${width} bits within the source.`,
  badIndex: (width: number) => `Enter a bit index from 0 to ${width - 1}.`,
  close: 'Close', disconnect: 'Disconnect', unconnected: 'UNCONNECTED',
  openRtl: 'Open RTL definition', waiting: 'Waiting for the SoC Composer project…',
  empty: 'This project has no IP or Top Ports.', canvas: 'IP Canvas',
  yaml: 'YAML', wrapper: 'Wrapper', language: 'Switch language',
  openYaml: 'Open YAML', switchLight: 'Switch to light theme', switchDark: 'Switch to dark theme',
  top_inputs: 'TOP INPUTS', top_outputs: 'TOP OUTPUTS', top_inouts: 'TOP INOUTS', miscPorts: 'Misc Ports',
  promoteTop: '↗ Top', promotePin: (name: string) => `Promote ${name} to Top`,
  renamePort: (name: string) => `Rename Top Port ${name}`, removePort: (name: string) => `Remove Top Port ${name}`,
  expand: (label: string) => `Expand ${label}`,
  collapse: (label: string) => `Collapse ${label}`,
  signalLegend: 'Signal Legend', allSignals: 'All',
  signalLabels: {
    clock: 'Clock', reset: 'Reset', bus_ctrl: 'Control Bus', bus_data: 'Data / MEM Bus',
    irq: 'IRQ / Sideband', inout: 'Inout (Bi-dir)', signal: 'General Signal',
  } satisfies Record<SignalKind, string>,
  enterIp: '↳ Enter', drillInto: (module: string, count: number) => `Drill into ${module} (${count} submodules)`,
  hierarchy: 'Canvas hierarchy', back: '← Back', readOnly: 'Inspect · Read-only',
  makeEditable: 'Make Editable', editableSubCanvas: 'Editable Sub-Canvas',
};

const zh: typeof en = {
  smartConnect: '智能连线', foldBuses: '折叠总线', autoLayout: '自动排版',
  verilatorRunning: '正在运行 Verilator…', syncedLine: (fileKind, line) => `已同步 · ${fileKind === 'verilog' ? 'RTL' : 'YAML'} 第 ${line} 行`,
  widthMapping: '位宽映射', padBits: '填充位', applyMapping: '应用并同步代码',
  badPad: (width) => `请输入 ${width} 个二进制位（0、1、x 或 z）。`,
  badSlice: (width) => `请在源信号中选择连续 ${width} 位。`,
  badIndex: (width) => `请输入 0 到 ${width - 1} 之间的位索引。`,
  close: '关闭', disconnect: '断开连接', unconnected: '未连接',
  openRtl: '打开 RTL 定义', waiting: '正在等待 SoC Composer 项目…',
  empty: '此项目没有 IP 或 Top Port。', canvas: 'IP 画布',
  yaml: 'YAML', wrapper: 'Wrapper', language: '切换语言',
  openYaml: '打开 YAML', switchLight: '切换至浅色主题', switchDark: '切换至深色主题',
  top_inputs: 'TOP INPUTS', top_outputs: 'TOP OUTPUTS', top_inouts: 'TOP INOUTS', miscPorts: '其他端口',
  promoteTop: '↗ 引出', promotePin: (name) => `引出 ${name} 至顶层`,
  renamePort: (name) => `重命名顶层端口 ${name}`, removePort: (name) => `删除顶层端口 ${name}`,
  expand: (label) => `展开 ${label}`,
  collapse: (label) => `折叠 ${label}`,
  signalLegend: '信号图例', allSignals: '全部',
  signalLabels: {
    clock: 'Clock 时钟', reset: 'Reset 复位', bus_ctrl: 'Control 控制总线', bus_data: 'Data / MEM 数据总线',
    irq: 'IRQ 中断/边带', inout: 'Inout 双向', signal: 'Signal 普通信号',
  },
  enterIp: '↳ 进入', drillInto: (module, count) => `进入 ${module} 内部视图（${count} 个子模块）`,
  hierarchy: '画布层级', back: '← 返回上层', readOnly: '只读透视',
  makeEditable: '转为可编辑', editableSubCanvas: '可编辑子画布',
};

export function strings(language: Language) {
  return language === 'zh' ? zh : en;
}

export function busToggleLabel(language: Language, folded: boolean) {
  if (language === 'en') return 'Fold Buses';
  return folded ? '总线已折叠' : zh.foldBuses;
}
