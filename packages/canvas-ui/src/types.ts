export type Language = 'en' | 'zh';
export type Theme = 'light' | 'dark';
export type FileKind = 'yaml' | 'verilog';
export type DiagramFormat = 'svg' | 'png';
export type SignalKind = 'clock' | 'reset' | 'bus_ctrl' | 'bus_data' | 'irq' | 'inout' | 'signal';

export interface PinPort {
  signalKind?: SignalKind;
  endpoint: string;
  portName: string;
  direction: 'INPUT' | 'OUTPUT' | 'INOUT';
  width: number | null;
  range: string;
  connected: boolean;
  tieOff: string;
  isFloating?: boolean;
  stale: boolean;
  hasError: boolean;
  hasWarning: boolean;
  yamlLine: number | null;
  verilogLine: number | null;
}

export interface BusGroup {
  id: string;
  label: string;
  protocol: string;
  side: 'left' | 'right';
  count: number;
  pins: PinPort[];
}

export interface CanvasNode {
  hasChildren?: boolean;
  childCount?: number;
  subSpecPath?: string;
  id: string;
  kind: 'top_inputs' | 'top_inouts' | 'top_outputs' | 'ip';
  title: string;
  subtitle: string;
  params: Record<string, string>;
  yamlLine: number | null;
  verilogLine: number | null;
  sourceFile: string;
  sourceLine: number | null;
  hasError: boolean;
  hasWarning: boolean;
  busGroups: BusGroup[];
}

export type SourceLines = Pick<PinPort, 'yamlLine' | 'verilogLine'>;

export interface CanvasNodeData extends Record<string, unknown> {
  card: CanvasNode;
  open: ReadonlySet<string>;
  synced: ReadonlySet<string>;
  language: Language;
  readOnly?: boolean;
  highlighted?: ReadonlySet<string>;
  onTracePin?: (endpoint: string) => void;
  onConcat?: (pin: PinPort) => void;
  onToggle: (key: string, nodeId: string) => void;
  onReveal: (source: SourceLines) => void;
}

export interface CanvasEdge {
  signalKind?: SignalKind;
  id: string;
  netId: string;
  netName: string;
  sourceNode: string;
  sourceHandle: string;
  targetNode: string;
  targetHandle: string;
  sourceEndpoint: string;
  targetEndpoint: string;
  isBus: boolean;
  busCount: number;
  label: string;
  signals: string[];
  connIds: string[];
  members?: (Pick<CanvasEdge, 'yamlLine' | 'verilogLine' | 'widthMapping' | 'mappingLabel' |
    'sourceWidth' | 'targetWidth' | 'mappingMsb' | 'mappingLsb' | 'mappingCustom' | 'allowedMappings' | 'invert'> &
    Partial<Pick<CanvasEdge, 'netId' | 'netName'>>)[];
  widthMapping: string;
  mappingLabel: string;
  sourceWidth?: number | null;
  targetWidth?: number | null;
  mappingMsb?: number | null;
  mappingLsb?: number | null;
  mappingCustom?: string;
  allowedMappings?: string[];
  invert?: boolean;
  isInout: boolean;
  isStale: boolean;
  hasError: boolean;
  hasWarning: boolean;
  yamlLine: number | null;
  verilogLine: number | null;
}

export interface BreadcrumbEntry {
  instance: string;
  module: string;
  sourceFile?: string;
  specPath?: string;
}

export interface HierarchyContext {
  mode: 'editable' | 'readonly_rtl';
  canPromoteEditable: boolean;
  rtlFile?: string;
  specPath?: string;
  breadcrumb: BreadcrumbEntry[];
}

export interface CanvasState {
  protocolVersion: 2;
  topModule: string;
  language: string;
  yamlPath: string;
  wrapperPath: string;
  wrapperCode: string;
  stats: {
    ips: number;
    modules: number;
    connections: number;
    topPorts: number;
    drcErrors: number;
    drcWarnings: number;
  };
  ipTree: IpTreeEntry[];
  designHierarchy?: DesignHierarchy;
  hierarchyContext?: HierarchyContext;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  savedPositions?: Record<string, { x: number; y: number }>;
  drcFindings: DrcFinding[];
  lineIndex: { yaml: Record<string, string[]>; verilog: Record<string, string[]> };
}

export type HostCanvasState = Omit<CanvasState, 'nodes'> & {
  nodes: (Omit<CanvasNode, 'kind'> & { kind: CanvasNode['kind'] | 'top_input' | 'top_inout' | 'top_output' })[];
};

export interface IpTreeEntry {
  kind: 'ip_package';
  id: string;
  label: string;
  sourcePath: string;
  topModule: string;
  inCanvas: boolean;
  instanceNames: string[];
  hierarchy: HierarchyNode[];
}

export interface HierarchyNode {
  instance: string;
  module: string;
  ports: number;
  params: Record<string, string>;
  sourceFile: string;
  sourceLine: number;
  isBlackbox: boolean;
  children: HierarchyNode[];
}

export interface DesignHierarchy {
  topModule: string;
  wrapperFile: string;
  wrapperLine: number | null;
  topPorts: (Pick<PinPort, 'endpoint' | 'direction' | 'range' | 'width' | 'verilogLine' | 'yamlLine'> & {
    name: string;
  })[];
  instances: (Omit<HierarchyNode, 'isBlackbox'> & {
    isBlackbox?: boolean;
    ipPackage: string;
    wrapperLine: number | null;
    yamlLine: number | null;
  })[];
}

export interface DrcFinding {
  ruleId: string;
  severity: 'ERROR' | 'WARNING' | 'INFO';
  instance: string;
  port: string;
  endpoint: string;
  net: string;
  description: string;
  rtlFile: string;
  rtlLine: number;
  yamlLine: number;
  verilogLine: number;
  waived: boolean;
  quickFixes: QuickFix[];
}

export interface QuickFix {
  id: string;
  action: 'export_to_top' | 'import_from_top' | 'tie_off_0' | 'waive';
  title: string;
  endpoint: string;
  ruleId?: string;
}

export interface WidthMismatchPrompt {
  source: string;
  target: string;
  sourceWidth: number;
  targetWidth: number;
  allowedMappings: string[];
  screenX: number;
  screenY: number;
  initialMapping?: string;
  initialMsb?: number | null;
  initialLsb?: number | null;
  initialPad?: string;
  replaceExisting?: boolean;
}

export interface SmartConnectMismatch {
  source: string;
  target: string;
  sourceWidth: number;
  targetWidth: number;
  allowedMappings: string[];
  rule: string;
  reason: string;
}

export type ConnectMessage = {
  type: 'connect';
  source: string;
  target: string;
  isBus?: boolean;
  widthMapping?: string;
  msb?: number | null;
  lsb?: number | null;
  customPad?: string;
  replaceExisting?: boolean;
};

export type HostMessage =
  | { type: 'ready' }
  | { type: 'revealSource'; file: FileKind | 'rtl'; path?: string; line: number }
  | ConnectMessage
  | { type: 'disconnect'; connIds?: string[]; endpoint?: string }
  | { type: 'setTieOff'; endpoint: string; value: string }
  | { type: 'setFloating'; endpoint: string; floating: boolean }
  | { type: 'smartConnect' }
  | { type: 'toggleBundle'; bundleBuses: boolean }
  | { type: 'runVerilator' }
  | { type: 'applyQuickFix'; action: string; endpoint: string; ruleId?: string }
  | { type: 'toggleLanguage'; language: Language }
  | { type: 'toggleTheme'; theme: Theme }
  | { type: 'openYaml' }
  | { type: 'drillDown'; instance: string; module: string }
  | { type: 'navigateBreadcrumb'; depth: number }
  | { type: 'promoteSubProject' }
  | { type: 'promoteToTop'; endpoint: string; portName?: string }
  | { type: 'renameTopPort'; oldName: string; newName: string }
  | { type: 'removeTopPort'; portName: string }
  | { type: 'updateInstance'; instanceName: string; newName?: string; params?: Record<string, string> }
  | { type: 'removeInstance'; instanceName: string }
  | { type: 'duplicateInstance'; instanceName: string; newName?: string }
  | { type: 'renameNet'; netId: string; newName: string }
  | { type: 'saveLayout'; positions: NonNullable<CanvasState['savedPositions']> }
  | { type: 'clearLayout' }
  | { type: 'connectBus'; sourceGroup: string; targetGroup: string; replaceExisting?: boolean }
  | { type: 'toggleInvert'; connId: string; invert: boolean }
  | { type: 'setConcat'; target: string; sources: string[] }
  | { type: 'exportDiagram'; format: DiagramFormat; content: string; suggestedName?: string }
  | { type: 'undo' }
  | { type: 'redo' };

export type VerilatorResult = { type: 'verilatorResult'; passed: boolean; walltimeMs?: number; message: string };

export type CanvasMessage =
  | { type: 'state'; state: HostCanvasState; language?: Language; bundleBuses?: boolean; theme?: Theme }
  | { type: 'cursorChanged'; fileKind: FileKind; line: number }
  | { type: 'widthMismatch'; prompt: WidthMismatchPrompt }
  | { type: 'smartConnectResult'; applied: number; skipped: number; widthMismatches: SmartConnectMismatch[] }
  | VerilatorResult
  | { type: 'languageChanged'; language: Language }
  | { type: 'themeChanged'; theme: Theme }
  | { type: 'requestExportDiagram'; format: DiagramFormat }
  | { type: 'openSearch' };
