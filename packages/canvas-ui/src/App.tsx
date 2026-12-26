import { useCallback, useEffect, useId, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import { Background, ConnectionMode, getViewportForBounds, MiniMap, ReactFlow, ReactFlowProvider, useReactFlow, useStore,
  type Connection, type OnConnectEnd, type OnConnectStart, type OnNodesChange } from '@xyflow/react';
import type { HostBridge } from './bridge';
import { BreadcrumbBar } from './components/BreadcrumbBar';
import { BoundaryPortNode, type BoundaryFlowNode } from './components/BoundaryPortNode';
import { BusEdge, SignalMarkers, type BusFlowEdge } from './components/BusEdge';
import { CanvasSearch } from './components/CanvasSearch';
import { CanvasMenu } from './components/CanvasMenu';
import { ConcatNode, type ConcatFlowNode } from './components/ConcatNode';
import { EdgeActionMenu } from './components/EdgeActionMenu';
import { GlueConcatDialog } from './components/GlueConcatDialog';
import { InstanceEditPopover } from './components/InstanceEditPopover';
import { IpNode, type IpFlowNode } from './components/IpNode';
import { RegionNode, type RegionFlowNode } from './components/RegionNode';
import { SignalLegend } from './components/SignalLegend';
import { SmartConnectBanner } from './components/SmartConnectBanner';
import { SmartOpenBar } from './components/SmartOpenBar';
import { StitchReview } from './components/StitchReview';
import { SyncDiffPanel } from './components/SyncDiffPanel';
import { TieOffPopover, type TieOffPrompt } from './components/TieOffPopover';
import { TopToolbar } from './components/TopToolbar';
import { WidthMappingPopover } from './components/WidthMappingPopover';
import { exportCanvasToSvg, svgToPngDataUrl } from './export/exportDiagram';
import { allGroups, classifyEdges, concatGraph, connectionEndpoints, expandBundles, presentationState,
  structuredMembers, syncIds, type DisplayEdge } from './graph';
import { strings } from './i18n';
import { layoutCanvas, rerouteMovedNodes, type CanvasLayout } from './layout/elkLayout';
import { defaultPinFilter, groupKey, hasPinFilter, ipSummaryGeometry, isIndividualGroup, layoutGroups, LOD_ZOOM, nodeGeometry, PIN_PAGE_SIZE,
  pinWindow, visibleEdges, type Point } from './layout/geometry';
import { canvasRegions, projectRegions, regionBounds, regionNodeId } from './layout/regions';
import { CodePreview } from './preview/CodePreview';
import { traceFromEdge, traceFromEndpoint } from './trace/traceNet';
import type { CanvasContext, CanvasEdge, CanvasMessage, CanvasNode, CanvasNodeData, CanvasRegion, CanvasState, ConnectMessage, DiagramFormat,
  EditMessage, FileKind, HostMessage, InstancePreview, IpSyncDiffPayload, Language, OpenProgress, OperationResult, PinFilterState, PinPort,
  RequestContext, SessionMode, SignalKind, SourceLines, StitchPlan, StitchScope, Theme, VerilatorResult, WidthMismatchPrompt } from './types';

const nodeTypes = { ipNode: IpNode, boundaryPort: BoundaryPortNode, concat: ConcatNode, region: RegionNode };
const edgeTypes = { bus: BusEdge };
const emptyLayout: CanvasLayout = { positions: {}, routes: {} };
const minZoom = 0.05;
const textEntry = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

type Cursor = { fileKind: FileKind; line: number };
type FlowNode = IpFlowNode | BoundaryFlowNode | ConcatFlowNode | RegionFlowNode;
type PromotionDrag = { start: Point; source: Element; direction: 'INPUT' | 'OUTPUT'; endpoint: string };
type SmartConnectResult = Extract<CanvasMessage, { type: 'smartConnectResult' }>;
type PinHit = { nodeId: string; endpoint?: string };
type SearchHit = PinHit | { edgeId: string } | { pins: PinHit[] };
type Surface = 'open' | 'edge' | 'instance' | 'concat' | 'mapping' | 'tie' | 'review' | 'context' | 'layout' | 'canvas' | 'regions' | 'syncDiff';
type Command = EditMessage | Extract<HostMessage, { type: 'requestSyncDiff' | 'applySyncDiff' | 'saveRegions' }> |
  { [K in Extract<HostMessage, RequestContext>['type']]:
  Omit<Extract<HostMessage, { type: K }>, keyof RequestContext> }[Extract<HostMessage, RequestContext>['type']];
type RequestFeedback = Partial<Record<Surface, { pending?: boolean; error?: string }>>;
type PendingRequest = { ctx: CanvasContext; surface: Surface; type: Command['type'];
  onSuccess?: () => void; onFailure?: (error: string) => void };

const scopeKey = (ctx: CanvasContext) => JSON.stringify([ctx.sessionId, ctx.instancePath]);
const sameScope = (left: CanvasContext | undefined, right: CanvasContext) => left && scopeKey(left) === scopeKey(right);

function eventPoint(event: MouseEvent | TouchEvent): Point | undefined {
  const contact = 'changedTouches' in event ? event.changedTouches[0] : event;
  return contact && { x: contact.clientX, y: contact.clientY };
}

function projectKey(state: CanvasState) {
  return JSON.stringify([state.yamlPath, state.hierarchyContext?.breadcrumb.map(({ instance, module }) => [instance, module])]);
}

function canvasAnchor(container: HTMLElement | null, point?: Point) {
  const bounds = container?.getBoundingClientRect();
  return point ? { screenX: point.x - (bounds?.left ?? 0), screenY: point.y - (bounds?.top ?? 0) } :
    { screenX: (bounds?.width ?? 0) / 2, screenY: (bounds?.height ?? 0) / 2 };
}

function busConnection({ sourceHandle, targetHandle }: Partial<Pick<Connection, 'sourceHandle' | 'targetHandle'>>) {
  if (sourceHandle?.includes('::bus:') && targetHandle?.includes('::bus:') &&
    sourceHandle.replace(/(?:::opposite|:out)$/, '') !== targetHandle.replace(/(?:::opposite|:out)$/, '')) {
    return { sourceGroup: sourceHandle, targetGroup: targetHandle };
  }
}

function nodePosition(id: string, layout: CanvasLayout, moved?: Record<string, Point>) {
  if (moved && Object.hasOwn(moved, id)) return moved[id];
  return Object.hasOwn(layout.positions, id) ? layout.positions[id] : undefined;
}

function canUseLayoutRoute(edge: CanvasEdge, moved: Record<string, Point>, lod: boolean) {
  return !lod && [edge.sourceNode, edge.targetNode].every((id) => !id.startsWith('::region:') && !Object.hasOwn(moved, id));
}

export function App({ bridge }: { bridge: HostBridge }) {
  return <ReactFlowProvider><Canvas bridge={bridge} /></ReactFlowProvider>;
}

function Canvas({ bridge }: { bridge: HostBridge }) {
  const [state, setState] = useState<CanvasState>();
  const [mode, setMode] = useState<SessionMode>();
  const [context, setContext] = useState<CanvasContext>();
  const [openProgress, setOpenProgress] = useState<OpenProgress>();
  const [feedback, setFeedback] = useState<RequestFeedback>({});
  const [instancePreview, setInstancePreview] = useState<InstancePreview>();
  const [review, setReview] = useState<{ scope: StitchScope; plan?: StitchPlan }>();
  const [canvasMenu, setCanvasMenu] = useState<{ anchor: Point; position?: Point; nodeId?: string; regionId?: string }>();
  const [batchDelete, setBatchDelete] = useState<CanvasEdge[]>();
  const [pinFilters, setPinFilters] = useState<Record<string, PinFilterState>>({});
  const [language, setLanguage] = useState<Language>('en');
  const [theme, setTheme] = useState<Theme>(() => document.body.matches('.vscode-light, .vscode-high-contrast-light') ? 'light' : 'dark');
  const [folded, setFolded] = useState(true);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [forcedMembers, setForcedMembers] = useState<Set<string>>(new Set());
  const [cursor, setCursor] = useState<Cursor>();
  const [prompt, setPrompt] = useState<WidthMismatchPrompt>();
  const [tiePrompt, setTiePrompt] = useState<TieOffPrompt>();
  const [smartConnectResult, setSmartConnectResult] = useState<SmartConnectResult>();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<VerilatorResult>();
  const [layout, setLayout] = useState(emptyLayout);
  const [moved, setMoved] = useState<Record<string, Point>>({});
  const [measured, setMeasured] = useState<Record<string, { width: number; height: number }>>({});
  const [layoutRequest, setLayoutRequest] = useState(0);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [selectedIps, setSelectedIps] = useState<ReadonlySet<string>>(new Set());
  const [collapsedRegions, setCollapsedRegions] = useState<ReadonlySet<string>>(new Set());
  const [syncDiff, setSyncDiff] = useState<IpSyncDiffPayload>();
  const [syncDiffOpen, setSyncDiffOpen] = useState(false);
  const [menu, setMenu] = useState<{ edgeId: string; anchor: Point }>();
  const [instanceEditor, setInstanceEditor] = useState<{ nodeId: string; anchor: Point }>();
  const [concatEndpoint, setConcatEndpoint] = useState<string>();
  const [traceStart, setTraceStart] = useState<{ endpoint: string; edgeId?: string }>();
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchHit, setSearchHit] = useState<SearchHit>();
  const [minimapOpen, setMinimapOpen] = useState(false);
  const [exportRequest, setExportRequest] = useState<{ format: DiagramFormat } | { format: 'reviewPack'; lang?: Language }>();
  const [exportFailed, setExportFailed] = useState(false);
  const focusRequest = useRef<{ hit: SearchHit; waitFor?: CanvasLayout } | undefined>(undefined);
  const [activeSignalFilter, setActiveSignalFilter] = useState<SignalKind | null>(null);
  const root = useRef<HTMLElement>(null);
  const overlays = useRef<HTMLDivElement>(null);
  const project = useRef('');
  const currentContext = useRef<CanvasContext | undefined>(undefined);
  const stateVersion = useRef('');
  const stateFingerprint = useRef<string | undefined>(undefined);
  const lintVersion = useRef<string | undefined>(undefined);
  const cancelledScan = useRef<string | undefined>(undefined);
  const pendingRequests = useRef(new Map<string, PendingRequest>());
  const savedSnapshot = useRef<CanvasState['savedPositions']>(undefined);
  const requestSequence = useRef(0);
  const readOnlySnapshot = useRef(false);
  const requestedFit = useRef(true);
  const autoFrame = useRef(true);
  const requestedAnchor = useRef<{ id: string; point: Point } | undefined>(undefined);
  const pointer = useRef<Point | undefined>(undefined);
  const promotionDrag = useRef<PromotionDrag | undefined>(undefined);
  const drops = useRef(new Map<string, Point>());
  const flow = useReactFlow<FlowNode, BusFlowEdge>();
  const minimapWidth = useStore((store) => Math.max(1, Math.min(164, Math.floor(store.width * 0.36))));
  const lod = useStore((store) => store.transform[2] < LOD_ZOOM);
  const copy = strings(language);
  const markerPrefix = useId();
  const hierarchy = state?.hierarchyContext;
  const readOnly = mode === 'inspect' || hierarchy?.mode === 'readonly_rtl';
  const parentDepth = (hierarchy?.breadcrumb.length ?? 0) - 2;
  const hasSmartConnectBanner = !readOnly && Boolean(smartConnectResult?.widthMismatches.length);

  const sendRequest = useCallback((surface: Surface, command: Command, onSuccess?: () => void,
    onFailure?: (error: string) => void) => {
    const ctx = currentContext.current;
    if (!ctx) {
      if (command.type === 'planStitch' || command.type === 'applyStitch' || command.type === 'previewInstance' ||
        command.type === 'quickAdd' || command.type === 'saveDraft') {
        setFeedback((previous) => ({ ...previous, [surface]: { error: language === 'zh'
          ? '此操作需要 v2.1 宿主。' : 'This action requires a v2.1 host.' } }));
        return false;
      }
      bridge.post(command);
      onSuccess?.();
      return true;
    }
    if ([...pendingRequests.current.values()].some((request) => request.surface === surface)) return false;
    const requestId = crypto.randomUUID?.() ?? `${markerPrefix}-${++requestSequence.current}`;
    pendingRequests.current.set(requestId, { ctx, surface, type: command.type, onSuccess, onFailure });
    setFeedback((previous) => ({ ...previous, [surface]: { pending: true } }));
    bridge.post({ ...command, ctx, requestId });
    return true;
  }, [bridge, language, markerPrefix]);

  const closePopovers = useCallback(() => {
    setMenu(undefined);
    setTiePrompt(undefined);
    setPrompt(undefined);
    setInstanceEditor(undefined);
    setConcatEndpoint(undefined);
    setSearchOpen(false);
    setSyncDiffOpen(false);
    setCanvasMenu(undefined);
    setBatchDelete(undefined);
    setInstancePreview(undefined);
    setFeedback((previous) => Object.fromEntries(Object.entries(previous).filter(([surface, value]) =>
      value.pending || ['open', 'review', 'layout', 'canvas', 'syncDiff'].includes(surface))));
  }, []);

  const openSearch = useCallback(() => {
    closePopovers();
    setSearchOpen(true);
  }, [closePopovers]);

  const openMapping = useCallback((details: Omit<WidthMismatchPrompt, 'screenX' | 'screenY'>, point?: Point) => {
    closePopovers();
    setPrompt({ ...details, ...canvasAnchor(root.current, point) });
  }, [closePopovers]);

  useEffect(() => {
    const receive = (message: CanvasMessage) => {
      switch (message.type) {
        case 'state': {
          const snapshot = presentationState(message.state);
          const nextProject = message.ctx ? scopeKey(message.ctx) : projectKey(snapshot);
          const changedProject = project.current !== nextProject;
          const version = JSON.stringify([nextProject, message.ctx?.revision,
            message.fingerprint ?? snapshot.fingerprint ?? (message.ctx ? '' : [snapshot.wrapperCode, snapshot.savedPositions])]);
          const revisionChanged = stateVersion.current !== version;
          if (revisionChanged || snapshot.syncDiff) setSyncDiff(snapshot.syncDiff);
          stateVersion.current = version;
          stateFingerprint.current = message.fingerprint ?? snapshot.fingerprint;
          currentContext.current = message.ctx;
          setContext(message.ctx);
          setMode(message.mode);
          setOpenProgress(undefined);
          readOnlySnapshot.current = message.mode === 'inspect' || snapshot.hierarchyContext?.mode === 'readonly_rtl';
          if (revisionChanged) {
            setResult(undefined);
            setRunning(false);
            setInstancePreview(undefined);
            setSmartConnectResult(undefined);
            drops.current.clear();
            promotionDrag.current = undefined;
            for (const [id, request] of pendingRequests.current) {
              if (request.type !== 'requestSyncDiff' || request.ctx.revision === message.ctx?.revision) continue;
              pendingRequests.current.delete(id);
              setFeedback((previous) => ({ ...previous, syncDiff: {} }));
              setSyncDiffOpen(false);
            }
          }
          if (changedProject) {
            project.current = nextProject;
            pendingRequests.current.clear();
            setFeedback({});
            setPinFilters({});
            setForcedMembers(new Set());
            setReview(undefined);
            setOpen(message.bundleBuses === false ? allGroups(snapshot.nodes) : new Set());
            setCursor(undefined);
            setResult(undefined);
            setRunning(false);
            setSelected(new Set());
            setSelectedIps(new Set());
            setCollapsedRegions(new Set());
            savedSnapshot.current = snapshot.savedPositions;
            setLayout(emptyLayout);
            setMoved({});
            setMeasured({});
            setActiveSignalFilter(null);
            setTraceStart(undefined);
            setSearchHit(undefined);
            focusRequest.current = undefined;
            requestedAnchor.current = undefined;
            requestedFit.current = true;
          }
          if (changedProject || readOnlySnapshot.current && revisionChanged) {
            closePopovers();
            setSmartConnectResult(undefined);
            drops.current.clear();
            promotionDrag.current = undefined;
          }
          setState(snapshot);
          if (message.language) setLanguage(message.language);
          if (message.theme) setTheme(message.theme);
          if (message.bundleBuses !== undefined) setFolded(message.bundleBuses);
          break;
        }
        case 'cursorChanged': setCursor({ fileKind: message.fileKind, line: message.line }); break;
        case 'languageChanged': setLanguage(message.language); break;
        case 'themeChanged': setTheme(message.theme); break;
        case 'openSearch': openSearch(); break;
        case 'requestExportDiagram': setExportRequest({ format: message.format }); break;
        case 'requestExportReviewPack': setExportRequest({ format: 'reviewPack', lang: message.lang }); break;
        case 'openProgress':
          if (message.scanId !== cancelledScan.current) setOpenProgress(message);
          break;
        case 'syncDiffResult': {
          const current = currentContext.current;
          const requestId = message.requestId ?? [...pendingRequests.current].find(([, request]) => request.type === 'requestSyncDiff')?.[0];
          const request = requestId ? pendingRequests.current.get(requestId) : undefined;
          if (message.ctx && (!sameScope(current, message.ctx) || message.ctx.revision !== current?.revision)) break;
          if (requestId) {
            if (request?.type !== 'requestSyncDiff' || !current || !sameScope(request.ctx, current) ||
              request.ctx.revision !== current.revision) break;
            pendingRequests.current.delete(requestId);
            setFeedback((previous) => ({ ...previous, syncDiff: {} }));
          } else if (current && !message.ctx) break;
          setSyncDiff(message.diff);
          if (!requestId) {
            closePopovers();
            setSyncDiffOpen(true);
          }
          break;
        }
        case 'stitchPlan':
        case 'instancePreview':
        case 'operationResult': {
          const request = pendingRequests.current.get(message.requestId);
          if (!request || !sameScope(currentContext.current, message.ctx) || !sameScope(request.ctx, message.ctx)) break;
          const expected = request.type === 'planStitch' ? 'stitchPlan' : request.type === 'previewInstance' ?
            'instancePreview' : request.type === 'requestSyncDiff' ? 'syncDiffResult' : 'operationResult';
          if (message.type !== expected && !(message.type === 'operationResult' && !message.ok)) break;
          pendingRequests.current.delete(message.requestId);
          const outdated = message.type !== 'operationResult' && message.ctx.revision !== currentContext.current?.revision;
          const error = outdated ? 'The canvas changed. Run the preview again.' :
            message.type === 'operationResult' && !message.ok
              ? message.issues.map((issue) => issue.message).join(' · ') || 'The host rejected the operation.' : undefined;
          setFeedback((previous) => ({ ...previous, [request.surface]: { error } }));
          if (error) request.onFailure?.(error);
          else if (message.type === 'operationResult') request.onSuccess?.();
          else if (message.type === 'stitchPlan') setReview((previous) => previous && { ...previous, plan: message.plan });
          else setInstancePreview(message);
          break;
        }
        case 'verilatorResult':
          if (lintVersion.current && lintVersion.current !== stateVersion.current) break;
          if (message.fingerprint && stateFingerprint.current && message.fingerprint !== stateFingerprint.current) break;
          if (message.ctx && (!sameScope(currentContext.current, message.ctx) ||
            message.ctx.revision !== currentContext.current?.revision)) break;
          setRunning(false);
          setResult(message);
          break;
        case 'smartConnectResult':
          if (!readOnlySnapshot.current) setSmartConnectResult(message);
          break;
        case 'widthMismatch': {
          if (readOnlySnapshot.current) break;
          const { screenX, screenY, ...details } = message.prompt;
          const key = JSON.stringify([details.source, details.target]);
          const drop = drops.current.get(key);
          drops.current.delete(key);
          openMapping(details, screenX || screenY ? { x: screenX, y: screenY } : drop);
          break;
        }
      }
    };
    const unsubscribe = bridge.subscribe(receive);
    bridge.post({ type: 'ready', api: 1 });
    return unsubscribe;
  }, [bridge, closePopovers, openMapping, openSearch]);

  useEffect(() => { document.documentElement.lang = language === 'zh' ? 'zh-Hans' : 'en'; }, [language]);

  const concats = useMemo(() => state ? concatGraph(state) : { nodes: [], edges: [] }, [state]);
  const graphNodes = useMemo(() => [...(state?.nodes ?? []).map((node) => pinFilters[node.id]
    ? { ...node, pinFilter: pinFilters[node.id] } : node), ...concats.nodes], [state, pinFilters, concats.nodes]);
  const displayedEdges = useMemo(() => {
    if (!state) return [];
    return classifyEdges(graphNodes, visibleEdges<DisplayEdge>(graphNodes,
      [...expandBundles(state, state.edges, open, forcedMembers), ...concats.edges], open));
  }, [state, graphNodes, open, forcedMembers, concats.edges]);
  const regions = useMemo(() => canvasRegions(state?.regions, state?.nodes ?? []), [state?.regions, state?.nodes]);
  const regionView = useMemo(() => projectRegions(regions, collapsedRegions, displayedEdges), [regions, collapsedRegions, displayedEdges]);
  const clockInfo = useMemo(() => {
    const domains = new Set<string>();
    const byNode = new Map<string, { domains: Set<string>; crossings: number }>();
    for (const node of state?.nodes ?? []) {
      byNode.set(node.id, { domains: new Set(node.clockDomains), crossings: 0 });
      for (const domain of node.clockDomains ?? []) domains.add(domain);
    }
    for (const { cdcCrossing, sourceNode, targetNode } of state?.edges ?? []) {
      if (!cdcCrossing) continue;
      const { sourceDomain, targetDomain } = cdcCrossing;
      for (const [id, domain] of [[sourceNode, sourceDomain], [targetNode, targetDomain]]) {
        domains.add(domain);
        byNode.get(id)?.domains.add(domain);
      }
      for (const id of new Set([sourceNode, targetNode])) {
        const info = byNode.get(id);
        if (info) info.crossings++;
      }
    }
    return { byNode, multiDomain: domains.size > 1 };
  }, [state?.nodes, state?.edges]);
  const trace = useMemo(() => {
    if (!state || !traceStart) return;
    if (traceStart.edgeId && displayedEdges.some((edge) => edge.id === traceStart.edgeId)) {
      return traceFromEdge(graphNodes, displayedEdges, traceStart.edgeId);
    }
    const result = traceFromEndpoint(graphNodes, displayedEdges, traceStart.endpoint);
    return result.nodeIds.size ? result : undefined;
  }, [state, graphNodes, displayedEdges, traceStart]);
  const highlighted = useMemo(() => new Set([
    ...(trace?.nodeIds ?? []), ...(trace?.endpoints ?? []),
    ...(searchHit && 'nodeId' in searchHit ? [searchHit.nodeId, ...(searchHit.endpoint ? [searchHit.endpoint] : [])] : []),
    ...(searchHit && 'pins' in searchHit ? searchHit.pins.flatMap(({ nodeId, endpoint }) => endpoint ? [nodeId, endpoint] : [nodeId]) : []),
  ]), [trace, searchHit]);
  const menuWire = displayedEdges.find((edge) => edge.id === menu?.edgeId);
  const editedInstance = state?.nodes.find((node) => node.kind === 'ip' && node.id === instanceEditor?.nodeId);
  const contextNode = state?.nodes.find((node) => node.kind === 'ip' && node.id === canvasMenu?.nodeId);
  const contextRegion = regions.find((region) => region.id === canvasMenu?.regionId);
  const ungroupRegion = contextRegion ?? (contextNode && regions.find(({ nodeIds }) => nodeIds.includes(contextNode.id)));
  const groupCandidates = canvasMenu && !contextRegion ? graphNodes.filter(({ kind, id }) => kind === 'ip' &&
    (contextNode && !selectedIps.has(contextNode.id) ? id === contextNode.id : selectedIps.has(id))).map(({ id }) => id) : [];
  const existingConcat = state?.concats?.find(({ target }) => target === concatEndpoint);
  const concatTarget = state?.nodes.flatMap((node) => node.busGroups.flatMap((group) => group.pins))
    .find((pin) => pin.endpoint === concatEndpoint && (existingConcat || !pin.connected) && (pin.width ?? 0) > 1);
  const concatDrivers = useMemo(() => {
    if (!concatEndpoint || !state) return [];
    return state.nodes.flatMap((node) => node.busGroups.flatMap((group) => group.pins.flatMap((pin) =>
      pin.width && (node.kind === 'top_inputs' || (node.kind === 'ip' && pin.direction === 'OUTPUT'))
        ? [{ endpoint: pin.endpoint, label: pin.endpoint, width: pin.width }] : [],
    )));
  }, [state, concatEndpoint]);
  const signalCounts = useMemo(() => {
    const counts = new Map<SignalKind, number>();
    for (const edge of regionView.wires) {
      if (edge.concatTarget && edge.targetEndpoint !== edge.concatTarget) continue;
      const members = edge.isBus && edge.signalKind !== 'sv_interface' ? structuredMembers(edge) : [];
      for (const kind of members.length ? members.map(({ signalKind }) => signalKind) : [edge.signalKind]) {
        counts.set(kind, (counts.get(kind) ?? 0) + 1);
      }
    }
    return counts;
  }, [regionView.wires]);
  const hasLegend = signalCounts.size > 0;
  useEffect(() => {
    if (activeSignalFilter && !signalCounts.has(activeSignalFilter)) setActiveSignalFilter(null);
  }, [activeSignalFilter, signalCounts]);

  const layoutInput = useMemo(() => JSON.stringify([
    state && projectKey(state),
    graphNodes.map((node) => [node.id, node.kind, nodeGeometry(node, open)]),
    displayedEdges.map((edge) => [edge.id, edge.sourceNode, edge.sourceHandle, edge.targetNode, edge.targetHandle]),
  ]), [state, graphNodes, displayedEdges, open]);
  const summaries = useMemo(() => {
    const byId = new Map(graphNodes.map((node) => [node.id, node]));
    return regions.flatMap((region) => {
      const collapsed = collapsedRegions.has(region.id);
      const cards = region.nodeIds.flatMap((id) => byId.get(id) ?? []);
      const bounds = regionBounds(cards, (id) => nodePosition(id, layout, moved), open, lod, collapsed);
      return bounds ? [{ region, collapsed, bounds }] : [];
    });
  }, [regions, graphNodes, layout, moved, open, lod, collapsedRegions]);
  const layoutSources = useRef({ state, graphNodes, displayedEdges, open, layout, moved, lod, summaries, regionView });
  layoutSources.current = { state, graphNodes, displayedEdges, open, layout, moved, lod, summaries, regionView };

  useEffect(() => {
    const input = layoutSources.current;
    if (!input.state?.nodes.length) return;
    let current = true;
    void layoutCanvas(input.graphNodes, input.displayedEdges, input.open, undefined, input.state.savedPositions).then((next) => {
      if (!current) return;
      const saved = layoutSources.current.state?.savedPositions ?? {};
      const positions = Object.fromEntries(Object.entries(saved).filter(([id]) => Object.hasOwn(next.positions, id)));
      next = rerouteMovedNodes(next, input.graphNodes, input.displayedEdges, input.open, positions);
      const anchor = requestedAnchor.current;
      const position = anchor && nodePosition(anchor.id, next);
      if (position && anchor && !Object.keys(input.state?.savedPositions ?? {}).length) {
        const dx = anchor.point.x - position.x;
        const dy = anchor.point.y - position.y;
        const translate = (point: Point) => ({ x: point.x + dx, y: point.y + dy });
        next.positions = Object.fromEntries(Object.entries(next.positions).map(([id, point]) => [id, translate(point)]));
        next.routes = Object.fromEntries(Object.entries(next.routes).map(([id, path]) => [id, path.map(translate)]));
      }
      requestedAnchor.current = undefined;
      setLayout(next);
    });
    return () => { current = false; };
  }, [layoutInput, layoutRequest]);

  useEffect(() => {
    const previous = savedSnapshot.current;
    const saved = state?.savedPositions;
    savedSnapshot.current = saved;
    if (previous === saved) return;
    if (Object.keys(previous ?? {}).some((id) => !Object.hasOwn(saved ?? {}, id))) {
      setLayoutRequest((value) => value + 1);
      return;
    }
    const { graphNodes, displayedEdges, open } = layoutSources.current;
    const changed = Object.entries(saved ?? {}).filter(([id, point]) => previous?.[id]?.x !== point.x || previous?.[id]?.y !== point.y);
    if (!changed.length) return;
    setLayout((current) => rerouteMovedNodes(current, graphNodes, displayedEdges, open,
      Object.fromEntries(changed.filter(([id]) => Object.hasOwn(current.positions, id)))));
  }, [state?.savedPositions]);

  const fitBounds = useCallback(() => {
    const container = root.current;
    if (!container?.clientWidth || !container.clientHeight) return false;
    const { graphNodes, open, layout, moved, lod, summaries, regionView } = layoutSources.current;
    const rectangles = graphNodes.flatMap((node) => {
      const point = nodePosition(node.id, layout, moved);
      if (!point || regionView.hidden.has(node.id)) return [];
      const { width, height, stubClearance } = lod && node.kind === 'ip' ? ipSummaryGeometry(node, open) : nodeGeometry(node, open);
      return [{ x: point.x - stubClearance.left, y: point.y, width: width + stubClearance.left + stubClearance.right, height }];
    });
    rectangles.push(...summaries.map(({ bounds }) => bounds));
    if (!rectangles.length) return false;
    const routePoints = regionView.wires.flatMap((edge) => canUseLayoutRoute(edge, moved, lod) ? layout.routes[edge.id] ?? [] : []);
    const x = Math.min(...rectangles.map((box) => box.x), ...routePoints.map((pt) => pt.x - 28));
    const y = Math.min(...rectangles.map((box) => box.y), ...routePoints.map((pt) => pt.y - 16));
    const right = Math.max(...rectangles.map((box) => box.x + box.width), ...routePoints.map((pt) => pt.x + 28));
    const bottom = Math.max(...rectangles.map((box) => box.y + box.height), ...routePoints.map((pt) => pt.y + 16));

    const frame = container.getBoundingClientRect();
    const toolbar = overlays.current?.querySelector('.toolbar-area')?.getBoundingClientRect();
    const legend = overlays.current?.querySelector('.signal-legend')?.getBoundingClientRect();
    const banner = container.querySelector('.smart-connect-banner')?.getBoundingClientRect();
    const margin = 18;
    const toolbarBottom = (toolbar?.bottom ?? frame.top) - frame.top + margin;
    const belowLegend = (legend?.bottom ?? frame.top) - frame.top + margin;
    const regions = [{ top: Math.max(toolbarBottom, belowLegend), right: container.clientWidth - margin }];
    if (legend) regions.push({ top: toolbarBottom, right: legend.left - frame.left - margin });
    const candidates = regions.flatMap((area) => {
      const width = area.right - margin;
      const height = (banner ? banner.top - frame.top : container.clientHeight) - area.top - margin;
      if (width <= 0 || height <= 0) return [];
      const viewport = getViewportForBounds({ x, y, width: right - x, height: bottom - y }, width, height, minZoom, 1, 0);
      return [{ ...viewport, x: viewport.x + margin, y: viewport.y + area.top }];
    });
    const viewport = candidates.sort((a, b) => b.zoom - a.zoom)[0];
    if (!viewport) return false;
    void flow.setViewport(viewport);
    return true;
  }, [flow]);

  useEffect(() => {
    if (!requestedFit.current || !Object.keys(layout.positions).length) return;
    const frame = requestAnimationFrame(() => {
      if (fitBounds()) { requestedFit.current = false; autoFrame.current = true; }
    });
    return () => cancelAnimationFrame(frame);
  }, [layout, fitBounds]);

  useEffect(() => {
    if (!root.current || !overlays.current) return;
    const observer = new ResizeObserver(() => {
      if (autoFrame.current && fitBounds()) requestedFit.current = false;
    });
    observer.observe(root.current);
    overlays.current.querySelectorAll('.toolbar-area, .signal-legend').forEach((element) => observer.observe(element));
    const banner = root.current.querySelector('.smart-connect-banner');
    if (banner) observer.observe(banner);
    return () => observer.disconnect();
  }, [hasLegend, hasSmartConnectBanner, fitBounds]);

  const navigateBreadcrumb = useCallback((depth: number) => bridge.post({ type: 'navigateBreadcrumb', depth }), [bridge]);

  const reveal = useCallback((source: SourceLines) => {
    if (source.verilogLine) {
      bridge.post({ type: 'revealSource', file: 'verilog', line: source.verilogLine });
    } else if (source.yamlLine) {
      bridge.post({ type: 'revealSource', file: 'yaml', line: source.yamlLine });
    }
  }, [bridge]);

  const promote = (endpoint: string) => sendRequest('canvas', { type: 'promoteToTop', endpoint });

  function editInstance(node: CanvasNode, anchor: Point) {
    closePopovers();
    setInstanceEditor({ nodeId: node.id, anchor });
  }

  function editConcat(endpoint: string) {
    closePopovers();
    setConcatEndpoint(endpoint);
  }

  function planStitch(scope: StitchScope) {
    closePopovers();
    setReview((previous) => ({ scope, plan: previous?.scope.mode === scope.mode ? previous.plan : undefined }));
    sendRequest('review', { type: 'planStitch', scope });
  }

  function editTieOff(pin: PinPort, x: number, y: number) {
    if (readOnly) return;
    const { endpoint, portName, width, tieOff } = pin;
    closePopovers();
    setTiePrompt({ endpoint, portName, width, tieOff, ...canvasAnchor(root.current, { x, y }) });
  }

  function editMapping(wire: CanvasEdge, x: number, y: number) {
    const { sourceEndpoint, targetEndpoint, sourceWidth, targetWidth, allowedMappings } = wire;
    if (readOnly || sourceWidth == null || targetWidth == null || !allowedMappings?.length) return;
    openMapping({ source: sourceEndpoint, target: targetEndpoint, sourceWidth, targetWidth, allowedMappings,
      initialMapping: wire.widthMapping, initialMsb: wire.mappingMsb, initialLsb: wire.mappingLsb,
      initialPad: wire.mappingCustom, replaceExisting: true }, x || y ? { x, y } : undefined);
  }

  function tracePin(endpoint: string) {
    closePopovers();
    setTraceStart({ endpoint });
  }

  const activeIds = useMemo(() => syncIds(state, cursor), [state, cursor]);
  const nodes = graphNodes.flatMap<FlowNode>((card) => {
    const position = nodePosition(card.id, layout, moved);
    if (!position || regionView.hidden.has(card.id)) return [];
    const node = { id: card.id, position, selectable: false, measured: Object.hasOwn(measured, card.id) ? measured[card.id] : undefined };
    const data: CanvasNodeData = {
      card, open, synced: activeIds, language, readOnly, onReveal: reveal, highlighted, onTracePin: tracePin,
      onConcat: (pin) => editConcat(pin.endpoint),
      onToggle: (key, id) => {
        requestedAnchor.current = { id, point: position };
        setOpen((previous) => {
          const next = new Set(previous);
          if (next.has(key)) next.delete(key);
          else next.add(key);
          return next;
        });
      },
    };
    if (card.kind === 'concat') return [{
      ...node, type: 'concat', draggable: false, data: {
        ...data,
        onActivate: (trace) => trace || readOnly ? tracePin(card.concatTarget!) : editConcat(card.concatTarget!),
      },
    }];
    if (card.kind === 'ip') return [{
      ...node, selectable: !readOnly, selected: selectedIps.has(card.id), type: 'ipNode', dragHandle: '.ip-header', data: {
        ...data, card: !card.clockDomains?.length && clockInfo.byNode.get(card.id)?.domains.size
          ? { ...card, clockDomains: Array.from(clockInfo.byNode.get(card.id)!.domains) } : card,
        showClockDomains: clockInfo.multiDomain, cdcCount: clockInfo.byNode.get(card.id)?.crossings,
        onPromote: promote, onEditTieOff: editTieOff,
        onEditInstance: (node, x, y) => editInstance(node, { x, y }),
        onPinFilter: (filter) => {
          requestedAnchor.current = { id: card.id, point: position };
          setPinFilters((previous) => ({ ...previous, [card.id]: filter }));
        },
        onSetFloating: (endpoint, floating) => sendRequest('canvas', { type: 'setFloating', endpoint, floating }),
        onDrillDown: (instance, module) => {
          closePopovers();
          setSelected(new Set());
          setSelectedIps(new Set());
          bridge.post({ type: 'drillDown', instance, module });
        },
        onRevealRtl: (path, line) => bridge.post({ type: 'revealSource', file: 'rtl', path, line }),
      },
    }];
    return [{
      ...node, type: 'boundaryPort', dragHandle: '.boundary-header', data: {
        ...data, card: { ...card, kind: card.kind },
        awaitResult: Boolean(context),
        onRename: (oldName, newName, onResult) => sendRequest('canvas', { type: 'renameTopPort', oldName, newName },
          () => onResult?.(), onResult),
        onRemove: (portName, onResult) => sendRequest('canvas', { type: 'removeTopPort', portName }, () => onResult?.(), onResult),
      },
    }];
  });
  for (const { region, collapsed, bounds: { x, y, width, height } } of summaries) {
    const id = regionNodeId(region.id);
    nodes.push({ id, type: 'region', position: { x, y }, width, height, measured: measured[id],
      draggable: false, selectable: false, connectable: false, zIndex: collapsed ? 1 : -1,
      style: { pointerEvents: collapsed ? 'auto' : 'none' },
      data: { region, collapsed, sockets: Array.from(regionView.sockets.get(region.id)?.values() ?? []), language,
        onToggle: () => {
          setCollapsedRegions((previous) => {
            const next = new Set(previous);
            if (next.has(region.id)) next.delete(region.id);
            else next.add(region.id);
            return next;
          });
          setSelectedIps((previous) => new Set([...previous].filter((id) => !region.nodeIds.includes(id))));
        } } });
  }
  const positioned = new Set(nodes.map((node) => node.id));
  const linkedLine = cursor?.fileKind === 'verilog' ? 'verilogLine' : 'yamlLine';
  const matchingOrigins = new Set(displayedEdges.filter((edge) =>
    activeIds.has(edge.id) || edge[linkedLine] === cursor?.line).map((edge) => edge.originId));
  const edges: BusFlowEdge[] = regionView.wires.filter((edge) => positioned.has(edge.sourceNode) && positioned.has(edge.targetNode))
    .map((edge) => ({
      id: edge.id, source: edge.sourceNode, sourceHandle: edge.sourceHandle, target: edge.targetNode, targetHandle: edge.targetHandle,
      type: 'bus', selected: selected.has(edge.id), ariaLabel: `${edge.sourceEndpoint} → ${edge.targetEndpoint}`,
      data: {
        wire: edge, activeSignalFilter, markerPrefix, language, readOnly, onEditMapping: editMapping,
        protocol: edge.protocol, traced: trace?.edgeIds.has(edge.id),
        active: Boolean(searchHit && 'edgeId' in searchHit && searchHit.edgeId === edge.id) ||
          activeIds.has(edge.id) || edge[linkedLine] === cursor?.line ||
          Boolean(edge.originId && activeIds.has(edge.originId) && !matchingOrigins.has(edge.originId)),
        route: canUseLayoutRoute(edge, moved, lod) ? layout.routes[edge.id] : undefined,
      },
    }));

  const onNodesChange: OnNodesChange<FlowNode> = (changes) => {
    const selections = changes.filter((change) => change.type === 'select');
    if (selections.length) setSelectedIps((previous) => {
      const next = new Set(previous);
      for (const { id, selected } of selections) {
        if (selected) next.add(id);
        else next.delete(id);
      }
      return next;
    });
    const dimensions = changes.flatMap((change) => change.type === 'dimensions' && change.dimensions
      ? [[change.id, change.dimensions] as const] : []);
    if (dimensions.length) setMeasured((previous) => ({ ...previous, ...Object.fromEntries(dimensions) }));
    const positions = changes.flatMap((change) => change.type === 'position' && change.position
      ? [[change.id, change.position] as const] : []);
    if (positions.length) {
      autoFrame.current = false;
      setMoved((previous) => ({ ...previous, ...Object.fromEntries(positions) }));
    }
  };

  const onConnectStart: OnConnectStart = (event, { nodeId, handleId }) => {
    promotionDrag.current = undefined;
    const card = state?.nodes.find((node) => node.id === nodeId && node.kind === 'ip');
    const pin = card?.busGroups.flatMap((group) => group.pins).find((item) => item.endpoint === handleId);
    if (!pin || pin.connected || pin.direction === 'INOUT') return;
    const start = eventPoint(event);
    const source = event.target instanceof Element ? event.target.closest('.react-flow__node') : null;
    if (start && source) promotionDrag.current = { start, source, endpoint: pin.endpoint, direction: pin.direction };
  };

  const onConnectEnd: OnConnectEnd = (event, connection) => {
    const drag = promotionDrag.current;
    promotionDrag.current = undefined;
    const container = root.current;
    if (!drag || !container || connection.isValid || connection.toHandle || !drag.source.isConnected) return;
    const end = eventPoint(event);
    if (!end || !container.ownerDocument.elementFromPoint(end.x, end.y)?.classList.contains('react-flow__pane')) return;
    const bounds = container.getBoundingClientRect();
    const source = drag.source.getBoundingClientRect();
    const edgeZone = Math.min(72, bounds.width * 0.12);
    if (end.x < bounds.left || end.x > bounds.right || end.y < bounds.top || end.y > bounds.bottom) return;
    const towardInput = drag.direction === 'INPUT' && end.x <= bounds.left + edgeZone &&
      drag.start.x - end.x >= 36 && end.x <= source.left - 18;
    const towardOutput = drag.direction === 'OUTPUT' && end.x >= bounds.right - edgeZone &&
      end.x - drag.start.x >= 36 && end.x >= source.right + 18;
    if (towardInput || towardOutput) promote(drag.endpoint);
  };

  function connect(connection: Connection) {
    if (!state || readOnly) return;
    const groups = busConnection(connection);
    if (groups) {
      if (context) planStitch({ mode: 'bus', owners: [...new Set([connection.source, connection.target])],
        groups: [groups.sourceGroup, groups.targetGroup] });
      else sendRequest('canvas', { type: 'connectBus', ...groups });
      return;
    }
    const endpoints = connectionEndpoints(state.nodes, connection);
    if (!endpoints) return;
    const key = JSON.stringify([endpoints.source, endpoints.target]);
    if (pointer.current) {
      if (drops.current.size >= 16) drops.current.clear();
      drops.current.set(key, pointer.current);
    }
    sendRequest('canvas', { type: 'connect', ...endpoints });
  }

  function applyMapping(fields: Pick<ConnectMessage, 'widthMapping' | 'msb' | 'lsb' | 'customPad' | 'replaceExisting'>) {
    if (!prompt || readOnly) return;
    sendRequest('mapping', { type: 'connect', source: prompt.source, target: prompt.target, ...fields }, () => {
      setPrompt(undefined);
      setSmartConnectResult((previous) => previous && { ...previous, widthMismatches: previous.widthMismatches.filter(
        ({ source, target }) => source !== prompt.source || target !== prompt.target,
      ) });
    });
  }

  const disconnect = useCallback((wires: CanvasEdge[]) => {
    if (readOnly || !wires.length) return;
    const connIds = [...new Set(wires.flatMap((wire) => wire.connIds))];
    const finish = () => { setMenu(undefined); setSelected(new Set()); setBatchDelete(undefined); };
    if (connIds.length) sendRequest('edge', { type: 'disconnect', connIds }, finish);
    else if (wires.length === 1 && !wires[0].concatTarget) {
      sendRequest('edge', { type: 'disconnect', endpoint: wires[0].targetEndpoint }, finish);
    }
  }, [readOnly, sendRequest]);

  const showEdgeMenu = useCallback((wire: CanvasEdge, anchor: Point, extend = false) => {
    closePopovers();
    setSelected((previous) => new Set([...(extend ? previous : []), wire.id]));
    setMenu({ edgeId: wire.id, anchor });
  }, [closePopovers]);

  function clickEdge(event: ReactMouseEvent, edge: BusFlowEdge) {
    const wire = edge.data?.wire;
    if (!wire) return;
    if (event.altKey) {
      closePopovers();
      setTraceStart({ edgeId: wire.id, endpoint: wire.sourceEndpoint });
      return;
    }
    if (wire.concatTarget) {
      if (readOnly) reveal(wire);
      else editConcat(wire.concatTarget);
      return;
    }
    showEdgeMenu(wire, { x: event.clientX, y: event.clientY }, event.metaKey || event.ctrlKey || event.shiftKey);
    if (readOnly && event.type === 'click') reveal(wire);
  }

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing) return;
      const target = event.target instanceof Element ? event.target : null;
      const focused = root.current?.ownerDocument.activeElement;
      const typing = target?.closest(textEntry) || focused?.closest(textEntry);
      const key = event.key.toLowerCase();
      const command = event.metaKey || event.ctrlKey;
      if (command && key === 'f') {
        event.preventDefault();
        openSearch();
        return;
      }
      if (typing || event.repeat) return;
      const hasPopover = Boolean(menuWire || prompt || tiePrompt || editedInstance || concatTarget || searchOpen ||
        canvasMenu || review || batchDelete || syncDiffOpen);
      if (event.key === 'Escape' && (hasPopover || trace || selected.size || selectedIps.size || searchHit)) {
        event.preventDefault();
        closePopovers();
        setReview(undefined);
        setSelected(new Set());
        setSelectedIps(new Set());
        setTraceStart(undefined);
        setSearchHit(undefined);
        return;
      }
      if (!hasPopover && parentDepth >= 0 && (event.key === 'Escape' || (event.altKey && event.key === 'ArrowLeft'))) {
        event.preventDefault();
        navigateBreadcrumb(parentDepth);
        return;
      }
      const edgeElement = target?.closest('.react-flow__edge');
      if (edgeElement && (event.key === 'Enter' || event.key === ' ')) {
        const wire = displayedEdges.find((edge) => edge.id === edgeElement.getAttribute('data-id'));
        if (wire && !wire.concatTarget) {
          event.preventDefault();
          const bounds = edgeElement.getBoundingClientRect();
          showEdgeMenu(wire, { x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2 }, command);
        }
      }
      if (readOnly) return;
      if (!prompt && !tiePrompt && !editedInstance && !concatTarget && !searchOpen && !canvasMenu && !review && !batchDelete && !syncDiffOpen &&
        (event.key === 'Delete' || event.key === 'Backspace')) {
        const wires = displayedEdges.filter((edge) => selected.has(edge.id) && !edge.concatTarget);
        if (wires.length) {
          event.preventDefault();
          if (wires.some((edge) => edge.isBus && edge.connIds.length > 1)) setBatchDelete(wires);
          else disconnect(wires);
        }
      }
      if (!hasPopover && command && (key === 'z' || (event.ctrlKey && key === 'y'))) {
        event.preventDefault();
        sendRequest('canvas', { type: key === 'y' || event.shiftKey ? 'redo' : 'undo' });
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [batchDelete, canvasMenu, closePopovers, concatTarget, disconnect, displayedEdges, editedInstance, menuWire, navigateBreadcrumb,
    openSearch, parentDepth, prompt, readOnly, review, searchHit, searchOpen, selected, selectedIps, sendRequest, showEdgeMenu,
    syncDiffOpen, tiePrompt, trace]);

  function savePositions(dragged: FlowNode[]) {
    const ids = new Set(dragged.map(({ id }) => id));
    const positions = Object.fromEntries(dragged.flatMap(({ id, position }) => {
      const original = nodePosition(id, layout);
      return original && (original.x !== position.x || original.y !== position.y) ? [[id, position]] : [];
    }));
    const clearMoved = () => setMoved((previous) => Object.fromEntries(Object.entries(previous).filter(([id]) => !ids.has(id))));
    if (readOnly || !Object.keys(positions).length || !sendRequest('layout', { type: 'saveLayout', positions }, () => {
      const { graphNodes, displayedEdges, open } = layoutSources.current;
      setLayout((current) => rerouteMovedNodes(current, graphNodes, displayedEdges, open, positions));
      if (!context) setState((current) => current && { ...current, savedPositions: { ...current.savedPositions, ...positions } });
      clearMoved();
    }, clearMoved)) clearMoved();
  }

  function autoLayout() {
    const reset = () => {
      requestedAnchor.current = undefined;
      requestedFit.current = true;
      setMoved({});
      if (readOnly || !context) setState((current) => current && { ...current, savedPositions: undefined });
      setLayoutRequest((value) => value + 1);
    };
    if (readOnly) reset();
    else sendRequest('layout', { type: 'clearLayout' }, reset);
  }

  function persistRegions(next: CanvasRegion[]) {
    sendRequest('regions', { type: 'saveRegions', regions: next.map(({ id, label, nodeIds }) => ({ id, label, nodeIds })) }, () => {
      setState((current) => current && { ...current, regions: next.map((region) => ({ ...region,
        color: current.regions?.find(({ id }) => id === region.id)?.color ?? region.color,
      })) });
      setSelectedIps(new Set());
      setCanvasMenu(undefined);
    });
  }

  function groupIntoRegion(label: string) {
    const selectedNodes = new Set(groupCandidates);
    if (!selectedNodes.size) return;
    const remaining = regions.map((region) => ({ ...region, nodeIds: region.nodeIds.filter((id) => !selectedNodes.has(id)) }));
    const next = { id: crypto.randomUUID?.() ?? `${markerPrefix}-region-${++requestSequence.current}`, label, nodeIds: groupCandidates };
    persistRegions([...remaining.filter(({ nodeIds }) => nodeIds.length), next]);
  }

  function toggleSyncDiff() {
    closePopovers();
    if (syncDiffOpen) return;
    setSyncDiffOpen(true);
    if (!syncDiff?.hasChanges && context && !readOnly) sendRequest('syncDiff', { type: 'requestSyncDiff' });
  }

  function expandRegionsFor(hits: PinHit[]) {
    const hidden = hits.flatMap(({ nodeId }) => regionView.hidden.get(nodeId) ?? []);
    if (hidden.length) setCollapsedRegions((previous) => {
      const next = new Set(previous);
      for (const id of hidden) next.delete(id);
      return next;
    });
  }

  function revealPins(pins: PinHit[]) {
    expandRegionsFor(pins);
    const opened = new Set(open);
    const filters: typeof pinFilters = {};
    for (const { nodeId, endpoint } of pins) {
      const card = graphNodes.find((node) => node.id === nodeId);
      if (!card || !endpoint) continue;
      const group = layoutGroups(card).find((item) => item.pins.some((pin) => pin.endpoint === endpoint));
      if (group && !isIndividualGroup(group)) opened.add(groupKey(card, group));
      if (hasPinFilter(card) && !pinWindow(card, opened).visible.has(endpoint)) {
        const index = pinWindow({ ...card, pinFilter: defaultPinFilter }, opened).pins.findIndex((pin) => pin.endpoint === endpoint);
        if (index >= 0) filters[card.id] = { ...defaultPinFilter, page: Math.floor(index / PIN_PAGE_SIZE) };
      }
    }
    if (opened.size !== open.size) setOpen(opened);
    if (Object.keys(filters).length) setPinFilters((previous) => ({ ...previous, ...filters }));
    return opened.size !== open.size || Object.keys(filters).length > 0;
  }

  function selectSearchNode(nodeId: string, endpoint?: string) {
    const hit = { nodeId, endpoint };
    focusRequest.current = { hit, waitFor: revealPins([hit]) ? layout : undefined };
    setSelected(new Set());
    setSearchHit(hit);
  }

  function selectSearchEdge(edgeId: string, connId?: string, anchor?: Point) {
    const wire = displayedEdges.find((edge) => edge.id === edgeId);
    if (wire) expandRegionsFor([{ nodeId: wire.sourceNode }, { nodeId: wire.targetNode }]);
    const member = wire && structuredMembers(wire).find((member) => member.connId === connId);
    if (member && wire?.isBus) {
      revealPins([{ nodeId: wire.sourceNode, endpoint: member.sourceEndpoint },
        { nodeId: wire.targetNode, endpoint: member.targetEndpoint }]);
      setForcedMembers((previous) => new Set([...previous, member.connId]));
    }
    const hit = { edgeId: member && wire?.isBus ? `${edgeId}/${member.connId}` : edgeId };
    focusRequest.current = { hit, waitFor: member && wire?.isBus ? layout : undefined };
    setSearchHit(hit);
    setSelected(new Set([hit.edgeId]));
    if (anchor) setMenu({ edgeId: hit.edgeId, anchor });
  }

  function highlightStitch(source: string, target: string) {
    const pins = [source, target].flatMap((endpoint) => {
      const owner = graphNodes.find((node) => node.busGroups.some((group) => group.pins.some((pin) => pin.endpoint === endpoint)));
      return owner ? [{ nodeId: owner.id, endpoint }] : [];
    });
    if (!pins.length) return;
    const hit = { pins };
    focusRequest.current = { hit, waitFor: revealPins(pins) ? layout : undefined };
    setSearchHit(hit);
    setSelected(new Set());
  }

  useEffect(() => {
    const request = focusRequest.current;
    if (!request || request.waitFor === layout) return;
    const { hit } = request;
    const pointFor = (id: string, endpoint?: string) => {
      const position = nodePosition(id, layout, moved);
      const node = graphNodes.find((node) => node.id === id);
      if (!position || !node) return;
      const geometry = nodeGeometry(node, open);
      const port = geometry.ports.find((port) => port.id === endpoint);
      return { x: position.x + (port ? port.side === 'right' ? geometry.width : 0 : geometry.width / 2),
        y: position.y + (port?.y ?? geometry.height / 2) };
    };
    let point: Point | undefined;
    if ('nodeId' in hit) point = pointFor(hit.nodeId, hit.endpoint);
    else if ('pins' in hit) {
      const points = hit.pins.flatMap(({ nodeId, endpoint }) => pointFor(nodeId, endpoint) ?? []);
      if (points.length) point = { x: (points[0].x + points.at(-1)!.x) / 2, y: (points[0].y + points.at(-1)!.y) / 2 };
    }
    else {
      const wire = displayedEdges.find((edge) => edge.id === hit.edgeId);
      if (wire) {
        const path = layout.routes[wire.id];
        const start = path?.[Math.floor((path.length - 1) / 2)] ?? pointFor(wire.sourceNode, wire.sourceHandle);
        const end = path?.[Math.ceil((path.length - 1) / 2)] ?? pointFor(wire.targetNode, wire.targetHandle);
        if (start && end) point = { x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 };
      }
    }
    if (!point) return;
    focusRequest.current = undefined;
    requestedFit.current = false;
    autoFrame.current = false;
    if (!('pins' in hit)) root.current?.focus({ preventScroll: true });
    void flow.setCenter(point.x, point.y, { zoom: Math.max(flow.getZoom(), 0.8), duration: 300 });
  }, [displayedEdges, flow, graphNodes, layout, moved, open, searchHit]);

  const readyToExport = Boolean(state && graphNodes.every((node) => regionView.hidden.has(node.id) || positioned.has(node.id)));
  useEffect(() => {
    if (!exportRequest || !readyToExport || !state) return;
    let current = true;
    const frame = requestAnimationFrame(async () => {
      if (!root.current) return;
      const { format } = exportRequest;
      try {
        const svg = exportCanvasToSvg(root.current, { theme, title: state.topModule });
        if (format === 'reviewPack') {
          if (!current) return;
          const packLang = exportRequest.lang ?? language;
          bridge.post({ type: 'exportReviewPack', payload: { canvasSvg: svg, lang: packLang } });
          setExportFailed(false);
          return;
        }
        const content = format === 'svg' ? svg : await svgToPngDataUrl(svg, 2);
        if (!current) return;
        const suggestedName = `${state.topModule || 'schematic'}.${format}`;
        if (bridge.preview) {
          const link = document.createElement('a');
          link.download = suggestedName;
          link.href = format === 'svg' ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(content)}` : content;
          root.current.append(link);
          link.click();
          link.remove();
        } else bridge.post({ type: 'exportDiagram', format, content, suggestedName });
        setExportFailed(false);
      } catch {
        if (current) setExportFailed(true);
      } finally {
        if (current) setExportRequest(undefined);
      }
    });
    return () => { current = false; cancelAnimationFrame(frame); };
  }, [bridge, exportRequest, language, readyToExport, state, theme]);

  const closeReview = () => {
    setReview(undefined);
    setSearchHit((previous) => previous && 'pins' in previous ? undefined : previous);
  };
  const batchCount = new Set(batchDelete?.flatMap((edge) => edge.connIds)).size;
  const batchLabel = batchDelete?.length === 1 && batchDelete[0].isBus ? batchDelete[0].label.split(' · ')[0] : undefined;
  const batchQuestion = language === 'zh'
    ? `删除${batchLabel ? ` ${batchLabel} 中的` : ''} ${batchCount} 条信号？`
    : `Delete ${batchCount} signals${batchLabel ? ` in ${batchLabel}` : ''}?`;

  return (
    <div className="stitch-workbench" data-theme={theme} data-preview={Boolean(bridge.preview)}>
      <main className="canvas-area" aria-label={copy.canvas} ref={root} tabIndex={-1}
        onPointerDownCapture={(event) => {
          if (event.target instanceof Element) {
            if (menu && !feedback.edge?.pending && !event.target.closest('.edge-action-menu')) setMenu(undefined);
            if (canvasMenu && !feedback.context?.pending && !feedback.regions?.pending && !event.target.closest('.canvas-menu')) setCanvasMenu(undefined);
          }
        }}
        onPointerUpCapture={(event) => { pointer.current = { x: event.clientX, y: event.clientY }; }}>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} colorMode={theme}
          onNodesChange={onNodesChange} onConnect={readOnly ? undefined : connect}
          onNodeDragStop={(_, node, dragged) => savePositions(dragged.length ? dragged : [node])}
          onConnectStart={readOnly ? undefined : onConnectStart} onConnectEnd={readOnly ? undefined : onConnectEnd}
          onMoveStart={(event) => { if (event) autoFrame.current = false; }}
          nodesConnectable={!readOnly} nodesDraggable={!readOnly} nodesFocusable={false} deleteKeyCode={null}
          multiSelectionKeyCode={['Meta', 'Control', 'Shift']}
          connectionMode={ConnectionMode.Loose} minZoom={minZoom} maxZoom={2.25}
          isValidConnection={(connection) => Boolean(!readOnly && state &&
            (busConnection(connection) || connectionEndpoints(state.nodes, connection)))}
          onPaneClick={() => { closePopovers(); setSelected(new Set()); setSelectedIps(new Set()); setSearchHit(undefined); }}
          onPaneContextMenu={(context || selectedIps.size) && !readOnly ? (event) => {
            event.preventDefault();
            const anchor = { x: event.clientX, y: event.clientY };
            closePopovers();
            setCanvasMenu({ anchor, position: flow.screenToFlowPosition(anchor, { snapToGrid: false }) });
          } : undefined}
          onNodeContextMenu={(event, node) => {
            if (node.type !== 'ipNode' && (node.type !== 'region' || readOnly)) return;
            event.preventDefault();
            closePopovers();
            setCanvasMenu({ ...(node.type === 'region' ? { regionId: node.data.region.id } : { nodeId: node.id }),
              anchor: { x: event.clientX, y: event.clientY } });
          }}
          onEdgeClick={clickEdge}
          onEdgeDoubleClick={(_, edge) => { if (edge.data) reveal(edge.data.wire); }}
          onEdgeContextMenu={(event, edge) => {
            event.preventDefault();
            clickEdge(event, edge);
          }}>
          <Background gap={22} size={1.25} color="var(--grid)" bgColor="var(--canvas-bg)" />
          <SignalMarkers prefix={markerPrefix} />
          {minimapOpen && <MiniMap position="bottom-left" ariaLabel={copy.minimap} pannable zoomable
            style={{ width: minimapWidth, height: 104 }}
            nodeColor={(node) => trace?.nodeIds.has(node.id) ? 'var(--cyan)' : 'var(--minimap-node)'} />}
        </ReactFlow>
        <div className="canvas-overlays" ref={overlays} data-has-legend={hasLegend}>
          <TopToolbar language={language} theme={theme} folded={folded} cursor={cursor} running={running} result={result}
            searchOpen={searchOpen} minimapOpen={minimapOpen} canExport={readyToExport && !exportRequest}
            onSearch={() => searchOpen ? setSearchOpen(false) : openSearch()}
            onSyncDiff={syncDiff || (context && !readOnly) ? toggleSyncDiff : undefined} syncDiffOpen={syncDiffOpen}
            onMinimap={() => setMinimapOpen((value) => !value)}
            onExport={(format) => setExportRequest({ format })}
            onExportReviewPack={() => setExportRequest({ format: 'reviewPack' })}
            onSmartConnect={readOnly ? undefined : () => context
              ? planStitch({ mode: 'auto', owners: [] })
              : bridge.post({ type: 'smartConnect' })}
            onFold={() => {
              if (!state) return;
              setFolded(!folded);
              setOpen(folded ? allGroups(state.nodes) : new Set());
              setForcedMembers(new Set());
              requestedFit.current = true;
              setLayoutRequest((value) => value + 1);
              bridge.post({ type: 'toggleBundle', bundleBuses: !folded });
            }}
            onLayout={autoLayout}
            onVerilator={readOnly ? undefined : () => {
              lintVersion.current = stateVersion.current;
              setRunning(true);
              setResult(undefined);
              bridge.post({ type: 'runVerilator' });
            }}
            onTheme={(next) => { setTheme(next); bridge.post({ type: 'toggleTheme', theme: next }); }}
            onOpenYaml={readOnly ? undefined : () => bridge.post({ type: 'openYaml' })}
            onLanguage={(next) => { setLanguage(next); bridge.post({ type: 'toggleLanguage', language: next }); }}>
            <SmartOpenBar progress={openProgress} mode={mode} issues={state?.issues} language={language}
              pending={feedback.open?.pending} error={feedback.open?.error}
              onCancel={(scanId) => {
                cancelledScan.current = scanId;
                setOpenProgress(undefined);
                bridge.post({ type: 'cancelOpen', scanId });
              }}
              onSave={context ? () => sendRequest('open', { type: 'saveDraft' }) : undefined} />
            {hierarchy && <BreadcrumbBar context={hierarchy} language={language} onNavigate={navigateBreadcrumb}
              onPromote={() => sendRequest('canvas', { type: 'promoteSubProject' })} />}
            {trace && <button type="button" className="trace-chip" onClick={() => setTraceStart(undefined)}>
              <span aria-hidden="true">× </span>{copy.clearTrace}
            </button>}
            {exportFailed && <p className="sync-pill" role="status">{copy.exportFailed}</p>}
            {(feedback.canvas?.error || feedback.layout?.error) && <p className="sync-pill mapping-error" role="alert">
              {feedback.canvas?.error ?? feedback.layout?.error}
            </p>}
            <CanvasSearch open={searchOpen} language={language} nodes={state?.nodes ?? []} edges={displayedEdges}
              onSelectNode={selectSearchNode} onSelectEdge={selectSearchEdge} onClose={() => setSearchOpen(false)} />
          </TopToolbar>
          {hasLegend && <SignalLegend counts={signalCounts} language={language} activeFilter={activeSignalFilter}
            onFilter={setActiveSignalFilter} markerPrefix={markerPrefix} />}
        </div>
        {(!state || !state.nodes.length) && <p className="canvas-empty">{state ? copy.empty : copy.waiting}</p>}
        {menu && menuWire && <EdgeActionMenu wire={menuWire} language={language} readOnly={readOnly}
          x={canvasAnchor(root.current, menu.anchor).screenX} y={canvasAnchor(root.current, menu.anchor).screenY}
          tracing={trace?.edgeIds.has(menuWire.id) ?? false}
          {...feedback.edge} awaitResult={Boolean(context)}
          onRenameNet={(netId, newName) => sendRequest('edge', { type: 'renameNet', netId, newName },
            context ? () => setMenu(undefined) : undefined)}
          onDelete={() => disconnect([menuWire])}
          onExpandMember={(connId) => selectSearchEdge(menuWire.id, connId, menu.anchor)}
          onEditMapping={menuWire.allowedMappings?.length && menuWire.sourceWidth != null && menuWire.targetWidth != null &&
            menuWire.sourceWidth !== menuWire.targetWidth && !menuWire.isBus
            ? () => editMapping(menuWire, menu.anchor.x, menu.anchor.y) : undefined}
          onToggleInvert={(connId, invert) => sendRequest('edge', { type: 'toggleInvert', connId, invert })}
          onToggleTrace={() => {
            setTraceStart(trace?.edgeIds.has(menuWire.id) ? undefined : { edgeId: menuWire.id, endpoint: menuWire.sourceEndpoint });
            setMenu(undefined);
          }}
          onClose={() => setMenu(undefined)} />}
        {batchDelete && <section role="dialog" aria-label={batchQuestion} className="mapping-popover batch-delete">
          <header><h2>{batchQuestion}</h2>
            <button type="button" className="popover-close" aria-label={copy.close} onClick={() => setBatchDelete(undefined)}>×</button>
          </header>
          {feedback.edge?.error && <p role="alert" className="mapping-error">{feedback.edge.error}</p>}
          <button type="button" className="mapping-apply" disabled={feedback.edge?.pending}
            onClick={() => disconnect(batchDelete)}>{copy.disconnect}</button>
        </section>}
        {canvasMenu && (contextNode || contextRegion || canvasMenu.position) && <CanvasMenu key={contextNode?.id ?? contextRegion?.id ?? 'library'}
          language={language} x={canvasAnchor(root.current, canvasMenu.anchor).screenX}
          y={canvasAnchor(root.current, canvasMenu.anchor).screenY} packages={state?.ipTree ?? []}
          node={contextNode} region={contextRegion} readOnly={readOnly}
          pending={feedback.context?.pending || feedback.regions?.pending} error={feedback.context?.error ?? feedback.regions?.error}
          onGroup={groupCandidates.length ? groupIntoRegion : undefined}
          onUngroup={ungroupRegion ? () => persistRegions(regions.filter(({ id }) => id !== ungroupRegion.id)) : undefined}
          onAdd={(packageId) => canvasMenu.position && sendRequest('context',
            { type: 'quickAdd', packageId, position: canvasMenu.position }, () => setCanvasMenu(undefined))}
          onEdit={() => { if (contextNode) editInstance(contextNode, canvasMenu.anchor); }}
          onDuplicate={() => contextNode && sendRequest('context', { type: 'duplicateInstance', instanceName: contextNode.id },
            () => setCanvasMenu(undefined))}
          onDelete={() => contextNode && sendRequest('context', { type: 'removeInstance', instanceName: contextNode.id },
            () => setCanvasMenu(undefined))}
          onEnter={() => {
            if (!contextNode) return;
            closePopovers();
            bridge.post({ type: 'drillDown', instance: contextNode.id, module: contextNode.subtitle });
          }}
          onOpenRtl={() => {
            if (contextNode?.sourceFile) bridge.post({ type: 'revealSource', file: 'rtl',
              path: contextNode.sourceFile, line: contextNode.sourceLine ?? 1 });
          }}
          onClose={() => setCanvasMenu(undefined)} />}
        {syncDiffOpen && <SyncDiffPanel key={context?.revision} diff={syncDiff} language={language} {...feedback.syncDiff}
          onClose={() => setSyncDiffOpen(false)} onApply={readOnly ? undefined : (acceptRenames) => {
            sendRequest('syncDiff', { type: 'applySyncDiff', acceptRenames }, () => {
              setSyncDiff(undefined);
              setSyncDiffOpen(false);
            });
          }} />}
        {instanceEditor && editedInstance && !readOnly && <InstanceEditPopover node={editedInstance} language={language}
          x={canvasAnchor(root.current, instanceEditor.anchor).screenX} y={canvasAnchor(root.current, instanceEditor.anchor).screenY}
          existingNames={state?.nodes.filter((node) => node.kind === 'ip').map((node) => node.id) ?? []}
          {...feedback.instance} preview={instancePreview}
          onPreview={context ? (payload) => {
            setInstancePreview(undefined);
            sendRequest('instance', { type: 'previewInstance', ...payload });
          } : undefined}
          onSave={(payload) => sendRequest('instance', { type: 'updateInstance', ...payload }, () => setInstanceEditor(undefined))}
          onDuplicate={(instanceName) => sendRequest('instance', { type: 'duplicateInstance', instanceName }, () => setInstanceEditor(undefined))}
          onDelete={(instanceName) => sendRequest('instance', { type: 'removeInstance', instanceName }, () => setInstanceEditor(undefined))}
          onClose={() => setInstanceEditor(undefined)} />}
        {concatTarget?.width && !readOnly && <GlueConcatDialog open language={language} targetEndpoint={concatTarget.endpoint}
          targetWidth={concatTarget.width} candidateDrivers={concatDrivers} initialSources={existingConcat?.sources} {...feedback.concat}
          onClose={() => setConcatEndpoint(undefined)}
          onApply={(target, sources) => sendRequest('concat', { type: 'setConcat', target, sources }, () => setConcatEndpoint(undefined))} />}
        {review && !readOnly && <StitchReview plan={review.plan} language={language} {...feedback.review}
          owners={state?.nodes.filter((node) => node.kind === 'ip').map(({ id }) => id)}
          onReplan={review.scope.mode === 'auto' ? (owners, domains) => planStitch({ mode: 'auto', owners, domains }) : undefined}
          onHighlight={highlightStitch} onClose={closeReview}
          onApply={(selected) => {
            if (review.plan) sendRequest('review', { type: 'applyStitch', planId: review.plan.planId, selected }, closeReview);
          }} />}
        {!readOnly && smartConnectResult && <SmartConnectBanner {...smartConnectResult} language={language}
          onClose={() => setSmartConnectResult(undefined)} onMapWidth={(mismatch, x, y) => openMapping(mismatch, { x, y })} />}
        {!readOnly && prompt && <WidthMappingPopover key={JSON.stringify([prompt.source, prompt.target, prompt.replaceExisting])}
          prompt={prompt} language={language}
          pending={feedback.mapping?.pending} failure={feedback.mapping?.error}
          onClose={() => setPrompt(undefined)} onApply={applyMapping} />}
        {!readOnly && tiePrompt && <TieOffPopover key={tiePrompt.endpoint} prompt={tiePrompt} language={language}
          pending={feedback.tie?.pending} failure={feedback.tie?.error}
          onClose={() => setTiePrompt(undefined)}
          onApply={(message) => sendRequest('tie', message, () => setTiePrompt(undefined))} />}
      </main>
      {bridge.preview && state && <CodePreview host={bridge.preview} state={state} language={language}
        cursor={cursor} onCursor={(fileKind, line) => setCursor({ fileKind, line })} />}
    </div>
  );
}
