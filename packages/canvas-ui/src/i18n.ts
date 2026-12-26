import type { FileKind, Language, SignalKind } from './types';

const en = {
  smartConnect: 'Smart Connect', foldBuses: 'Fold Buses', autoLayout: 'Auto Layout',
  search: 'Search (⌘F / Ctrl+F)', searchPlaceholder: 'Search IP, port, or net…', searchEmpty: 'No matches',
  minimap: 'Minimap', exportSvg: 'Export SVG', exportPng: 'Export PNG (2×)', exportReviewPack: 'Export Design Review Pack',
  reviewPack: 'Review', exportFailed: 'Diagram export failed.',
  editInstance: 'Edit Instance', concat: 'Concat', inverted: 'Inverted signal', clearTrace: 'Clear Trace',
  verilatorRunning: 'Verilator running…',
  syncedLine: (fileKind: FileKind, line: number) => `Synced · ${fileKind === 'verilog' ? 'Wrapper' : 'YAML'} Line ${line}`,
  widthMapping: 'Width Mapping', padBits: 'Pad Bits', applyMapping: 'Apply & Sync Code',
  editMapping: 'Click to edit width mapping', mapWidth: 'Map Width',
  smartConnectMismatches: (applied: number, mismatches: number) =>
    `Smart Connect: ${applied} connected, ${mismatches} skipped due to width mismatch`,
  tiePin: '⊥ Tie', tieOffValue: 'Tie-Off Value', applyTieOff: 'Apply Tie-Off', clearTieOff: 'Clear',
  verilogLiteral: 'Verilog literal', badLiteral: 'Enter a valid Verilog literal.', zero: 'Zero', ones: 'Ones',
  floatPin: '⊘ NC', floating: 'Intentional Float (NC)', unmarkFloating: 'Intentional Float (NC) — click to unmark',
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
    irq: 'IRQ / Sideband', inout: 'Inout (Bi-dir)', sv_interface: 'SV Interface', signal: 'General Signal',
  } satisfies Record<SignalKind, string>,
  groupRegion: 'Group into Subsystem Region', ungroupRegion: 'Ungroup Subsystem Region', regionName: 'Subsystem name',
  subsystem: 'Subsystem', regionSize: (count: number) => `${count} ${count === 1 ? 'IP' : 'IPs'}`,
  clockDomains: 'Clock domains', interfaces: 'Interfaces',
  issueCounts: (errors: number, warnings: number, cdc: number) => `${errors} errors · ${warnings} warnings · ${cdc} CDC`,
  syncDiff: 'Sync Diff', syncDiffTitle: 'IP Upgrade Sync Diff', applySync: 'Apply Sync', loadingSyncDiff: 'Checking for IP changes…',
  noSyncChanges: 'No IP changes to sync.', syncAdded: '+ Added', syncRemoved: '− Removed', syncWidth: '↔ Width Changed',
  syncDirection: '↔ Direction Changed', syncAffected: 'Affected Nets', syncRenames: 'Suggested Renames',
  enterIp: '↳ Enter', drillInto: (module: string, count: number) => `Drill into ${module} (${count} submodules)`,
  hierarchy: 'Canvas hierarchy', back: '← Back', readOnly: 'Inspect · Read-only',
  makeEditable: 'Make Editable', editableSubCanvas: 'Editable Sub-Canvas',
};

const zh: typeof en = {
  smartConnect: '智能连线', foldBuses: '折叠总线', autoLayout: '自动排版',
  search: '搜索 (⌘F / Ctrl+F)', searchPlaceholder: '搜索 IP、端口或信号名…', searchEmpty: '未找到匹配项',
  minimap: '缩略图', exportSvg: '导出 SVG', exportPng: '导出 PNG (2×)', exportReviewPack: '导出设计评审包',
  reviewPack: '评审包', exportFailed: '导出原理图失败。',
  editInstance: '编辑实例', concat: '拼接', inverted: '反相信号', clearTrace: '清除追踪',
  verilatorRunning: '正在运行 Verilator…', syncedLine: (fileKind, line) => `已同步 · ${fileKind === 'verilog' ? 'RTL' : 'YAML'} 第 ${line} 行`,
  widthMapping: '位宽映射', padBits: '填充位', applyMapping: '应用并同步代码',
  editMapping: '点击修改位宽映射', mapWidth: '配置位宽',
  smartConnectMismatches: (applied, mismatches) => `智能连线：已连 ${applied} 条，${mismatches} 条因位宽不齐跳过`,
  tiePin: '⊥ Tie 值', tieOffValue: 'Tie 值', applyTieOff: '应用 Tie 值', clearTieOff: '清除 Tie 值',
  verilogLiteral: 'Verilog 字面量', badLiteral: '请输入有效的 Verilog 字面量。', zero: '全零', ones: '全一',
  floatPin: '⊘ NC', floating: 'Float (NC)', unmarkFloating: 'Float (NC) — 点击取消',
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
    irq: 'IRQ 中断/边带', inout: 'Inout 双向', sv_interface: 'SV 接口', signal: 'Signal 普通信号',
  },
  groupRegion: '编组为子系统区域', ungroupRegion: '取消子系统区域编组', regionName: '子系统名称',
  subsystem: '子系统', regionSize: (count) => `${count} 个 IP`,
  clockDomains: '时钟域', interfaces: '接口',
  issueCounts: (errors, warnings, cdc) => `${errors} 个错误 · ${warnings} 个警告 · ${cdc} 个 CDC`,
  syncDiff: '同步差异', syncDiffTitle: 'IP 升级同步差异', applySync: '应用同步', loadingSyncDiff: '正在检查 IP 变更…',
  noSyncChanges: '没有需要同步的 IP 变更。', syncAdded: '+ 新增', syncRemoved: '− 移除', syncWidth: '↔ 位宽变更',
  syncDirection: '↔ 方向变更', syncAffected: '受影响的网络', syncRenames: '建议重命名',
  enterIp: '↳ 进入', drillInto: (module, count) => `进入 ${module} 内部视图（${count} 个子模块）`,
  hierarchy: '画布层级', back: '← 返回上层', readOnly: '只读透视',
  makeEditable: '转为可编辑', editableSubCanvas: '可编辑子画布',
};

export function strings(language: Language) {
  return language === 'zh' ? zh : en;
}

export function busToggleLabel(language: Language, folded: boolean) {
  if (language === 'en') return folded ? 'Unfold Buses' : en.foldBuses;
  return folded ? '总线已折叠' : zh.foldBuses;
}
