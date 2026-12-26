import { useCallback, useEffect, useId, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';
import { Background, ConnectionMode, getViewportForBounds, MiniMap, ReactFlow, ReactFlowProvider, useReactFlow, useStore,
  type Connection, type OnConnectEnd, type OnConnectStart, type OnNodesChange } from '@xyflow/react';
import type { HostBridge } from './bridge';
import { BreadcrumbBar } from './components/BreadcrumbBar';
import { BoundaryPortNode, type BoundaryFlowNode } from './components/BoundaryPortNode';
import { BusEdge, SignalMarkers, type BusFlowEdge } from './components/BusEdge';
import { CanvasSearch } from './components/CanvasSearch';
import { EdgeActionMenu } from './components/EdgeActionMenu';
import { GlueConcatDialog } from './components/GlueConcatDialog';
import { InstanceEditPopover } from './components/InstanceEditPopover';
import { IpNode, type IpFlowNode } from './components/IpNode';
import { SignalLegend } from './components/SignalLegend';
import { SmartConnectBanner } from './components/SmartConnectBanner';
import { TieOffPopover, type TieOffPrompt } from './components/TieOffPopover';
import { TopToolbar } from './components/TopToolbar';
import { WidthMappingPopover } from './components/WidthMappingPopover';
import { buildStandaloneSvg, svgToPngDataUrl } from './export/exportDiagram';
import { allGroups, classifyEdges, connectionEndpoints, expandBundles, presentationState, syncIds } from './graph';
import { strings } from './i18n';
import { layoutCanvas, type CanvasLayout } from './layout/elkLayout';
import { groupKey, isIndividualGroup, layoutGroups, nodeGeometry, visibleEdges, type Point } from './layout/geometry';
import { CodePreview } from './preview/CodePreview';
import { traceFromEdge, traceFromEndpoint } from './trace/traceNet';
import type { CanvasEdge, CanvasMessage, CanvasNode, CanvasNodeData, CanvasState, ConnectMessage, DiagramFormat, FileKind, Language, PinPort,
  SignalKind, SourceLines, Theme, VerilatorResult, WidthMismatchPrompt } from './types';

const nodeTypes = { ipNode: IpNode, boundaryPort: BoundaryPortNode };
const edgeTypes = { bus: BusEdge };
const emptyLayout: CanvasLayout = { positions: {}, routes: {} };
const minZoom = 0.05;
const textEntry = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

type Cursor = { fileKind: FileKind; line: number };
type FlowNode = IpFlowNode | BoundaryFlowNode;
type PromotionDrag = { start: Point; source: Element; direction: 'INPUT' | 'OUTPUT'; endpoint: string };
type SmartConnectResult = Extract<CanvasMessage, { type: 'smartConnectResult' }>;
type SearchHit = { nodeId: string; endpoint?: string } | { edgeId: string };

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

export function App({ bridge }: { bridge: HostBridge }) {
  return <ReactFlowProvider><Canvas bridge={bridge} /></ReactFlowProvider>;
}

function Canvas({ bridge }: { bridge: HostBridge }) {
  const [state, setState] = useState<CanvasState>();
  const [language, setLanguage] = useState<Language>('en');
  const [theme, setTheme] = useState<Theme>(() => document.body.matches('.vscode-light, .vscode-high-contrast-light') ? 'light' : 'dark');
  const [folded, setFolded] = useState(true);
  const [open, setOpen] = useState<Set<string>>(new Set());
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
  const [menu, setMenu] = useState<{ edgeId: string; anchor: Point }>();
  const [instanceEditor, setInstanceEditor] = useState<{ nodeId: string; anchor: Point }>();
  const [concatEndpoint, setConcatEndpoint] = useState<string>();
  const [traceStart, setTraceStart] = useState<{ endpoint: string; edgeId?: string }>();
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchHit, setSearchHit] = useState<SearchHit>();
  const [minimapOpen, setMinimapOpen] = useState(false);
  const [exportRequest, setExportRequest] = useState<{ format: DiagramFormat }>();
  const [exportFailed, setExportFailed] = useState(false);
  const focusRequest = useRef<{ hit: SearchHit; waitFor?: CanvasLayout } | undefined>(undefined);
  const [activeSignalFilter, setActiveSignalFilter] = useState<SignalKind | null>(null);
  const root = useRef<HTMLElement>(null);
  const overlays = useRef<HTMLDivElement>(null);
  const project = useRef('');
  const readOnlySnapshot = useRef(false);
  const requestedFit = useRef(true);
  const autoFrame = useRef(true);
  const requestedAnchor = useRef<{ id: string; point: Point } | undefined>(undefined);
  const pointer = useRef<Point | undefined>(undefined);
  const promotionDrag = useRef<PromotionDrag | undefined>(undefined);
  const drops = useRef(new Map<string, Point>());
  const flow = useReactFlow<FlowNode, BusFlowEdge>();
  const minimapWidth = useStore((store) => Math.max(1, Math.min(164, Math.floor(store.width * 0.36))));
  const copy = strings(language);
  const markerPrefix = useId();
  const hierarchy = state?.hierarchyContext;
  const readOnly = hierarchy?.mode === 'readonly_rtl';
  const parentDepth = (hierarchy?.breadcrumb.length ?? 0) - 2;
  const hasSmartConnectBanner = !readOnly && Boolean(smartConnectResult?.widthMismatches.length);

  const closePopovers = useCallback(() => {
    setMenu(undefined);
    setTiePrompt(undefined);
    setPrompt(undefined);
    setInstanceEditor(undefined);
    setConcatEndpoint(undefined);
    setSearchOpen(false);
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
          const nextProject = projectKey(snapshot);
          const changedProject = project.current !== nextProject;
          readOnlySnapshot.current = snapshot.hierarchyContext?.mode === 'readonly_rtl';
          if (changedProject) {
            project.current = nextProject;
            setOpen(message.bundleBuses === false ? allGroups(snapshot.nodes) : new Set());
            setCursor(undefined);
            setResult(undefined);
            setRunning(false);
            setSelected(new Set());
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
          if (changedProject || readOnlySnapshot.current) {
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
        case 'verilatorResult': setRunning(false); setResult(message); break;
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
    bridge.post({ type: 'ready' });
    return unsubscribe;
  }, [bridge, closePopovers, openMapping, openSearch]);

  useEffect(() => { document.documentElement.lang = language === 'zh' ? 'zh-Hans' : 'en'; }, [language]);

  const displayedEdges = useMemo(() => {
    if (!state) return [];
    return classifyEdges(state.nodes, visibleEdges(state.nodes, expandBundles(state, state.edges, open), open));
  }, [state, open]);
  const trace = useMemo(() => {
    if (!state || !traceStart) return;
    if (traceStart.edgeId && displayedEdges.some((edge) => edge.id === traceStart.edgeId)) {
      return traceFromEdge(state.nodes, displayedEdges, traceStart.edgeId);
    }
    const result = traceFromEndpoint(state.nodes, displayedEdges, traceStart.endpoint);
    return result.nodeIds.size ? result : undefined;
  }, [state, displayedEdges, traceStart]);
  const highlighted = useMemo(() => new Set([
    ...(trace?.nodeIds ?? []), ...(trace?.endpoints ?? []),
    ...(searchHit && 'nodeId' in searchHit ? [searchHit.nodeId, ...(searchHit.endpoint ? [searchHit.endpoint] : [])] : []),
  ]), [trace, searchHit]);
  const menuWire = displayedEdges.find((edge) => edge.id === menu?.edgeId);
  const editedInstance = state?.nodes.find((node) => node.kind === 'ip' && node.id === instanceEditor?.nodeId);
  const concatTarget = state?.nodes.flatMap((node) => node.busGroups.flatMap((group) => group.pins))
    .find((pin) => pin.endpoint === concatEndpoint && !pin.connected && (pin.width ?? 0) > 1);
  const concatDrivers = useMemo(() => {
    if (!concatEndpoint || !state) return [];
    return state.nodes.flatMap((node) => node.busGroups.flatMap((group) => group.pins.flatMap((pin) =>
      pin.width && (node.kind === 'top_inputs' || (node.kind === 'ip' && pin.direction === 'OUTPUT'))
        ? [{ endpoint: pin.endpoint, label: pin.endpoint, width: pin.width }] : [],
    )));
  }, [state, concatEndpoint]);
  const signalCounts = useMemo(() => {
    const counts = new Map<SignalKind, number>();
    for (const { signalKind } of displayedEdges) counts.set(signalKind, (counts.get(signalKind) ?? 0) + 1);
    return counts;
  }, [displayedEdges]);
  const hasLegend = signalCounts.size > 0;
  useEffect(() => {
    if (activeSignalFilter && !signalCounts.has(activeSignalFilter)) setActiveSignalFilter(null);
  }, [activeSignalFilter, signalCounts]);

  const layoutInput = useMemo(() => JSON.stringify([
    state && projectKey(state),
    state?.nodes.map((node) => [node.id, node.kind, nodeGeometry(node, open)]),
    displayedEdges.map((edge) => [edge.id, edge.sourceNode, edge.sourceHandle, edge.targetNode, edge.targetHandle]),
    Object.entries(state?.savedPositions ?? {}).sort(([a], [b]) => a.localeCompare(b)),
  ]), [state, displayedEdges, open]);
  const layoutSources = useRef({ state, displayedEdges, open, layout, moved });
  layoutSources.current = { state, displayedEdges, open, layout, moved };

  useEffect(() => {
    const input = layoutSources.current;
    if (!input.state?.nodes.length) return;
    let current = true;
    void layoutCanvas(input.state.nodes, input.displayedEdges, input.open, undefined, input.state.savedPositions).then((next) => {
      if (!current) return;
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

  const fitBounds = useCallback(() => {
    const container = root.current;
    if (!container?.clientWidth || !container.clientHeight) return false;
    const { state, open, layout, moved, displayedEdges } = layoutSources.current;
    const rectangles = (state?.nodes ?? []).flatMap((node) => {
      const point = nodePosition(node.id, layout, moved);
      if (!point) return [];
      const { width, height, stubClearance } = nodeGeometry(node, open);
      return [{ x: point.x - stubClearance.left, y: point.y, width: width + stubClearance.left + stubClearance.right, height }];
    });
    if (!rectangles.length) return false;
    const routePoints = displayedEdges.flatMap((edge) =>
      Object.hasOwn(moved, edge.sourceNode) || Object.hasOwn(moved, edge.targetNode) ? [] : layout.routes[edge.id] ?? []);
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

  const promote = (endpoint: string) => bridge.post({ type: 'promoteToTop', endpoint });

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
  const nodes = (state?.nodes ?? []).flatMap<FlowNode>((card) => {
    const position = nodePosition(card.id, layout, moved);
    if (!position) return [];
    const node = { id: card.id, position, selectable: false, measured: Object.hasOwn(measured, card.id) ? measured[card.id] : undefined };
    const data: CanvasNodeData = {
      card, open, synced: activeIds, language, readOnly, onReveal: reveal, highlighted, onTracePin: tracePin,
      onConcat: (pin) => {
        closePopovers();
        setConcatEndpoint(pin.endpoint);
      },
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
    if (card.kind === 'ip') return [{
      ...node, type: 'ipNode', dragHandle: '.ip-header', data: {
        ...data, onPromote: promote, onEditTieOff: editTieOff,
        onEditInstance: (node, x, y) => {
          closePopovers();
          setInstanceEditor({ nodeId: node.id, anchor: { x, y } });
        },
        onSetFloating: (endpoint, floating) => bridge.post({ type: 'setFloating', endpoint, floating }),
        onDrillDown: (instance, module) => {
          closePopovers();
          setSelected(new Set());
          bridge.post({ type: 'drillDown', instance, module });
        },
        onRevealRtl: (path, line) => bridge.post({ type: 'revealSource', file: 'rtl', path, line }),
      },
    }];
    return [{
      ...node, type: 'boundaryPort', dragHandle: '.boundary-header', data: {
        ...data, card: { ...card, kind: card.kind },
        onRename: (oldName, newName) => bridge.post({ type: 'renameTopPort', oldName, newName }),
        onRemove: (portName) => bridge.post({ type: 'removeTopPort', portName }),
      },
    }];
  });
  const positioned = new Set(nodes.map((node) => node.id));
  const linkedLine = cursor?.fileKind === 'verilog' ? 'verilogLine' : 'yamlLine';
  const matchingOrigins = new Set(displayedEdges.filter((edge) =>
    activeIds.has(edge.id) || edge[linkedLine] === cursor?.line).map((edge) => edge.originId));
  const edges: BusFlowEdge[] = displayedEdges.filter((edge) => positioned.has(edge.sourceNode) && positioned.has(edge.targetNode))
    .map((edge) => ({
      id: edge.id, source: edge.sourceNode, sourceHandle: edge.sourceHandle, target: edge.targetNode, targetHandle: edge.targetHandle,
      type: 'bus', selected: selected.has(edge.id), ariaLabel: `${edge.sourceEndpoint} → ${edge.targetEndpoint}`,
      data: {
        wire: edge, activeSignalFilter, markerPrefix, language, readOnly, onEditMapping: editMapping,
        protocol: edge.protocol, traced: trace?.edgeIds.has(edge.id),
        active: Boolean(searchHit && 'edgeId' in searchHit && searchHit.edgeId === edge.id) ||
          activeIds.has(edge.id) || edge[linkedLine] === cursor?.line ||
          Boolean(edge.originId && activeIds.has(edge.originId) && !matchingOrigins.has(edge.originId)),
        route: Object.hasOwn(moved, edge.sourceNode) || Object.hasOwn(moved, edge.targetNode) ? undefined : layout.routes[edge.id],
      },
    }));

  const onNodesChange: OnNodesChange<FlowNode> = (changes) => {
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
      bridge.post({ type: 'connectBus', ...groups });
      return;
    }
    const endpoints = connectionEndpoints(state.nodes, connection);
    if (!endpoints) return;
    const key = JSON.stringify([endpoints.source, endpoints.target]);
    if (pointer.current) {
      if (drops.current.size >= 16) drops.current.clear();
      drops.current.set(key, pointer.current);
    }
    bridge.post({ type: 'connect', ...endpoints });
  }

  function applyMapping(fields: Pick<ConnectMessage, 'widthMapping' | 'msb' | 'lsb' | 'customPad' | 'replaceExisting'>) {
    if (!prompt || readOnly) return;
    setPrompt(undefined);
    setSmartConnectResult((previous) => previous && { ...previous, widthMismatches: previous.widthMismatches.filter(
      ({ source, target }) => source !== prompt.source || target !== prompt.target,
    ) });
    bridge.post({ type: 'connect', source: prompt.source, target: prompt.target, ...fields });
  }

  const disconnect = useCallback((wires: CanvasEdge[]) => {
    if (readOnly || !wires.length) return;
    setMenu(undefined);
    setSelected(new Set());
    const connIds = [...new Set(wires.flatMap((wire) => wire.connIds))];
    if (connIds.length) bridge.post({ type: 'disconnect', connIds });
    for (const endpoint of new Set(wires.filter((wire) => !wire.connIds.length).map((wire) => wire.targetEndpoint))) {
      bridge.post({ type: 'disconnect', endpoint });
    }
  }, [bridge, readOnly]);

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
      const hasPopover = Boolean(menuWire || prompt || tiePrompt || editedInstance || concatTarget || searchOpen);
      if (event.key === 'Escape' && (hasPopover || trace || selected.size || searchHit)) {
        event.preventDefault();
        closePopovers();
        setSelected(new Set());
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
        if (wire) {
          event.preventDefault();
          const bounds = edgeElement.getBoundingClientRect();
          showEdgeMenu(wire, { x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2 }, command);
        }
      }
      if (readOnly) return;
      if (!prompt && !tiePrompt && !editedInstance && !concatTarget && !searchOpen &&
        (event.key === 'Delete' || event.key === 'Backspace')) {
        const wires = displayedEdges.filter((edge) => selected.has(edge.id));
        if (wires.length) {
          event.preventDefault();
          disconnect(wires);
        }
      }
      if (!hasPopover && command && (key === 'z' || (event.ctrlKey && key === 'y'))) {
        event.preventDefault();
        bridge.post({ type: key === 'y' || event.shiftKey ? 'redo' : 'undo' });
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [bridge, closePopovers, concatTarget, disconnect, displayedEdges, editedInstance, menuWire, navigateBreadcrumb,
    openSearch, parentDepth, prompt, readOnly, searchHit, searchOpen, selected, showEdgeMenu, tiePrompt, trace]);

  function savePosition(node: FlowNode) {
    const { id, position } = node;
    const original = nodePosition(id, layout);
    if (!readOnly && (original?.x !== position.x || original?.y !== position.y)) {
      const affected = new Set(displayedEdges.filter((edge) => edge.sourceNode === id || edge.targetNode === id).map((edge) => edge.id));
      setLayout((current) => ({
        positions: { ...current.positions, [id]: position },
        routes: Object.fromEntries(Object.entries(current.routes).filter(([edgeId]) => !affected.has(edgeId))),
      }));
      setState((current) => current && { ...current, savedPositions: { ...current.savedPositions, [id]: position } });
      bridge.post({ type: 'saveLayout', positions: { [id]: position } });
    }
    setMoved(({ [id]: _, ...remaining }) => remaining);
  }

  function autoLayout() {
    requestedAnchor.current = undefined;
    requestedFit.current = true;
    setMoved({});
    setState((current) => current && { ...current, savedPositions: undefined });
    setLayoutRequest((value) => value + 1);
    if (!readOnly) bridge.post({ type: 'clearLayout' });
  }

  function selectSearchNode(nodeId: string, endpoint?: string) {
    const card = state?.nodes.find((node) => node.id === nodeId);
    if (!card) return;
    const group = endpoint && layoutGroups(card).find((item) => item.pins.some((pin) => pin.endpoint === endpoint));
    const key = group && !isIndividualGroup(group) && groupKey(card, group);
    const hit = { nodeId, endpoint };
    focusRequest.current = { hit, waitFor: key && !open.has(key) ? layout : undefined };
    if (focusRequest.current.waitFor && key) setOpen((previous) => new Set([...previous, key]));
    setSelected(new Set());
    setSearchHit(hit);
  }

  function selectSearchEdge(edgeId: string) {
    const hit = { edgeId };
    focusRequest.current = { hit };
    setSearchHit(hit);
    setSelected(new Set([edgeId]));
  }

  useEffect(() => {
    const request = focusRequest.current;
    if (!request || request.waitFor === layout) return;
    const { hit } = request;
    const pointFor = (id: string, endpoint?: string) => {
      const position = nodePosition(id, layout, moved);
      const node = state?.nodes.find((node) => node.id === id);
      if (!position || !node) return;
      const geometry = nodeGeometry(node, open);
      const port = geometry.ports.find((port) => port.id === endpoint);
      return { x: position.x + (port ? port.side === 'right' ? geometry.width : 0 : geometry.width / 2),
        y: position.y + (port?.y ?? geometry.height / 2) };
    };
    let point: Point | undefined;
    if ('nodeId' in hit) point = pointFor(hit.nodeId, hit.endpoint);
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
    root.current?.focus({ preventScroll: true });
    void flow.setCenter(point.x, point.y, { zoom: Math.max(flow.getZoom(), 0.8), duration: 300 });
  }, [displayedEdges, flow, layout, moved, open, searchHit, state]);

  const readyToExport = Boolean(state && state.nodes.every((node) => positioned.has(node.id)));
  useEffect(() => {
    if (!exportRequest || !readyToExport || !state) return;
    let current = true;
    const frame = requestAnimationFrame(async () => {
      if (!root.current) return;
      const { format } = exportRequest;
      try {
        const svg = buildStandaloneSvg(root.current, { theme, title: state.topModule });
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
  }, [bridge, exportRequest, readyToExport, state, theme]);

  return (
    <div className="stitch-workbench" data-theme={theme} data-preview={Boolean(bridge.preview)}>
      <main className="canvas-area" aria-label={copy.canvas} ref={root} tabIndex={-1}
        onPointerDownCapture={(event) => {
          if (menu && event.target instanceof Element && !event.target.closest('.edge-action-menu')) setMenu(undefined);
        }}
        onPointerUpCapture={(event) => { pointer.current = { x: event.clientX, y: event.clientY }; }}>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} colorMode={theme}
          onNodesChange={onNodesChange} onConnect={readOnly ? undefined : connect}
          onNodeDragStop={(_, node) => savePosition(node)}
          onConnectStart={readOnly ? undefined : onConnectStart} onConnectEnd={readOnly ? undefined : onConnectEnd}
          onMoveStart={(event) => { if (event) autoFrame.current = false; }}
          nodesConnectable={!readOnly} nodesDraggable={!readOnly} nodesFocusable={false} deleteKeyCode={null}
          connectionMode={ConnectionMode.Loose} minZoom={minZoom} maxZoom={2.25}
          isValidConnection={(connection) => Boolean(!readOnly && state &&
            (busConnection(connection) || connectionEndpoints(state.nodes, connection)))}
          onPaneClick={() => { closePopovers(); setSelected(new Set()); setSearchHit(undefined); }}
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
            onMinimap={() => setMinimapOpen((value) => !value)}
            onExport={(format) => setExportRequest({ format })}
            onSmartConnect={readOnly ? undefined : () => bridge.post({ type: 'smartConnect' })}
            onFold={() => {
              if (!state) return;
              setFolded(!folded);
              setOpen(folded ? allGroups(state.nodes) : new Set());
              requestedFit.current = true;
              setLayoutRequest((value) => value + 1);
              bridge.post({ type: 'toggleBundle', bundleBuses: !folded });
            }}
            onLayout={autoLayout}
            onVerilator={readOnly ? undefined : () => { setRunning(true); setResult(undefined); bridge.post({ type: 'runVerilator' }); }}
            onTheme={(next) => { setTheme(next); bridge.post({ type: 'toggleTheme', theme: next }); }}
            onOpenYaml={readOnly ? undefined : () => bridge.post({ type: 'openYaml' })}
            onLanguage={(next) => { setLanguage(next); bridge.post({ type: 'toggleLanguage', language: next }); }}>
            {hierarchy && <BreadcrumbBar context={hierarchy} language={language} onNavigate={navigateBreadcrumb}
              onPromote={() => bridge.post({ type: 'promoteSubProject' })} />}
            {trace && <button type="button" className="trace-chip" onClick={() => setTraceStart(undefined)}>
              <span aria-hidden="true">× </span>{copy.clearTrace}
            </button>}
            {exportFailed && <p className="sync-pill" role="status">{copy.exportFailed}</p>}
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
          onRenameNet={(netId, newName) => bridge.post({ type: 'renameNet', netId, newName })}
          onDelete={() => disconnect([menuWire])}
          onEditMapping={menuWire.allowedMappings?.length && menuWire.sourceWidth != null && menuWire.targetWidth != null &&
            menuWire.sourceWidth !== menuWire.targetWidth && !menuWire.isBus
            ? () => editMapping(menuWire, menu.anchor.x, menu.anchor.y) : undefined}
          onToggleInvert={(connId, invert) => bridge.post({ type: 'toggleInvert', connId, invert })}
          onToggleTrace={() => {
            setTraceStart(trace?.edgeIds.has(menuWire.id) ? undefined : { edgeId: menuWire.id, endpoint: menuWire.sourceEndpoint });
            setMenu(undefined);
          }}
          onClose={() => setMenu(undefined)} />}
        {instanceEditor && editedInstance && !readOnly && <InstanceEditPopover node={editedInstance} language={language}
          x={canvasAnchor(root.current, instanceEditor.anchor).screenX} y={canvasAnchor(root.current, instanceEditor.anchor).screenY}
          existingNames={state?.nodes.filter((node) => node.kind === 'ip').map((node) => node.id) ?? []}
          onSave={(payload) => { setInstanceEditor(undefined); bridge.post({ type: 'updateInstance', ...payload }); }}
          onDuplicate={(instanceName) => { setInstanceEditor(undefined); bridge.post({ type: 'duplicateInstance', instanceName }); }}
          onDelete={(instanceName) => { setInstanceEditor(undefined); bridge.post({ type: 'removeInstance', instanceName }); }}
          onClose={() => setInstanceEditor(undefined)} />}
        {concatTarget?.width && !readOnly && <GlueConcatDialog open language={language} targetEndpoint={concatTarget.endpoint}
          targetWidth={concatTarget.width} candidateDrivers={concatDrivers}
          onClose={() => setConcatEndpoint(undefined)}
          onApply={(target, sources) => { setConcatEndpoint(undefined); bridge.post({ type: 'setConcat', target, sources }); }} />}
        {!readOnly && smartConnectResult && <SmartConnectBanner {...smartConnectResult} language={language}
          onClose={() => setSmartConnectResult(undefined)} onMapWidth={(mismatch, x, y) => openMapping(mismatch, { x, y })} />}
        {!readOnly && prompt && <WidthMappingPopover key={JSON.stringify([prompt.source, prompt.target, prompt.replaceExisting])}
          prompt={prompt} language={language}
          onClose={() => setPrompt(undefined)} onApply={applyMapping} />}
        {!readOnly && tiePrompt && <TieOffPopover key={tiePrompt.endpoint} prompt={tiePrompt} language={language}
          onClose={() => setTiePrompt(undefined)} onApply={(message) => { setTiePrompt(undefined); bridge.post(message); }} />}
      </main>
      {bridge.preview && state && <CodePreview host={bridge.preview} state={state} language={language}
        cursor={cursor} onCursor={(fileKind, line) => setCursor({ fileKind, line })} />}
    </div>
  );
}
