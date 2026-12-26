export type Language = 'en' | 'zh';
export type Theme = 'light' | 'dark';
export type FileKind = 'yaml' | 'verilog';
export type DiagramFormat = 'svg' | 'png';
export type SignalKind = 'clock' | 'reset' | 'bus_ctrl' | 'bus_data' | 'irq' | 'inout' | 'sv_interface' | 'signal';
export type SessionMode = 'existing' | 'draft' | 'inspect';
export type CanvasContext = { sessionId: string; revision: number; instancePath: string[] };
export type Issue = { code: string; severity: 'info' | 'warning' | 'error'; message: string;
  path?: string; line?: number; expression?: string };
export type ParameterMeta = { name: string; defaultExpr: string; effective: string; overridable: boolean; sourceLine?: number };
export type ConcatEdge = { target: string; sources: string[]; verilogLine?: number };
export type StitchScope = { mode: 'auto' | 'exact' | 'clk-rst' | 'bus'; owners: string[];
  groups?: [string, string]; domains?: Record<string, string> };
export type StitchRow = { id: string; source: string; target: string; rule: string; reason: string;
  status: 'ready' | 'review' | 'blocked' | 'width' | 'already'; confidence: 'high' | 'medium' | 'low';
  checked: boolean; sourceWidth: number | null; targetWidth: number | null; allowedMappings: string[] };
export type StitchChoice = { id: string; widthMapping?: string; msb?: number; lsb?: number; customPad?: string };
export type StitchPlan = { planId: string; fingerprint: string; rows: StitchRow[]; unmatched: string[];
  planned: number; skipped: number; issues: Issue[] };
export type ScanPhase = 'walk' | 'parse' | 'elaborate';
export type OpenProgress = { type: 'openProgress'; scanId: string; phase: ScanPhase; done: number; total?: number };
export type RequestContext = { ctx: CanvasContext; requestId: string };
export type InstancePreview = RequestContext & { type: 'instancePreview'; parameters: ParameterMeta[];
  affectedConnIds: string[]; issues: Issue[] };
export type OperationResult = RequestContext & { type: 'operationResult'; ok: boolean; issues: Issue[]; applied?: number };

export type CanvasRegion = { id: string; label: string; nodeIds: string[]; color?: string };
export type BusMemberTemplate = {
  role: string;
  aliases: string[];
  direction_from_master: 'out' | 'in' | 'inout';
  required: boolean;
  width_hint: number | null;
};
export type BusProtocolTemplate = {
  name: string;
  display_name: string;
  signal_class: string;
  color_hex: string | null;
  master_prefixes: string[];
  slave_prefixes: string[];
  members: BusMemberTemplate[];
  min_match_members: number;
};
export type NamingConvention = {
  net_template: string;
  header_template: string;
  author: string;
  company: string;
  indent_spaces: number;
  port_align: boolean;
  signal_prefix: string;
};
export type TeamConventions = {
  busTemplates: BusProtocolTemplate[];
  naming: NamingConvention | null;
};
type SyncPort = Pick<PinPort, 'portName' | 'direction' | 'width' | 'range'>;
export type SyncRename = { oldPort: string; newPort: string; confidence?: number };
export type IpSyncDiffPayload = {
  hasChanges: boolean;
  modules: {
    module: string;
    addedPorts: SyncPort[];
    removedPorts: SyncPort[];
    widthChangedPorts: { portName: string; oldWidth: number | null; newWidth: number | null; oldRange?: string; newRange?: string }[];
    directionChangedPorts?: { portName: string; oldDirection: string; newDirection: string }[];
  }[];
  affectedConnections: { source: string; destination: string; connId?: string; netName?: string; reason?: string }[];
  suggestedRenames: (SyncRename | [string, string])[];
  diagnostics?: string[];
};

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
  interfaceId?: string;
  id: string;
  label: string;
  protocol: string;
  side: 'left' | 'right';
  count: number;
  pins: PinPort[];
}

export interface CanvasNode {
  clockDomains?: string[];
  regionId?: string;
  hasChildren?: boolean;
  childCount?: number;
  subSpecPath?: string;
  id: string;
  kind: 'top_inputs' | 'top_inouts' | 'top_outputs' | 'ip' | 'concat';
  title: string;
  subtitle: string;
  params: Record<string, string>;
  parameters?: ParameterMeta[];
  yamlLine: number | null;
  verilogLine: number | null;
  sourceFile: string;
  sourceLine: number | null;
  hasError: boolean;
  hasWarning: boolean;
  busGroups: BusGroup[];
  pinFilter?: PinFilterState;
  concatTarget?: string;
}

export type PinFilterState = { mode: 'all' | 'unconnected' | 'issues' | 'input' | 'output'; query: string; page: number };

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
  onPinFilter?: (filter: PinFilterState) => void;
  onToggle: (key: string, nodeId: string) => void;
  onReveal: (source: SourceLines) => void;
}

export interface CanvasEdge {
  signalKind?: SignalKind;
  cdcCrossing?: { sourceDomain: string; targetDomain: string; suggestion?: string };
  interfaceType?: string;
  concatTarget?: string;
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
  members?: (CanvasEdgeMember | LegacyCanvasEdgeMember)[];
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

type LegacyCanvasEdgeMember = Pick<CanvasEdge, 'yamlLine' | 'verilogLine' | 'widthMapping' | 'mappingLabel' |
  'sourceWidth' | 'targetWidth' | 'mappingMsb' | 'mappingLsb' | 'mappingCustom' | 'allowedMappings' | 'invert'> &
  Partial<Pick<CanvasEdge, 'netId' | 'netName'>>;

export type CanvasEdgeMember = LegacyCanvasEdgeMember & {
  connId: string; netId: string; netName: string; sourceEndpoint: string; targetEndpoint: string;
  signalKind: SignalKind; sourceWidth: number | null; targetWidth: number | null; invert: boolean;
};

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
  issues?: Issue[];
  concats?: ConcatEdge[];
  fingerprint?: string;
  savedPositions?: Record<string, { x: number; y: number }>;
  regions?: CanvasRegion[];
  teamConventions?: TeamConventions;
  syncDiff?: IpSyncDiffPayload;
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

type LegacyHostMessage =
  | { type: 'ready'; api?: 1 }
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
  | { type: 'exportReviewPack'; payload: { canvasSvg: string; lang: Language } }
  | { type: 'undo' }
  | { type: 'redo' };

export type EditMessage = Extract<LegacyHostMessage, { type: 'connect' | 'disconnect' | 'setTieOff' |
  'setFloating' | 'applyQuickFix' | 'promoteSubProject' | 'promoteToTop' | 'renameTopPort' | 'removeTopPort' |
  'updateInstance' | 'removeInstance' | 'duplicateInstance' | 'renameNet' | 'saveLayout' | 'clearLayout' |
  'connectBus' | 'toggleInvert' | 'setConcat' | 'undo' | 'redo' }>;

export type HostMessage =
  | Exclude<LegacyHostMessage, EditMessage>
  | (EditMessage & Partial<RequestContext>)
  | { type: 'cancelOpen'; scanId: string }
  | ({ type: 'requestSyncDiff' } & Partial<RequestContext>)
  | ({ type: 'applySyncDiff'; acceptRenames?: [string, string][] } & Partial<RequestContext>)
  | ({ type: 'saveRegions'; regions: Pick<CanvasRegion, 'id' | 'label' | 'nodeIds'>[] } & Partial<RequestContext>)
  | (RequestContext & (
    { type: 'saveDraft' } |
    { type: 'quickAdd'; packageId: string; position: { x: number; y: number } } |
    { type: 'planStitch'; scope: StitchScope } |
    { type: 'applyStitch'; planId: string; selected: StitchChoice[] } |
    { type: 'previewInstance'; instanceName: string; newName?: string; params: Record<string, string> }
  ));

export type VerilatorResult = { type: 'verilatorResult'; passed: boolean; walltimeMs?: number; message: string;
  ctx?: CanvasContext; fingerprint?: string };

export type CanvasMessage =
  | { type: 'state'; state: HostCanvasState; language?: Language; bundleBuses?: boolean; theme?: Theme;
    ctx?: CanvasContext; mode?: SessionMode; dirty?: boolean; lossless?: boolean; canUndo?: boolean; canRedo?: boolean;
    fingerprint?: string }
  | OpenProgress
  | ({ type: 'syncDiffResult'; diff: IpSyncDiffPayload } & Partial<RequestContext>)
  | (RequestContext & { type: 'stitchPlan'; plan: StitchPlan })
  | InstancePreview
  | OperationResult
  | { type: 'cursorChanged'; fileKind: FileKind; line: number }
  | { type: 'widthMismatch'; prompt: WidthMismatchPrompt }
  | { type: 'smartConnectResult'; applied: number; skipped: number; widthMismatches: SmartConnectMismatch[] }
  | VerilatorResult
  | { type: 'languageChanged'; language: Language }
  | { type: 'themeChanged'; theme: Theme }
  | { type: 'requestExportDiagram'; format: DiagramFormat }
  | { type: 'requestExportReviewPack'; lang?: Language }
  | { type: 'openSearch' };
